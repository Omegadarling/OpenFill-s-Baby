# SPDX-License-Identifier: Apache-2.0
"""A repair should preserve the wall and ground where a broad object hides the join."""

import sys
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT.parent / "gimp-openfill")]

from openfill_photocraft.surface_boundary import restores_boundary  # noqa: E402


class BoundaryTests(unittest.TestCase):
    def setUp(self):
        self.selection = Image.new("L", (160, 128))
        ImageDraw.Draw(self.selection).rectangle((5, 10, 154, 116), fill=255)
        self.wall = Image.new("RGB", self.selection.size, "#a74230")
        self.good = self.wall.copy()
        ImageDraw.Draw(self.good).rectangle((0, 76, 159, 127), fill="#beb2a0")
        self.scene = self.good.copy()
        self.scene.paste(Image.new("RGB", self.scene.size, "blue"), mask=self.selection)

    def test_two_repairs_erase_the_floor(self):
        self.assertTrue(restores_boundary(self.scene, self.selection, [self.wall, self.wall, self.good]))

    def test_abstain_on_disagreement(self):
        for left, right in [(self.good, self.wall), (self.wall, self.good)]:
            self.assertFalse(restores_boundary(self.scene, self.selection, [left, right, self.good]))

    def test_exposed_reference_and_contrast_required(self):
        full = Image.new("L", self.selection.size, 255)
        for scene, mask in [(self.wall, self.selection), (self.scene, full)]:
            self.assertFalse(restores_boundary(scene, mask, [self.wall, self.wall, self.good]))

    def test_distinct_but_unrelated_color_is_not_evidence(self):
        wrong = self.good.copy()
        ImageDraw.Draw(wrong).rectangle((0, 76, 159, 127), fill="#003399")
        self.assertFalse(restores_boundary(self.scene, self.selection, [self.wall, self.wall, wrong]))
