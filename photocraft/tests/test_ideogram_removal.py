# SPDX-License-Identifier: Apache-2.0
"""Ideogram 4.6 Dev as a removal method: its graph, where it is offered, its place in Automatic and the grey check."""

import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
# The helpers of two sibling test modules and of the shared FLUX 3 tests are used here.
sys.path[:0] = [
    str(ROOT / "photocraft"),
    str(ROOT / "gimp-openfill"),
    str(Path(__file__).resolve().parent),
    str(ROOT / "tests"),
]

import test_auto_removal as auto  # noqa: E402
import test_generate_discovery as discovery  # noqa: E402
import test_removal_plan_selection as plan  # noqa: E402
from openfill_photocraft import modelinfo, removal_check, removal_plan, removal_table, tips  # noqa: E402
from openfill_photocraft.bridge import PCImage, PCLayer  # noqa: E402
from openfill_photocraft.removal_plan import AUTO_REMOVAL  # noqa: E402
from openfill_photocraft.service import LAST_METHOD, Service  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

from openfill import remote_models, workflow  # noqa: E402
from openfill.app import App  # noqa: E402
from openfill.backend import IDEOGRAM46_TEMPLATE, InpaintRequest, ModelSpec, Sampling  # noqa: E402
from openfill.geometry import Rect  # noqa: E402
from openfill.remote_models import (  # noqa: E402
    FLUX3_KLEIN_ID,
    H3_IMAGE_ID,
    IDEOGRAM46_BF16_ID,
    IDEOGRAM46_INT8_ID,
    IDEOGRAM46_INT8_MAGIC_ID,
    LAMA_ID,
    QWEN21_LIGHTNING_ID,
    ROREM_ID,
)
from openfill.workflow import Capabilities, build_fill  # noqa: E402

UNET, ENCODER, VAE = (
    "ideogram_4.6_int8_convrot.safetensors",
    "qwen3vl_8b_int8_convrot.safetensors",
    "flux2-vae.safetensors",
)
EVERYTHING = frozenset({ROREM_ID, LAMA_ID, QWEN21_LIGHTNING_ID, FLUX3_KLEIN_ID})


def request(**changes):
    base = InpaintRequest(
        image_png=b"fixture",
        mask_png=b"mask",
        width=1024,
        height=768,
        work_width=1024,
        work_height=768,
        prompt=workflow.IDEOGRAM46_REMOVAL_PROMPT,
        negative="",
        model=ModelSpec(arch="ideogram46", template=IDEOGRAM46_TEMPLATE, unet=UNET, clip1=ENCODER, vae=VAE),
        sampling=Sampling(steps=12, cfg=1.0),
    )
    return replace(base, **changes)


def graph(req):
    return build_fill(req, "openfill-test/source.png", "openfill-test/selection.png", 42, Capabilities())


