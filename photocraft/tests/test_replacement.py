# SPDX-License-Identifier: Apache-2.0
"""Automatic should remove the subject without introducing a replacement."""

import sys
import unittest
from itertools import permutations
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT.parent / "gimp-openfill")]
try:
    from openfill_photocraft import removal_plan, replacement
    from openfill_photocraft.removal_check import RemovalChecks
    from openfill_photocraft.service import JobState, Service

    from openfill.geometry import Rect
finally:
    del sys.path[:3]


class ReplacementTests(unittest.TestCase):
    def setUp(self):
        self.wall = Image.new("RGB", (160, 144), (180, 194, 210))
        self.mask = Image.new("L", self.wall.size)
        self.mask.paste(255, (26, 24, 134, 120))
        self.source = self.wall.copy()
        self.source.paste((205, 44, 3), (29, 28, 130, 117))
        self.clean = self.wall.copy()
        self.clean.paste((181, 192, 207), self.mask.getbbox())
        self.bad = self.wall.copy()
        ImageDraw.Draw(self.bad).ellipse((49, 48, 116, 95), fill=(109, 67, 28))

    def check(self, *pics):
        return replacement.rejected(self.source, self.mask, list(pics))

    def test_isolated_object_regardless_of_rank(self):
        for pics in permutations([self.wall, self.bad, self.clean]):
            self.assertEqual(self.check(*pics), {pics.index(self.bad)})

    def test_no_consensus_from_one_method_or_a_duplicate(self):
        self.assertFalse(self.check(self.wall, self.bad))
        self.assertFalse(self.check(self.wall, self.bad, self.wall.copy()))
        checks = RemovalChecks(self.source, self.mask)
        self.assertFalse(checks.replacements([self.layer(p) for p in (self.wall, self.clean, self.bad)],
                                             ["flux", "flux", "rorem"]))

    def test_two_retained_objects_cannot_outvote_a_repair(self):
        old = self.source.copy()
        old.paste((210, 40, 5), (30, 30, 129, 116))
        self.assertFalse(self.check(self.source, old, self.wall))

    def test_ignores_outside_changes_and_a_uniform_shift(self):
        other = self.wall.copy()
        other.paste("black", (0, 0, 160, 20))
        self.assertFalse(self.check(self.clean, other, self.wall))
        other.paste((115, 120, 130), self.mask.getbbox())
        self.assertFalse(self.check(self.clean, other, self.wall))

    def test_ignores_fine_texture_and_small_marks(self):
        other = self.wall.copy()
        for x in range(40, 120, 12):
            ImageDraw.Draw(other).line((x, 25, x, 118), fill=(146, 131, 90))
        other.paste("red", (58, 30, 60, 34))
        self.assertFalse(self.check(self.clean, other, self.wall))

    def layer(self, picture):
        return SimpleNamespace(origin=Rect(0, 0, *picture.size), rgba=picture.convert("RGBA").tobytes(),
                               mask_kind="pixels", mask=self.mask.tobytes(), visible=True)

    def run_automatic(self, count):
        svc = Service.__new__(Service)
        svc.bridge = SimpleNamespace(_snapshot=lambda image: (self.source, self.mask))
        svc.state = JobState(state="running")
        svc._notice = svc.state.notices.append
        svc._check_document = lambda: None
        image = SimpleNamespace(layers=[], pending=[])
        app = SimpleNamespace(installed_models=lambda mode: [])
        layers = [self.layer(pic) for pic in (self.bad, self.clean, self.wall)]
        methods = ["one", "two", "three"]

        def stage(image, app, method, seed, variations, **kwargs):
            if method not in methods:
                return []
            layer = layers[methods.index(method)]
            image.layers.append(layer)
            return [layer]

        svc._remove_with = stage
        with (patch.object(removal_plan, "rated", return_value=True),
              patch.object(removal_plan, "size_notice", return_value=""),
              patch.object(removal_plan, "results", return_value=3),
              patch.object(removal_plan, "steps", return_value=[(m, 1) for m in methods]),
              patch("openfill_photocraft.backdrop.stage", return_value=[])):
            result = svc._remove_auto(image, app, 5, count)
        self.assertEqual(image.pending, result)
        self.assertEqual(len(image.layers), len(result))
        self.assertEqual([x.visible for x in result], [True] + [False] * (len(result) - 1))
        self.assertTrue(svc.state.notices)
        return [layers.index(x) for x in result]

    def test_skips_an_extra_without_leaking_a_hidden_layer(self):
        self.assertEqual(self.run_automatic(1), [1, 2])

    def test_explicit_count_keeps_suspect_last(self):
        self.assertEqual(self.run_automatic(3), [1, 2, 0])
