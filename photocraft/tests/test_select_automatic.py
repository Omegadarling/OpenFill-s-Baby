# SPDX-License-Identifier: Apache-2.0
"""Adversarial point hits, singular descriptions, and selection cache boundaries. No GPU."""

import io
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image, ImageChops

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "photocraft"), str(ROOT / "gimp-openfill")]

from openfill_photocraft import selection_cache  # noqa: E402
from openfill_photocraft import wevisone as w  # noqa: E402
from openfill_photocraft.selection_description import at_position, position  # noqa: E402

from openfill.backend import GenerationCancelled  # noqa: E402

SIZE = 600, 400
CENTER = 300, 200
CLICK = 0.5, 0.5


def mask(rect, fill=255):
    image = Image.new("L", SIZE)
    image.paste(fill, rect)
    return image


def encode(image):
    stream = io.BytesIO()
    image.save(stream, "PNG")
    return stream.getvalue()


def active():
    return False


class PreviewReads(unittest.TestCase):
    @staticmethod
    def previews(count):
        return [{"type": "temp", "filename": str(i), "subfolder": "here"} for i in range(count)]

    def test_reads_three_at_a_time_in_metadata_order(self):
        owner = threading.get_ident()
        barrier = threading.Barrier(3, timeout=5)
        release_first = threading.Event()
        active_readers = set()
        lock = threading.Lock()

        def fetch(filename, folder, kind):
            self.assertEqual((folder, kind), ("here", "temp"))
            i = int(filename)
            if i < 3:
                with lock:
                    active_readers.add(threading.get_ident())
                barrier.wait()
                if i == 0:
                    self.assertTrue(release_first.wait(4))
                elif i == 2:
                    release_first.set()
            return encode(Image.new("L", (45, 52), 100 + i))

        def cancelled():
            self.assertEqual(threading.get_ident(), owner)
            return False

        client = Mock()
        client.view.side_effect = fetch
        got = w._preview_masks(client, self.previews(7), (45, 52), cancelled)
        self.assertEqual(len(active_readers), 3)
        self.assertEqual([m.getpixel((0, 0)) for m in got], list(range(100, 107)))
        self.assertEqual(client.view.call_count, 7)

    def test_cancel_during_first_group_prevents_prefetching_the_rest(self):
        client = Mock()
        stopped = threading.Event()

        def fetch(*_):
            stopped.set()
            return encode(Image.new("L", (45, 52), 200))

        client.view.side_effect = fetch
        with self.assertRaises(GenerationCancelled):
            w._preview_masks(client, self.previews(10), (45, 52), stopped.is_set)
        self.assertLessEqual(client.view.call_count, 3)

    def test_rejects_bad_metadata_before_fetch_and_wrong_dimensions_before_reuse(self):
        client = Mock()
        previews = self.previews(9)
        previews[-1]["type"] = "input"
        with self.assertRaisesRegex(ValueError, "unexpected preview"):
            w._preview_masks(client, previews, (45, 52), active)
        client.view.assert_not_called()
        client.view.return_value = encode(Image.new("L", (32, 32), 200))
        with self.assertRaisesRegex(ValueError, "dimensions"):
            w._preview_masks(client, self.previews(9), (45, 52), active)
        self.assertLessEqual(client.view.call_count, 3)


