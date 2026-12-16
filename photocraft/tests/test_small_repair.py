# SPDX-License-Identifier: Apache-2.0
"""Small removal checks use only sampled repairs and the selected core."""

import sys
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "photocraft"), str(ROOT / "gimp-openfill")]

from openfill_photocraft.small_repair import prefer_flux  # noqa: E402


class SmallRepairTests(unittest.TestCase):
    def setUp(self):
        self.base = Image.new("RGB", (64, 64), (145, 145, 145))
        self.core = Image.new("L", self.base.size)
        self.core.paste(255, (8, 8, 56, 56))
        self.mark = self.base.copy()
        ImageDraw.Draw(self.mark).line((20, 25, 42, 32), fill="black", width=2)

    def test_unmatched_dark_stroke(self):
        self.assertTrue(prefer_flux(0.02, self.core, self.base, self.mark, self.base))

    def test_stroke_seen_in_either_peer(self):
        self.assertFalse(prefer_flux(0.02, self.core, self.base, self.mark, self.mark))
        self.assertFalse(prefer_flux(0.02, self.core, self.mark, self.mark, self.base))

    def test_unrelated_light_stroke_or_change_of_background(self):
        bright = self.base.copy()
        ImageDraw.Draw(bright).line((20, 25, 42, 32), fill="white", width=2)
        changed = Image.new("RGB", self.base.size, (78, 78, 78))
        for flux, ideogram in [(self.base, bright), (changed, self.mark), (self.base, self.base)]:
            self.assertFalse(prefer_flux(0.02, self.core, flux, ideogram, self.base))

    def test_unstudied_sizes_and_empty_core(self):
        for share in (0, 0.009, 0.03, 0.08, 0.45):
            self.assertFalse(prefer_flux(share, self.core, self.base, self.mark, self.base))
        for size in (0, 7):
            mask = Image.new("L", self.base.size)
            mask.paste(255, (20, 25, 20 + size, 25 + size))
            self.assertFalse(prefer_flux(0.02, mask, self.base, self.mark, self.base))

    def test_mark_outside_selection(self):
        self.core.paste(0, (14, 19, 49, 39))
        self.assertFalse(prefer_flux(0.02, self.core, self.base, self.mark, self.base))


if __name__ == "__main__":
    unittest.main()
