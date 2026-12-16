# SPDX-License-Identifier: Apache-2.0
"""Layer transfer progress at the editor boundary. Jobs use an in-memory client."""

import io
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT.parent / "gimp-openfill")]
try:
    from openfill_photocraft import canvas_recents
    from openfill_photocraft.bridge import PCImage, PhotoCraftBridge
    from openfill_photocraft.canvas_work import CanvasRequest
    from openfill_photocraft.service import JobState, Service
finally:
    del sys.path[:3]


class TransferTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        bridge = self.bridge = PhotoCraftBridge(Mock(), Path(folder.name), Path(folder.name))
        svc = self.svc = Service.__new__(Service)
        svc.state = JobState(state="running", kind="generate", fraction=0.99, text="Running node decode")
        svc._warm = svc.image = None
        svc.layers = []
        svc.bridge, svc.client = bridge, bridge.client
        svc.app = svc._job_app = Mock()
        svc._revision_now = Mock(return_value=2)
        svc._same_document = Mock(return_value=True)
        svc._one_step = Mock()
        bridge.before_open = svc._begin_commit
        bridge.session = lambda: {"active": 0}
        bridge.client.run.return_value = {"activeLayer": 7}
        bridge._build = Mock(return_value=(12, [11], 11))
        bridge._close = Mock()
        bridge.activate = Mock()
        self.events = []
        self.pngs = []
        for color in ("red", "green", "blue", "purple", "orange"):
            data = io.BytesIO()
            Image.new("RGB", (32, 32), color).save(data, "PNG")
            self.pngs.append(data.getvalue())

        def opening(*args, **kwargs):
            self.events.append(svc.state.snapshot())
            return {"name": "New"}

        def copy(*args):
            self.events.append(svc.state.snapshot())
            return 10 + len(self.events)

        bridge.client.call.side_effect = opening
        bridge._copy_in = Mock(side_effect=copy)
        svc.app.text_to_image.side_effect = lambda *_: bridge.new_image_from_pngs(self.pngs, "Test", None)

    def generate(self, new=True):
        self.svc._job("generate", {"prompt": "Colors", "model": "test", "variations": 5,
                                  "_canvas_request": CanvasRequest(new_image=new)})

    def test_layer_counter_and_binding_in_return_order(self):
        with patch.object(canvas_recents, "record", return_value=True) as record, \
                patch.object(canvas_recents, "bind_batch", return_value=True, create=True) as bind:
            self.generate()
        state = self.svc.state
        self.assertEqual(state.state, "done", state.message)
        record.assert_called_once_with(self.svc, self.pngs, "Colors")
        bind.assert_called_once()
        service, document, ids = bind.call_args.args
        self.assertIs(service, self.svc)
        self.assertEqual((document.name, document.index, ids), ("New", 0, (7, 12, 13, 14, 15)))
        self.assertEqual([s["transfer"] for s in self.events], [(i, 5) for i in range(1, 6)])
        self.assertEqual([s["fraction"] for s in self.events], [0, .2, .4, .6, .8])
        self.assertTrue(all(s["committing"] and "PhotoCraft" in s["text"] for s in self.events))
        self.assertIn("Recent", state.message)
        self.assertEqual(state.snapshot()["fraction"], 1)
        self.assertIsNone(state.snapshot()["transfer"])
        self.assertIsNone(self.bridge.on_transfer)

    def test_only_bind_complete_new_batches(self):
        for complete, first_id in ((False, 7), (True, None), (True, 13)):
            with self.subTest(complete=complete, first_id=first_id):
                self.events.clear()
                self.svc.state.state = "running"
                self.bridge.client.run.return_value = {"activeLayer": first_id}
                with patch.object(canvas_recents, "record", return_value=complete), \
                        patch.object(canvas_recents, "bind_batch", create=True) as bind:
                    self.generate()
                self.assertEqual(self.svc.state.state, "done")
                self.assertNotIn("Recent", self.svc.state.message)
                bind.assert_not_called()

    def test_failed_copy_does_not_publish_or_leak_transfer(self):
        self.bridge._copy_in.side_effect = RuntimeError("copy failed")
        with patch.object(canvas_recents, "record") as record:
            self.generate()
        self.assertEqual(self.svc.state.state, "error")
        self.assertFalse(self.svc.state.committing)
        self.assertIsNone(self.svc.state.transfer)
        self.assertIsNone(self.bridge.on_transfer)
        self.assertIsNone(self.bridge.on_canvas_image)
        record.assert_not_called()

    def test_layer_target_waits_for_commit_and_survives_optional_metadata_failure(self):
        from openfill.geometry import Rect

        image = PCImage(self.bridge, "Example", 0)
        self.bridge.active_image = Mock(return_value=image)
        self.bridge.history = Mock(return_value=["Open"])

        def stage(*args):
            self.bridge.insert_results(image, self.pngs, Rect(0, 0, 32, 32), "Test", 0, None)
            self.events.append(self.svc.state.snapshot())

        def commit(target):
            self.events.append(self.svc.state.snapshot())
            for i, layer in enumerate(target.layers):
                layer.id = 11 + i

        self.svc.app.text_to_image.side_effect = stage
        self.bridge.finish = commit
        with patch.object(canvas_recents, "record", return_value=True), \
                patch.object(canvas_recents, "bind_batch", side_effect=ValueError("stale"), create=True) as bind:
            self.generate(new=False)
        self.assertEqual(self.svc.state.state, "done", self.svc.state.message)
        bind.assert_called_once_with(self.svc, image, (11, 12, 13, 14, 15))
        self.assertNotIn("Recent", self.svc.state.message)
        self.assertEqual([s["committing"] for s in self.events], [False, True])
        self.assertIn("Preparing", self.events[0]["text"])
        self.assertIn("Adding 5 layers", self.events[1]["text"])
        self.assertTrue(all(s["transfer"] == (0, 0) for s in self.events))

    def test_canvas_replaces_stale_percent_and_uses_actual_commit_flag(self):
        import tkinter as tk

        from openfill_photocraft import canvas_results, ui

        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        self.addCleanup(setattr, ui, "FONTS", None)
        self.addCleanup(ui._cache.clear)
        state = self.svc.state
        bar = SimpleNamespace(service=self.svc, fonts=ui.fonts(root))
        card = SimpleNamespace(body=tk.Frame(root), bar=bar, ws=SimpleNamespace(width=1200))
        refresh = canvas_results.progress(card)
        head, _, _, actions = card.body.winfo_children()
        title = head.winfo_children()[1]
        _, cancel, percent = actions.winfo_children()
        self.assertEqual(percent["text"], "99%")
        state.transfer = "Preparing images for PhotoCraft…", 0, 0
        refresh()
        self.assertEqual(percent["text"], "")
        self.assertEqual(cancel["state"], "normal")
        state.committing = True
        state.transfer = "Adding layers to PhotoCraft…", 2, 5
        refresh()
        self.assertIn("Adding layers", title["text"])
        self.assertEqual(percent["text"], "2 / 5")
        self.assertEqual(cancel["state"], "disabled")

    def test_progress_and_results_keep_long_model_labels(self):
        import tkinter as tk

        from openfill_photocraft import canvas_results, ui

        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        self.addCleanup(setattr, ui, "FONTS", None)
        self.addCleanup(ui._cache.clear)
        name = "Qwen Image 2.1 Lightning v2 RL (4 steps)"
        self.svc._thread = None
        self.svc.layers = [SimpleNamespace(label=name)]
        bar = SimpleNamespace(service=self.svc, profile=ROOT, fonts=ui.fonts(root), tab=Mock())
        state = self.svc.state
        state.kind, state.model = "fill", name
        for width in (420, 560, 680, 1200):
            with self.subTest(width=width):
                card = SimpleNamespace(body=tk.Frame(root), bar=bar, ws=SimpleNamespace(width=width, mode="fill"))
                state.state, state.stage_word, state.stage = "running", "Edit", (1, 3)
                state.text = "Edit 2 of 3: Sampling"
                refresh = canvas_results.progress(card)
                model = card.body.winfo_children()[1]
                root.update_idletasks()
                self.assertIn(name, model["text"])
                self.assertIn("Automatic · comparing 3 candidates", model["text"])
                self.assertIn(name, ui.tip_of(model))
                self.assertLessEqual(card.body.winfo_reqwidth(), width - 14)
                state.stage_word = "Part"
                refresh()
                self.assertEqual(model["text"], name)
                self.assertEqual(ui.tip_of(model), name)
                card.body.destroy()
                state.state, state.variations = "done", ["Result"]
                card.body = tk.Frame(root)
                review = canvas_results.results(card).__self__
                root.update_idletasks()
                self.assertEqual(review.title["text"], name)
                self.assertIn(name, ui.tip_of(review.title))
                self.assertLessEqual(card.body.winfo_reqwidth(), width - 14)
                card.cleanup()
                card.body.destroy()
