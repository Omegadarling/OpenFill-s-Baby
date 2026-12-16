# SPDX-License-Identifier: Apache-2.0
"""Automatic removal should continue a verified surface and decline other scenes."""

import sys
import unittest
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "photocraft"), str(ROOT / "gimp-openfill")]

from openfill_photocraft.backdrop import backdrop  # noqa: E402
from openfill_photocraft.contact_shadow import footprint  # noqa: E402
from openfill_photocraft.removal_check import _sparse_across_frame  # noqa: E402


def fixture():
    background = Image.new("RGB", (380, 240), (204, 160, 125))
    draw = ImageDraw.Draw(background)
    for y in range(0, 240, 23):
        draw.rectangle((0, y, 379, y + 6), fill=(102, 71, 93))
    selection = Image.new("L", background.size)
    ImageDraw.Draw(selection).ellipse((70, 31, 287, 200), fill=255)
    picture = Image.composite(Image.new("RGB", background.size, "navy"), background, selection)
    return background, picture.convert("RGBA"), selection


class BackdropTests(unittest.TestCase):
    def test_penumbra_stays_on_the_floor_and_keeps_a_neighbour(self):
        size = (320, 246)
        obj = Image.new("L", size)
        ImageDraw.Draw(obj).rounded_rectangle((87, 72, 233, 178), radius=12, fill=255)
        shadow = Image.new("L", size)
        ImageDraw.Draw(shadow).ellipse((87, 172, 233, 202), fill=112)
        surface = Image.new("RGB", size, (164, 157, 140))
        surface.paste((9, 12, 10), mask=shadow.filter(ImageFilter.GaussianBlur(17)))
        surface.paste((23, 45, 112), mask=obj)
        surface.paste((255, 0, 0), (235, 125, 291, 160))
        extended = footprint(surface, obj)
        self.assertIsNotNone(extended)
        self.assertIsNone(ImageChops.subtract(obj, extended).getbbox())
        self.assertEqual(extended.getpixel((160, 210)), 255)
        self.assertIsNone(extended.crop((235, 125, 291, 160)).getbbox())
        self.assertEqual(extended.getpixel((160, 234)), 0)

    def test_checked_print_behind_object_and_irregular_control(self):
        clean = Image.new("RGB", (352, 256), "ivory")
        for y in range(0, clean.height, 16):
            for x in range(y % 32, clean.width, 32):
                clean.paste("navy", (x, y, x + 16, y + 16))
        mask = Image.new("L", clean.size)
        mask.paste(255, (74, 51, 270, 219))
        composite = clean.copy()
        composite.paste("brown", mask.getbbox())
        restored = backdrop(composite, mask)
        self.assertIsNotNone(restored)
        self.assertIsNone(ImageChops.difference(clean, restored).getbbox())
        composite.paste("red", (9, 101, 59, 104))
        self.assertIsNone(backdrop(composite, mask))

    def test_contact_must_really_touch_and_match_surface(self):
        sel = Image.new("L", (288, 220))
        sel.paste(255, (78, 30, 210, 140))
        for gap in range(7):
            scene = Image.new("RGB", sel.size, "#d8d8d8")
            scene.paste("red", sel.getbbox())
            scene.paste("#777777", (79, 140 + gap, 209, 165))
            wider = footprint(scene, sel)
            if gap == 0:
                self.assertIsNotNone(wider)
                self.assertEqual(wider.getpixel((130, 155)), 255)
                self.assertIsNone(ImageChops.subtract(sel, wider).getbbox())
            else:
                self.assertIsNone(wider, gap)
        scene.paste("#0000ff", (79, 140, 209, 165))
        self.assertIsNone(footprint(scene, sel))
        scene.paste("#777777", (79, 140, 209, 165))
        scene.putalpha(240)
        self.assertIsNone(footprint(scene, sel))

    def test_carries_bands_across_large_object(self):
        clean, picture, mask = fixture()
        for turn in (0, 90, 180, 270):
            result = backdrop(picture.rotate(turn, expand=True), mask.rotate(turn, expand=True))
            self.assertIsNotNone(result)
            self.assertIsNone(ImageChops.difference(clean.rotate(turn, expand=True), result).getbbox())

    def test_rejects_unexplained_structure_near_object(self):
        _, picture, mask = fixture()
        ImageDraw.Draw(picture).line((0, 128, 65, 156), fill="white", width=4)
        self.assertIsNone(backdrop(picture, mask))

    def test_rejects_grain_and_incomplete_background(self):
        _, picture, mask = fixture()
        picture.putalpha(205)
        self.assertIsNone(backdrop(picture, mask))
        grain = Image.effect_noise(mask.size, 10)
        self.assertIsNone(backdrop(grain.convert("RGB"), mask))

    def test_declines_ambiguous_or_unsupported_selections(self):
        clean, picture, mask = fixture()
        self.assertIsNone(backdrop(clean, mask))
        for alpha in (0, 1, 40, 160, 200):
            self.assertIsNone(backdrop(picture, mask.point([0] + [alpha] * 255)))
        for box in ((48, 60, 55, 90), (5, 8, 360, 220)):
            other = Image.new("L", clean.size)
            other.paste(255, box)
            self.assertIsNone(backdrop(picture, other))

    def test_soft_network_must_have_a_sparse_confident_core(self):
        sel = Image.new("L", (400, 200))
        sel.paste(88, (20, 50, 380, 120))
        sel.paste(255, (20, 50, 380, 58))
        sel.paste(255, (20, 112, 380, 120))
        self.assertTrue(_sparse_across_frame(sel, sel.getbbox()))
        sel.paste(255, (20, 60, 380, 118))
        self.assertFalse(_sparse_across_frame(sel, sel.getbbox()))
        sel.paste(88, (0, 0, 400, 200))
        sel.paste(255, (20, 80, 380, 90))
        self.assertFalse(_sparse_across_frame(sel, sel.getbbox()))
