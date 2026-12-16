# SPDX-License-Identifier: Apache-2.0
"""Only change which staged edit opens first, with deterministic crops in place of model runs."""

import sys
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "photocraft"), str(ROOT / "gimp-openfill")]

from openfill_photocraft import edit_check, edit_plan  # noqa: E402
from openfill_photocraft.bridge import PCImage, PCLayer  # noqa: E402
from openfill_photocraft.service import JobState, Service  # noqa: E402

from openfill.geometry import Rect  # noqa: E402
from openfill.remote_models import QWEN21_LIGHTNING_ID, TURBO_ID  # noqa: E402

PROMPT = "Replace the box with a striped suitcase."
MODELS = (TURBO_ID, QWEN21_LIGHTNING_ID)


def _patch(width=10, border=0):
    # A document crop with an asymmetric offset. The selected region is [80,180) on both axes.
    pixels = Image.new("RGBA", (160, 144), "red")
    if width:
        brush = ImageDraw.Draw(pixels)
        for x in range(0, pixels.width, width * 2):
            brush.rectangle((x, 0, x + width - 1, pixels.height), fill="navy")
    mask = Image.new("L", pixels.size)
    mask.paste(255, (24 - border, 20 - border, 124 + border, 120 + border))
    return PCLayer(None, "Fill", Rect(56, 60, *pixels.size), pixels.tobytes(), mask_kind="pixels", mask=mask.tobytes())


