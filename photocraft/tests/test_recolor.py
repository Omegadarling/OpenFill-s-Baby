# SPDX-License-Identifier: Apache-2.0
"""Offline checks for the extra Local color layer in Automatic Edit."""

import sys
import unittest
from itertools import pairwise
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageChops, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "photocraft"), str(ROOT / "gimp-openfill")]

from openfill_photocraft import recolor  # noqa: E402
from openfill_photocraft.bridge import PCLayer, PhotoCraftBridge  # noqa: E402


def flat(visible, layer):
    """Use the actual bridge's canvas mask, with no editor connection."""
    bridge = PhotoCraftBridge.__new__(PhotoCraftBridge)
    alpha = bridge._mask_image(None, layer, visible.size)
    pixels = Image.frombytes("RGBA", layer.origin.size, layer.rgba)
    output = visible.convert("RGBA")
    output.paste(pixels, (layer.origin.x, layer.origin.y))
    return Image.composite(output, visible.convert("RGBA"), alpha), alpha


class LocalColorTests(unittest.TestCase):
    def test_a_prohibition_does_not_offer_a_local_tint(self):
        for prompt in ("Change nothing to blue", "Make nothing blue.", "Make neither red.", "Turn none to purple"):
            self.assertIsNone(recolor.request(prompt), prompt)

    def setUp(self):
        self.image = Image.new("RGBA", (280, 210), (180, 180, 180, 255))
        self.mask = Image.new("L", self.image.size)
        ImageDraw.Draw(self.mask).ellipse((68, 40, 195, 166), fill=255)
        self.image.paste((183, 29, 21, 255), mask=self.mask)
        self.prompt = "Make the ball blue."

    def test_one_straight_alpha_layer_hidden_and_cropped_to_changed_area(self):
        self.mask.putpixel((119, 84), 128)
        layer = recolor.make_layer(self.image, self.mask, self.prompt)
        self.assertIsInstance(layer, PCLayer)
        self.assertEqual(layer.name, "Generative Fill: Make the ball blue.")
        self.assertEqual(layer.label, "Local color")
        self.assertEqual((layer.visible, layer.id, layer.group), (False, None, None))
        self.assertEqual((layer.mask_kind, layer.grow, layer.feather), ("pixels", 0, 0))
        self.assertEqual(len(layer.mask), layer.origin.area)
        self.assertEqual(len(layer.rgba), 4 * layer.origin.area)
        self.assertEqual(set(layer.rgba[3::4]), {255})
        self.assertEqual((layer.origin.x, layer.origin.y, layer.origin.right, layer.origin.bottom), self.mask.getbbox())
        output, alpha = flat(self.image, layer)
        self.assertEqual(alpha.getpixel((119, 84)), 128)
        blue = output.getpixel((120, 84))
        self.assertGreater(blue[2], blue[0] * 3)
        self.assertEqual(
            output.getpixel((119, 84)),
            tuple(round((a * 127 + b * 128) / 255) for a, b in zip(self.image.getpixel((119, 84)), blue, strict=True)),
        )

    def test_opaque_rgb_and_rgba_give_the_same_alternative(self):
        rgb = recolor.make_layer(self.image.convert("RGB"), self.mask, self.prompt)
        rgba = recolor.make_layer(self.image, self.mask, self.prompt)
        self.assertEqual((rgb.rgba, rgb.mask, rgb.origin), (rgba.rgba, rgba.mask, rgba.origin))

    def test_neutral_highlights_different_pigments_and_untouched_holes_survive(self):
        for index, colour in enumerate(((245, 245, 245), (4, 4, 4), (135, 131, 133), (18, 149, 36), (224, 191, 12))):
            self.image.paste((*colour, 255), (90 + index * 15, 90, 100 + index * 15, 100))
        alpha = self.mask.filter(ImageFilter.GaussianBlur(1.4))
        alpha.paste(0, (142, 113, 152, 125))
        self.image.putpixel((143, 115), (80, 0, 0, 0))
        source, original = self.image.tobytes(), alpha.tobytes()
        layer = recolor.make_layer(self.image, alpha, self.prompt)
        result, applied = flat(self.image, layer)
        self.assertEqual((self.image.tobytes(), alpha.tobytes()), (source, original))
        self.assertIsNone(ImageChops.subtract(applied, alpha).getbbox())
        outside = alpha.point(lambda n: 255 if n == 0 else 0)
        self.assertEqual(Image.composite(result, self.image, outside).tobytes(), source)
        for index in range(5):
            self.assertEqual(applied.getpixel((95 + index * 15, 95)), 0)
        pixels = Image.frombytes("RGBA", layer.origin.size, layer.rgba)
        self.assertEqual(pixels.getpixel((143 - layer.origin.x, 115 - layer.origin.y)), (80, 0, 0, 0))

    def test_backlit_print_is_still_darker_and_tone_order_survives(self):
        self.image.paste((83, 11, 9, 255), mask=self.mask)
        self.image.paste((36, 4, 4, 255), (105, 72, 158, 81))
        for n, value in enumerate(range(45, 226, 2)):
            self.image.putpixel((85 + n, 116), (value, round(value / 6), round(value / 9), 255))
        layer = recolor.make_layer(self.image, self.mask, "Change the man's t-shirt to bright yellow.")
        result, _ = flat(self.image, layer)
        ink, cloth = [result.getpixel(xy)[:3] for xy in ((115, 75), (115, 85))]
        self.assertLess(max(ink), max(cloth) * 0.7)
        self.assertLess(max(cloth), 150)
        ramp = [max(result.getpixel((85 + n, 116))[:3]) for n in range(91)]
        self.assertEqual(ramp, sorted(ramp))
        self.assertGreater(len(set(ramp)), 75)

    def test_do_not_tint_the_whole_subject_when_only_a_part_is_named(self):
        for part in ("buttons", "wheels", "edges", "sleeves", "collar", "soles", "pupils", "patches"):
            with self.subTest(part=part):
                self.assertIsNone(recolor.request(f"Make the {part} blue."))

    def test_saturated_flat_artwork_does_not_divide_by_zero(self):
        self.image.paste((255, 0, 0, 255), mask=self.mask)
        result, _ = flat(self.image, recolor.make_layer(self.image, self.mask, "Turn the ball navy blue"))
        r, g, b, a = result.getpixel((100, 100))
        self.assertTrue(r < g < b < 145 and a == 255)

    def test_simple_requests_preserve_the_named_colour(self):
        for text in (
            "Make the red ball blue.",
            "Please change the ball to a blue ball.",
            "Set the colour of the ball to blue.",
            "Change the ball's color to blue.",
            "Recolour the ball blue",
            "Change the ball from red to blue.",
        ):
            with self.subTest(text=text):
                self.assertIsNotNone(recolor.make_layer(self.image, self.mask, text))

    def test_multiple_edits_parts_materials_and_mismatched_source_are_declined(self):
        for text in (
            None,
            "",
            "red",
            "make it blue",
            "Make the sky blue",
            "Turn the background blue",
            "Make the lettering red",
            "Make the man's face green",
            "Make the shadow blue",
            "Make the blue ball green",
            "Make the ball red",
            "Make the left ball blue",
            "Change the ball to blue or yellow",
            "Don't make the ball blue",
            "Make the ball and wall blue",
            "Make the ball green. Then add lettering.",
            "Make the ball green except the logo",
            "Change the jacket to blue and remove the button",
            "Change the raincoat to a blue denim jacket",
            "Change the sofa to mustard yellow velvet",
            "Change the bicycle frame to matte black",
            "Change the car to a red truck",
            "Change the ball into a red hat",
            "Make it a blue ball",
            "Paint the ball in blue stripes",
            "Make the bottle green glass",
            "Change the ball to a blue ball with a logo",
            "Make the ball blue with yellow text",
            "Remove the red ball",
            "Change the time of day to red",
        ):
            with self.subTest(text=text):
                self.assertIsNone(recolor.make_layer(self.image, self.mask, text))

    def test_transparent_canvas_or_selected_source_and_unsupported_inputs(self):
        invisible = Image.new("RGBA", self.image.size)
        invisible.paste(self.image, mask=self.mask)
        self.assertIsNone(recolor.make_layer(invisible, self.mask, self.prompt))
        self.image.putpixel((122, 117), (192, 22, 25, 127))
        self.assertIsNone(recolor.make_layer(self.image, self.mask, self.prompt))
        for mask in (
            None,
            Image.new("L", self.image.size),
            Image.new("L", self.image.size, 255),
            self.mask.convert("RGB"),
            self.mask.resize((37, 21)),
            self.mask.point(lambda x: x // 2),
        ):
            self.assertIsNone(recolor.make_layer(self.image.convert("RGB"), mask, self.prompt))
        self.assertIsNone(recolor.make_layer(self.image.convert("P"), self.mask, self.prompt))

    def test_neutral_or_multicolour_subjects_and_ambiguous_geometry(self):
        grey = Image.new("RGB", self.image.size, "grey")
        self.assertIsNone(recolor.make_layer(grey, self.mask, self.prompt))
        mixed = self.image.copy()
        mixed.paste((30, 129, 15, 255), (132, 0, 280, 210))
        self.assertIsNone(recolor.make_layer(mixed, self.mask, self.prompt))
        split = self.mask.copy()
        split.paste(0, (117, 0, 148, 210))
        self.assertIsNone(recolor.make_layer(self.image, split, self.prompt))
        self.assertIsNone(recolor.make_layer(self.image, self.mask.filter(ImageFilter.MinFilter(17)), self.prompt))
        box = Image.new("L", self.image.size)
        box.paste(255, (55, 47, 205, 151))
        self.assertIsNone(recolor.make_layer(self.image, box, self.prompt))

    def test_large_inputs_decline_before_expensive_scans_or_allocations(self):
        with patch.object(recolor, "MAX_CANVAS", 500), patch.object(Image.Image, "getbbox", side_effect=AssertionError):
            self.assertIsNone(recolor.make_layer(self.image, self.mask, self.prompt))
        for limit in ("MAX_SIDE", "MAX_CROP"):
            with patch.object(recolor, limit, 100), patch.object(Image.Image, "crop", side_effect=AssertionError):
                self.assertIsNone(recolor.make_layer(self.image, self.mask, self.prompt))


class MaterialTests(unittest.TestCase):
    def setUp(self):
        self.base = Image.new("RGBA", (300, 218), (175, 162, 145, 255))
        self.mask = Image.new("L", self.base.size)
        ImageDraw.Draw(self.mask).ellipse((60, 28, 230, 195), fill=255)
        self.dark = "Change the black backpack to teal. Keep the white logo and trim."
        self.dual = "Change the blue on the bag to green and the green to blue. Keep the white straps."
        self.base.paste((29, 31, 32, 255), mask=self.mask)

    def paired(self, split=145):
        for box, color in (((0, 0, split, 218), (21, 64, 125, 255)), ((split, 0, 300, 218), (153, 195, 45, 255))):
            self.base.paste(color, box, self.mask.crop(box))

    def test_black_retains_texture_bright_trim_saturated_marks_and_mask_falloff(self):
        self.base.paste((242, 244, 246, 255), (85, 80, 109, 99))
        self.base.paste((164, 24, 19, 255), (122, 80, 151, 99))
        for x in range(145):
            self.base.putpixel((x + 72, 116), (x, x, x, 255))
        self.mask.putpixel((160, 120), 128)
        originals = (self.base.tobytes(), self.mask.tobytes())
        result = recolor.make_layer(self.base, self.mask, self.dark)
        after, support = flat(self.base, result)
        self.assertTrue(recolor.prefer_first(self.dark, result, self.mask))
        self.assertFalse(result.visible)
        self.assertEqual((self.base.tobytes(), self.mask.tobytes()), originals)
        self.assertIsNone(ImageChops.subtract(support, self.mask).getbbox())
        for point in ((30, 100), (94, 91), (139, 87)):
            self.assertEqual(after.getpixel(point), self.base.getpixel(point))
            self.assertEqual(support.getpixel(point), 0)
        self.assertEqual(support.getpixel((160, 120)), 128)
        red, green, blue, _ = after.getpixel((145, 135))
        self.assertLess(red * 2, min(green, blue))
        ramp = list(after.convert("L").crop((72, 116, 217, 117)).tobytes())
        self.assertEqual(ramp[0], 0)
        self.assertGreater(len(set(ramp)), 90)
        self.assertTrue(all(b >= a - 1 for a, b in pairwise(ramp)))

    def test_black_requires_an_explicit_source_and_a_complete_dark_pigment(self):
        self.assertIsNone(recolor.make_layer(self.base, self.mask, "Make the backpack teal"))
        self.assertIsNone(recolor.make_layer(self.base, self.mask, "Make the black jacket teal and add a logo."))
        for color in ((3, 3, 3), (50, 30, 10), (180, 180, 180)):
            image = self.base.copy()
            image.paste((*color, 255), mask=self.mask)
            self.assertIsNone(recolor.make_layer(image, self.mask, self.dark))
        small = self.mask.filter(ImageFilter.MinFilter(21))
        self.assertIsNone(recolor.make_layer(self.base, small, self.dark))

    def test_closeup_needs_two_matching_pigments_and_keeps_neutral_trim(self):
        self.mask.paste(255, (25, 30, 275, 188))
        self.paired()
        self.base.paste((246, 246, 246, 255), (134, 50, 165, 172))
        result = recolor.make_layer(self.base, self.mask, self.dual)
        self.assertIsNotNone(result)
        after, support = flat(self.base, result)
        self.assertFalse(ImageChops.subtract(support, self.mask).getbbox())
        self.assertEqual(after.getpixel((149, 70)), self.base.getpixel((149, 70)))
        self.assertNotEqual(after.getpixel((99, 70)), self.base.getpixel((99, 70)))
        self.assertIsNone(recolor.make_layer(self.base, self.mask, "Change the blue bag to green."))
        self.mask.paste(255, (0, 0, *self.mask.size))
        self.assertIsNone(recolor.make_layer(self.base, self.mask, self.dual))

    def test_simultaneous_pigment_swap_keeps_white_straps_and_unrelated_red(self):
        self.paired()
        self.base.paste((225, 228, 235, 255), (136, 52, 154, 174))
        self.base.paste((181, 18, 9, 255), (111, 133, 169, 153))
        result = recolor.make_layer(self.base, self.mask, self.dual)
        after, support = flat(self.base, result)
        self.assertTrue(recolor.prefer_first(self.dual, result, self.mask))
        self.assertIsNone(ImageChops.subtract(support, self.mask).getbbox())
        for point in ((31, 50), (141, 85), (130, 139)):
            self.assertEqual(after.getpixel(point), self.base.getpixel(point))
        left, right = [after.getpixel((x, 119)) for x in (100, 188)]
        self.assertGreater(left[1], max(left[0], left[2]))
        self.assertGreater(right[2], max(right[0], right[1]))
        reverse = "Change the green on the bag to blue and the blue to green."
        reversed_layer = recolor.make_layer(self.base, self.mask, reverse)
        self.assertEqual((result.rgba, result.mask), (reversed_layer.rgba, reversed_layer.mask))

    def test_small_second_paint_and_single_tint_stay_alternatives(self):
        self.paired(split=216)
        result = recolor.make_layer(self.base, self.mask, self.dual)
        self.assertIsNotNone(result)
        self.assertFalse(recolor.prefer_first(self.dual, result, self.mask))
        self.paired(split=290)
        self.assertIsNone(recolor.make_layer(self.base, self.mask, self.dual))
        text = "Change the blue bag to green."
        tint = recolor.make_layer(self.base, self.mask, text)
        self.assertIsNotNone(tint)
        self.assertFalse(recolor.prefer_first(text, tint, self.mask))

    def test_small_patches_of_old_paint_count_but_isolated_specks_do_not(self):
        from dataclasses import replace

        self.paired(split=290)
        text = "Change the blue bag to green."
        local = recolor.make_layer(self.base, self.mask, text)
        self.assertIsNotNone(local)
        colors = Image.frombytes("RGBA", local.origin.size, local.rgba)

        def compare(size):
            colors.paste((21, 64, 125, 255), (50, 50, 50 + size, 50 + size))
            rendered = replace(local, rgba=colors.tobytes(), label="Qwen")
            return recolor.corrects_mapping(text, self.base, local, rendered, selection=self.mask)

        self.assertFalse(compare(1))
        self.assertTrue(compare(8))
        self.assertFalse(recolor.corrects_mapping(text, self.base, local, local, selection=self.mask))

    def test_white_accessories_survive_and_unrelated_instructions_stay_unsupported(self):
        self.paired()
        self.base.paste((240, 237, 239, 255), (126, 88, 173, 105))
        prompt = "Change the blue on the coat to red and the green to yellow."
        for detail in ("collar", "piping", "handles", "cuffs and seams"):
            layer = recolor.make_layer(self.base, self.mask, prompt + " Keep the white " + detail + ".")
            self.assertIsNotNone(layer)
            after, _ = flat(self.base, layer)
            self.assertEqual(after.getpixel((140, 99)), self.base.getpixel((140, 99)))
        self.assertIsNone(recolor.make_layer(self.base, self.mask, prompt + " Make the collar white."))

    def test_direct_swap_uses_bright_reference_and_preserves_shading(self):
        # Use only the two requested paints in the selected region.
        self.base.paste((153, 14, 17, 255), (0, 0, 145, 218))
        self.base.paste((209, 184, 24, 255), (145, 0, 300, 218))
        self.base.paste((131, 12, 14, 255), (84, 130, 135, 155))
        self.base = Image.composite(self.base, Image.new("RGBA", self.base.size, "white"), self.mask)
        prompt = "Change the red on the cap to yellow and the yellow to red."
        layer = recolor.make_layer(self.base, self.mask, prompt)
        self.assertIsNotNone(layer)
        after, _ = flat(self.base, layer)
        hsv = after.convert("HSV")
        self.assertGreater(hsv.getpixel((105, 98))[2], 170)
        self.assertLess(hsv.getpixel((105, 138))[2], hsv.getpixel((105, 98))[2])

    def test_ambiguous_or_unmatched_cues_do_not_produce_partial_changes(self):
        self.paired()
        for prompt in (
            "Change the blue on the bag to green and the red to purple.",
            "Change the blue on the bag to green and the blue to red.",
            "Change the blue on the bag to orange and the green to purple, add a logo.",
            "Change the blue on the bag to orange and the green to purple. Keep the blue trim.",
            "Change the blue on the background to orange and the green to purple.",
            "Change the blue on the bag to orange and the green to silver.",
        ):
            self.assertIsNone(recolor.make_layer(self.base, self.mask, prompt), prompt)

    def test_small_opacity_variations_are_preserved_but_translucent_materials_are_declined(self):
        self.base.putpixel((112, 77), (24, 24, 24, 247))
        self.base.putpixel((113, 77), (24, 24, 24, 203))
        result = recolor.make_layer(self.base, self.mask, self.dark)
        after, support = flat(self.base, result)
        self.assertEqual(after.getpixel((112, 77))[3], 247)
        self.assertEqual(support.getpixel((113, 77)), 0)
        self.base.putalpha(254)
        self.assertIsNone(recolor.make_layer(self.base, self.mask, self.dark))


if __name__ == "__main__":
    unittest.main()
