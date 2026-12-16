# SPDX-License-Identifier: Apache-2.0
"""Ordered requests are resolved against an entire, unambiguous set of object mattes."""

import sys
import unittest
from functools import reduce
from itertools import permutations
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image, ImageChops

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "photocraft"), str(ROOT / "gimp-openfill")]

from openfill_photocraft import wevisone as w  # noqa: E402
from openfill_photocraft.selection_description import ordered_selection  # noqa: E402

from openfill.backend import GenerationCancelled  # noqa: E402


def tile(x, y, peak=213, size=24):
    mask = Image.new("L", (280, 280))
    mask.paste(peak, (x, y, x + size, y + size))
    return mask


class OrderedSelectionTests(unittest.TestCase):
    def setUp(self):
        self.row = [tile(10, 108), tile(78, 122, 135), tile(150, 101), tile(230, 128, 247)]
        self.model = w.WeVisOne(".")
        self.model._client = Mock()

    def select(self, query, *responses, point=None):
        self.model._instances = Mock(side_effect=responses)
        with patch.object(w, "encoder", return_value="enc"):
            return self.model.mask(None, Image.new("RGB", (280, 280)), query, point, Mock(), lambda: False)

    def queries(self):
        return [call.args[3] for call in self.model._instances.call_args_list]

    def test_left_right_top_bottom_keep_the_qualified_subject_and_original_alpha(self):
        for query, expected, group in (
            ("Please SELECT the 2nd red chair from the right.", [2], "red chairs"),
            ("the first and the third chairs from the left", [0, 2], "chairs"),
            ("the 4th and 2nd mice from right", [0, 2], "mice"),
            ("the middle two fish", [1, 2], "fish"),
            ("the two centre chairs", [1, 2], "chairs"),
            ("the two children on the left", [0, 1], "children"),
            ("the 3 benches on the right", [1, 2, 3], "benches"),
            ("the third wrench from the top", [2], "wrenches"),
            ("the second raspberry from the bottom", [2], "raspberries"),
            ("the second person from the top", [1], "people"),
            ("the 2 men at the bottom", [2, 3], "men"),
        ):
            with self.subTest(query=query):
                vertical = "top" in query or "bottom" in query
                row = [m.transpose(Image.Transpose.TRANSPOSE) for m in self.row] if vertical else self.row
                truth = reduce(ImageChops.lighter, (row[i] for i in expected))
                self.assertEqual(self.select(query, row[1::2] + row[::2]), w.clean_matte(truth))
                self.assertEqual(self.queries(), ["all " + group])

    def test_exclusions_preserve_the_set_and_do_not_depend_on_return_order(self):
        for query, slots in (
            ("All the red chairs except the leftmost chair", [1, 2, 3]),
            ("all red chairs but the rightmost one", [0, 1, 2]),
            ("all red chairs except the second from the right", [0, 1, 3]),
            ("all red chairs except the first and 3rd ones from the left", [1, 3]),
            ("all red chairs except the two leftmost ones", [2, 3]),
            ("all red chairs except the two middle chairs", [0, 3]),
        ):
            plan = ordered_selection(query)
            self.assertEqual(plan.noun, "red chairs")
            for arrangement in permutations(self.row):
                self.assertCountEqual(plan.choose(arrangement), [self.row[i] for i in slots], query)
        self.assertEqual(
            self.select("all red chairs except the middle one", self.row[:3]),
            w.clean_matte(ImageChops.lighter(self.row[0], self.row[2])),
        )

    def test_relative_words_qualifiers_and_ambiguous_pronouns_stay_intact(self):
        for query in (
            "the second chair from the left next to the door",
            "the second chair near the door from the left",
            "two handles of the doors on the left",
            "the second woman wearing a hat from the top",
            "the man between the two women on the right",
            "the second object from the left",
            "the first and 1st chairs from left",
            "the second from the left",
            "the first the second chair from the left",
            "all red chairs except the leftmost blue chair",
            "all chairs except the second stool from the right",
            "all chairs except the leftmost ones",
            "all chairs except the second and third one from the right",
            "all three chairs except the rightmost one",
            "the two people in green on the left",
            "the middle school student",
            "the last two birds",
            "the 20th chair from the right",
        ):
            self.assertIsNone(ordered_selection(query), query)
            self.select(query, [self.row[0]])
            self.assertEqual(self.queries(), [query], query)

    def test_missing_merged_repeated_tiny_and_ambiguous_masks_get_the_exact_description(self):
        first, second, third, last = self.row
        query = "the third chair from the left"
        for listed in (
            [],
            [first, last],
            [first, first, last],
            [first, second, tile(70, 3)],
            [first, second, tile(230, 100, 31)],
            [first, second, tile(230, 100, size=2)],
            [ImageChops.lighter(first, second), third, last],
            self.row * 7,
        ):
            self.assertEqual(self.select(query, listed, [third]), w.clean_matte(third))
            self.assertEqual(self.queries(), ["all chairs", query])
        middle = "the middle two chairs"
        grid = [tile(15, 15), tile(15, 120), tile(120, 15), tile(120, 120)]
        conflicting = [tile(15, 15), tile(78, 78), tile(150, 225), tile(225, 150)]
        for listed in (self.row[:3], grid, conflicting):
            self.assertEqual(self.select(middle, listed, [first]), w.clean_matte(first))
            self.assertEqual(self.queries(), ["all chairs", middle])

    def test_exact_fallback_does_not_evict_the_list_for_the_next_request(self):
        client = self.model._client.return_value
        client.base_url = "mock"
        client.wait_for.return_value = {}
        first = "the second chair from the left"
        second = "the third chair from the left"
        picture = Image.new("RGB", (280, 280))
        issued = []

        def previews(*args):
            query = client.queue_prompt.call_args.args[0]["3"]["inputs"]["query"]
            issued.append(query)
            return {"all chairs": [self.row[0]], first: [self.row[1]], second: [self.row[2]]}[query]

        with patch.object(w, "encoder", return_value="enc"), patch.object(w, "_preview_masks", side_effect=previews):
            for query, target in ((first, self.row[1]), (second, self.row[2]), (first, self.row[1])):
                result = self.model.mask(None, picture, query, None, Mock(), lambda: False)
                self.assertEqual(result, w.clean_matte(target))
        self.assertEqual(issued, ["all chairs", first, second])

    def test_explicit_sets_skip_parts_search_preserve_clicks_and_respect_cancel(self):
        query = "all chairs except the leftmost one"
        self.model._courtesy_client = Mock()
        subject = self.row[0]
        self.assertIs(self.model.whole(None, None, subject, query, lambda: False), subject)
        self.model._courtesy_client.assert_not_called()
        self.assertEqual(self.select(query, self.row, point=(0.075, 0.435)), w.clean_matte(subject))
        self.assertEqual(self.queries(), [query])
        with self.assertRaises(GenerationCancelled):
            self.select(query, GenerationCancelled("stop"))
        self.assertEqual(self.queries(), ["all chairs"])


if __name__ == "__main__":
    unittest.main()
