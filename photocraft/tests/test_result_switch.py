# SPDX-License-Identifier: Apache-2.0
"""In-memory PhotoCraft replies for the Edit and Remove results picker."""

import sys
import threading
import unittest
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT.parent / "gimp-openfill")]
try:
    from openfill_photocraft.bridge import PCImage, PCLayer, PhotoCraftBridge
    from openfill_photocraft.service import JobState, Service
finally:
    del sys.path[:3]


class Editor:
    def __init__(self):
        self.calls = []
        self.locked = self.reduced = False
        self.tab = {"name": "Suitcase", "index": 1, "path": "case.png"}
        self.rows = [{"id": i, "name": str(i), "visible": i == 11} for i in (11, 12, 13)]
        self.doc = {"name": "Suitcase", "revision": 10, "history": ["Open", "Fill"], "activeLayer": 11,
                    "layers": [{"id": 4, "children": self.rows}, {"id": 9, "visible": True}]}
        self.active = 1
        self.after_write = lambda: None

    @contextmanager
    def sequence(self):
        self.locked = True
        try:
            yield
        finally:
            self.locked = False

    def call(self, method):
        assert self.locked and method == "ui.inspect"
        self.calls.append(method)
        view = deepcopy(self.doc)
        if self.reduced:
            del view["history"]
        tab = {**self.tab, "revision": self.doc["revision"]}
        return {"session": {"active": self.active, "documents": [tab]}, "document": view}

    def run(self, command, **params):
        assert self.locked
        self.calls.append(command)
        if command == "document.inspect":
            return deepcopy(self.doc)
        assert self.active == self.tab["index"]
        if command == "layer.setProps":
            assert set(params) == {"layer", "visible"}
            row = next(r for r in self.rows if r["id"] == params["layer"])
            row["visible"] = params["visible"]
            assert any(r["visible"] for r in self.rows)
            self.doc["history"].append("Layer Visibility")
        else:
            assert command == "layer.select" and set(params) == {"layer"}
            self.doc["activeLayer"] = params["layer"]
        self.doc["revision"] += 1
        self.after_write()


