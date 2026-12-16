# SPDX-License-Identifier: Apache-2.0
"""Continue verified tiles and sloping seams without using pixels from the selection."""

import sys
import unittest
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "photocraft"), str(ROOT / "gimp-openfill")]

from openfill_photocraft.backdrop import backdrop  # noqa: E402
from openfill_photocraft.periodic_background import reconstruct  # noqa: E402


def checked_plate():
    plate = Image.new("RGB", (367, 241), "wheat")
    draw = ImageDraw.Draw(plate)
    for i in range(0, plate.width, 23):
        for j in range(0, plate.height, 19):
            if (i // 23 + j // 19) % 2:
                draw.rectangle((i, j, i + 22, j + 18), fill="#97481b")
    return plate


def masked(plate, box):
    matte = Image.new("L", plate.size)
    matte.paste(255, box)
    scene = plate.copy()
    scene.paste("navy", box)
    return scene, matte


class PeriodicTests(unittest.TestCase):
    def test_large_sloping_horizon_and_nonrepeating_pinstripes(self):
        # An angled surface break, a thin groove and a second, wider groove.
        clean = Image.new("RGB", (371, 251))
        draw = ImageDraw.Draw(clean)
        for x in range(clean.width):
            y = 59 + 3 * x // 7
            draw.line((x, 0, x, y), fill="wheat")
            draw.line((x, y + 1, x, clean.height), fill="sienna")
            draw.point((x, y + 14), fill="maroon")
            draw.line((x, y + 30, x, y + 32), fill="maroon")
        matte = Image.new("L", clean.size)
        ImageDraw.Draw(matte).ellipse((43, 48, 333, 211), fill=255)
        scene = Image.composite(Image.new("RGB", clean.size, "navy"), clean, matte)
        for angle in (0, 90, 180, 270):
            with self.subTest(angle=angle):
                actual = backdrop(scene.convert("RGBA").rotate(angle, expand=True), matte.rotate(angle, expand=True))
                self.assertIsNotNone(actual)
                self.assertEqual(actual.tobytes(), clean.rotate(angle, expand=True).tobytes())

    def test_diagonal_must_explain_every_visible_pixel(self):
        clean = Image.new("RGB", (310, 230), "wheat")
        for x in range(clean.width):
            clean.paste("sienna", (x, 200 - x // 2, x + 1, clean.height))
        scene, matte = masked(clean, (54, 44, 253, 188))
        self.assertEqual(reconstruct(scene, matte).tobytes(), clean.tobytes())
        # A mismatch at the collar is invisible to a border-only test.
        scene.putpixel((50, 110), (212, 31, 31))
        self.assertIsNone(reconstruct(scene, matte))
        cut, clipped = masked(clean, (0, 44, 182, 188))
        self.assertIsNone(reconstruct(cut, clipped))

    def test_subtle_and_untrusted_diagonal_evidence_is_declined(self):
        clean = Image.new("RGB", (304, 220), "ivory")
        for x in range(clean.width):
            clean.paste("steelblue", (x, 40 + x // 3, x + 1, clean.height))
        scene, matte = masked(clean, (53, 51, 253, 186))
        self.assertEqual(reconstruct(scene, matte).tobytes(), clean.tobytes())
        self.assertIsNone(reconstruct(clean, matte))
        self.assertIsNone(reconstruct(scene, matte.point([0] + [120] * 255)))
        scene.putalpha(255)
        scene.putpixel((0, 0), (10, 10, 20, 0))
        self.assertIsNone(reconstruct(scene, matte))

    def test_gingham_and_nonrectangular_selection(self):
        clean = checked_plate()
        matte = Image.new("L", clean.size)
        ImageDraw.Draw(matte).ellipse((69, 21, 285, 200), fill=255)
        for color in ("navy", "white"):
            scene = Image.composite(Image.new("RGB", clean.size, color), clean, matte)
            result = reconstruct(scene.convert("RGBA"), matte)
            self.assertIsNotNone(result)
            self.assertEqual(result.tobytes(), clean.tobytes())

    def test_one_axis_only_and_donor_from_far_edge(self):
        # A single repeated strip has a different motif on every row.
        clean = Image.new("RGB", (387, 231))
        strip = Image.new("RGB", (37, 231))
        strip.putdata([(x * 5, y, (x * y) % 255) for y in range(231) for x in range(37)])
        for x in range(0, clean.width, 37):
            clean.paste(strip, (x, 0))
        for angle in (0, 90, 180, 270):
            with self.subTest(angle=angle):
                scene, mask = masked(clean, (0, 0, 180, 231))
                result = reconstruct(scene.rotate(angle, expand=True), mask.rotate(angle, expand=True))
                self.assertIsNotNone(result)
                self.assertEqual(result.tobytes(), clean.rotate(angle, expand=True).tobytes())

    def test_asymmetric_margins_must_verify_every_phase_twice(self):
        # 372 pixels contain eight 46-pixel motifs plus the first four columns again.
        clean = Image.new("RGB", (372, 240))
        clean.putdata([(5 * (x % 46), y, 64) for y in range(240) for x in range(372)])
        for flip in (False, True):
            for right, safe in ((337, True), (344, False)):
                scene, mask = masked(clean, (68, 60, right, 184))
                result = reconstruct(scene.rotate(180 * flip), mask.rotate(180 * flip))
                self.assertEqual(result is not None, safe)
                if safe:
                    self.assertEqual(result.tobytes(), clean.rotate(180 * flip).tobytes())

    def test_minor_print_variation_is_preserved_outside_hole(self):
        clean = checked_plate()
        scene, matte = masked(clean, (87, 49, 274, 188))
        scene.putpixel((13, 12), tuple(x + 2 for x in scene.getpixel((13, 12))))
        result = reconstruct(scene, matte)
        self.assertIsNotNone(result)
        self.assertEqual(result.getpixel((13, 12)), scene.getpixel((13, 12)))
        self.assertLessEqual(max(hi for _, hi in ImageChops.difference(clean, result).getextrema()), 2)

    def test_small_unexplained_detail_or_shift_rejects_period(self):
        clean = checked_plate()
        for spot in ((3, 127), (320, 107), (84, 146)):
            scene, matte = masked(clean, (87, 49, 274, 188))
            scene.putpixel(spot, (255, 0, 255))
            self.assertIsNone(reconstruct(scene, matte))
        scene, matte = masked(clean, (87, 49, 274, 188))
        # A full-height vertical seam would still have an exact vertical repeat.
        # A slipped patch at the side of the subject must rule out both axes.
        scene.paste(clean.crop((275, 51, 367, 174)), (274, 51))
        self.assertIsNone(reconstruct(scene, matte))

    def test_unreliable_donors_are_not_used(self):
        clean = checked_plate()
        scene, matte = masked(clean, (87, 49, 274, 188))
        self.assertIsNone(reconstruct(clean, matte))
        self.assertIsNone(reconstruct(scene, matte.point([0] + [120] * 255)))
        for box in ((133, 50, 135, 64), (18, 11, 339, 207)):
            self.assertIsNone(reconstruct(*masked(clean, box)))
        scene.putalpha(255)
        scene.putpixel((2, 45), (0, 0, 0, 0))
        self.assertIsNone(reconstruct(scene, matte))
        self.assertIsNone(reconstruct(Image.new("RGB", clean.size), matte))
        self.assertIsNone(reconstruct(Image.linear_gradient("L").resize(clean.size).convert("RGB"), matte))

    def test_guard_has_no_foreground_donors(self):
        clean = checked_plate()
        scene, matte = masked(clean, (87, 49, 274, 188))
        scene.paste("red", (85, 47, 276, 190))
        result = reconstruct(scene, matte)
        self.assertIsNotNone(result)
        self.assertEqual(result.tobytes(), clean.tobytes())
