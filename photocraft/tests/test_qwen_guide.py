# SPDX-License-Identifier: Apache-2.0
"""Qwen's removal guide: the object's place filled from its surroundings and outlined in red just outside what the
removal may change (``qwen_guide``), asked for with the matching prompt (``App.QWEN_REMOVAL_PROMPT``)."""

import io
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "photocraft"), str(ROOT / "gimp-openfill")]

from openfill_photocraft import qwen_guide  # noqa: E402
from openfill_photocraft.bridge import PhotoCraftBridge  # noqa: E402
from openfill_photocraft.local_removal import removal_mask  # noqa: E402
from PIL import Image, ImageChops, ImageDraw  # noqa: E402

from openfill.app import App  # noqa: E402

SIZE = (200, 160)
BOX = (70, 50, 130, 110)


def scene():
    """A blue wall with a horizontal stripe and an orange object on it."""
    picture = Image.new("RGB", SIZE, (60, 90, 150))
    draw = ImageDraw.Draw(picture)
    draw.rectangle((0, 76, SIZE[0], 84), fill=(200, 200, 210))
    draw.ellipse(BOX, fill=(240, 140, 20))
    selection = Image.new("L", SIZE)
    ImageDraw.Draw(selection).ellipse(BOX, fill=255)
    return picture, selection


def red(picture):
    """Pure red pixels (the outline's colour) as a mask."""
    r, g, b = picture.split()
    return ImageChops.multiply(r.point(lambda v: 255 if v == 255 else 0),
                               ImageChops.lighter(g, b).point(lambda v: 255 if v == 0 else 0))


class GuideTests(unittest.TestCase):
    def guide(self, selection_too=True):
        picture, selection = scene()
        prepared = removal_mask(selection)
        data = qwen_guide.guide(SIZE, picture.convert("RGBA").tobytes(), prepared.tobytes(),
                                selection.tobytes() if selection_too else None)
        with Image.open(io.BytesIO(data)) as opened:
            return picture, selection, prepared, opened.convert("RGB")

    def test_the_outline_lies_just_outside_what_the_removal_may_change(self):
        _picture, _selection, prepared, guide = self.guide()
        outline = red(guide)
        support = prepared.point(lambda v: 255 if v else 0)
        self.assertIsNotNone(outline.getbbox())
        self.assertIsNone(ImageChops.multiply(outline, support).getbbox())   # never where the result is taken from
        band = qwen_guide.outline_band(prepared, qwen_guide.outline_width(SIZE))
        self.assertEqual(outline.tobytes(), band.tobytes())
        self.assertEqual(qwen_guide.outline_width(SIZE), 3)
        self.assertEqual(qwen_guide.outline_width((4000, 3000)), 16)

    def test_the_object_is_hidden_and_its_place_continues_the_surroundings(self):
        picture, selection, _prepared, guide = self.guide()
        centre = (100, 65)   # the wall above the stripe, inside the object
        self.assertEqual(picture.getpixel(centre), (240, 140, 20))
        r, g, b = guide.getpixel(centre)
        self.assertLess(abs(r - 60) + abs(g - 90) + abs(b - 150), 60)   # blue wall, no orange
        orange = [guide.getpixel((x, y)) for x in range(70, 130) for y in range(50, 110)
                  if selection.getpixel((x, y)) >= 128 and guide.getpixel((x, y))[0] > 200 and guide.getpixel((x, y))[2] < 60]
        self.assertEqual(orange, [])

    def test_nothing_outside_the_outline_changes(self):
        picture, _selection, prepared, guide = self.guide()
        touched = ImageChops.lighter(prepared.point(lambda v: 255 if v else 0), qwen_guide.outline_band(prepared, 3))
        outside = ImageChops.invert(touched)
        changed = ImageChops.difference(picture, guide).convert("L").point(lambda v: 255 if v else 0)
        self.assertIsNone(ImageChops.multiply(changed, outside).getbbox())

    def test_a_soft_selection_is_replaced_outright_where_half_selected(self):
        picture, selection = scene()
        soft = selection.point(lambda v: 160 if v else 0)   # a soft selection: the object would show through the blend
        prepared = removal_mask(soft)
        hidden = qwen_guide.hidden_mask(soft, prepared)
        self.assertEqual(hidden.getpixel((100, 80)), 255)
        filled = qwen_guide.fill_blur(picture, prepared, hidden)
        r, _g, _b = filled.getpixel((100, 65))
        self.assertLess(r, 150)   # not the orange object blended through
        without = qwen_guide.fill_blur(picture, prepared)
        self.assertGreater(without.getpixel((100, 65))[0], r)

    def test_without_the_selection_the_prepared_mask_stands_in(self):
        _picture, _selection, prepared, guide = self.guide(selection_too=False)
        self.assertEqual(guide.size, SIZE)
        self.assertIsNone(ImageChops.multiply(red(guide), prepared.point(lambda v: 255 if v else 0)).getbbox())

    def test_a_selection_with_nothing_around_it_gets_grey(self):
        picture = Image.new("RGB", (20, 20), (200, 0, 0))
        everything = Image.new("L", (20, 20), 255)
        self.assertEqual(qwen_guide.fill_blur(picture, everything).getpixel((10, 10)), (128, 128, 128))

    def test_the_bridge_and_the_app_ask_for_the_same_guide(self):
        picture, selection = scene()
        prepared = removal_mask(selection)
        args = (SIZE, picture.convert("RGBA").tobytes(), prepared.tobytes(), selection.tobytes())
        self.assertEqual(PhotoCraftBridge.removal_locator(None, *args), qwen_guide.guide(*args))
        self.assertEqual(App.QWEN_REMOVAL_PROMPT, qwen_guide.PROMPT)
        self.assertIn("outlines the place", App.QWEN_REMOVAL_PROMPT)