class GraphTests(unittest.TestCase):
    def test_the_selection_is_greyed_in_the_reference_and_the_instruction_names_it(self):
        g = graph(request())
        self.assertEqual(g["clip"]["inputs"], {"clip_name": ENCODER, "type": "ideogram4", "device": "default"})
        self.assertEqual(g["guide_gray"]["inputs"]["color"], 0x808080)
        self.assertEqual(g["selection_guide"]["inputs"]["destination"], ["load_image", 0])
        self.assertEqual(g["selection_guide"]["inputs"]["mask"], ["selection_support", 0])
        self.assertEqual(g["reference"]["class_type"], "ReferenceMultiLatent")
        self.assertEqual(g["reference"]["inputs"]["images.image0"], ["selection_guide", 0])
        self.assertEqual(g["reference"]["inputs"]["resolution"], "keep resolution")
        self.assertEqual(g["prompt_positive"]["inputs"]["text"], workflow.IDEOGRAM46_REMOVAL_TEXT)
        self.assertIn("gray selected area", workflow.IDEOGRAM46_REMOVAL_TEXT)
        # The model's own recipe: 12 steps on its scheduler, no CFG, sampled from the reference's empty latent.
        self.assertEqual(g["sigmas"]["class_type"], "Ideogram4Scheduler")
        self.assertEqual(g["sigmas"]["inputs"]["steps"], 12)
        self.assertEqual(g["guider"]["class_type"], "BasicGuider")
        self.assertEqual(g["guider"]["inputs"]["conditioning"], ["reference", 0])
        self.assertEqual(g["sampler"]["inputs"]["latent_image"], ["reference", 2])
        self.assertEqual(workflow.total_steps(g), 12)
        # No snapback, no magic prompt, no noise mask: the panel rated those recipes lower or the same.
        kinds = {node["class_type"] for node in g.values()}
        self.assertFalse(kinds & {"Ideogram46Snapback", "Ideogram46MagicPrompt", "SetLatentNoiseMask", "LoraLoader"})

    def test_the_original_is_composited_back_outside_the_selection_once(self):
        g = graph(request())
        last = g[workflow.OUTPUT_NODE]["inputs"]["images"]
        self.assertEqual(last, ["selection_composite", 0])
        self.assertEqual(g["selection_composite"]["inputs"]["destination"], ["load_image", 0])
        self.assertEqual(g["selection_composite"]["inputs"]["mask"], ["selection_support", 0])
        self.assertEqual(
            sum(node["class_type"] == "ImageCompositeMasked" for node in g.values()), 2
        )  # the guide and this

    def test_a_large_crop_is_sampled_at_four_megapixels_and_a_small_one_raised(self):
        self.assertEqual(workflow.ideogram46_removal_size(2496, 1664), (2464, 1632))
        self.assertEqual(workflow.ideogram46_removal_size(1024, 768), (1024, 768))
        for width, height in ((2496, 1664), (4000, 3000), (640, 480), (3000, 500), (1024, 768)):
            w, h = workflow.ideogram46_removal_size(width, height)
            self.assertEqual((w % 32, h % 32), (0, 0))
            self.assertLessEqual(w * h, 4.6 * 1_000_000)
        self.assertGreaterEqual(min(workflow.ideogram46_removal_size(640, 480)), 768)
        big = graph(request(width=2496, height=1664, work_width=2464, work_height=1632))
        self.assertEqual((big["guide_gray"]["inputs"]["width"], big["guide_gray"]["inputs"]["height"]), (2464, 1632))
        self.assertEqual(big["selection_guide"]["inputs"]["destination"], ["image_scale", 0])
        self.assertEqual(big["selection_guide"]["inputs"]["mask"], ["guide_mask", 0])
        self.assertEqual((big["sigmas"]["inputs"]["width"], big["sigmas"]["inputs"]["height"]), (2464, 1632))

    def test_variations_share_one_reference(self):
        g = graph(request(sampling=Sampling(steps=12, cfg=1.0, batch=2)))
        self.assertEqual(g["latent_batch"]["inputs"], {"samples": ["reference", 2], "amount": 2})
        self.assertEqual(g["sampler"]["inputs"]["latent_image"], ["latent_batch", 0])
        self.assertEqual(g["selection_composite"]["inputs"]["destination"], ["source_batch", 0])

    def test_anything_but_a_removal_is_refused(self):
        for changes, words in (
            ({"prompt": "Make the coat red."}, "use it from Remove"),
            ({"mode": "expand"}, "use it from Remove"),
            ({"model": replace(request().model, vae="")}, "FLUX.2 VAE"),
        ):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, words):
                graph(request(**changes))
        with self.assertRaisesRegex(ValueError, "no reference images"):
            workflow.build_ideogram46_removal(request(), "a.png", "b.png", 1, Capabilities(), reference_refs=("c.png",))

    def test_generate_still_has_its_own_builder_and_the_template_waits_its_turn_on_a_server(self):
        self.assertIs(workflow.TXT2IMG_BUILDERS[IDEOGRAM46_TEMPLATE], workflow.build_ideogram46_txt2img)
        self.assertIs(workflow.select_builder(IDEOGRAM46_TEMPLATE), workflow.build_ideogram46_removal)
        self.assertIn(IDEOGRAM46_TEMPLATE, workflow.SERVER_TEMPLATES)
        self.assertEqual(len(set(workflow.SERVER_TEMPLATES)), len(workflow.SERVER_TEMPLATES))

    def test_the_apps_profile_for_it_leaves_generate_sizing_alone(self):
        app = App.__new__(App)
        app.settings = SimpleNamespace(
            max_side_sd15=768, max_side_sdxl=1024, steps=20, cfg=7.0, sampler="euler", scheduler="simple"
        )
        profile = app.profile_for(request().model)
        self.assertEqual(
            (profile.name, profile.min_side, profile.max_side, profile.multiple), ("ideogram46", 768, 2048, 32)
        )
        self.assertIsNotNone(workflow.txt2img_size(request().model, 1024, 1024))  # Generate never asks the profile