class WarmBoxTests(unittest.TestCase):
    def setUp(self):
        self.model = w.WeVisOne(".")
        self.client = Mock(base_url="http://engine-a")
        self.model._client = Mock(return_value=self.client)
        self.source = Image.new("RGB", SIZE, "gold")
        self.box = (0.16, 0.24, 0.339, 0.51)
        self.matte = mask((100, 100, 200, 200))
        self.model._listed = selection_cache.Answers(2_000_000, 1)
        self.remember([self.matte])
        self.model._instances = Mock(side_effect=RuntimeError("normal crop"))

    def remember(self, mattes):
        key = ("http://engine-a", "model", selection_cache.fingerprint(self.source)[0], "instances", w.DEFAULT_QUERY)
        self.model._listed.put(key, "", mattes)

    def select(self, query=w.DEFAULT_QUERY, encoder="model", cancel=active):
        with patch.object(w, "encoder", return_value=encoder):
            return self.model.mask(None, self.source, query, None, Mock(), cancel, box=self.box)

    def test_tight_warm_box_reuses_the_whole_matte_without_another_request(self):
        result = self.select()
        self.assertEqual(result, w.clean_matte(self.matte))
        self.model._instances.assert_not_called()
        result.paste(0, (0, 0, *SIZE))
        self.assertEqual(self.select(), w.clean_matte(self.matte))
        with self.assertRaises(GenerationCancelled):
            self.select(cancel=lambda: True)

    def test_a_translucent_second_object_outside_the_box_requires_a_close_up(self):
        for opacity in (64, 92, 127):
            matte = self.matte.copy()
            matte.paste(opacity, (440, 240, 540, 340))
            self.remember([matte])
            with self.assertRaisesRegex(RuntimeError, "normal crop"):
                self.select()

    def test_ambiguous_cut_off_faint_or_sparse_instances_still_get_a_close_up(self):
        sparse = self.matte.copy()
        sparse.paste(0, (104, 104, 196, 196))
        for mattes in (
            [self.matte, mask((110, 110, 195, 190))],
            [mask((93, 100, 195, 200))],
            [mask((100, 100, 200, 200), 72)],
            [sparse],
            [mask((120, 125, 185, 180))],
        ):
            self.remember(mattes)
            with self.assertRaisesRegex(RuntimeError, "normal crop"):
                self.select()

    def test_no_reuse_for_a_description_another_engine_or_edited_pixels(self):
        with self.assertRaisesRegex(RuntimeError, "normal crop"):
            self.select("a plant")
        with self.assertRaisesRegex(RuntimeError, "normal crop"):
            self.select(encoder="other")
        self.client.base_url = "http://engine-b"
        with self.assertRaisesRegex(RuntimeError, "normal crop"):
            self.select()
        self.client.base_url = "http://engine-a"
        self.source.putpixel((507, 325), (0, 0, 0))
        with self.assertRaisesRegex(RuntimeError, "normal crop"):
            self.select()

    def test_previously_answered_crop_stays_authoritative(self):
        # (96,96,204,204) with half a box around it.
        crop = self.source.crop((42, 42, 258, 258))
        key = (self.client.base_url, "model", selection_cache.fingerprint(crop)[0], "instances", w.DEFAULT_QUERY)
        self.model._answers.put(key, "", [Image.new("L", crop.size, 255)])
        with self.assertRaisesRegex(RuntimeError, "normal crop"):
            self.select()