class PickerTests(unittest.TestCase):
    def setUp(self):
        svc = self.service = Service.__new__(Service)
        editor = self.editor = svc.client = Editor()
        svc.bridge = PhotoCraftBridge.__new__(PhotoCraftBridge)
        svc.image = PCImage(svc.bridge, "Suitcase", 1)
        svc._operation_lock, svc._thread = threading.Lock(), None
        svc.state = JobState(state="done")
        svc._choice_kind = "fill"
        svc.layers = [PCLayer(r["id"], r["name"], None, b"", group=4, visible=r["visible"]) for r in editor.rows]
        svc.watcher = Mock()
        svc.watcher.own_revisions.return_value = 2
        svc._expected_history, svc._expected_revision = list(editor.doc["history"]), 8

    def test_repeated_switches_keep_undo_history_and_skip_extra_reads(self):
        svc, editor = self.service, self.editor
        for index in (2, 1, 0, 1):
            editor.calls.clear()
            svc.show_variation(index)
            self.assertEqual(editor.calls, ["ui.inspect", "layer.setProps", "ui.inspect", "layer.setProps",
                                            "ui.inspect", "layer.select", "ui.inspect"])
            self.assertFalse(editor.locked)
            self.assertEqual(svc.state.shown, index)
            self.assertEqual(editor.doc["activeLayer"], 11 + index)
            self.assertEqual([r.visible for r in svc.layers], [i == index for i in range(3)])
            self.assertTrue(editor.doc["layers"][-1]["visible"])
            self.assertEqual(svc._expected_history, editor.doc["history"])
            self.assertEqual(svc._expected_revision, editor.doc["revision"] - 2)
            svc.watcher.own_revisions.assert_called_with(1, "Suitcase")

    def test_earlier_artist_change_cannot_be_rewound(self):
        self.editor.doc["revision"] += 2  # same step labels after an Undo and paint
        self.service.show_variation(1)
        self.assertEqual(self.service.state.shown, 1)
        self.assertEqual((self.service._expected_history, self.service._expected_revision), ([], None))

    def test_unexpected_history_labels_never_authorize_rewind(self):
        editor = self.editor

        def replace_step():
            if editor.calls[-1] == "layer.setProps":
                editor.doc["history"][-1] = "Brush"

        editor.after_write = replace_step
        self.service.show_variation(1)
        self.assertEqual(editor.doc["history"], ["Open", "Fill", "Brush", "Brush"])
        self.assertEqual((self.service._expected_history, self.service._expected_revision), ([], None))

    def test_final_history_checked_again_after_select(self):
        editor = self.editor

        def replace_step():
            if editor.calls[-1] == "layer.select":
                editor.doc["history"][-1] = "Brush"

        editor.after_write = replace_step
        self.service.show_variation(2)
        self.assertEqual(self.service._expected_history, [])

    def test_closing_previous_tab_follows_only_the_confirmed_document(self):
        svc, editor = self.service, self.editor
        editor.tab["index"] = editor.active = 0
        svc.watcher.own_revisions.side_effect = lambda i, _: 2 if i == 0 else 0
        svc.show_variation(2)
        self.assertEqual((svc.image.index, svc.state.shown, svc._expected_revision), (0, 2, 11))
        svc.watcher.own_revisions.assert_called_with(0, "Suitcase")
        self.assertEqual(len(editor.calls), 7)

    def test_moved_tab_requires_matching_layers_history_revision_and_active_result(self):
        svc, editor = self.service, self.editor
        editor.tab["index"] = editor.active = 0
        for data, key, value in (
            (editor.rows[0], "name", "Other"),
            (editor.rows[1], "id", 202),
            (editor.rows[2], "visible", True),
            (editor.doc["layers"][0], "id", 120),
            (editor.doc, "activeLayer", 9),
            (editor.doc, "history", ["Open", "Brush"]),
            (editor.doc, "revision", 11),
        ):
            with self.subTest(key=key, value=value):
                previous, data[key] = data[key], value
                with self.assertRaises(RuntimeError):
                    svc.show_variation(1)
                self.assertEqual(svc.image.index, 1)
                self.assertEqual(editor.calls, ["ui.inspect"])
                editor.calls.clear()
                data[key] = previous

    def test_duplicate_tab_names_block_rebinding(self):
        editor = self.editor
        editor.tab["index"] = editor.active = 0
        read = editor.call

        def duplicate(method):
            view = read(method)
            view["session"]["documents"].append({**editor.tab, "index": 1})
            return view

        editor.call = duplicate
        with self.assertRaises(ValueError):
            self.service.show_variation(1)
        self.assertEqual(self.service.image.index, 1)
        self.assertEqual(editor.calls, ["ui.inspect"])

    def test_active_document_change_stops_writes(self):
        self.editor.active = 0
        with self.assertRaises(RuntimeError):
            self.service.show_variation(1)
        self.assertEqual(self.editor.calls, ["ui.inspect"])
        self.editor.active = 1
        self.editor.after_write = lambda: setattr(self.editor, "active", 0)
        with self.assertRaises(RuntimeError):
            self.service.show_variation(1)
        self.assertFalse(self.editor.locked)
        self.assertEqual(self.editor.calls.count("layer.setProps"), 1)
        self.assertNotIn("layer.select", self.editor.calls)
        self.assertEqual(self.service.state.shown, 0)
        self.assertEqual(self.service._expected_history, [])

    def test_older_document_reply_is_read_without_activating_tabs(self):
        self.editor.reduced = True
        self.service.show_variation(1)
        self.assertIn("document.inspect", self.editor.calls)
        self.assertEqual(self.service._expected_revision, 11)
        self.assertEqual(self.service.state.shown, 1)

    def test_missing_result_layer_refused_without_writes(self):
        self.editor.rows.pop()
        with self.assertRaises(RuntimeError):
            self.service.show_variation(1)
        self.assertEqual(self.editor.calls, ["ui.inspect"])

    def test_unrelated_edit_mid_switch_cannot_be_rewound(self):
        def paint():
            self.editor.doc["history"].append("Brush")
            self.editor.doc["revision"] += 1

        self.editor.after_write = paint
        with self.assertRaises(RuntimeError):
            self.service.show_variation(1)
        self.assertEqual(self.editor.calls.count("layer.setProps"), 1)
        self.assertEqual(self.service._expected_history, [])
        self.assertIn("Brush", self.editor.doc["history"])

    def test_discard_uses_original_undo_boundary_after_a_switch(self):
        svc = self.service
        svc._job_base = ["Open"]
        svc.bridge.has_image = Mock(return_value=True)
        svc.bridge.history = Mock(side_effect=lambda _: list(self.editor.doc["history"]))
        svc.bridge._revision = Mock(side_effect=lambda _: self.editor.doc["revision"])
        svc.bridge.rewind = Mock()
        svc._log_choice = Mock()
        original = svc.image
        svc.show_variation(1)
        svc.keep("none")
        svc.bridge.rewind.assert_called_once_with(original, 1)
        self.assertEqual(svc.layers, [])