class DiscoveryTests(unittest.TestCase):
    def discover(self, **overrides):
        client, _, _ = discovery.engine(**overrides)
        return {entry.id: entry for entry in remote_models._discover_ideogram46(client, "Studio")}

    def removal_nodes(self, *, without=()):
        _, _, node = discovery.engine()
        return {name: node(name) for name in remote_models.IDEOGRAM46_REMOVAL_NODES if name not in without}

    def test_the_plain_entries_remove_where_the_graphs_nodes_are_there(self):
        entries = self.discover(**self.removal_nodes())
        self.assertEqual(entries[IDEOGRAM46_INT8_ID].capabilities, ("remove", "txt2img"))
        self.assertEqual(entries[IDEOGRAM46_BF16_ID].capabilities, ("remove", "txt2img"))
        self.assertNotIn("fill", entries[IDEOGRAM46_INT8_ID].capabilities)  # never an Edit model

    def test_the_magic_prompt_stays_in_generate(self):
        entries = self.discover(**self.removal_nodes())
        self.assertEqual(entries[IDEOGRAM46_INT8_MAGIC_ID].capabilities, ("txt2img",))
        self.assertEqual(entries[remote_models.IDEOGRAM46_BF16_MAGIC_ID].capabilities, ("txt2img",))

    def test_one_missing_node_leaves_generate_only(self):
        for missing in ("ReferenceMultiLatent", "EmptyImage", "ThresholdMask"):
            with self.subTest(missing=missing):
                entries = self.discover(**self.removal_nodes(without=(missing,)), **{missing: {}})
                self.assertEqual(entries[IDEOGRAM46_INT8_ID].capabilities, ("txt2img",))

    def test_every_node_the_graph_uses_is_asked_for(self):
        scaled = graph(
            request(
                width=2496,
                height=1664,
                work_width=2464,
                work_height=1632,
                sampling=Sampling(steps=12, cfg=1.0, batch=2),
            )
        )
        known = {
            *remote_models.IDEOGRAM46_NODES,
            *remote_models.IDEOGRAM46_REMOVAL_NODES,
            # core nodes every server graph here already relies on
            "UNETLoader",
            "CLIPLoader",
            "VAELoader",
            "LoadImage",
            "SaveImage",
            "RepeatLatentBatch",
            "RepeatImageBatch",
        }
        extra = {node["class_type"] for node in scaled.values()} - known
        self.assertFalse(extra - {node["class_type"] for node in auto_flux_graph().values()}, extra)

    def test_the_detail_line_says_where_it_is_offered(self):
        row = {"template": "ideogram46_txt2img", "id": IDEOGRAM46_INT8_ID, "capabilities": ("remove", "txt2img")}
        self.assertEqual(
            modelinfo.model_detail(row), "Smaller INT8 · 12 steps · description as written · Generate and Remove"
        )
        row["capabilities"] = ("txt2img",)
        self.assertTrue(modelinfo.model_detail(row).endswith("Generate only"))


def auto_flux_graph():
    """A FLUX 3 removal graph: the finishing nodes it uses are ones this app already needs on a server."""
    import test_flux3_klein as flux

    return flux.graph(
        flux.request(prompt=workflow.FLUX3_REMOVAL_PROMPT, width=2496, height=1664, work_width=2496, work_height=1664)
    )


