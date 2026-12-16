# SPDX-License-Identifier: Apache-2.0
"""Only correct intrusions that disagree with the picture inside a real opening."""

import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image, ImageChops

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "photocraft"), str(ROOT / "gimp-openfill")]

from openfill_photocraft import wevisone  # noqa: E402


def tile(shade="navy"):
    image = Image.new("RGB", (360, 160), "#eee7e0")
    clean = Image.new("L", image.size)
    clean.paste(255, (30, 24, 138, 130))
    clean.paste(0, (50, 44, 118, 110))
    image.paste(shade, mask=clean)
    predicted = clean.copy()
    predicted.paste(255, (49, 70, 119, 80))
    return image, clean, predicted


class OpeningTests(unittest.TestCase):
    @staticmethod
    def handles(gap="#eee7e0", shade="navy", outside="#eee7e0"):
        frame, matte, _ = tile(shade)
        matte.paste(255, (10, 115, 151, 146))
        frame.paste(shade, mask=matte)
        frame.paste(outside, (0, 0, 30, 115))
        # A second narrow opening between two straps. The model filled it in.
        for row in range(24):
            frame.paste(gap, (38, 54 + row, 39 + row // 5, 55 + row))
        return frame, matte

    def test_tapered_slot_uses_nearby_background_and_preserves_thin_material(self):
        frame, predicted = self.handles()
        frame.paste("navy", (38, 60, 43, 61))  # a real crossing thread
        for transpose in (False, True):
            with self.subTest(transpose=transpose):
                def transform(im, transpose=transpose):
                    return im.transpose(Image.Transpose.TRANSPOSE) if transpose else im

                out = wevisone._clear_openings(transform(frame), transform(predicted))
                result = transform(out)
                self.assertLess(result.getpixel((40, 75)), 64)
                self.assertEqual(result.getpixel((39, 60)), 255)
                self.assertEqual(result.getpixel((37, 75)), 255)
                self.assertEqual(result.getpixel((43, 75)), 255)
                self.assertEqual(predicted.getpixel((40, 75)), 255)

    def test_tapered_slot_needs_contrast_and_matching_exterior(self):
        corner, matte = self.handles(outside="teal")
        corner.paste("#eee7e0", (18, 52, 23, 57))  # a small coincidental match
        for frame, predicted in [
            (corner, matte),
            self.handles(gap="yellow"),
            self.handles(outside="teal"),
            self.handles(shade="#d4dadb"),
        ]:
            self.assertEqual(wevisone._clear_openings(frame, predicted), predicted)

    def test_background_coloured_stripe_and_edge_are_not_carved_out(self):
        frame, predicted = self.handles(gap="navy")
        frame.paste("#eee7e0", (38, 54, 42, 78))
        self.assertEqual(wevisone._clear_openings(frame, predicted), predicted)
        frame, predicted = self.handles()
        frame.paste("#eee7e0", (30, 70, 39, 75))
        self.assertEqual(wevisone._clear_openings(frame, predicted), predicted)

    def test_removes_false_bridge_but_keeps_real_crossbar(self):
        frame, clean, predicted = tile()
        self.assertEqual(wevisone._clear_openings(frame, predicted), clean)
        frame.paste("navy", (49, 70, 119, 80))
        self.assertEqual(wevisone._clear_openings(frame, predicted), predicted)

    def test_ambiguous_evidence_leaves_the_matte_intact(self):
        frame, clean, predicted = tile("#d4dadb")
        self.assertEqual(wevisone._clear_openings(frame, predicted), predicted)
        frame, clean, predicted = tile()
        filled = clean.copy()
        filled.paste(255, (50, 44, 118, 110))
        self.assertEqual(wevisone._clear_openings(frame, filled), filled)
        self.assertEqual(wevisone._clear_openings(frame, clean), clean)
        self.assertEqual(wevisone._clear_openings(frame.crop((0, 0, 160, 100)), predicted), predicted)

    def test_soft_edges_outside_the_opening_are_unchanged(self):
        frame, clean, predicted = tile()
        for mask in (clean, predicted):
            mask.paste(133, (29, 24, 30, 130))
        self.assertEqual(wevisone._clear_openings(frame, predicted), clean)

    def test_only_ordered_group_resolution_uses_the_correction(self):
        frame, clean, predicted = tile()
        original = predicted.copy()
        second = ImageChops.offset(predicted, 180, 0)
        model = wevisone.WeVisOne(".")
        model._client = Mock()
        model._instances = Mock(return_value=[predicted, second])

        def query(description, point=None):
            return model.mask(None, frame, description, point, Mock(), lambda: False)

        with patch.object(wevisone, "encoder", return_value="enc"):
            self.assertEqual(query("the first frame from the left"), clean)
            self.assertEqual(query("the second frame from the left"), second)
            self.assertEqual(query("frames", (0.12, 0.5)), predicted)
            self.assertEqual(query("all frames"), ImageChops.lighter(predicted, second))
        self.assertEqual(predicted, original)
        self.assertEqual(model._instances.call_count, 4)
