# SPDX-License-Identifier: Apache-2.0
"""Guard the two extra sources of support in Automatic Remove."""

import sys
import unittest
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
if (ROOT / "src").is_dir():
    sys.path.insert(0, str(ROOT / "src"))
else:
    sys.path[:0] = [str(ROOT), str(ROOT.parent / "gimp-openfill")]

from openfill_photocraft import cast  # noqa: E402
from openfill_photocraft.cast_continuation import continuation  # noqa: E402

SIZE = (384, 304)
OBJECT = (110, 40, 224, 256)


def matte(box):
    mask = Image.new("L", SIZE)
    mask.paste(255, box)
    return mask


def scene():
    image = Image.new("RGB", SIZE, (182, 154, 119))
    image.paste((20, 34, 190), OBJECT)
    return image


def wall(image, offset=0, tint=None):
    draw = ImageDraw.Draw(image)
    for y in range(76, 236):
        colour = (75, 61, 52) if (y // 12) % 2 == 0 else (41, 35, 29)
        draw.line((224 + offset, y, 224 + offset + min(58, y - 76), y), fill=tint or colour)


def find(image, candidates, automatic=True):
    def segment(_im, question):
        for kind, boxes in candidates.items():
            if question.startswith("the " + kind):
                return [matte(box) for box in boxes]
        return [matte(OBJECT)]

    return cast.find(image, matte(OBJECT), lambda *_: "blue vase", segment, automatic=automatic)


class ContinuationTests(unittest.TestCase):
    def test_a_slatted_shadow_extends_between_two_legs_when_it_reaches_both(self):
        image = scene()
        seat = matte((75, 100, 305, 200))
        seat.paste(255, (75, 200, 95, 260))
        seat.paste(255, (285, 200, 305, 260))
        seed = dict(touch=14, darker=50, area=0.16, solid=matte((95, 196, 285, 220)))
        for y in range(220, 250, 7):
            image.paste((58, 48, 40), (95, y, 285, y + 5))
        # A single flat rectangle beneath the seat could be a neighbour.
        self.assertIsNone(continuation(image, seat, seed))
        for y in range(220, 250, 7):
            image.paste((80, 69, 57), (190, y, 285, y + 5))
        extra = continuation(image, seat, seed)
        self.assertIsNotNone(extra)
        self.assertEqual(extra.getpixel((145, 234)), 255)
        self.assertEqual(extra.getpixel((145, 275)), 0)

    def test_follows_verified_floor_shadow_up_the_wall_only_in_automatic(self):
        a = scene()
        wall(a)
        floor = (205, 236, 284, 262)
        a.paste((26, 21, 19), floor)
        a.paste((20, 34, 190), OBJECT)
        model = {"shadow": [floor], "reflection": []}
        manual, auto = find(a, model, False), find(a, model)
        self.assertEqual(manual.mask.getpixel((239, 170)), 0)
        self.assertEqual(auto.mask.getpixel((239, 170)), 255)
        self.assertIsNone(ImageChops.subtract(manual.mask, auto.mask).getbbox())
        self.assertEqual(auto.mask.getpixel((300, 170)), 0)

    def test_ignored_neighbour_is_separate_coloured_or_uniform(self):
        seed = dict(touch=8, darker=40, area=0.16, solid=matte((205, 236, 284, 262)))
        for gap, color in ((9, None), (0, (130, 5, 15)), (0, (55, 50, 40))):
            image = scene()
            wall(image, gap, color)
            self.assertIsNone(continuation(image, matte(OBJECT), seed))

    def test_short_bright_highlight_is_mirrored_under_the_subject(self):
        a = scene()
        a.paste((90, 62, 39), (0, 256, SIZE[0], SIZE[1]))
        box = (140, 256, 191, 276)
        a.paste((198, 170, 112), box)
        a.paste((253, 252, 240), (153, 256, 168, 276))
        model = {"shadow": [box], "reflection": [box]}
        self.assertIsNone(find(a, model, False).mask)
        result = find(a, model)
        self.assertEqual(result.words, "reflection")
        self.assertEqual(result.mask.getpixel((160, 267)), 255)
        self.assertIsNone(find(a, {"shadow": [], "reflection": [box]}).mask)
        self.assertIsNone(find(a, {"shadow": [box], "reflection": [(177, 256, 203, 277)]}).mask)
        a.paste((198, 170, 112), box)
        self.assertIsNone(find(a, model).mask)