class SwapCheckTests(unittest.TestCase):
    def setUp(self):
        self.source = Image.new("RGBA", (256, 256), "white")
        self.mask = Image.new("L", self.source.size)
        self.mask.paste(255, (80, 80, 180, 180))
        self.plan = edit_plan.plan(PROMPT, 0.15, set(MODELS), self.mask)
        self.spill = _patch(border=10)
        self.neat = _patch()
        self.other = _patch(12)

    def choose(self, first, second):
        return edit_check.prefer_second(self.source, self.mask, self.plan, [first, second, self.other])

    def test_avoid_unnecessary_repainting_and_excess_clutter(self):
        self.assertTrue(self.choose(self.spill, self.neat))
        self.assertTrue(self.choose(_patch(2), self.neat))
        self.assertFalse(self.choose(self.neat, self.spill))
        self.assertFalse(self.choose(self.neat, self.neat))
        self.assertFalse(self.choose(_patch(2), self.spill))

    def test_quiet_outer_band_does_not_excuse_a_clipped_swap(self):
        # A tight mask can hide a bad edge from the wider spill check.
        def prefer(first, second):
            return edit_check.prefer_second(
                self.source, self.mask, self.plan, [first, second, self.other], share=0.2
            )

        detailed = _patch(5)
        self.assertTrue(prefer(detailed, detailed))
        pixels = Image.frombytes("RGBA", detailed.origin.size, detailed.rgba)
        faded = Image.blend(pixels, Image.new("RGBA", pixels.size, "white"), 0.18)
        self.assertFalse(prefer(detailed, replace(detailed, rgba=faded.tobytes())))
        self.assertFalse(prefer(detailed, _patch(5, border=2)))
        self.assertTrue(prefer(_patch(5, border=10), detailed))

    def test_large_swaps_need_a_cleaner_rim_and_substantial_detail(self):
        def check(first, second, share):
            return edit_check.prefer_second(
                self.source, self.mask, self.plan, [first, second, self.other], share=share
            )

        first = _patch(10, border=3)
        pixels = Image.frombytes("RGBA", first.origin.size, first.rgba)
        lighter = Image.blend(pixels, Image.new("RGBA", pixels.size, "white"), 0.12)
        self.assertTrue(check(replace(first, rgba=lighter.tobytes()), self.neat, 0.4))
        self.assertFalse(check(self.neat, _patch(10, border=3), 0.4))
        self.assertFalse(check(self.spill, _patch(0), 0.4))
        self.assertFalse(check(self.spill, self.neat, 0.5))

    def test_third_candidate_requires_material_intent_and_preserved_detail(self):
        prompt = "Turn the carving into bronze. Keep the same face."

        def choose(text, layer):
            return edit_check.prefer_preserve(
                text, self.source, self.mask, self.plan, [self.spill, _patch(10, border=3), layer]
            )

        self.assertTrue(choose(prompt, self.neat))
        self.assertFalse(choose(PROMPT, self.neat))
        self.assertFalse(choose(prompt, self.spill))
        self.assertFalse(choose(prompt, _patch(0)))
        self.assertFalse(choose(prompt, replace(self.neat, mask=None)))

    def test_an_empty_mask_transparent_edit_or_flat_alternative_cannot_win(self):
        self.assertFalse(self.choose(self.spill, replace(self.neat, mask=bytes(len(self.neat.mask)))))
        self.assertFalse(self.choose(self.spill, replace(self.neat, rgba=bytes(len(self.neat.rgba)))))
        self.assertFalse(self.choose(self.spill, _patch(0)))

    def test_does_not_modify_pixels_masks_or_original_feather(self):
        layer = replace(self.neat, feather=2)
        expected = replace(layer)
        original = self.mask.tobytes()
        self.assertTrue(self.choose(self.spill, layer))
        self.assertEqual((layer.feather, layer.mask, layer.rgba), (expected.feather, expected.mask, expected.rgba))
        self.assertEqual(self.mask.tobytes(), original)

    def test_abstain_on_unsupported_inputs(self):
        self.assertFalse(self.choose(replace(self.spill, mask_kind="selection"), self.neat))
        self.assertFalse(self.choose(self.spill, replace(self.neat, mask=None)))
        self.assertFalse(edit_check.prefer_second(self.source, self.mask, self.plan, [self.spill]))
        self.assertFalse(self.choose(self.spill, replace(self.neat, origin=Rect(0, 0, 4096, 4096), feather=3)))
        self.source.putalpha(192)
        self.assertFalse(self.choose(self.spill, self.neat))

    def test_nearly_opaque_picture_with_rounding_noise_is_still_checked(self):
        self.source.putalpha(254)
        self.assertTrue(self.choose(self.spill, self.neat))
        self.source.putalpha(253)
        self.assertFalse(self.choose(self.spill, self.neat))
        self.source.putalpha(255)
        self.source.putpixel((90, 90), (255, 255, 255, 0))
        self.assertFalse(self.choose(self.spill, self.neat))

    def test_sparse_alpha_dips_only_allow_a_boundary_improvement(self):
        # This crop has 15,376 pixels. One stray dip is rare, two are over the limit.
        self.source.putpixel((90, 90), (255, 255, 255, 128))
        self.assertTrue(self.choose(self.spill, self.neat))
        self.assertFalse(self.choose(_patch(2), self.neat))  # Detail alone is insufficient.
        layers = [self.neat, self.other, self.neat]
        self.assertFalse(edit_check.prefer_second(self.source, self.mask, self.plan, layers, share=0.2))
        self.source.putpixel((91, 90), (255, 255, 255, 160))
        self.assertFalse(self.choose(self.spill, self.neat))

    def test_large_swap_with_comparable_detail_can_reduce_spill_on_both_sides(self):
        self.source.putpixel((90, 90), (255, 255, 255, 198))
        first = _patch(8, border=6)

        def choose(share, alternative):
            layers = [first, alternative, self.neat]
            return edit_check.prefer_second(self.source, self.mask, self.plan, layers, share=share)

        self.assertTrue(choose(0.20, _patch(8, border=5)))
        self.assertFalse(choose(0.10, _patch(8, border=5)))
        self.assertFalse(choose(0.20, _patch(16, border=5)))  # The second repair dropped detail.
        self.assertFalse(choose(0.20, _patch(8, border=6)))  # Both changed the same surroundings.

    def test_larger_swap_prefers_a_substantive_alternative_inside_the_same_boundary(self):
        def choose(share, alternative):
            layers = [self.neat, alternative, self.neat]
            return edit_check.prefer_second(self.source, self.mask, self.plan, layers, share=share)

        self.assertTrue(choose(0.2, self.other))
        self.assertFalse(choose(0.10, self.other))
        self.assertFalse(choose(0.30, self.other))
        self.assertFalse(choose(0.22, self.spill))
        self.assertFalse(choose(0.22, _patch(0)))

    def test_size_alone_does_not_displace_a_detailed_repair_of_an_intricate_subject(self):
        draw = ImageDraw.Draw(self.source)
        for x in range(80, 180, 8):
            draw.rectangle((x, 80, x + 3, 179), fill="black")

        def choose(first):
            layers = [first, self.other, self.neat]
            return edit_check.prefer_second(self.source, self.mask, self.plan, layers, share=0.2)

        self.assertFalse(choose(_patch(6)))
        self.assertTrue(choose(_patch(16)))  # Little detail in the first candidate.
        self.assertTrue(choose(_patch(6, border=10)))  # Strong spill still wins.
        first = _patch(6)
        pixels = Image.frombytes("RGBA", (160, 144), first.rgba)
        subtle = Image.blend(self.source.crop((56, 60, 216, 204)), pixels, 0.6)
        self.assertTrue(choose(replace(first, rgba=subtle.tobytes())))  # Much stronger change in Qwen.

    def test_smaller_swap_can_prefer_a_much_stronger_subject_change(self):
        layer = Image.frombytes("RGBA", (160, 144), self.neat.rgba)
        subtle = Image.blend(Image.new("RGBA", layer.size, "white"), layer, 0.6)
        self.assertTrue(self.choose(replace(self.neat, rgba=subtle.tobytes()), self.other))

    def _job(self, **kwargs):
        svc = Service.__new__(Service)
        svc.state = JobState(state="running")
        svc.bridge = Mock()
        svc.bridge._snapshot.return_value = self.source, self.mask
        app = Mock()
        app.settings.hidden_models = []
        app.installed_models.return_value = [SimpleNamespace(id=m, name=m) for m in MODELS]
        app.generative_fill.side_effect = [[self.spill], [self.other], [self.neat]]
        image = PCImage(svc.bridge, "picture.png", 0)
        args = dict(prompt=PROMPT, negative="", strength=None, seed=17, variations=1)
        layers = svc._edit_auto(image, app, **(args | kwargs))
        self.assertEqual(image.pending, layers)
        self.assertEqual([item.visible for item in layers], [True, False, False])
        self.assertEqual([item.name for item in layers], ["Fill (1)", "Fill (2)", "Fill (3)"])
        self.assertEqual([call.args[6] for call in app.generative_fill.call_args_list], [TURBO_ID] * 2 + [MODELS[1]])
        return [item.label for item in layers]

    def test_display_order_changes_without_running_more_passes(self):
        self.assertEqual(self._job(), ["Qwen", "FIBO Replace", "FIBO Preserve"])

    def test_original_order_survives_an_unavailable_check(self):
        with patch.object(edit_check, "prefer_second", side_effect=ValueError("unavailable")) as check:
            self.assertEqual(self._job(), ["FIBO Replace", "Qwen", "FIBO Preserve"])
            check.assert_called_once()

    def test_leave_custom_requests_and_references_in_their_original_order(self):
        with patch.object(edit_check, "prefer_second", return_value=True) as check:
            for request in (
                {"negative": "no blue"},
                {"strength": 0.4},
                {"local_alternative": False},
                {"variations": 2},
            ):
                with self.subTest(request=request):
                    self.assertEqual(self._job(**request), ["FIBO Replace", "Qwen", "FIBO Preserve"])
            check.assert_not_called()