class PickTests(unittest.TestCase):
    def test_a_spot_on_an_unrelated_small_object_does_not_steal_a_click(self):
        background = mask((200, 100, 400, 300))
        speck = mask((10, 10, 25, 35))
        for x in (300, 301):
            speck.putpixel((x, 200), 80)
            self.assertEqual(w.choose_matte([background, speck], CLICK), background)
            self.assertEqual(w.choose_matte([speck, background], CLICK), background)
            with self.assertRaises(w.NothingFound):
                w.choose_matte([speck], CLICK)

    def test_a_small_solid_thing_or_a_single_pixel_strand_can_still_win(self):
        behind = mask((200, 100, 400, 300))
        for foreground in (mask((300, 200, 302, 202)), mask((210, 200, 390, 201), 26)):
            self.assertEqual(w.choose_matte([behind, foreground], CLICK), foreground)
        wire = mask((210, 201, 390, 202), 44)
        self.assertEqual(w.choose_matte([wire], CLICK), wire)

    def test_a_speck_at_the_frame_edge_is_ambiguous_but_a_visible_gap_is_not(self):
        behind = mask((200, 0, 400, 150))
        other = mask((10, 10, 25, 35))
        other.putpixel((300, 2), 255)
        self.assertEqual(w.choose_matte([behind, other], (0.5, 2 / 400)), behind)
        other.putpixel((300, 0), 255)
        self.assertEqual(w.choose_matte([behind, other], (0.5, 0.0)), other)

    def test_an_empty_looking_fleck_is_no_match_but_a_large_translucent_object_is(self):
        fleck = mask((300, 200, 303, 203), 12)
        glass = mask((270, 175, 330, 225), 37)
        for point in (None, CLICK):
            with self.subTest(point=point):
                with self.assertRaises(w.NothingFound):
                    w.choose_matte([fleck], point)
                self.assertEqual(w.choose_matte([fleck, glass], point), glass)

    def test_a_large_box_rejects_small_spots_and_keeps_long_thin_objects(self):
        box = (180, 100, 420, 300)
        spot = mask((299, 199, 302, 202))
        wire = mask((220, 200, 397, 201))
        self.assertIsNone(w.choose_box_matte([spot], box))
        self.assertEqual(w.choose_box_matte([spot, wire], box), wire)
        self.assertEqual(w.choose_box_matte([spot], (298, 198, 303, 203)), spot)
        small = mask((292, 192, 308, 208))
        self.assertEqual(w.choose_box_matte([small], box), small)

    def test_local_cleanup_preserves_full_frame_grid_holes_and_soft_edges(self):
        for size in ((641, 500), (1281, 929), (2177, 1321)):
            alpha = Image.new("L", size)
            alpha.paste(190, (253, 125, 463, 279))
            alpha.paste(55, (280, 159, 410, 240))
            alpha.paste(0, (292, 170, 390, 212))
            alpha.paste(36, (225, 200, 253, 201))
            for index, level in enumerate(range(110, 5, -9)):
                alpha.paste(level, (292, 158 + index, 390, 159 + index))
            block = (max(size) + w.WORK - 1) // w.WORK
            self.assertEqual(w.clean_matte(alpha), w._clean_region(alpha, max(size), block))

    def test_a_fleck_in_the_crop_falls_through_to_the_real_object_in_the_full_image(self):
        model = w.WeVisOne(".")
        model._client = Mock()
        target = mask((230, 145, 365, 250))

        def answer(client, name, frame, query, progress, cancel, *, cache=True):
            if cache:
                return [target]
            patch_mask = Image.new("L", frame.size)
            patch_mask.putpixel(tuple(n // 2 for n in frame.size), 255)
            return [patch_mask]

        model._instances = answer
        with patch.object(w, "encoder", return_value="enc"):
            result = model.mask(
                None, Image.new("RGB", SIZE), w.DEFAULT_QUERY, None, Mock(), active, box=(0.35, 0.32, 0.65, 0.68)
            )
        self.assertEqual(result, target)

    def test_a_genuine_miss_gets_the_close_up_but_preview_errors_stop_it(self):
        model = w.WeVisOne(".")
        model._client = Mock()
        model._instances = Mock(side_effect=[[mask((300, 200, 302, 202), 10)], ValueError("bad preview")])
        with patch.object(w, "encoder", return_value="enc"), self.assertRaisesRegex(ValueError, "bad preview"):
            model.mask(None, Image.new("RGB", SIZE), w.DEFAULT_QUERY, CLICK, Mock(), active)
        self.assertEqual(model._instances.call_count, 2)

    def test_a_shifted_minimum_never_wraps_the_border_into_a_solid_square(self):
        stripe = mask((0, 0, 7, 400), 127)
        stripe.paste(127, (594, 0, 600, 400))
        self.assertFalse(w._thick(stripe, (1, 25), 127, 1))
        stripe.paste(127, (0, 0, 13, 13))
        self.assertTrue(w._thick(stripe, (0, 0), 127, 1))
        self.assertFalse(w._thick(stripe, (0, 0), 128, 1))


class DescriptionTests(unittest.TestCase):
    def setUp(self):
        self.left = mask((85, 130, 180, 260))
        self.right = mask((350, 140, 435, 270))
        self.pair = [self.right, self.left]
        self.model = w.WeVisOne(".")
        self.model._client = Mock()

    def select(self, query, *responses):
        self.model._instances = Mock(side_effect=responses)
        with patch.object(w, "encoder", return_value="enc"):
            return self.model.mask(None, Image.new("RGB", SIZE), query, None, Mock(), active)

    def test_a_count_or_quantifier_on_an_unchanging_plural_does_not_choose_only_one(self):
        for query in (
            "the five sheep on the left",
            "six fish on the right",
            "many deer on the left",
            "the ten sheep on the right",
            "the twenty-one fish on the left",
        ):
            self.assertIsNone(position(query), query)

    def test_an_ordinal_or_middle_object_does_not_force_the_outermost_instance(self):
        for query in (
            "fourth vase on the left",
            "middle vase on the right",
            "the centre vase at the bottom",
            "the fifteenth chair on the right",
        ):
            self.assertIsNone(position(query), query)

    def test_an_explicit_single_position_selects_that_object_from_the_returned_instances(self):
        for query, expected in (
            ("the person on the left", self.left),
            ("the rightmost person", self.right),
            ("Please SELECT the LEFT-MOST red mug.", self.left),
        ):
            self.assertEqual(self.select(query, self.pair), expected)
            self.assertEqual(self.model._instances.call_count, 1)
        upper, lower = mask((230, 10, 390, 115)), mask((220, 230, 375, 340))
        self.assertEqual(self.select("the print at the bottom", [upper, lower]), lower)
        self.assertEqual(self.select("the topmost print", [upper, lower]), upper)

    def test_multiple_or_relative_objects_still_have_their_exact_union(self):
        self.assertEqual(position("mask on the right"), ("right", "mask"))
        self.assertEqual(position("Mask the hat on the right"), ("right", "hat"))
        for query in (
            "the two men on the left",
            "all cups on the left",
            "the left shoe",
            "the cup left of the bag",
            "the building behind the house on the right",
            "leftmost geese",
            "rightmost mice",
            "the bench near the tree on the left",
            "the sign above the door on the right",
            "the man and woman on the left",
            "the second object from the left",
            "the handles on the right",
        ):
            self.assertIsNone(position(query))
            self.assertEqual(self.select(query, self.pair), ImageChops.lighter(*self.pair))

    def test_a_miss_retries_once_without_losing_colour_or_position(self):
        self.assertEqual(self.select("the red mug on the right", [], self.pair), self.right)
        self.assertEqual(
            [call.args[3] for call in self.model._instances.call_args_list], ["the red mug on the right", "red mug"]
        )
        self.assertEqual(self.select("Please select the blue mug", [], [self.left]), self.left)
        self.assertEqual(self.model._instances.call_args.args[3], "the blue mug")

    def test_an_extreme_must_not_be_a_pair_of_separate_objects(self):
        from openfill_photocraft.selection_description import counted_masks

        pair = mask((20, 100, 55, 150))
        pair.paste(255, (75, 100, 110, 150))
        masks = [pair, mask((320, 100, 355, 150)), mask((475, 100, 510, 150))]
        for speck in (0, 255):
            pair.putpixel((210, 109), speck)
            self.assertIsNone(at_position(masks, "left"))
            self.assertIsNone(counted_masks(masks, 2, "left"))

    def test_a_broader_answer_requires_a_clear_winner(self):
        for masks in ([], [self.left], [self.left, self.left], [self.left, mask((5, 5, 8, 8))]):
            self.assertIsNone(at_position(masks, "left"))
            with self.assertRaises(w.NothingFound):
                self.select("the leftmost red vase", [], masks)
            self.assertEqual(self.model._instances.call_count, 2)

    def test_a_plain_query_miss_or_a_model_error_has_no_extra_pass(self):
        with self.assertRaises(w.NothingFound):
            self.select("the yellow vase", [])
        self.assertEqual(self.model._instances.call_count, 1)
        with self.assertRaisesRegex(ValueError, "wrong size"):
            self.select("select the yellow vase", ValueError("wrong size"))
        self.assertEqual(self.model._instances.call_count, 1)


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock(base_url="http://one")
        self.client.object_info.return_value = {"PreviewAny": {}}
        self.client.upload_image.return_value = "picture.png"
        self.client.queue_prompt.return_value = "p"
        self.client.wait_for.return_value = {
            "outputs": {
                "5": {"images": [{"type": "temp", "filename": "p.png"}]},
                "6": {"text": ["A bird"]},
            }
        }
        self.chosen = mask((90, 85, 391, 230))
        self.client.view.return_value = encode(self.chosen)
        self.picture = self.chosen.convert("RGB")
        self.model = w.WeVisOne(".")

    def instances(self, name="enc", query="bird", cache=True, cancel=active):
        return self.model._instances(self.client, name, self.picture, query, None, cancel, cache=cache)

    def test_identical_pixels_skip_compression_and_outputs_are_not_shared_with_the_caller(self):
        with (
            patch.object(selection_cache, "png", wraps=selection_cache.png) as encode_metadata,
            patch.object(w, "png", wraps=w.png) as encode_normal,
        ):
            self.instances()[0].putpixel(CENTER, 0)
            self.picture = self.picture.copy()
            self.assertEqual(self.instances(), [self.chosen])
            self.instances()[0].paste(0, (0, 0, *SIZE))
            self.assertEqual(self.instances(), [self.chosen])
            self.assertEqual(encode_normal.call_count + encode_metadata.call_count, 1)
        self.assertEqual(self.client.queue_prompt.call_count, 1)

    def test_a_repeated_crop_does_not_evict_the_full_frame(self):
        self.instances()
        for _ in range(2):
            self.instances(query="crop", cache=False)
            self.instances()
        self.assertEqual(self.client.queue_prompt.call_count, 2)

    def test_engine_encoder_query_and_source_pixels_are_part_of_the_key(self):
        self.instances()
        self.client.base_url = "http://two"
        self.instances()
        self.instances("other")
        self.instances("other", "cloud")
        self.picture.putpixel((1, 1), (4, 5, 6))
        self.instances("other", "cloud")
        self.assertEqual(self.client.queue_prompt.call_count, 5)

    def test_same_bytes_with_different_dimensions_or_alpha_are_distinct(self):
        images = [Image.new("RGB", (4, 6)), Image.new("RGB", (6, 4)), Image.new("RGBA", (3, 6))]
        transparent = images[0].copy()
        transparent.info["transparency"] = (0, 0, 0)
        images.append(transparent)
        self.assertEqual(len({selection_cache.fingerprint(im)[0] for im in images}), len(images))

    def test_questions_and_instances_only_cancel_their_own_prompt(self):
        ask, segment = self.model._questions(self.client, "enc", active, 60)
        ask(self.picture, "What is this?")
        segment(self.picture, "bird")
        self.instances()
        waits = self.client.wait_for.call_args_list
        self.assertEqual(len(waits), 3)
        self.assertTrue(all(call.kwargs["shared_queue"] for call in waits))

    def test_questions_reuse_only_the_same_task_across_sessions(self):
        for _ in range(2):
            ask, segment = self.model._questions(self.client, "enc", active, 60)
            self.assertEqual(ask(self.picture, "bird"), "A bird")
            masks = segment(self.picture, "bird")
            self.assertEqual(masks, [self.chosen])
            masks[0].putpixel(CENTER, 0)
        self.assertEqual(self.client.queue_prompt.call_count, 2)
        self.assertEqual(self.client.upload_image.call_count, 1)

    def test_cancel_errors_and_empty_masks_do_not_poison_results(self):
        history = self.client.wait_for.return_value
        self.client.wait_for.side_effect = [RuntimeError("offline"), {"outputs": {}}, history, history]
        with self.assertRaisesRegex(RuntimeError, "offline"):
            self.instances()
        self.assertEqual(self.instances(), [])
        self.client.view.return_value = encode(Image.new("L", SIZE))
        self.assertIsNone(self.instances()[0].getbbox())
        self.client.view.return_value = encode(self.chosen)
        self.assertEqual(self.instances(), [self.chosen])
        with self.assertRaises(GenerationCancelled):
            self.instances(cancel=lambda: True)
        self.assertEqual(self.client.queue_prompt.call_count, 4)

    def test_a_cancel_during_preview_download_does_not_save_the_interrupted_answer(self):
        pending = []

        def interrupt(*args):
            pending.append(True)
            return encode(self.chosen)

        self.client.view.side_effect = interrupt
        with self.assertRaises(GenerationCancelled):
            self.instances(cancel=lambda: bool(pending))
        self.assertEqual(self.instances(), [self.chosen])
        self.assertEqual(self.client.queue_prompt.call_count, 2)

    def test_faint_speck_rejected_by_the_picker_is_not_a_successful_answer(self):
        self.client.view.side_effect = [encode(mask((300, 200, 303, 203), 12)), encode(self.chosen)]
        with self.assertRaises(w.NothingFound):
            w.choose_matte(self.instances(), None)
        self.assertEqual(self.instances(), [self.chosen])
        self.assertEqual(self.client.queue_prompt.call_count, 2)

    def test_an_empty_word_answer_or_segment_is_retried(self):
        ask, segment = self.model._questions(self.client, "enc", active, 60)
        history = self.client.wait_for.return_value
        self.client.wait_for.side_effect = [{"outputs": {}}, history, {"outputs": {"6": {"text": ["none"]}}}, history]
        self.assertEqual(ask(self.picture, "what?"), "")
        self.assertEqual(ask(self.picture, "what?"), "A bird")
        self.assertEqual(segment(self.picture, "bird"), [])
        self.assertEqual(segment(self.picture, "bird"), [self.chosen])
        self.assertEqual(self.client.queue_prompt.call_count, 4)

    def test_count_payload_and_recency_bounds(self):
        answers = selection_cache.Answers(limit=12, count=2)
        answers.put("a", "a", [])
        answers.put("b", "b", [])
        answers.get("a")
        answers.put("c", "c", [])
        self.assertIsNone(answers.get("b"))
        answers.put("big", "", [self.chosen])
        self.assertIsNone(answers.get("big"))
        self.assertIsNotNone(answers.get("a"))
        answers.put("d", "abc", [])
        self.assertIsNone(answers.get("a"))
        self.assertEqual(answers.get("d"), ("abc", []))


if __name__ == "__main__":
    unittest.main()
