# SPDX-License-Identifier: Apache-2.0
"""Offline tests for the optional block-letter replacement layer."""

import random
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "photocraft"), str(ROOT / "gimp-openfill")]

from openfill_photocraft import local_text as word  # noqa: E402

POSTER = "Change the word COFFEE to MATCHA."
SIGN = "Change the text of the sign to OPEN."
SHOP = "Replace the lettering on the sign with the word OPEN."


def synthetic(text="COFFEE", *, face="arialbd.ttf", size=80, fg="#421304", bg="#fcf2dc", marquee=False):
    pixels = Image.new("RGBA", (850, 370), bg)
    letters = Image.new("L", pixels.size)
    draw = ImageDraw.Draw(letters)
    try:
        font = ImageFont.truetype(face, size) if face else ImageFont.load_default(size=size)
    except (OSError, ImportError, TypeError) as error:
        raise unittest.SkipTest(f"Font unavailable for fixture {face}") from error
    draw.text((425, 185), text, fill=255, anchor="mm", font=font)
    pixels.paste(fg, mask=letters)
    if marquee:
        x0, t, r, b = letters.getbbox()
        letters.paste(255, (x0 - 14, t - 13, r + 14, b + 13))
    return pixels, letters


def composite(pixels, layer):
    after = pixels.copy()
    o = layer.origin
    mask = Image.frombytes("L", (o.width, o.height), layer.mask)
    rgba = Image.frombytes("RGBA", (o.width, o.height), layer.rgba)
    after.paste(rgba, (o.x, o.y), mask)
    return after


class Requests(unittest.TestCase):
    def test_positives(self):
        for prompt, wanted in (
            (POSTER, ("COFFEE", "MATCHA")),
            ("Please replace the word “WINTER” with “SPRING”.", ("WINTER", "SPRING")),
            ("Replace 'NORTH' with 'SOUTH'", ("NORTH", "SOUTH")),
            ("Change the word BLUE to GOLD", ("BLUE", "GOLD")),
            ('Change the word "NORTH" to "BOLDER".', ("NORTH", "BOLDER")),
            ("Change the word PINE to BLUE", ("PINE", "BLUE")),
            ("Swap the word NIGHT for DAY", ("NIGHT", "DAY")),
            ("Change the sign to read 'NORTH'.", (None, "NORTH")),
            ("Make the sign say GOLD.", (None, "GOLD")),
            ("Change the text on the sign to “BLUE”.", (None, "BLUE")),
            ("Switch ‘HELLO’ to ‘BYE’.", ("HELLO", "BYE")),
            (SHOP, (None, "OPEN")),
            (SIGN, (None, "OPEN")),
            ('CHANGE THE WORD "NAME" TO "TITLE".', ("NAME", "TITLE")),
        ):
            with self.subTest(prompt=prompt):
                self.assertEqual(word.request(prompt), wanted)

    def test_ambiguous(self):
        for prompt in (
            "",
            "OPEN",
            "Change it to OPEN",
            "Replace the sky with the word OPEN.",
            "Change the word to MATCHA.",
            "Change the word COFFEE to.",
            "Do not change the word COFFEE to MATCHA.",
            "Change the word COFFEE to COFFEE.",
            "Change the word COFFEE to matcha.",
            "Change the word COFFEE to MATCHA and tea.",
            'Change the word "COFFEE" to "MATCHA',
            "Change the text of the sign to OPEN in blue.",
            SIGN + " Also clean the sign.",
            "Change the text of the sign to OPEN\nTODAY.",
            "Change the sign to OPEN.",
            "Change the word COFFEE to MÁTCHA.",
            "Replace the lettering on the sign with a bird.",
            "Change the word COFFEE to BOLD RED.",
            "Change the text of the sign to RED.",
            "Change the text of the sign to BOLD.",
            "Change the word COFFEE to BOLDER.",
            "Change the word COFFEE to OUTLINED.",
            "Change the text on the sign to ITALICIZED.",
            "Change the word COFFEE to TRANSPARENT.",
            "Change COFFEE to RED.",
            "Change BLUE to GOLD.",
            "Change the sign to GOLD.",
            "Make the text on the sign GOLD.",
            "Replace the word “NORTH” with “SOUTH'.",
            "Change the text of the sign to ITALICS.",
            "Replace 'SPRING' with WINTER.",
            "Change the sign to read 'HELLO WORLD'.",
            "Change the word WINTER with SPRING.",
            "Change the word COFFEE to SMALLER.",
            "Change the word COFFEE to ITALIC.",
        ):
            with self.subTest(prompt=prompt):
                self.assertIsNone(word.request(prompt))


