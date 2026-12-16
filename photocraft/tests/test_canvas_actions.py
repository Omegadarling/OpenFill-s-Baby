# SPDX-License-Identifier: Apache-2.0
"""Canvas command tests with an in-memory control client and no editor."""

import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT.parent / "gimp-openfill")]
from openfill_photocraft.canvas_actions import grow_selection, run_editor  # noqa: E402
from openfill_photocraft.control import ControlError  # noqa: E402
from openfill_photocraft.selection import key_for  # noqa: E402


class CanvasActionTests(unittest.TestCase):
    def setUp(self):
        self.doc = {
            "name": "Lake.pcraft", "width": 1600, "height": 900, "revision": 9,
            "hasSelection": True, "selectionBounds": [100, 210, 75, 51], "activeLayer": 3,
        }
        self.key = key_for(0, self.doc)
        self.client = Mock()
        self.client.call.return_value = {"session": {"active": 0}, "document": self.doc}
        self.lock = threading.Lock()
        self.service = SimpleNamespace(
            client=self.client, _operation_lock=self.lock, busy=Mock(return_value=False), layers=[], start=Mock(),
        )

    def test_known_history_and_view_actions(self):
        for action, command in (
            ("undo", "history.undo"), ("redo", "history.redo"),
            ("fit", "view.fitOnScreen"), ("actual", "view.actualPixels"),
            ("zoom_in", "view.zoomIn"), ("zoom_out", "view.zoomOut"),
            ("edges", "view.show.selectionEdges"), ("screen", "view.screenMode.cycle"),
        ):
            with self.subTest(action=action):
                self.client.reset_mock()
                run_editor(self.service, action, self.key)
                self.assertEqual(self.client.mock_calls, [call.call("ui.inspect"), call.run(command)])
                self.assertFalse(self.lock.locked())

    def test_brush_modes_target_only_the_selection(self):
        for mode in ("add", "subtract"):
            self.client.reset_mock()
            run_editor(self.service, mode, self.key)
            self.assertEqual(self.client.mock_calls, [
                call.call("ui.inspect"), call.run("tools.select.selectionBrush"),
                call.call("ui.set", selectionBrush={"mode": mode}),
            ])

    def test_can_add_but_cannot_subtract_from_nothing(self):
        self.doc.update(hasSelection=False, selectionBounds=None)
        key = key_for(0, self.doc)
        with self.assertRaises(ValueError):
            run_editor(self.service, "subtract", key)
        self.client.run.assert_not_called()
        run_editor(self.service, "add", key)
        self.client.run.assert_called_once_with("tools.select.selectionBrush")

    def test_missing_or_stale_document_does_not_run(self):
        with self.assertRaises(ValueError):
            run_editor(self.service, "undo", "")
        self.doc["revision"] += 1
        with self.assertRaises(ValueError):
            run_editor(self.service, "undo", self.key)
        self.client.call.return_value = {}
        with self.assertRaises(ValueError):
            run_editor(self.service, "undo", self.key)
        self.client.run.assert_not_called()
        self.assertFalse(self.lock.locked())

    def test_unsupported_tool_does_not_switch_to_painting(self):
        self.client.run.side_effect = ControlError("No Selection Brush")
        with self.assertRaises(ControlError):
            run_editor(self.service, "add", self.key)
        self.assertEqual(self.client.mock_calls, [call.call("ui.inspect"), call.run("tools.select.selectionBrush")])
        self.assertFalse(self.lock.locked())

    def test_conflicting_actions_rejected(self):
        with self.lock, self.assertRaises(RuntimeError):
            run_editor(self.service, "undo", self.key)
        with self.assertRaises(ValueError):
            run_editor(self.service, "layer.delete", self.key)
        for busy, layers in ((True, []), (False, [object()])):
            self.service.busy.return_value, self.service.layers = busy, layers
            with self.assertRaises(RuntimeError):
                run_editor(self.service, "redo", self.key)
            with self.assertRaises(RuntimeError):
                grow_selection(self.service, self.key, 4)
        self.assertFalse(self.lock.locked())
        self.assertEqual(self.client.mock_calls, [])
        self.service.start.assert_not_called()

    def test_grow_reuses_existing_checked_job(self):
        self.service.start.side_effect = lambda *_: self.assertFalse(self.lock.locked())
        for pixels in (1, 6, 500):
            grow_selection(self.service, self.key, pixels)
            self.service.start.assert_called_with("select", {"action": "grow", "key": self.key, "pixels": pixels})
        self.assertEqual(self.service.start.call_count, 3)
        self.assertEqual(self.client.mock_calls, [])

    def test_invalid_grow_never_starts(self):
        for pixels in (0, -1, 501, 2.5, "5", None, True):
            with self.assertRaises(ValueError):
                grow_selection(self.service, self.key, pixels)
        with self.assertRaises(ValueError):
            grow_selection(self.service, "", 4)
        self.service.start.assert_not_called()


if __name__ == "__main__":
    unittest.main()