class AppAsksForTheGuideTests(unittest.TestCase):
    """``App.generative_fill`` gives the guide the prepared removal mask and the selection as drawn, and Qwen the
    outline prompt."""

    def test_qwen_removal_sends_the_outline_guide_and_its_prompt(self):
        from types import SimpleNamespace
        from unittest.mock import Mock

        from openfill.backend import (
            QWEN21_EDIT_TEMPLATE,
            QWEN21_LIGHTNING_FILE,
            GenerationResult,
            ModelSpec,
        )
        from openfill.config import Settings
        from openfill.geometry import Rect

        app = App.__new__(App)
        app.settings = Settings(remote_fibo=True)
        app.io, app.log, app.server = Mock(), Mock(), Mock()
        app.io.image_rect.return_value = Rect(0, 0, 80, 64)
        app.io.selection_rect.return_value = Rect(22, 20, 16, 18)
        app.io.export_region.return_value = b"original PNG", bytes(80 * 64 * 4)
        drawn = bytes([0, 63, 255, 0]) * (80 * 64 // 4)
        prepared = bytes([0, 90, 255, 30]) * (80 * 64 // 4)
        app.io.export_selection_mask.return_value = b"selection", drawn
        app.io.prepare_removal_mask.side_effect = lambda _size, _pixels: prepared
        app.io.removal_locator.return_value = b"outline guide"
        app.io.insert_results.return_value = []
        entry = SimpleNamespace(name="Qwen", id="qwen", capabilities=("fill", "edit", "remove"))
        model = ModelSpec(arch="qwen_image", template=QWEN21_EDIT_TEMPLATE, unet=QWEN21_LIGHTNING_FILE)
        app.resolve_model = Mock(return_value=(entry, model))
        app._check_image, app._after_generation, app._debug_dump = Mock(), Mock(), Mock()
        app.paths, app.interactive = Mock(), False
        app.runner_cls = Mock()
        app.runner_cls.return_value.run.side_effect = lambda job: job(Mock(), Mock(), lambda: False)
        app.backend = Mock()
        app.backend.return_value.inpaint.return_value = GenerationResult([], 25)
        app.generative_fill(object(), "", "", 1, 1, 25, "qwen", remove=True, as_picked=True)
        size, _rgba, mask, selection = app.io.removal_locator.call_args.args
        self.assertEqual((tuple(size), mask, selection), ((80, 64), prepared, drawn))
        req = app.backend.return_value.inpaint.call_args.args[0]
        self.assertEqual(req.reference_images, (b"outline guide",))
        self.assertEqual(req.prompt, App.QWEN_REMOVAL_PROMPT)


if __name__ == "__main__":
    unittest.main()
