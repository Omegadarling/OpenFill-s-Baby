# SPDX-License-Identifier: Apache-2.0
"""Projected cast shadows require a good silhouette fit and matching wall material."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageChops, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
if (ROOT / "src").is_dir():
    sys.path.insert(0, str(ROOT / "src"))
else:
    sys.path[:0] = [str(ROOT), str(ROOT.parent / "gimp-openfill")]
sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_cast as fixture  # noqa: E402
from openfill_photocraft import cast, contact_shadow  # noqa: E402
from openfill_photocraft.bridge import PCImage  # noqa: E402
from openfill_photocraft.removal_plan import AUTO_REMOVAL  # noqa: E402


def projected_scene():
    # A tall instrument and a displaced copy of its silhouette on a textured wall.
    size = 160, 124
    wall = Image.new("RGB", size, (140, 145, 150))
    draw = ImageDraw.Draw(wall)
    for y in range(0, 124, 6):
        draw.line((0, y, 159, y), fill=(88, 93, 98))
    mask = Image.new("L", size)
    brush = ImageDraw.Draw(mask)
    brush.rectangle((77, 8, 82, 70), fill=255)
    brush.ellipse((60, 42, 99, 75), fill=255)
    brush.ellipse((61, 68, 98, 103), fill=255)
    cast = Image.new("L", size)
    cast.paste(mask, (-17, 6))
    wall.paste(wall.point(lambda x: round(x * 0.34)), mask=cast)
    wall.paste((162, 60, 24), mask=mask)
    return [im.resize((640, 496), Image.Resampling.NEAREST) for im in (wall, mask, cast)]


class WallShadowTests(unittest.TestCase):
    def test_shadow_can_fall_to_either_side(self):
        wall, selected, shadow = projected_scene()
        for mirror in (False, True):
            if mirror:
                wall, selected, shadow = [
                    im.transpose(Image.Transpose.FLIP_LEFT_RIGHT) for im in (wall, selected, shadow)
                ]
            extra = contact_shadow.projected(wall, selected, [{"each": [{"counted": "whole"}]}])
            self.assertIsNotNone(extra)
            combined = ImageChops.lighter(selected, extra)
            self.assertIsNone(ImageChops.subtract(shadow, combined).getbbox())
            self.assertEqual(combined.getpixel((15, 5)), 0)
            self.assertIsNone(contact_shadow.projected(wall, combined, []))

    def test_no_change_for_colour_conflicts_or_a_different_shape(self):
        wall, selected, _ = projected_scene()
        for color in ((225, 30, 55), (180, 179, 168)):
            protected = wall.copy()
            protected.paste(color, (180, 220, 230, 280))
            self.assertIsNone(contact_shadow.projected(protected, selected, []))
        flat = wall.copy()
        flat.paste((22, 22, 22), (128, 85, 235, 446))
        self.assertIsNone(contact_shadow.projected(flat, selected, []))

    def test_no_change_for_an_ambiguous_owner_or_partial_transparency(self):
        wall, selected, _ = projected_scene()
        for rows in ([{"counted": "pieces"}], [{"counted": "whole"}, {"counted": ""}]):
            self.assertIsNone(contact_shadow.projected(wall, selected, [{"each": rows}]))
        image = wall.convert("RGBA")
        image.putpixel((1, 1), (10, 60, 100, 150))
        self.assertIsNone(contact_shadow.projected(image, selected, []))
        self.assertIsNone(contact_shadow.projected(wall, selected.point(lambda level: min(level, 180)), []))
        selected.paste(255, (20, 50, 58, 120))
        self.assertIsNone(contact_shadow.projected(wall, selected, []))

    def test_only_automatic_after_successful_empty_cast_lookup(self):
        wall, selected, _ = projected_scene()
        with tempfile.TemporaryDirectory() as profile:
            for method, enabled, found, allowed in (
                (AUTO_REMOVAL, True, cast.Cast(), True),
                (AUTO_REMOVAL, False, cast.Cast(), False),
                (AUTO_REMOVAL, True, cast.Cast(selected, "shadow", "instrument"), False),
                ("rorem", True, cast.Cast(), False),
            ):
                svc, _ = fixture.service(profile, chosen=selected)
                svc.bridge.visible = wall.convert("RGBA")
                image = PCImage(svc.bridge, "picture.png", 0)
                original = selected.tobytes()
                with (
                    patch.object(cast, "find", return_value=found),
                    patch.object(contact_shadow, "projected", wraps=contact_shadow.projected) as check,
                ):
                    svc._remove(image, {"removal": method, "cast": enabled}, 7, 1)
                    self.assertEqual(check.call_count, int(allowed))
                if allowed:
                    self.assertEqual(svc._cast_words, "shadow")
                    self.assertEqual(image.widened.getpixel((205, 220)), 255)
                    self.assertIsNone(ImageChops.subtract(selected, image.widened).getbbox())
                self.assertEqual(selected.tobytes(), original)
