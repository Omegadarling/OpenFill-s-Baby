# SPDX-License-Identifier: Apache-2.0
"""A finished image in the live preview never publishes a layer to the editor."""

import io
import struct
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "photocraft"), str(ROOT / "gimp-openfill")]

from openfill_photocraft.bridge import PCLayer  # noqa: E402
from openfill_photocraft.service import JobState, Service, WebRunner  # noqa: E402
from openfill_photocraft.staged_preview import LIMIT, offer  # noqa: E402

from openfill.backend import GenerationCancelled  # noqa: E402
from openfill.geometry import Rect  # noqa: E402


class StagedPreviewTests(unittest.TestCase):
    def setUp(self):
        self.state = JobState(state="running")
        self.source = Image.new("RGBA", (130, 90), "blue")
        self.selection = Image.new("L", self.source.size)
        self.selection.paste(255, (40, 40, 75, 70))
        self.layer = PCLayer(
            None,
            "First",
            Rect(20, 20, 80, 60),
            Image.new("RGBA", (80, 60), "red").tobytes(),
            mask_kind="selection",
            selection=self.selection.tobytes(),
        )

    def preview(self):
        offer(self.state, self.source, self.selection, self.layer)

    def test_first_valid_candidate_stays_visible_until_results_are_ready(self):
        state = self.state
        app = SimpleNamespace(job_state=state)
        run = WebRunner(app, "Edit", "test")
        payload = struct.pack(">II", 1, 2) + b"draft"
        run._preview(payload)
        self.assertEqual(state.preview, b"draft")
        self.preview()
        self.assertIsNotNone(state.candidate_at)
        before = state.preview
        self.layer.rgba = Image.new("RGBA", (80, 60), "yellow").tobytes()
        self.preview()
        run._preview(payload)
        Service._region(SimpleNamespace(state=state), (0, 0, 8, 8))
        self.assertEqual((state.preview, state.preview_seq, state.preview_rect), (before, 2, (20, 20, 80, 60)))
        self.assertEqual(state.variations, [])
        self.assertFalse(state.committing)
        self.assertIsNone(self.layer.id)
        self.assertEqual(self.source.getpixel((50, 50)), (0, 0, 255, 255))

    def test_uses_staged_mask_in_canvas_coordinates(self):
        self.selection.paste(0, (0, 0, *self.selection.size))
        self.preview()
        with Image.open(io.BytesIO(self.state.preview)) as image:
            self.assertEqual(image.size, (80, 60))
            self.assertEqual(image.getpixel((0, 0)), (0, 0, 255))
            self.assertEqual(image.getpixel((30, 30)), (255, 0, 0))
        self.assertEqual(self.state.preview_mime, "image/png")

    def test_pixel_mask_is_in_layer_coordinates_and_applied_once(self):
        self.layer.mask_kind = "pixels"
        self.layer.mask = bytes([128] * 4800)
        self.preview()
        with Image.open(io.BytesIO(self.state.preview)) as image:
            self.assertEqual(image.getpixel((0, 0)), (128, 0, 127))

    def test_cancelled_finished_or_unreadable_results_do_not_overwrite_a_live_preview(self):
        self.state.cancel_requested = True
        self.preview()
        self.state.cancel_requested = False
        self.state.state = "done"
        self.preview()
        self.state.state = "running"
        self.layer.rgba = b"short"
        self.preview()
        self.assertEqual((self.state.preview_seq, self.state.candidate_at), (0, None))

    def test_source_transparency_is_composited_before_the_result_without_exposing_hidden_rgb(self):
        self.source.putpixel((20, 20), (238, 0, 221, 0))
        self.source.putpixel((21, 20), (17, 88, 175, 0))
        self.source.putpixel((22, 20), (255, 0, 0, 128))
        self.source.putpixel((44, 44), (199, 11, 14, 0))
        self.preview()
        with Image.open(io.BytesIO(self.state.preview)) as image:
            self.assertEqual(image.getpixel((0, 0)), (128, 128, 128))
            self.assertEqual(image.getpixel((1, 0)), (128, 128, 128))
            self.assertEqual(image.getpixel((2, 0)), (192, 64, 64))
            self.assertEqual(image.getpixel((24, 24)), (255, 0, 0))
        self.assertEqual(self.source.getpixel((20, 20)), (238, 0, 221, 0))

    def test_cancel_releases_the_pinned_candidate_and_rejects_late_frames(self):
        svc = Service.__new__(Service)
        svc.state = self.state
        svc.app = SimpleNamespace(job_state=self.state, settings=SimpleNamespace(remote_fibo=True))
        runner = WebRunner(svc.app, "Edit", "test")
        self.preview()
        self.assertTrue(self.state.preview)
        before = self.state.preview_seq
        svc.cancel()
        self.assertTrue(self.state.cancel_requested)
        self.assertGreater(self.state.preview_seq, before)
        cleared = self.state.preview_seq
        self.preview()
        runner._preview(struct.pack(">II", 1, 2) + b"late")
        svc._region((0, 0, 2, 2))
        self.assertEqual(self.state.preview_seq, cleared)
        self.assertEqual((self.state.preview, self.state.preview_mime), (b"", ""))
        self.assertIsNone(self.state.candidate_at)
        self.assertIsNone(self.state.preview_rect)

    def test_failure_or_backend_cancellation_releases_the_frame_before_another_job(self):
        for reason, result in ((RuntimeError("failed"), "error"), (GenerationCancelled("stop"), "cancelled")):
            with self.subTest(result=result):
                svc = Service.__new__(Service)
                svc.state = self.state = JobState(state="running")
                svc.app = SimpleNamespace(job_state=self.state, log=Mock())
                svc._warm = None
                runner = WebRunner(svc.app, "Edit", "test")
                svc.bridge = Mock()

                def fail(reason=reason):
                    self.preview()
                    self.assertTrue(self.state.preview)
                    raise reason

                svc.bridge.active_image.side_effect = fail
                svc._job("fill", {})
                self.assertEqual(self.state.state, result)
                self.assertFalse(self.state.cancel_requested)
                self.assertGreater(self.state.preview_seq, 1)
                runner._preview(struct.pack(">II", 1, 2) + b"late")
                svc._region((0, 0, 2, 2))
                self.assertEqual((self.state.preview, self.state.preview_mime), (b"", ""))
                self.assertIsNone(self.state.candidate_at)
                self.assertIsNone(self.state.preview_rect)
                svc.bridge.finish.assert_not_called()

    def test_strips_retain_the_sampling_grid_for_offset_masks_and_pixels(self):
        from openfill_photocraft.staged_preview import _strip_preview
        from PIL import ImageChops

        box = (16, 7, 2241, 1639)
        ramp = Image.linear_gradient("L").resize((2300, 1680))
        for row in range(5, 1680, 17):
            ramp.paste(255, (0, row, 2300, row + 2))
        for plane in (ramp, Image.merge("RGBA", (ramp, ramp, ramp, ramp))):
            expected = plane.crop(box).resize((640, 469), Image.Resampling.BILINEAR)
            actual = _strip_preview(plane, box, expected.size)
            difference = ImageChops.difference(actual, expected)
            for channel in difference.split():
                self.assertLessEqual(channel.getextrema()[1], 1)

    def test_4k_transparent_preview_with_a_selection_hides_invisible_color(self):
        size = (4096, 3018)
        source = Image.new("RGBA", size, (255, 0, 255, 0))
        chosen = Image.new("L", size)
        chosen.paste(255, (2048, 0, 4096, 3018))
        layer = PCLayer(None, "4K", Rect(0, 0, *size), bytes((0, 255, 0, 255)) * (4096 * 3018), mask_kind="selection")
        offer(self.state, source, chosen, layer)
        with Image.open(io.BytesIO(self.state.preview)) as image:
            self.assertEqual(image.size, (640, 472))
            self.assertEqual(image.getpixel((100, 100)), (128, 128, 128))
            self.assertEqual(image.getpixel((500, 100)), (0, 255, 0))

    def test_large_layer_is_reduced_before_preview_encoding(self):
        large = Image.new("RGBA", (1920, 1080), "red")
        offer(self.state, large, None, PCLayer(None, "Wide", Rect(0, 0, *large.size), large.tobytes()))
        with Image.open(io.BytesIO(self.state.preview)) as image:
            self.assertEqual(image.size, (LIMIT, LIMIT * 9 // 16))
