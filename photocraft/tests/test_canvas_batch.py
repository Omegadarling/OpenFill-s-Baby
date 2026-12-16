# SPDX-License-Identifier: Apache-2.0
"""Protect the active document and all unrelated layers while browsing generated pictures."""

import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT.parent / "gimp-openfill")]
try:
    from openfill_photocraft import canvas_batch, canvas_recents
finally:
    del sys.path[:3]


class Editor:
    def __init__(self):
        self.session = dict(active=1, documents=[dict(index=1, name="Generated", path="one")])
        self.doc = dict(name="Generated", activeLayer=101, revision=10, width=800, height=400)
        self.rows = {n: dict(id=n, name=f"Layer {n}", parent=70, visible=n in (101, 201)) for n in
                     (101, 102, 103, 104, 105, 201)}
        self.mutations = []
        self.change_tab = False

    def call(self, command):
        assert command == "ui.inspect"
        return dict(session=self.session, document=self.doc)

    def run(self, command, **p):
        if command == "layer.list":
            assert p == {"document": 1, "flat": True}
            return dict(layers=list(self.rows.values()))
        # Same argument contract as the real PhotoCraft control endpoint.
        assert set(p) == ({"layer", "visible"} if command == "layer.setProps" else {"layer"})
        assert p["layer"] in range(101, 106)
        self.mutations.append(command)
        if command == "layer.setProps":
            self.rows[p["layer"]]["visible"] = p["visible"]
            self.doc["revision"] += 1
            if self.change_tab:
                self.session["active"] = 2
        elif command == "layer.select":
            self.doc["activeLayer"] = p["layer"]
        else:
            raise AssertionError(command)


class InlineEditor(Editor):
    def __init__(self):
        super().__init__()
        self.calls = []
        self.group = 70
        self.incomplete = False

    def call(self, command):
        self.calls.append(command)
        rows = [{k: v for k, v in row.items() if k != "parent"} for row in self.rows.values()]
        if self.incomplete:
            rows[0].pop("visible")
        self.doc["layers"] = [dict(id=self.group, children=rows)]
        return super().call(command)

    def run(self, command, **params):
        self.calls.append(command)
        return super().run(command, **params)