class Pixels(unittest.TestCase):
    def test_clean_examples(self):
        for text, prompt, options in (
            ("COFFEE", POSTER, {}),
            ("WINTER", "Replace the word “WINTER” with “SPRING”.", {"size": 76}),
            ("BAKERY", SHOP, {"marquee": True, "fg": "#ffffef", "bg": "#004078"}),
            ("APPLE", "Change the word APPLE to PEAR.", {"face": "arial.ttf", "size": 68}),
            ("HELLO", "Change the word HELLO to HOLA.", {"face": "timesbd.ttf", "marquee": True}),
            ("FRESH", "Change the word FRESH to FARM.", {"size": 102}),
        ):
            with self.subTest(text=text):
                source, mask = synthetic(text, **options)
                before = source.tobytes(), mask.tobytes()
                layer = word.make_layer(source, mask, prompt)
                self.assertIsNotNone(layer)
                self.assertEqual((source.tobytes(), mask.tobytes()), before)
                self.assertEqual((layer.visible, layer.mask_kind, layer.feather, layer.grow), (False, "pixels", 0, 0))
                result = composite(source, layer)
                diff = ImageChops.difference(result.convert("RGB"), source.convert("RGB"))
                self.assertIsNotNone(diff.getbbox())
                self.assertEqual(result.getchannel("A").getextrema(), (255, 255))
                o = layer.origin
                self.assertEqual(diff.getbbox(), (o.x, o.y, o.right, o.bottom))
                x0, t, r, b = mask.getbbox()
                self.assertTrue(o.x >= x0 - 3 and o.y >= t - 3 and o.right <= r + 3 and o.bottom <= b + 3)
                self.assertTrue(0 in layer.mask and 255 in layer.mask)
                self.assertEqual(layer.rgba, word.make_layer(source, mask, prompt).rgba)

    def test_independent_lettering(self):
        # None of the source faces here are candidates used by the renderer.
        if not any(path.stem.lower() in {"arial", "arialbd", "arial bold"} for path in word._fonts()):
            self.skipTest("No Arial equivalent available for comparison")
        for face, old, new in (
            ("segoeui.ttf", "WINTER", "SPRING"),
            ("calibri.ttf", "NORTH", "SOUTH"),
            ("georgia.ttf", "FRESH", "FOOD"),
            ("verdanab.ttf", "GARDEN", "PLAY"),
            (None, "HELLO", "SITE"),
        ):
            with self.subTest(face=face):
                source, mask = synthetic(old, face=face, size=76 if face else 80)
                layer = word.make_layer(source, mask, f"Replace '{old}' with '{new}'")
                self.assertIsNotNone(layer)
                self.assertNotEqual(composite(source, layer).tobytes(), source.tobytes())

    def test_large_sign_with_decorations(self):
        source, letters = synthetic("WINTER", size=76)
        x0, t, r, b = letters.getbbox()
        box = (x0 - 52, t - 51, r + 54, b + 50)
        selected = Image.new("L", source.size)
        selected.paste(255, box)
        draw = ImageDraw.Draw(source)
        draw.rectangle(box, outline="navy", width=4)
        draw.ellipse((x0 - 42, t - 42, x0 - 34, t - 34), "#df4114")
        draw.rectangle((r + 62, t + 4, r + 100, b - 1), "darkgreen")
        layer = word.make_layer(source, selected, "Change the word WINTER to SPRING.")
        self.assertIsNotNone(layer)
        result = composite(source, layer)
        changed = ImageChops.difference(source.convert("RGB"), result.convert("RGB"))
        changed.paste("black", (x0 - 3, t - 3, r + 3, b + 3))
        self.assertIsNone(changed.getbbox())

    def test_retains_paper(self):
        source, mask = synthetic("COFFEE", bg="#eeeeee")
        x0, t, r, b = mask.getbbox()
        pt = x0 + round((r - x0) * 0.115), (t + b) // 2
        self.assertEqual(mask.getpixel(pt), 0)
        source.putpixel(pt, (235, 236, 235, 255))
        layer = word.make_layer(source, mask, "Change the word COFFEE to TEA.")
        self.assertIsNotNone(layer)
        result = composite(source, layer)
        self.assertEqual(source.getpixel(pt), result.getpixel(pt))
        self.assertEqual(result.getpixel((x0 + 3, pt[1])), (238, 238, 238, 255))

    def test_transparency(self):
        source, mask = synthetic()
        source.putpixel((1, 1), (2, 4, 5, 0))
        layer = word.make_layer(source, mask, POSTER)
        self.assertIsNotNone(layer)
        self.assertEqual(composite(source, layer).getpixel((1, 1)), (2, 4, 5, 0))
        source.putpixel((430, 175), (4, 2, 5, 254))
        self.assertIsNone(word.make_layer(source, mask, POSTER))

    def test_no_selection_without_fonts(self):
        self.assertIsNone(word.make_layer(Image.new("RGB", (25, 25)), None, SIGN))
        image = Image.new("RGBA", (400, 240), "navy")
        selection = Image.new("L", image.size)
        selection.paste(255, (0, 12, 280, 105))
        self.assertIsNone(word.make_layer(image, selection, SIGN))

    def test_selection(self):
        source, mask = synthetic()
        x0, t, _r, b = mask.getbbox()
        clipped = mask.copy()
        clipped.paste(0, (x0, t, x0 + 35, b))
        gap = mask.copy()
        gap.paste(0, (x0 + 2, (t + b) // 2, x0 + 7, (t + b) // 2 + 4))
        for reason, selection in (
            ("small hole", gap),
            ("none", None),
            ("blank", Image.new("L", source.size)),
            ("whole", Image.new("L", source.size, 255)),
            ("wrong-size", Image.new("L", (20, 30), 255)),
            ("clipped", clipped),
            ("faint", mask.point(lambda n: n // 2)),
            ("format", mask.convert("RGB")),
        ):
            with self.subTest(reason=reason):
                self.assertIsNone(word.make_layer(source, selection, POSTER))

    def test_bad_lines(self):
        for text, opts, prompt in (
            ("SALE\nSHOP", {"marquee": True}, SHOP),
            ("COFFEE", {"size": 19}, POSTER),
            ("COFFEE", {"fg": "#d0d0d0"}, POSTER),
            ("COFFEE", {}, "Change the word TOFFEE to MATCHA."),
            ("COFFEE", {}, "Change the word GOFFEE to MATCHA."),
            ("COFFEE", {}, "Change the word COFFEF to MATCHA."),
            ("OPEN", {}, SIGN),
            ("COFFEE", {}, "Change the word COFFEE to INCONCEIVABLE."),
            ("COFFEE", {}, "Change the word TEA to MATCHA."),
            ("OOO", {}, SIGN),
            ("COFFEE", {}, "Change the word COFFEE to COFFEE."),
            ("Blue", {}, SIGN),
            ("GOOD DAY", {}, SIGN),
        ):
            with self.subTest(text=text, opts=opts, prompt=prompt):
                self.assertIsNone(word.make_layer(*synthetic(text, **opts), prompt))

    def test_intruders(self):
        for which in ("noise", "mixed", "spot", "logo", "bars", "gradient", "outline"):
            source, mask = synthetic(marquee=True)
            x0, t, r, b = mask.getbbox()
            draw = ImageDraw.Draw(source)
            if which == "noise":
                rng = random.Random(43)
                texture = Image.frombytes("L", source.size, rng.randbytes(source.width * source.height))
                source = Image.blend(source, texture.convert("RGBA"), 0.36)
            elif which == "mixed":
                fg = synthetic()[1]
                fg.paste(0, (0, 0, 440, 370))
                source.paste("#6053ea", mask=fg)
            elif which == "spot":
                draw.rectangle((x0 + 42, t + 35, x0 + 49, t + 42), "#aa4422")
            elif which == "logo":
                draw.ellipse((x0 + 30, t + 27, x0 + 49, t + 49), "#421304")
            elif which == "bars":
                draw.rectangle((x0, t, r, b), "#fcf2dc")
                for pos in range(x0 + 14, r - 20, 50):
                    draw.rectangle((pos, t + 13, pos + 20, b - 13), "#421304")
            elif which == "gradient":
                grad = Image.linear_gradient("L").rotate(90).resize(source.size)
                source = Image.blend(source, grad.convert("RGBA"), 0.6)
            else:
                fg = synthetic()[1]
                source.paste("#9470ff", mask=fg.filter(ImageFilter.MaxFilter(11)))
                source.paste("#421304", mask=fg)
            with self.subTest(which=which):
                self.assertIsNone(word.make_layer(source, mask, SIGN))

    def test_pillow_only(self):
        # Exercise the renderer even on test machines lacking OS font files.
        source, mask = synthetic("HELLO", face=None)
        face = ImageFont.load_default(size=80)

        def load(_path, size):
            return face.font_variant(size=size)

        with (
            patch.object(word, "_fonts", return_value=("builtin",)),
            patch.object(word.ImageFont, "truetype", load),
        ):
            self.assertIsNotNone(word.make_layer(source, mask, "Replace 'HELLO' with 'SITE'."))

    def test_missing_fonts(self):
        source, mask = synthetic(face=None)
        with patch.object(word, "_fonts", return_value=[]):
            self.assertIsNone(word.make_layer(source, mask, POSTER))


if __name__ == "__main__":
    unittest.main()
