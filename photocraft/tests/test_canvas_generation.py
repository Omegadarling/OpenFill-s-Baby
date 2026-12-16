# SPDX-License-Identifier: Apache-2.0
"""Canvas destinations and the boundary between the native UI and HTTP JSON."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT.parent / "gimp-openfill")]
from openfill_photocraft.canvas_work import CanvasRequest  # noqa: E402
from openfill_photocraft.service import JobState, Service  # noqa: E402


class GenerationTargets(unittest.TestCase):
    def setUp(self):
        svc = self.svc = Service.__new__(Service)
        svc.state = JobState()
        svc._warm = svc.image = None
        svc.app = svc._job_app = Mock()
        svc.client = svc.bridge = Mock()
        self.doc = SimpleNamespace(index=1, name="example", layers=[Image.new("RGB", (24, 24))])
        svc.bridge.active_image.return_value = self.doc
        svc.bridge.history.return_value = ["Open"]
        svc.layers = []
        svc._revision_now = Mock(return_value=5)
        svc._same_document = Mock(return_value=True)
        svc._one_step = Mock()

    def generate(self, request):
        self.svc._job("generate", {
            "prompt": "A green hill", "seed": 20, "model": "test", "width": 1024,
            "height": 1024, "variations": 1, "_canvas_request": request,
        })

    def test_explicit_new_image_ignores_open_document(self):
        svc = self.svc
        svc.app.text_to_image.side_effect = lambda *_: svc.bridge.on_canvas_image([Image.new("RGB", (32, 24))])
        self.generate(CanvasRequest(new_image=True, document="previous"))
        self.assertEqual(svc.state.state, "done", svc.state.message)
        svc.bridge.active_image.assert_not_called()
        svc.bridge.finish.assert_not_called()
        self.assertIsNone(svc.app.text_to_image.call_args.args[0])
        self.assertIsNone(svc.bridge.on_canvas_image)
        self.assertEqual(svc._canvas_recents[0].prompt, "A green hill")

    def test_keep_layer_target_and_thumbnail(self):
        with patch("openfill_photocraft.selection.active") as check:
            self.generate(CanvasRequest(document="previous"))
            check.assert_called_once_with(self.svc.client, "previous")
        self.assertEqual(self.svc.state.state, "done", self.svc.state.message)
        self.svc.bridge.finish.assert_called_once_with(self.doc)
        self.assertIs(self.svc.app.text_to_image.call_args.args[0], self.doc)
        self.assertEqual(len(self.svc._canvas_recents), 1)

    def test_reject_changed_layer_target_before_dispatch(self):
        with patch("openfill_photocraft.selection.active", side_effect=ValueError("The document changed")):
            self.generate(CanvasRequest(document="previous"))
        self.assertEqual(self.svc.state.state, "error")
        self.svc.app.text_to_image.assert_not_called()
        self.svc.bridge.finish.assert_not_called()

    def test_json_body_cannot_override_destination(self):
        self.generate({"new_image": True})
        self.assertEqual(self.svc.state.state, "done", self.svc.state.message)
        self.assertIs(self.svc.app.text_to_image.call_args.args[0], self.doc)