class PlanTests(unittest.TestCase):
    def test_from_one_percent_it_is_tried_second_and_shown_as_a_third(self):
        have = EVERYTHING | {IDEOGRAM46_INT8_ID}
        for share in (0.01, 0.03, 0.4):
            with self.subTest(share=share):
                table = removal_plan._table_steps(share, have)
                self.assertEqual(removal_plan.steps(share, have), [table[0], (IDEOGRAM46_INT8_ID, 1), *table[1:]])
                self.assertEqual(removal_plan.results(share, have), removal_plan.RESULTS + 1)
        self.assertEqual(removal_plan.steps(0.03, have)[0][0], FLUX3_KLEIN_ID)  # the table still leads

    def test_under_one_percent_and_without_it_nothing_changes(self):
        have = EVERYTHING | {IDEOGRAM46_INT8_ID}
        self.assertEqual(removal_plan.steps(0.005, have), removal_plan.steps(0.005, EVERYTHING))
        self.assertEqual(removal_plan.results(0.005, have), removal_plan.RESULTS)
        self.assertEqual(removal_plan.steps(0.005, have, 3), removal_plan._table_steps(0.005, EVERYTHING))
        for share in (0.03, 0.4):
            self.assertEqual(removal_plan.steps(share, EVERYTHING), removal_plan._table_steps(share, EVERYTHING))
            self.assertEqual(removal_plan.results(share, EVERYTHING), removal_plan.RESULTS)
        self.assertEqual(removal_plan.extra_note(EVERYTHING), "")
        self.assertEqual(removal_plan.tip(EVERYTHING), removal_plan.TIP)

    def test_the_smaller_model_is_used_where_both_are_installed(self):
        both = EVERYTHING | {IDEOGRAM46_INT8_ID, IDEOGRAM46_BF16_ID}
        self.assertEqual(removal_plan.extras(0.03, both), [IDEOGRAM46_INT8_ID])
        self.assertEqual(removal_plan.extras(0.03, EVERYTHING | {IDEOGRAM46_BF16_ID}), [IDEOGRAM46_BF16_ID])
        self.assertEqual(removal_plan.short_label(IDEOGRAM46_BF16_ID), "Ideogram")
        self.assertTrue(removal_plan.greyed(IDEOGRAM46_INT8_ID) and removal_plan.greyed(IDEOGRAM46_BF16_ID))
        self.assertFalse(removal_plan.greyed(FLUX3_KLEIN_ID))

    def test_the_tables_own_counts_and_first_method_do_not_count_it(self):
        have = EVERYTHING | {IDEOGRAM46_INT8_ID}
        self.assertEqual(removal_plan.made(0.03, have), removal_plan.made(0.03, EVERYTHING))
        self.assertEqual(removal_plan.by_size(have), removal_plan.by_size(EVERYTHING))
        self.assertEqual(removal_plan.first_method(have), removal_plan.first_method(EVERYTHING))
        self.assertEqual(removal_plan.size_notice(0.005, have), "")
        # An engine with nothing the table rates but Ideogram: Automatic still plans with it from 1%, and not below.
        self.assertEqual(removal_plan.first_method({IDEOGRAM46_INT8_ID}, 0.03), IDEOGRAM46_INT8_ID)
        self.assertIsNone(removal_plan.first_method({IDEOGRAM46_INT8_ID}, 0.005))
        self.assertIsNone(removal_plan.first_method({IDEOGRAM46_INT8_ID}))

    def test_the_advice_says_from_which_size_its_repair_is_added(self):
        have = EVERYTHING | {IDEOGRAM46_INT8_ID}
        note = " From 1% of the picture Automatic adds a repair with Ideogram."
        self.assertEqual(removal_plan.extra_note(have), note)
        self.assertEqual(removal_plan.tip(have), removal_plan.TIP + note)
        sparse = {QWEN21_LIGHTNING_ID, LAMA_ID, IDEOGRAM46_INT8_ID}  # a server without FLUX 3 or RORem
        self.assertTrue(removal_plan.tip(sparse).endswith(note))
        self.assertEqual(removal_plan.tip(sparse)[: -len(note)], removal_plan.tip(sparse - {IDEOGRAM46_INT8_ID}))

    def test_the_rated_table_itself_is_untouched(self):
        self.assertFalse(any(family == "ideogram" for _below, order in removal_table.SIZES for family, _count in order))


def grey_patch(hole=auto.HOLE):
    """The wall with the selection left flat mid grey: what the model returns when it keeps the guide."""
    picture = auto.wall()
    ImageDraw.Draw(picture).rectangle(hole, fill=(128, 128, 128))
    return picture


