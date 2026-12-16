# SPDX-License-Identifier: Apache-2.0
"""Offline regression tests for choosing between broad scene repairs."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT.parent / "gimp-openfill")]
try:
    from openfill_photocraft import removal_check as checks
    from openfill_photocraft.removal_tone import prefer_alternative
finally:
    del sys.path[:3]


def pattern(mid, contrast):
    image = Image.new("RGB", (160, 120), (mid - contrast,) * 3)
    draw = ImageDraw.Draw(image)
    for x in range(0, image.width, 6):
        draw.rectangle((x, 0, x + 2, image.height), fill=(mid + contrast,) * 3)
    return image


def mask(box=(10, 12, 149, 107)):
    core = Image.new("L", (160, 120))
    ImageDraw.Draw(core).rectangle(box, fill=255)
    return core


def prefer(scene, core, first, second, extensive=True):
    return prefer_alternative(scene, core, checks._rim(core), checks._rim(core, inside=True),
                              first, second, extensive=extensive)


class RemovalToneTests(unittest.TestCase):
    def test_majority_fill_recovers_range_and_local_contrast_at_the_join(self):
        scene = pattern(150, 24)
        dim = pattern(142, 20)
        self.assertTrue(prefer(scene, mask(), dim, scene))
        self.assertFalse(prefer(scene, mask(), dim, pattern(150, 20)))
        self.assertFalse(prefer(scene, mask(), dim, pattern(142, 24)))
        self.assertFalse(prefer(scene, mask(), dim, pattern(150, 46)))
        self.assertFalse(prefer(scene, mask(), dim, pattern(196, 24)))
        only_center = dim.copy()
        only_center.paste(scene, mask=mask((14, 16, 145, 103)))
        self.assertFalse(prefer(scene, mask(), dim, only_center))

    def test_lack_of_context_or_color_cast_cannot_overrule(self):
        scene = pattern(150, 24)
        dim = pattern(142, 20)
        red, green, blue = scene.split()
        tinted = Image.merge("RGB", (red, green, blue.point(lambda n: n + 20)))
        self.assertFalse(prefer(scene, mask(), dim, tinted))
        self.assertFalse(prefer(scene, mask((0, 0, 159, 119)), dim, scene))

    def test_pale_surface_needs_seam_and_interior_agreement(self):
        scene = pattern(196, 10)
        raised = pattern(208, 10)
        core = mask((35, 25, 124, 94))
        self.assertTrue(prefer(scene, core, raised, scene, False))
        self.assertFalse(prefer(scene, core, raised, pattern(196, 0), False))
        self.assertFalse(prefer(scene, core, raised, pattern(196, 30), False))
        center = scene.copy()
        center.paste(raised, mask=mask((42, 32, 117, 87)))
        self.assertFalse(prefer(scene, core, center, scene, False))
        # A solid wall offers no contrast evidence. Preserve the older
        # three-way consensus rule even if one candidate is brighter.
        wall = pattern(100, 0)
        self.assertFalse(prefer(wall, core, pattern(112, 0), wall, False))

    def test_ranked_trio_preserves_extras_and_skips_incomplete_groups(self):
        dim, bright = pattern(142, 20), pattern(150, 24)
        layers = [SimpleNamespace(rgba=bytes([i]), mask_kind="none") for i in range(4)]
        methods = [checks.removal_plan.FAMILIES[k][0] for k in ("flux3", "ideogram", "rorem", "rorem")]
        rank = checks.RemovalChecks(bright, mask())
        rank._samples = list(zip(layers, (dim, bright, dim, dim), strict=True))
        self.assertEqual(rank.preferred_order(layers, methods), [layers[1], layers[0], *layers[2:]])
        self.assertEqual(rank.preferred_order(layers[:2], methods[:2]), layers[:2])
        self.assertEqual(rank.preferred_order(layers, methods[::-1]), layers)
