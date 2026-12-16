# SPDX-License-Identifier: Apache-2.0
"""A counted selection is the requested set of distinct instances, preserving their alpha."""

import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image, ImageChops

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "photocraft"), str(ROOT / "gimp-openfill")]

from openfill_photocraft import wevisone as w  # noqa: E402
from openfill_photocraft.selection_description import counted_masks, counted_position  # noqa: E402

from openfill.backend import GenerationCancelled  # noqa: E402


def square(x, y, width=48, alpha=235):
    im = Image.new("L", (400, 400))
    im.paste(alpha, (x, y, x + width, y + width))
    return im


class CountedSelection(unittest.TestCase):
    def setUp(self):
        self.model = w.WeVisOne(".")
        self.model._client = Mock()
        self.a, self.b, self.c = square(15, 258), square(138, 63), square(236, 157, 72)
        self.instances = [self.b, self.c, self.a]

    def select(self, query, point=None):
        with patch.object(w, "encoder", return_value="enc"):
            return self.model.mask(None, Image.new("RGB", (400, 400)), query, point, Mock(), lambda: False)

    def test_only_unambiguous_short_descriptions(self):
        self.assertEqual(counted_position("Please select the 2 left-most red chairs."), (2, "left", "red chairs"))
        self.assertEqual(counted_position("the three bottommost geese"), (3, "bottom", "geese"))
        for q in (
            "the three people on the left",
            "the leftmost chairs",
            "both mugs",
            "all four mice",
            "two rightmost birds in the trees",
            "topmost two blue mugs",
            "the three topmost red and blue pots",
            "four bottommost of the people",
            "the two leftmost glass",
            "the two rightmost men with hats",
        ):
            with self.subTest(q=q):
                self.assertIsNone(counted_position(q))

    def test_order_is_geometric_and_the_original_soft_masks_are_kept(self):
        for direction, expected in (
            ("left", [self.a, self.b]),
            ("right", [self.c, self.b]),
            ("top", [self.b, self.c]),
            ("bottom", [self.a, self.c]),
        ):
            self.assertEqual(counted_masks(self.instances, 2, direction), expected)
        self.assertEqual(counted_masks(self.instances, 3, "left"), [self.a, self.b, self.c])

    def test_never_guess_when_an_instance_is_doubtful(self):
        for guesses in (
            [self.a],
            [self.a, self.a, self.b],
            [self.a, self.b, square(16, 100)],
            [self.a, self.b, square(365, 21, 1)],
            [self.b, self.c, square(15, 16, 10)],
            [self.a, self.b, square(238, 28, 48, 42)],
        ):
            with self.subTest(guesses=guesses):
                self.assertIsNone(counted_masks(guesses, 2, "left"))

    def test_one_pass_for_a_clear_row_and_original_description_on_ambiguity(self):
        q = "the two rightmost red chairs"
        self.model._instances = Mock(return_value=self.instances)
        self.assertEqual(self.select(q), w.clean_matte(ImageChops.lighter(self.b, self.c)))
        self.assertEqual([c.args[3] for c in self.model._instances.call_args_list], ["all red chairs"])
        self.model._instances = Mock(side_effect=[[self.a], [self.c]])
        self.assertEqual(self.select(q), w.clean_matte(self.c))
        self.assertEqual([c.args[3] for c in self.model._instances.call_args_list], ["all red chairs", q])

    def test_two_chairs_in_one_matte_are_not_counted_as_a_single_chair(self):
        q = "the two leftmost red chairs"
        pair = ImageChops.lighter(square(15, 20), square(110, 21))
        merged = [pair, square(205, 22), square(300, 19)]
        self.assertIsNone(counted_masks(merged, 2, "left"))
        vertical = [m.transpose(Image.Transpose.TRANSPOSE) for m in merged]
        self.assertIsNone(counted_masks(vertical, 2, "top"))
        self.model._instances = Mock(side_effect=[merged, [pair]])
        self.assertEqual(self.select(q), w.clean_matte(pair))
        self.assertEqual([c.args[3] for c in self.model._instances.call_args_list], ["all red chairs", q])

    def test_point_bypasses_the_count_and_cancel_aborts_the_probe(self):
        q = "two rightmost red chairs"
        self.model._instances = Mock(return_value=self.instances)
        self.assertEqual(self.select(q, (0.09, 0.70)), w.clean_matte(self.a))
        self.assertEqual(self.model._instances.call_args.args[3], q)
        self.model._instances = Mock(side_effect=GenerationCancelled("stop"))
        with self.assertRaises(GenerationCancelled):
            self.select(q)
        self.model._instances.assert_called_once()

    def test_quoted_wording_has_no_cables_or_attached_parts_but_signs_and_mixed_queries_can(self):
        self.model._courtesy_client = Mock(side_effect=RuntimeError("unavailable"))
        for query in ('the word "OPEN"', "Please select the words “Grand Opening”.", "text 'A-5'", "the letter ‘T’"):
            self.assertIs(self.model.whole(None, None, self.a, query, lambda: False), self.a)
        self.model._courtesy_client.assert_not_called()
        for query in ('the sign reading "OPEN"', 'the word "OPEN" and its border', 'the text "OPEN'):
            self.model.whole(Mock(), None, self.a, query, lambda: False)
        self.assertEqual(self.model._courtesy_client.call_count, 3)

    def test_parts_cannot_expand_a_deliberate_count_or_pull_a_garment_onto_its_wearer(self):
        self.model._courtesy_client = Mock(side_effect=RuntimeError("unavailable"))
        for query in ("the two leftmost red chairs", "the man's t-shirt", "green dress", "a red scarf"):
            self.assertIs(self.model.whole(None, None, self.a, query, lambda: False), self.a)
            self.assertFalse(self.model.parts_missed)
        self.model._courtesy_client.assert_not_called()
        for query in (
            "the woman in a green dress",
            "person wearing a hat",
            "boots and scarf",
            "the orange logo on the t-shirt",
            "hat with a veil",
            "jacket and gloves",
            "",
        ):
            self.model.whole(Mock(), None, self.a, query, lambda: False)
        self.assertEqual(self.model._courtesy_client.call_count, 7)
