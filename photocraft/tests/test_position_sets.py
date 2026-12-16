# SPDX-License-Identifier: Apache-2.0
"""Position sets only use unambiguous, separately grounded objects."""

import sys
import unittest
from functools import reduce
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image, ImageChops

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "photocraft"), str(ROOT / "gimp-openfill")]

from openfill_photocraft import wevisone as w  # noqa: E402
from openfill_photocraft.selection_description import ordered_selection  # noqa: E402


def tile(x, y):
    m = Image.new("L", (256, 256))
    m.paste(199, (x, y, x + 20, y + 20))
    return m


class PositionSetTests(unittest.TestCase):
    def setUp(self):
        self.picture = Image.new("RGB", (256, 256))
        self.row = [tile(12 + i * 48, 104 + i * 3) for i in range(5)]
        self.model = w.WeVisOne(".")
        self.model._client = Mock()

    def select(self, query, *responses, **kwargs):
        self.model._instances = Mock(side_effect=responses)
        point = kwargs.pop("point", None)
        with patch.object(w, "encoder", return_value="enc"):
            out = self.model.mask(None, self.picture, query, point, Mock(), lambda: False, **kwargs)
        return out, [call.args[3] for call in self.model._instances.call_args_list]

    def test_range_ends_and_centre_keep_the_qualified_set(self):
        for query, indexes, noun in (
            ("Select the leftmost and the rightmost red chairs!", [0, 4], "red chairs"),
            ("the right-most and leftmost children", [0, 4], "children"),
            ("all red chairs except the leftmost and rightmost ones", [1, 2, 3], "red chairs"),
            ("the second through fourth chairs from the right", [1, 2, 3], "chairs"),
            ("all red chairs but the 1st to the 3rd chairs from the left", [3, 4], "red chairs"),
            ("the red chair in the centre", [2], "red chairs"),
            ("the middle chair", [2], "chairs"),
            ("the red chair immediately left of center", [1], "red chairs"),
            ("the chair just to the right of the middle", [3], "chairs"),
            ("all chairs except the one directly right of center", [0, 1, 2, 4], "chairs"),
            ("the topmost and bottommost chairs", [0, 4], "chairs"),
            ("the second through third chairs from the bottom", [2, 3], "chairs"),
            ("all chairs except the 2nd through 4th from the top", [0, 4], "chairs"),
            ("the chair just below the centre", [3], "chairs"),
            ("the chair immediately above center", [1], "chairs"),
        ):
            with self.subTest(query=query):
                vertical = any(word in query for word in ("top", "bottom", "below", "above"))
                row = [m.transpose(Image.Transpose.TRANSPOSE) for m in self.row] if vertical else self.row
                output, asked = self.select(query, row[1::2] + row[::2])
                expected = reduce(ImageChops.lighter, [row[i] for i in indexes])
                self.assertEqual(output, w.clean_matte(expected))
                self.assertEqual(asked, ["all " + noun])

    def test_uncertain_count_axis_or_result_gets_the_literal_description(self):
        for query, group in (
            ("the middle chair", self.row[:4]),
            ("the chair just above center", self.row),
            ("the chair immediately right of center", self.row[:4]),
            ("the second through fifth chairs from the right", self.row[:4]),
            ("all chairs except the first through third from the left", self.row[:3]),
            ("the leftmost and rightmost chairs", [*self.row, self.row[-1]]),
            ("all chairs except the leftmost and rightmost ones", self.row[:2]),
        ):
            with self.subTest(query=query):
                result, asked = self.select(query, group, [self.row[1]])
                self.assertEqual(result, w.clean_matte(self.row[1]))
                self.assertEqual(asked, ["all chairs", query])

    def test_other_nouns_and_references_are_never_dropped(self):
        for query in (
            "all red chairs except the leftmost and rightmost blue chairs",
            "all red chairs except the chair immediately left of center near the window",
            "the leftmost and topmost lamps",
            "the second through first chairs from left",
            "the first to 1st chairs from left",
            "the chair to the left of center",
            "the chair directly left of the middle table",
            "the middle school",
            "middle school student",
            "the middle finger",
            "the man wearing a jacket in the middle",
            "the middle of the row",
        ):
            self.assertIsNone(ordered_selection(query), query)

    def test_box_and_point_stay_with_the_original_query(self):
        query = "the middle chair"
        for args in (dict(point=(0.47, 0.46)), dict(box=(0, 0, 1, 1))):
            _, asked = self.select(query, [self.row[2]], **args)
            self.assertEqual(asked, [query])


if __name__ == "__main__":
    unittest.main()
