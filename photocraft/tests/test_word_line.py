# SPDX-License-Identifier: Apache-2.0
"""Text replacements can use the space between glyphs in a single selected word."""

import sys
import unittest
from pathlib import Path

from PIL import Image, ImageChops

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "photocraft"), str(ROOT / "gimp-openfill")]

from openfill_photocraft.word_line import space_for_letters  # noqa: E402


class LineTests(unittest.TestCase):
    def setUp(self):
        self.letters = Image.new("L", (380, 220))
        for start in (113, 139, 171, 202):
            self.letters.paste(255, (start, 90, start + 8, 133))
            self.letters.paste(255, (start, 90, start + 21, 97))
        self.letters.putpixel((112, 91), 65)
        self.source = Image.new("RGBA", self.letters.size, "tan")
        self.source.paste((10, 20, 30, 255), mask=self.letters)
        self.prompt = "Change the word FALL to BALL."

    def test_room_within_the_ink_extents_keeps_the_soft_edge(self):
        original = self.letters.copy()
        for prompt in (self.prompt, 'Replace the text "Fall" with "Next up".', "Change the words ‘Go In’ to ‘Go Out’."):
            line = space_for_letters(self.source, self.letters, prompt)
            self.assertIsNotNone(line, prompt)
            self.assertEqual(line.getpixel((112, 91)), 65)
            self.assertEqual(line.crop((113, 90, 223, 133)).getextrema(), (255, 255))
            self.assertEqual(ImageChops.subtract(original, line).getbbox(), None)
            self.assertEqual(line.getbbox(), original.getbbox())
            self.assertEqual(self.letters, original)

    def test_an_unselected_graphic_between_letters_is_not_painted_over(self):
        graphic = (123, 101, 136, 121)
        self.assertEqual(self.letters.crop(graphic).getextrema(), (0, 0))
        for color in ("#df4114", "#454545", "#093b94"):
            visible = self.source.copy()
            visible.paste(color, graphic)
            self.assertIsNone(space_for_letters(visible, self.letters, self.prompt), color)
        # A little paper grain should not defeat the lettering pass.
        self.source.paste("#d5ae84", graphic)
        self.assertIsNotNone(space_for_letters(self.source, self.letters, self.prompt))

    def test_style_requests_objects_and_unbounded_instructions_stay_unchanged(self):
        for prompt in (
            "Change the word FALL to bold.",
            "Change the color of the sign.",
            'Replace "FALL" with "DOG".',
            'Change the text "Fall" to "Next" but keep the border.',
            "Change the word FALL to BALL and add stars.",
            "Change the word FALL to FALL.",
            'Change the text "Fall" to "Go\nNow".',
            'Replace the text "Fall" with "Ball.',
        ):
            self.assertIsNone(space_for_letters(self.source, self.letters, prompt), prompt)

    def test_ambiguous_regions_and_unselected_transparency_are_protected(self):
        soft = self.letters.point(lambda x: x // 3 * 2)
        two = ImageChops.lighter(self.letters, ImageChops.offset(self.letters, 0, 55))
        apart = self.letters.copy()
        apart.paste(255, (315, 92, 335, 133))
        block = self.letters.copy()
        block.paste(255, (112, 90, 223, 133))
        for mask in (soft, two, apart, block):
            self.assertIsNone(space_for_letters(self.source, mask, self.prompt))
        self.assertIsNone(space_for_letters(Image.new("RGB", self.source.size, "tan"), self.letters, self.prompt))
        self.source.putpixel((130, 108), (1, 2, 3, 0))
        self.assertIsNone(space_for_letters(self.source, self.letters, self.prompt))