class BatchTests(unittest.TestCase):
    def setUp(self):
        self.client = c = Editor()
        self.service = s = SimpleNamespace(client=c, busy=lambda: False, layers=[], _operation_lock=threading.Lock())
        self.picture = SimpleNamespace(index=1, name="Generated")
        self.assertTrue(canvas_recents.bind_batch(s, self.picture, range(101, 106)))
        self.batch = s._canvas_batch

    def test_switches_fifth_then_second_and_preserves_unrelated_layer(self):
        for i in (4, 1, 0):
            before = self.service._canvas_batch
            after = canvas_batch.switch(self.service, before, i)
            self.assertNotEqual(before.key, after.key)
            self.assertEqual(after.shown, i)
            self.assertEqual(self.client.doc["activeLayer"], 101+i)
            self.assertEqual([r for r, row in self.client.rows.items() if row["visible"]], [101+i, 201])
            with self.assertRaises(ValueError):
                canvas_batch.switch(self.service, before, 3)

    def test_stale_identity_busy_and_manual_changes_block_all_writes(self):
        for change in (
            lambda c: c.doc.update(revision=11),
            lambda c: c.doc.update(activeLayer=201),
            lambda c: c.session.update(active=2),
            lambda c: c.session["documents"][0].update(path="other"),
            lambda c: c.session["documents"].append(dict(index=2, name="Generated")),
            lambda c: c.rows[103].update(visible=True),
            lambda c: c.rows[103].update(name="Other"),
            lambda c: c.rows[103].update(parent=2),
            lambda c: c.rows.pop(103),
            lambda c: self.service.layers.append(1),
        ):
            self.service.client = c = Editor()
            change(c)
            with self.assertRaises(ValueError):
                canvas_batch.switch(self.service, self.batch, 2)
            self.assertEqual(c.mutations, [])
        self.assertFalse(self.service._operation_lock.locked())

    def test_tab_change_during_transfer_stops_before_hiding_anything(self):
        self.client.change_tab = True
        with self.assertRaises(ValueError):
            canvas_batch.switch(self.service, self.batch, 4)
        self.assertEqual(self.client.mutations, ["layer.setProps"])
        self.assertTrue(self.client.rows[101]["visible"])

    def test_followup_click_before_watcher_catches_up_keeps_the_draft(self):
        import tkinter as tk
        from queue import Queue

        try:
            root = tk.Tk()
        except tk.TclError as exc:
            raise unittest.SkipTest("Tk needs a display") from exc
        root.withdraw()
        try:
            jobs = Queue()
            ws = SimpleNamespace(active=True, pending=False, document_key=self.batch.key, notice=self.fail)
            bar = SimpleNamespace(service=self.service, call_soon=lambda f, *a: jobs.put((f, a)))
            card = SimpleNamespace(bar=bar, ws=ws, closed=False)
            recent = canvas_recents._Recent(bytes(32 * 32 * 3), "previous", (512, 512))
            self.service._canvas_recents = (recent,) * 5
            row = tk.Frame(root)
            draft = tk.StringVar(master=root, value="new prompt")
            ws.sync = canvas_recents.populate(card, row, draft)
            holder = row.winfo_children()[0]
            widgets = holder.winfo_children()
            for n in (5, 2, 4, 2):
                widgets[n].invoke()
                self.assertTrue(ws.pending)
                self.assertIn("Showing", widgets[0]["text"])
                callback, args = jobs.get(timeout=3)
                callback(*args)
                self.assertFalse(ws.pending)
                self.assertEqual(widgets, holder.winfo_children())
                self.assertEqual(widgets[0]["text"], f"Recent  {n}/5")
                self.assertEqual(self.client.doc["activeLayer"], 100 + n)
                self.assertEqual(draft.get(), "new prompt")
            ws.document_key = self.service._canvas_batch.key
            ws.sync()
            ws.document_key = "another document"
            ws.sync()
            widgets[1].invoke()
            self.assertEqual(draft.get(), "previous")
            self.assertFalse(ws.pending)
        finally:
            root.update_idletasks()
            canvas_recents.ui.FONTS = None
            canvas_recents.ui._cache.clear()
            root.destroy()

    def test_complete_layer_tree_shortens_switch_and_keeps_tab_checks(self):
        editor = self.service.client = InlineEditor()
        self.assertEqual(canvas_batch.capture(self.service, self.picture, range(101, 106)), self.batch)
        self.assertEqual(editor.calls, ["ui.inspect"])
        editor.calls.clear()
        current = canvas_batch.switch(self.service, self.batch, 4)
        self.assertEqual(editor.calls, ["ui.inspect", "layer.setProps", "ui.inspect", "layer.setProps",
                                        "ui.inspect", "layer.select", "ui.inspect"])
        self.assertEqual(current.shown, 4)
        editor.group = 99
        editor.mutations.clear()
        with self.assertRaises(ValueError):
            canvas_batch.switch(self.service, current, 0)
        self.assertEqual(editor.mutations, [])
        editor.group = 70
        editor.change_tab = True
        with self.assertRaises(ValueError):
            canvas_batch.switch(self.service, current, 0)
        self.assertEqual(editor.mutations, ["layer.setProps"])

    def test_ignored_show_keeps_previous_picture_visible(self):
        for cls in (Editor, InlineEditor):
            editor = self.service.client = cls()
            original = editor.run

            def ignore_show(command, original=original, **params):
                if command == "layer.setProps" and params["visible"]:
                    return {}
                return original(command, **params)

            editor.run = ignore_show
            with self.assertRaises(ValueError):
                canvas_batch.switch(self.service, self.batch, 4)
            self.assertTrue(editor.rows[101]["visible"])
            self.assertEqual(editor.mutations, [])

    def test_incomplete_tree_rechecks_the_tab_after_listing(self):
        editor = self.service.client = InlineEditor()
        editor.incomplete = True
        self.assertEqual(canvas_batch.capture(self.service, self.picture, range(101, 106)), self.batch)
        self.assertEqual(editor.calls, ["ui.inspect", "layer.list", "ui.inspect"])

    def test_sequence_serializes_polling_and_permits_nested_calls(self):
        from openfill_photocraft.control import ControlClient
        client = ControlClient(0, Path("unused"))
        seen = []

        def check():
            with client.sequence():
                seen.append("poll")

        with client.sequence():
            poll = threading.Thread(target=check, daemon=True)
            poll.start()
            with client.sequence():
                seen.append("nested")
        poll.join(2)
        self.assertEqual(seen, ["nested", "poll"])

    def test_invalid_batch_and_incomplete_thumbnails_cannot_bind(self):
        for ids in ((1,), (101, 101), (101, None), (True, 102)):
            self.assertFalse(canvas_recents.bind_batch(self.service, self.picture, ids))
            self.assertIsNone(self.service._canvas_batch)
        self.assertFalse(canvas_recents.record(self.service, [b"invalid"], "a test"))
        self.assertIsNone(self.service._canvas_batch)
        self.assertFalse(self.client.mutations)