class GuideCheckTests(unittest.TestCase):
    def setUp(self):
        self.picture, self.selection = auto.scene()

    def test_a_flat_grey_selection_is_found_and_a_repaired_wall_is_not(self):
        self.assertGreater(removal_check.guide_share(self.picture, grey_patch(), self.selection), 0.9)
        self.assertEqual(removal_check.guide_share(self.picture, auto.wall(), self.selection), 0.0)
        self.assertTrue(
            removal_check.guide_left(self.picture, self.selection, auto.staged(grey_patch(), self.selection))
        )
        self.assertFalse(
            removal_check.guide_left(self.picture, self.selection, auto.staged(auto.wall(), self.selection))
        )
        self.assertFalse(removal_check.guide_left(self.picture, None, auto.staged(grey_patch(), self.selection)))
        self.assertEqual(removal_check.guide_share(self.picture, grey_patch(), Image.new("L", auto.SIZE)), 0.0)

    def test_the_grey_is_the_one_the_graph_paints(self):
        self.assertEqual(workflow.IDEOGRAM46_GUIDE_GREY, removal_check.GUIDE_GREY * 0x010101)

    def test_grain_matched_onto_the_patch_does_not_hide_it(self):
        patch_ = grey_patch()
        pixels = patch_.load()
        left, top, right, bottom = auto.HOLE
        for y in range(top, bottom + 1):
            for x in range(left, right + 1):
                step = ((x * 7 + y * 13) % 5) - 2  # grain of two levels either way
                pixels[x, y] = (128 + step, 128 + step, 128 + step)
        self.assertGreater(removal_check.guide_share(self.picture, patch_, self.selection), removal_check.GUIDE_LEFT)

    def test_part_of_the_selection_left_grey_counts_by_its_share(self):
        left, top, right, bottom = auto.HOLE
        quarter = auto.wall()
        ImageDraw.Draw(quarter).rectangle(
            (left, top, left + (right - left) // 2, top + (bottom - top) // 2), fill=(128, 128, 128)
        )
        share = removal_check.guide_share(self.picture, quarter, self.selection)
        self.assertTrue(0.15 < share < 0.4, share)
        sliver = auto.wall()
        ImageDraw.Draw(sliver).rectangle((left, top, left + 3, top + 10), fill=(128, 128, 128))
        self.assertLess(removal_check.guide_share(self.picture, sliver, self.selection), removal_check.GUIDE_LEFT)

    def test_a_backdrop_that_is_itself_mid_grey_is_never_called_a_failure(self):
        backdrop = Image.new("RGB", auto.SIZE, (128, 128, 128))
        with_object = backdrop.copy()
        ImageDraw.Draw(with_object).rectangle(auto.HOLE, fill=(200, 40, 40))
        self.assertEqual(removal_check.guide_share(with_object, backdrop, self.selection), 0.0)

    def test_grey_that_was_there_before_or_is_not_neutral_does_not_count(self):
        self.assertEqual(removal_check.guide_share(grey_patch(), grey_patch(), self.selection), 0.0)
        bluish = auto.wall()
        ImageDraw.Draw(bluish).rectangle(auto.HOLE, fill=(120, 130, 140))  # the wall's own colour, flat
        self.assertEqual(removal_check.guide_share(self.picture, bluish, self.selection), 0.0)


NAMES = {
    ROREM_ID: "RORem (SDXL)",
    LAMA_ID: "LaMa",
    QWEN21_LIGHTNING_ID: "Qwen Image 2.1 Lightning",
    IDEOGRAM46_INT8_ID: "Ideogram 4.6 Dev INT8",
}


def service(profile, results, installed=(ROREM_ID, LAMA_ID, QWEN21_LIGHTNING_ID, IDEOGRAM46_INT8_ID)):
    svc = auto.service(profile, results, installed=())
    svc.app.installed_models = lambda mode: [SimpleNamespace(id=i, name=NAMES[i]) for i in installed]
    return svc


class AutomaticTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.profile = Path(self.folder.name)
        self.picture, self.selection = auto.scene()
        pinned = patch.object(removal_table, "SIZES", auto.TABLE)  # at 3.5%: RORem, Qwen, LaMa, one repair each
        pinned.start()
        self.addCleanup(pinned.stop)

    def run_auto(self, svc, variations=1):
        image = PCImage(svc.bridge, "picture.png", 0)
        return image, svc._remove(image, {"removal": AUTO_REMOVAL, "cast": False}, 7, variations)

    def test_its_repair_is_the_third_between_the_tables_first_and_second(self):
        svc = service(
            self.profile,
            {
                ROREM_ID: auto.wall(),
                IDEOGRAM46_INT8_ID: auto.wall(),
                QWEN21_LIGHTNING_ID: auto.wall(),
                LAMA_ID: auto.wall(),
            },
        )
        image, layers = self.run_auto(svc)
        self.assertEqual([layer.label for layer in layers], ["RORem", "Ideogram", "Qwen"])
        self.assertEqual(svc.calls, [(ROREM_ID, 1), (IDEOGRAM46_INT8_ID, 1), (QWEN21_LIGHTNING_ID, 1)])
        self.assertEqual(
            [layer.name for layer in layers], ["Object Removal (1)", "Object Removal (2)", "Object Removal (3)"]
        )
        self.assertEqual((image.pending, image.pending_group), (layers, "Object Removal"))
        self.assertEqual(svc.state.notices, [])

    def test_without_it_automatic_makes_its_two_as_before(self):
        svc = service(
            self.profile,
            {ROREM_ID: auto.wall(), QWEN21_LIGHTNING_ID: auto.wall(), LAMA_ID: auto.wall()},
            installed=(ROREM_ID, LAMA_ID, QWEN21_LIGHTNING_ID),
        )
        _image, layers = self.run_auto(svc)
        self.assertEqual([layer.label for layer in layers], ["RORem", "Qwen"])

    def test_a_repair_that_kept_the_grey_is_dropped_and_the_next_method_stands_in(self):
        svc = service(
            self.profile,
            {
                ROREM_ID: auto.wall(),
                IDEOGRAM46_INT8_ID: grey_patch(),
                QWEN21_LIGHTNING_ID: auto.wall(),
                LAMA_ID: auto.wall(),
            },
        )
        image, layers = self.run_auto(svc)
        self.assertEqual([layer.label for layer in layers], ["RORem", "Qwen", "LaMa"])
        self.assertEqual(len(image.layers), 3)  # the grey one is not tracked as a result
        self.assertEqual(
            svc.state.notices, ["Ideogram left the selection grey, so Automatic went on to the next method."]
        )

    def test_the_grey_repair_is_not_shown_even_when_nothing_else_worked(self):
        svc = service(
            self.profile,
            {
                ROREM_ID: self.picture,
                IDEOGRAM46_INT8_ID: grey_patch(),
                QWEN21_LIGHTNING_ID: self.picture,
                LAMA_ID: self.picture,
            },
        )
        image, layers = self.run_auto(svc)
        self.assertTrue(layers and all(layer.label != "Ideogram" for layer in layers))
        self.assertIn("Every method left part of the object", svc.state.notices[-1])
        self.assertEqual(len(image.layers), len(layers))

    def test_a_good_repair_of_its_own_is_shown_where_the_others_left_the_object(self):
        svc = service(
            self.profile,
            {
                ROREM_ID: self.picture,
                IDEOGRAM46_INT8_ID: auto.wall(),
                QWEN21_LIGHTNING_ID: self.picture,
                LAMA_ID: self.picture,
            },
        )
        _image, layers = self.run_auto(svc)
        self.assertEqual([layer.label for layer in layers], ["Ideogram"])

    def test_the_advice_names_it_with_and_without_a_selection_size(self):
        svc = service(self.profile, {})
        available = [ROREM_ID, LAMA_ID, QWEN21_LIGHTNING_ID, IDEOGRAM46_INT8_ID]
        note = "From 1% of the picture Automatic adds a repair with Ideogram."
        for share in (None, 0.03):
            with (
                self.subTest(share=share),
                patch.object(type(svc), "_automatic", lambda self, have, snapshot, share=share: (ROREM_ID, share)),
            ):
                self.assertTrue(svc.removal_advice(available)["tip"].endswith(note))


class BesideTheOlderAdviceTests(plan.Pinned):
    """An engine with Ideogram and none of the table's methods for a selection of 1% or more: the older advice's method
    makes the repair, as before Ideogram was a method, and Ideogram's is shown beside it."""

    H3_AND_IDEOGRAM = frozenset({H3_IMAGE_ID, IDEOGRAM46_INT8_ID})

    def setUp(self):
        super().setUp()
        named = patch.dict(plan.NAMES, {IDEOGRAM46_INT8_ID: "Ideogram 4.6 Dev INT8"})
        named.start()
        self.addCleanup(named.stop)

    def remove(self, svc, variations=1):
        image = PCImage(svc.bridge, "picture.png", 0)
        return image, svc._remove(image, {"removal": AUTO_REMOVAL, "cast": False}, 7, variations)

    @staticmethod
    def greying(svc):
        """Ideogram keeps the guide's grey on this engine."""
        plain = svc.app.generative_fill

        def fill(image, prompt, negative, variations, strength, seed, how, remove=False, as_picked=False):
            if how != IDEOGRAM46_INT8_ID:
                return plain(
                    image, prompt, negative, variations, strength, seed, how, remove=remove, as_picked=as_picked
                )
            svc.calls.append((how, variations))
            grey = Image.new("RGBA", plan.SIZE, (128, 128, 128, 255)).tobytes()
            made = [
                PCLayer(
                    None,
                    "Object Removal",
                    Rect(0, 0, *plan.SIZE),
                    grey,
                    None,
                    True,
                    "pixels",
                    0,
                    0.0,
                    svc.bridge.selection.tobytes(),
                    None,
                    "",
                )
                for _ in range(variations)
            ]
            image.pending, image.pending_group = made, "Object Removal" if variations > 1 else ""
            image.layers.extend(made)
            return made

        svc.app.generative_fill = fill
        return svc

    def told(self, svc, how, beside="Ideogram"):
        share = removal_plan.percent(plan.share_of(svc.bridge.selection))
        return (
            f"This selection covers {share} of the picture, and none of the methods that rated best for one that size "
            f"is installed here, so Automatic used {how}" + (f", with {beside} beside it." if beside else ".")
        )

    def test_the_table_does_not_count_it_as_one_of_its_methods(self):
        self.assertEqual(removal_plan.rated(0.03, self.H3_AND_IDEOGRAM), [])
        self.assertEqual(removal_plan.steps(0.03, self.H3_AND_IDEOGRAM), [(IDEOGRAM46_INT8_ID, 1)])
        every = set(plan.EVERY)
        self.assertEqual(removal_plan.rated(0.03, every | {IDEOGRAM46_INT8_ID}), removal_plan.rated(0.03, every))
        # Automatic still has something of its own to do there, so the advice stays Automatic's.
        self.assertEqual(removal_plan.first_method(self.H3_AND_IDEOGRAM, 0.03), IDEOGRAM46_INT8_ID)
        self.assertIsNone(removal_plan.first_method(self.H3_AND_IDEOGRAM, 0.005))

    def test_the_older_advices_method_makes_the_repair_and_ideograms_is_beside_it(self):
        svc = plan.service(self.H3_AND_IDEOGRAM, plan.BOXES[0.03])
        image, layers = self.remove(svc)
        self.assertEqual(
            (svc.calls, [layer.label for layer in layers]),
            ([(H3_IMAGE_ID, 1), (IDEOGRAM46_INT8_ID, 1)], ["H3", "Ideogram"]),
        )
        self.assertEqual([layer.name for layer in layers], ["Object Removal (1)", "Object Removal (2)"])
        self.assertEqual((image.pending, image.pending_group), (layers, "Object Removal"))
        self.assertEqual(svc.state.notices, [self.told(svc, "H3")])
        self.assertEqual(svc._removal_older, H3_IMAGE_ID)
        self.assertEqual(svc.bridge.textures, [])  # no Local repair on top: the older advice gives Local where it suits
        svc = plan.service(self.H3_AND_IDEOGRAM, plan.BOXES[0.2])
        _image, layers = self.remove(svc, variations=2)
        self.assertEqual(
            (svc.calls, [layer.label for layer in layers]),
            ([(H3_IMAGE_ID, 2), (IDEOGRAM46_INT8_ID, 1)], ["H3", "H3", "Ideogram"]),
        )

    def test_a_grey_repair_is_dropped_and_the_older_methods_repair_stays(self):
        svc = self.greying(plan.service(self.H3_AND_IDEOGRAM, plan.BOXES[0.03]))
        image, layers = self.remove(svc)
        self.assertEqual([layer.label for layer in layers], ["H3"])
        self.assertEqual(len(image.layers), 1)
        self.assertEqual(svc.state.notices, [self.told(svc, "H3"), f"Ideogram left the selection grey. {LAST_METHOD}"])

    def test_alone_on_an_engine_the_scenes_method_leads_and_a_grey_repair_is_no_error(self):
        # Nothing else is installed: the older advice gives Local, which needs no engine.
        svc = plan.service({IDEOGRAM46_INT8_ID}, plan.BOXES[0.03])
        _image, layers = self.remove(svc)
        self.assertEqual((svc.bridge.textures, svc.calls), ([(1, False)], [(IDEOGRAM46_INT8_ID, 1)]))
        self.assertEqual([layer.label for layer in layers], ["Local", "Ideogram"])
        self.assertEqual(svc.state.notices, [self.told(svc, "Local")])
        svc = self.greying(plan.service({IDEOGRAM46_INT8_ID}, plan.BOXES[0.03]))
        _image, layers = self.remove(svc)
        self.assertEqual([layer.label for layer in layers], ["Local"])
        self.assertIn(f"Ideogram left the selection grey. {LAST_METHOD}", svc.state.notices)

    def test_the_older_method_that_fails_leaves_ideograms_repair(self):
        svc = plan.service(self.H3_AND_IDEOGRAM, plan.BOXES[0.03], fail={H3_IMAGE_ID})
        _image, layers = self.remove(svc)
        self.assertEqual([layer.label for layer in layers], ["Ideogram"])
        self.assertEqual(svc.state.notices[0], self.told(svc, "H3"))
        self.assertTrue(svc.state.notices[1].startswith("H3 could not make a repair ("))
        self.assertTrue(svc.state.notices[1].endswith("Automatic went on to the next method."))

    def test_under_one_percent_the_older_advice_is_all_there_is(self):
        svc = plan.service(
            self.H3_AND_IDEOGRAM, plan.BOXES[0.03], chosen=plan.ROUND[0]
        )  # bounds over 1%, the selection under
        _image, layers = self.remove(svc, variations=2)
        self.assertEqual((svc.calls, [layer.label for layer in layers]), ([(H3_IMAGE_ID, 2)], ["H3", "H3"]))
        self.assertEqual(svc.state.notices, [self.told(svc, "H3", beside="")])
        svc = plan.service(self.H3_AND_IDEOGRAM, plan.BOXES[0.005])
        self.assertEqual(svc.removal_advice(sorted(self.H3_AND_IDEOGRAM)), plan.older_advice(svc, self.H3_AND_IDEOGRAM))

    def test_the_advice_names_the_older_method_and_the_repair_beside_it(self):
        added = " From 1% of the picture Automatic adds a repair with Ideogram."
        svc = plan.service(self.H3_AND_IDEOGRAM, plan.BOXES[0.03])
        advice = svc.removal_advice(sorted(self.H3_AND_IDEOGRAM))
        self.assertEqual(
            (advice["method"], advice["displayMethod"]), (AUTO_REMOVAL, H3_IMAGE_ID)
        )  # H3 leads, as it runs first
        self.assertEqual(
            advice["tip"], "None of the methods that rated best is installed here, so Automatic uses H3." + added
        )
        with_lama = {LAMA_ID, IDEOGRAM46_INT8_ID}  # LaMa is rated under 1% only
        svc = plan.service(with_lama, plan.BOXES[0.03])
        advice = svc.removal_advice(sorted(with_lama))
        self.assertEqual((advice["method"], advice["displayMethod"]), (AUTO_REMOVAL, IDEOGRAM46_INT8_ID))
        self.assertTrue(
            advice["tip"].endswith(
                "For a selection covering 1% or more, none of the methods that rated best is installed "
                "here, so Automatic uses the method the colours and edges around it suggest." + added
            )
        )
        alone = plan.service({IDEOGRAM46_INT8_ID}, plan.BOXES[0.03]).removal_advice([IDEOGRAM46_INT8_ID])
        self.assertEqual(
            alone["tip"],
            "None of the methods that rated best is installed here, so Automatic uses the method the "
            "colours and edges around the selection suggest." + added,
        )

    def test_the_shadow_look_up_knows_the_engine_is_needed_for_the_repair_beside_local(self):
        svc = plan.service({IDEOGRAM46_INT8_ID}, plan.BOXES[0.03])
        picture, selection = svc.bridge.picture, svc.bridge.selection
        self.assertTrue(
            Service._may_start(svc.app, svc.app, AUTO_REMOVAL, selection, picture)
        )  # Local leads, Ideogram runs too
        small = plan.service({IDEOGRAM46_INT8_ID}, plan.BOXES[0.005])
        self.assertFalse(
            Service._may_start(small.app, small.app, AUTO_REMOVAL, small.bridge.selection, small.bridge.picture)
        )


class TipTests(unittest.TestCase):
    def test_the_plain_entries_say_what_they_do_in_remove_and_generate_keeps_to_drawing(self):
        from openfill_photocraft import generate

        for model_id in (IDEOGRAM46_INT8_ID, IDEOGRAM46_BF16_ID):
            text = tips.model_tip(model_id)
            self.assertIn("\nFor Remove: ", text)
            self.assertIn("Offered in Generate and Remove.", text)
            self.assertIn("(3.5 stars, the panel's: ", text)  # whose stars they are
            self.assertNotIn("For Remove", tips.model_tip(model_id, (), generate.KIND))
        magic = tips.model_tip(IDEOGRAM46_INT8_MAGIC_ID)
        self.assertIn("Offered in Generate only.", magic)
        self.assertIn("cannot edit a selection or remove.", magic)
        self.assertNotIn("For Remove", magic)

    def test_the_model_list_tells_its_two_versions_and_its_magic_prompt_apart(self):
        def detail(model_id, *capabilities):
            return modelinfo.model_detail(
                {"id": model_id, "template": IDEOGRAM46_TEMPLATE, "capabilities": list(capabilities)}
            )

        self.assertEqual(
            detail(IDEOGRAM46_INT8_ID, "txt2img"), "Smaller INT8 · 12 steps · description as written · Generate only"
        )
        self.assertEqual(
            detail(IDEOGRAM46_BF16_ID, "txt2img"),
            "Full-precision BF16 · 12 steps · description as written · Generate only",
        )
        self.assertEqual(
            detail(IDEOGRAM46_INT8_ID, "remove", "txt2img"),
            "Smaller INT8 · 12 steps · description as written · Generate and Remove",
        )
        self.assertIn("Smaller INT8 · 12 steps · magic prompt", detail(IDEOGRAM46_INT8_MAGIC_ID, "txt2img"))
        self.assertIn(
            "Full-precision BF16 · 12 steps · magic prompt", detail(remote_models.IDEOGRAM46_BF16_MAGIC_ID, "txt2img")
        )


if __name__ == "__main__":
    unittest.main()
