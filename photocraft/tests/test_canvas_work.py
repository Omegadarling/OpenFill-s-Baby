# SPDX-License-Identifier: Apache-2.0
"""Offline integration of the remote canvas request, planner, masks and commit guard."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT.parent / "gimp-openfill")]
from openfill_photocraft import canvas_work  # noqa: E402
from openfill_photocraft.bridge import PCImage, PCLayer, PhotoCraftBridge  # noqa: E402
from openfill_photocraft.edit_plan import AUTO_EDIT  # noqa: E402
from openfill_photocraft.selection import key_for  # noqa: E402
from openfill_photocraft.service import JobState, Service  # noqa: E402

from openfill.app import App  # noqa: E402
from openfill.geometry import Rect  # noqa: E402
from openfill.remote_models import TURBO_ID  # noqa: E402


class _Engine:
    """Record the actual crop and paint a constant opaque color without a model."""

    choosing = App.choosing
    option = App.option

    def __init__(self):
        self.log, self.job_options = Mock(), {}
        self.settings = SimpleNamespace(remote_fibo=True, hidden_models=[])
        self.seen = []
        self.after_fill = Mock()

    def installed_models(self, _operation):
        return [SimpleNamespace(id=TURBO_ID, name="FIBO Turbo")]

    def generative_fill(self, image, prompt, negative, variations, strength, seed, how, remove=False):
        visible, selection = image.bridge._snapshot(image)
        self.seen.append((visible, selection, prompt, seed, how))
        rect = Rect(*self.job_options["context_rect"])
        pixels = Image.new("RGBA", (rect.width, rect.height), "#bee3ec").tobytes()
        layer = PCLayer(None, "Part", rect, pixels)
        image.pending = [layer]
        image.layers.append(layer)
        self.after_fill()
        return [layer]


class ExpansionTests(unittest.TestCase):
    def setUp(self):
        # Keep the real bridge's snapshot cache, widening, compositing and resize.
        # Only the document session, history and final layer transfer are doubles.
        svc = self.svc = Service.__new__(Service)
        svc.app = self.engine = _Engine()
        svc.state = JobState(state="running")
        svc.layers, svc._warm = [], None
        bridge = self.bridge = PhotoCraftBridge.__new__(PhotoCraftBridge)
        svc.client = bridge.client = Mock()
        svc.bridge = bridge
        self.doc = {"name": "Bay.png", "width": 320, "height": 240, "revision": 9, "hasSelection": True,
                    "selectionBounds": [45, 60, 30, 20]}
        svc.client.call.return_value = {"document": self.doc, "session": {"active": 0}}
        image = self.image = PCImage(bridge, "Bay.png", 0)
        image.rgb_profile = b"profile"
        visible = Image.new("RGBA", (320, 240), "#734809")
        old = Image.new("L", visible.size)
        old.paste(255, (45, 60, 75, 80))
        image._snapshot = (9, visible, old)
        bridge._revision = Mock(side_effect=lambda i: self.doc["revision"])
        bridge.active_image = Mock(return_value=image)
        bridge.activate = Mock()
        bridge.track = Mock()
        bridge.history = Mock(return_value=["Open"])
        bridge.discard = Mock()
        bridge.collapse = Mock()
        bridge.finish = Mock(side_effect=self.finish)
        self.request = canvas_work.CanvasRequest(margins=(0, 0, 64, 0), document=key_for(0, self.doc))
        self.params = {"_canvas_request": self.request, "prompt": "more beach", "model": AUTO_EDIT,
                       "seed": 37, "variations": 1}

    def finish(self, image):
        self.assertTrue(self.svc.state.committing)
        self.assertTrue(image.pending)
        self.assertIs(image, self.image)
        self.bridge.history.return_value = ["Open", "Canvas", "Layers"]
        self.doc["revision"] += 2

    def unchanged(self):
        self.svc.client.run.assert_not_called()
        self.bridge.finish.assert_not_called()
        self.assertEqual(self.image.shift, (0, 0))
        self.assertEqual(self.image.pending, [])

    def test_in_memory_draft_preserves_pixels_profile_and_selection(self):
        draft = canvas_work.render(self.svc, self.image, self.engine, self.params, 37, 1, AUTO_EDIT, self.request)
        self.unchanged()
        self.assertEqual((draft.get_width(), draft.get_height()), (384, 240))
        self.assertEqual(draft.rgb_profile, self.image.rgb_profile)
        self.assertEqual(len(draft.pending), 1)
        # Asking the bridge for another snapshot would commit the staged result.
        _, canvas, selected = draft._snapshot
        self.assertEqual(selected.getbbox(), (320, 0, 384, 240))
        self.assertEqual(canvas.crop((0, 0, 320, 240)).tobytes(), self.image._snapshot[1].tobytes())
        self.assertEqual(self.image._snapshot[2].getbbox(), (45, 60, 75, 80))
        visible, _, prompt, seed, model = self.engine.seen[0]
        self.assertEqual(visible.size, (384, 240))
        self.assertIn("more beach", prompt)
        self.assertEqual((seed, model), (37, TURBO_ID))

    def test_all_edges_and_variants_use_one_resize_then_one_transfer(self):
        self.request.margins = (24, 8, 40, 16)
        self.params["variations"] = 2
        self.svc._job("fill", self.params)
        self.assertEqual(self.svc.state.state, "done", self.svc.app.log.warning.call_args)
        self.svc.client.run.assert_called_once_with("image.crop", x=-24, y=-8, width=384, height=264)
        self.bridge.finish.assert_called_once_with(self.image)
        self.bridge.collapse.assert_called_once()
        self.assertEqual(len(self.svc.layers), 2)
        self.assertEqual([layer.visible for layer in self.svc.layers], [True, False])
        self.assertEqual(self.image.shift, (24, 8))
        self.assertEqual({row[3] for row in self.engine.seen}, {37, 38})
        for layer in self.svc.layers:
            mask = self.bridge._mask_image(self.image, layer, (384, 264))
            for corner in ((0, 0), (383, 0), (383, 263), (0, 263)):
                self.assertEqual(mask.getpixel(corner), 255)
            self.assertEqual(mask.getpixel((160, 120)), 0)

    def test_reject_invalid_margins_and_untrusted_flags(self):
        self.assertIsNone(canvas_work.get_request({"_canvas_request": {"margins": [8, 8, 8, 8]}}))
        for n in (0, True, 7, -8, 4097, 12.5):
            self.request.margins = (n, 0, 0, 0)
            with self.assertRaises(ValueError):
                canvas_work.render(self.svc, self.image, self.engine, self.params, 37, 1, AUTO_EDIT, self.request)
        self.unchanged()
        self.assertFalse(self.engine.seen)

    def test_cancel_before_commit_leaves_size_alone(self):
        self.engine.after_fill.side_effect = lambda: setattr(self.svc.state, "cancel_requested", True)
        self.svc._job("fill", self.params)
        self.assertEqual(self.svc.state.state, "cancelled", self.svc.state.message)
        self.unchanged()

    def test_stale_tab_before_read(self):
        self.request.document = "gone"
        self.svc._job("fill", self.params)
        self.assertFalse(self.engine.seen)
        self.assertEqual(self.svc.state.state, "error")
        self.unchanged()

    def test_revision_change_during_render(self):
        self.engine.after_fill.side_effect = lambda: self.doc.update(revision=10)
        self.svc._job("fill", self.params)
        self.assertTrue(self.engine.seen)
        self.assertEqual(self.svc.state.state, "error")
        self.unchanged()

    def test_model_failure_before_resize(self):
        self.engine.after_fill.side_effect = RuntimeError("Synthetic engine failure")
        self.svc._job("fill", self.params)
        self.assertTrue(self.engine.seen)
        self.assertEqual(self.svc.state.state, "error")
        self.unchanged()

    def test_hidden_model_does_not_fall_back_to_an_edit(self):
        self.engine.settings.hidden_models = [TURBO_ID]
        self.svc._job("fill", self.params)
        self.assertEqual(self.svc.state.state, "error")
        self.assertFalse(self.engine.seen)
        self.unchanged()

    def test_keep_preserves_resize_and_drops_only_other_variants(self):
        self.request.margins = (48, 16, 0, 0)
        self.params["variations"] = 2
        self.svc._job("fill", self.params)
        self.assertEqual(self.svc.state.state, "done", self.svc.state.message)
        self.bridge.has_image = Mock(return_value=True)
        self.bridge.keep_one = Mock()
        self.svc._log_choice = Mock()
        self.svc.layers[0].id, self.svc.layers[1].id = 20, 21
        self.svc.state.shown = 1
        self.svc._keep("selected")
        # keep_one rewinds the whole job, which would also undo its resize.
        self.assertFalse(self.bridge.keep_one.called, "Keep would rewind the expanded canvas.")
        self.svc.client.run.assert_called_with("layer.delete", layer=20)
        self.assertEqual(self.image.shift, (48, 16))
        self.assertEqual(self.svc.layers, [])

    def test_discard_rewinds_the_resize_and_all_layers(self):
        self.svc._job("fill", self.params)
        self.assertEqual(self.svc.state.state, "done", self.svc.state.message)
        self.bridge.has_image = Mock(return_value=True)
        self.bridge.rewind = Mock()
        self.svc._log_choice = Mock()
        self.svc._keep("none")
        self.bridge.rewind.assert_called_once_with(self.image, 1)
        self.assertEqual(self.svc.layers, [])

    def test_keep_without_history_collapse_preserves_both_resize_and_layer(self):
        # Some hosts report crop and layer transfer as one entry from the start.
        def one_step(image):
            self.finish(image)
            image.pending[0].id = 82
            self.bridge.history.return_value = ["Open", "Expand"]

        self.bridge.finish.side_effect = one_step
        self.request.margins = (24, 8, 0, 0)
        self.svc._job("fill", self.params)
        self.assertEqual(self.svc.state.state, "done", self.svc.state.message)
        self.assertFalse(self.svc._collapsed)
        self.assertEqual(self.svc._choice_kind, "expand")
        self.bridge.has_image = Mock(return_value=True)
        self.bridge.rewind = Mock()
        self.bridge.keep_one = Mock()
        self.svc._log_choice = Mock()
        self.svc._keep("selected")
        self.assertFalse(self.bridge.rewind.called or self.bridge.keep_one.called)
        self.svc.client.run.assert_called_once_with("image.crop", x=-24, y=-8, width=344, height=248)
        self.assertEqual(self.image.shift, (24, 8))
        self.assertEqual(self.svc.layers, [])

    def test_failed_transfer_reports_resize_and_never_blindly_undoes(self):
        self.bridge.finish.side_effect = RuntimeError("Synthetic transfer failure")
        self.bridge.rewind = Mock()
        self.svc._job("fill", self.params)
        self.assertEqual(self.svc.state.state, "error")
        self.assertIn("canvas grew", self.svc.state.message.lower())
        self.assertIn("history", self.svc.state.message.lower())
        self.assertIn("undo", self.svc.state.message.lower())
        self.assertFalse(self.bridge.rewind.called or self.bridge.collapse.called)
        self.svc.client.run.assert_called_once_with("image.crop", x=0, y=0, width=384, height=240)
        self.assertEqual(self.svc.layers, [])
        self.assertFalse(self.svc.state.committing)
