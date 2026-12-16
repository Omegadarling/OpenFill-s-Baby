# SPDX-License-Identifier: Apache-2.0
"""No live editor. Preview and mask operations use in-memory test documents."""

import os
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image

try:
    import tkinter as tk
except ImportError as exc:
    raise unittest.SkipTest("Tk is not installed") from exc

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT.parent / "gimp-openfill")]
from openfill_photocraft import canvas_select as select  # noqa: E402
from openfill_photocraft import ui  # noqa: E402
from openfill_photocraft.selection import key_for  # noqa: E402


class MaskTests(unittest.TestCase):
    def test_area_weights_soft_edges_and_rejects_stale_or_missing_masks(self):
        from openfill_photocraft.selection_advice import area_label, remember_area

        bridge = Mock()
        doc = {"name": "Soft", "width": 4, "height": 4, "revision": 8,
               "activeLayer": 7, "hasSelection": True, "selectionBounds": [0, 0, 4, 4]}
        pc = {"selection": doc["selectionBounds"], "documentKey": key_for(0, doc)}
        mask = Image.new("L", (4, 4))
        mask.paste(255, (0, 0, 2, 2))
        mask.paste(128, (2, 2, 4, 4))
        self.assertEqual(area_label(bridge, pc), "")
        remember_area(bridge, 0, doc, mask)
        with patch.object(mask, "histogram", side_effect=AssertionError("re-read from panel")):
            for _ in range(3):
                self.assertEqual(area_label(bridge, pc), "37.5%")
        for change in ({"revision": 9}, {"activeLayer": 8}, {"name": "Other"}):
            self.assertEqual(area_label(bridge, dict(pc, documentKey=key_for(0, dict(doc, **change)))), "")
        self.assertEqual(area_label(bridge, dict(pc, selection=None)), "")
        bridge.client.call.assert_not_called()
        bridge.client.run.assert_not_called()

    def test_area_does_not_round_tiny_masks_to_empty_or_full(self):
        from openfill_photocraft.selection_advice import area_label, remember_area

        bridge = Mock()
        doc = {"name": "Tiny", "width": 100, "height": 100, "revision": 8,
               "hasSelection": True, "selectionBounds": [0, 0, 100, 100]}
        pc = {"selection": doc["selectionBounds"], "documentKey": key_for(0, doc)}
        mask = Image.new("L", (100, 100), 255)
        remember_area(bridge, 0, doc, mask)
        self.assertEqual(area_label(bridge, pc), "100.0%")
        mask.putpixel((50, 50), 0)
        remember_area(bridge, 0, doc, mask)
        self.assertEqual(area_label(bridge, pc), ">99.9%")
        remember_area(bridge, 0, doc, mask.point(lambda p: 255 - p))
        self.assertEqual(area_label(bridge, pc), "<0.1%")

    def test_import_area_requires_exactly_the_new_selection_revision(self):
        from openfill_photocraft.selection import Selection
        from openfill_photocraft.selection_advice import area_label

        selected = Selection.__new__(Selection)
        selected.bridge = Mock()
        doc = {"name": "A", "width": 10, "height": 8, "revision": 1, "hasSelection": False}
        mask = Image.new("L", (10, 8))
        mask.paste(255, (2, 2, 6, 6))
        for revision, label in ((2, "20.0%"), (3, "")):
            updated = dict(doc, revision=revision, hasSelection=True, selectionBounds=[2, 2, 4, 4])
            selected.bridge.client.run.return_value = updated
            selected.remember_import(0, doc, mask)
            pc = {"documentKey": key_for(0, updated), "selection": updated["selectionBounds"]}
            self.assertEqual(area_label(selected.bridge, pc), label)

    def test_adjustments_preserve_snapshot(self):
        original = Image.new("L", (40, 30))
        painted = select._mask(original, [(255, 2, [(0.4, 0.5), (0.8, 0.5)])], 0, 0)
        self.assertFalse(original.getbbox())
        self.assertEqual(painted.getpixel((21, 15)), 255)
        grown = select._mask(painted, [], 2, 0)
        self.assertGreater(grown.getbbox()[2], painted.getbbox()[2])
        softened = select._mask(grown, [], 0, 1.5)
        self.assertTrue(any(0 < p < 255 for _, p in softened.getcolors()))
        removed = select._mask(grown, [(0, 3, [(0.5, 0.5)])], 0, 0)
        self.assertEqual(removed.getpixel((20, 15)), 0)
        source = Image.new("RGB", original.size)
        for mode in select.VIEWS:
            self.assertTrue(select._composite(source, painted, mode).getbbox())
        self.assertFalse(source.getbbox())

    def _editor(self, leave=False):
        service = Mock()
        service._operation_lock = threading.Lock()
        service.layers = []
        service.busy.return_value = False
        doc = {"name": "A.png", "revision": 2, "width": 12, "height": 6,
               "hasSelection": True, "selectionBounds": [0, 0, 5, 5]}
        service.client.call.return_value = {"document": doc, "session": {"active": 0}}
        service.client.run.return_value = doc
        bridge = service.selection.bridge
        bridge.documents.return_value = [{"index": 0, "name": "A.png"}]

        def scratch(_, tag):
            name = f"OpenFill {tag} {os.getpid()}-22.png"
            bridge.documents.return_value = [{"index": 0, "name": "A.png"}, {"index": 1, "name": name}]
            return 1, 4

        bridge._open.side_effect = scratch
        bridge.session.return_value = {"active": 0 if leave else 1}
        return service, key_for(0, doc)

    def test_apply_uses_single_selection_only_edit(self):
        service, key = self._editor()
        mask = Image.new("L", (12, 6), 255)
        select._apply(service, key, mask)
        service.selection.remember_import.assert_called_once_with(0, service.client.run.return_value, mask)
        self.assertEqual([c.args[0] for c in service.client.run.call_args_list],
                         ["document.inspect", "document.activate", "select.loadSelection"])
        self.assertEqual(service.client.run.call_args.kwargs["operation"], "new")
        service.selection.bridge._close.assert_called_once_with(1)
        self.assertFalse(service._operation_lock.locked())

    def test_stale_and_busy_guards(self):
        service, key = self._editor(True)
        mask = Image.new("L", (12, 6), 255)
        with self.assertRaises(ValueError):
            select._apply(service, "stale", mask)
        with service._operation_lock, self.assertRaises(RuntimeError):
            select._apply(service, key, mask)
        with self.assertRaises(ValueError):
            select._apply(service, key, mask)
        service.client.run.assert_not_called()
        service.selection.bridge._close.assert_called_once_with(1)
        self.assertFalse(service._operation_lock.locked())


class SelectCards(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            raise unittest.SkipTest("Tk requires a display") from exc
        self.root.withdraw()
        self.addCleanup(self.dispose)
        self.pc = {"documentKey": "k", "connected": True, "selection": [1, 1, 3, 2]}
        view = SimpleNamespace(query=tk.StringVar(self.root, "bicycle"), operation="add",
                               whole=SimpleNamespace(var=tk.BooleanVar(self.root, True), get=lambda: True))
        self.service = service = Mock()
        service.busy.return_value = False
        service.layers = []
        service.selection.key = service.selection.matte_key = "k"
        service.selection.source = Image.new("RGB", (200, 100), "maroon")
        service.selection.matte = Image.new("L", (200, 100), 0)
        bar = SimpleNamespace(service=service, watcher=SimpleNamespace(snapshot=lambda: self.pc.copy()),
                              select_view_panel=view, fonts=ui.fonts(self.root))
        self.ws = SimpleNamespace(bar=bar, width=1600, mode="select", panel=Mock(), notice=Mock(), sync=Mock())
        self.card = SimpleNamespace(ws=self.ws, bar=bar, body=tk.Frame(self.root), close=Mock())
        self.card.body.pack()
        work = patch.object(select, "_run", side_effect=lambda c, work, ready: ready(work(), ""))
        work.start()
        self.addCleanup(work.stop)

    def dispose(self):
        self.root.update_idletasks()
        ui._cache.clear()
        ui.FONTS = None
        self.root.destroy()

    def test_toolbar_and_prompt(self):
        refresh = select.build(self.card)
        self.root.update_idletasks()
        self.assertLessEqual(self.card.body.winfo_reqwidth(), 725)
        self.assertLessEqual(self.card.body.winfo_reqheight(), 120)
        refresh()
        select._submit(self.card, "describe", "k")
        self.service.start.assert_called_once_with("select", {
            "action": "describe", "operation": "add", "whole": True, "query": "bicycle", "key": "k"})
        self.card.cleanup()

    def test_narrow_selection_preserves_query_and_instructions(self):
        self.ws.width = 420
        query = self.card.bar.select_view_panel.query
        text = "the bicycle including its front and rear wheels"
        query.set(text)
        select.build(self.card)
        self.root.update_idletasks()
        self.assertLessEqual(self.card.body.winfo_reqwidth(), self.ws.width - 14)
        self.assertEqual(query.get(), text)
        self.card.cleanup()
        for child in self.card.body.winfo_children():
            child.destroy()
        select.refine(self.card)
        panel = self.ws._refiner
        for tool in ("paint", "erase", "click", "box"):
            panel.choose(tool)
            self.root.update_idletasks()
            self.assertTrue(panel.hint["text"])
            self.assertLessEqual(self.card.body.winfo_reqwidth(), 340)
        self.card.cleanup()

    def test_box_selection_and_stale_prompt(self):
        self.ws._pick_tool = "box"
        select.refine(self.card)
        panel = self.ws._refiner
        panel.press(SimpleNamespace(x=190, y=120))
        panel.release(SimpleNamespace(x=50, y=30))
        panel.submit()
        target = self.service.start.call_args.args[1]["box"]
        self.assertLess(target[0], target[2])
        self.assertLess(target[1], target[3])
        self.pc["documentKey"] = "other"
        select._submit(self.card, "describe", "k")
        self.service.start.assert_called_once()
        self.ws.notice.assert_called_once()
        self.card.cleanup()

    def test_refine_preview_and_reset(self):
        refresh = select.refine(self.card)
        panel = self.ws._refiner
        self.root.update_idletasks()
        self.assertLessEqual(self.card.body.winfo_reqwidth(), 340)
        self.assertLessEqual(self.card.body.winfo_reqheight(), 500)
        for mode in select.VIEWS:
            panel.view(mode)
        panel.press(SimpleNamespace(x=100, y=50))
        panel.release(SimpleNamespace(x=122, y=55))
        self.assertTrue(panel.dirty)
        panel.undo()
        self.assertFalse(panel.dirty)
        panel.feather.set(1.5)
        panel.grow.set(3)
        panel.reset()
        self.assertFalse(panel.dirty)
        self.pc["documentKey"] = "other"
        refresh()
        self.assertIsNone(panel.source)
        self.service.start.assert_not_called()
        self.card.cleanup()
        self.assertIsNone(self.ws._refiner)

    def test_escape_undoes_one_stroke_before_allowing_panel_close(self):
        select.refine(self.card)
        panel = self.ws._refiner
        for x in (100, 122):
            point = SimpleNamespace(x=x, y=50)
            panel.press(point)
            panel.release(point)
        self.assertEqual(len(panel.strokes), 2)
        self.assertEqual(panel.escape(None), "break")
        self.assertEqual(len(panel.strokes), 1)
        self.assertTrue(panel.dirty)
        self.assertEqual(panel.escape(None), "break")
        self.assertFalse(panel.dirty)
        panel.feather.set(1.5)
        self.assertEqual(panel.escape(None), "break")
        self.assertFalse(panel.dirty)
        self.assertIsNone(panel.escape(None))
        self.card.cleanup()

    def test_escape_from_any_refiner_control_handles_draft_before_close(self):
        self.card.window = self.root
        with patch.object(self.root, "bind", wraps=self.root.bind) as bind:
            select.refine(self.card)
        panel = self.ws._refiner
        escape = next(call.args[1] for call in bind.call_args_list if call.args[0] == "<Escape>")
        panel.grow.set(4)
        event = SimpleNamespace(widget=panel.apply)
        self.assertEqual(escape(event), "break")
        self.assertFalse(panel.dirty)
        self.card.close.assert_not_called()
        self.assertEqual(escape(event), "break")
        self.card.close.assert_called_once()
        self.card.cleanup()

    def test_new_draft_stops_pending_describe_request(self):
        select.refine(self.card)
        panel = self.ws._refiner
        with patch.object(select, "_run") as request:
            select._submit(self.card, "describe", "k")
            panel.grow.set(4)
            request.call_args.args[-1](None, "")
        self.assertTrue(panel.dirty)
        self.assertIsNone(self.ws._selecting)
        self.service.start.assert_not_called()
        self.ws.panel.assert_not_called()
        self.ws.notice.assert_called_once()
        self.card.cleanup()

    def test_stale_draft_is_never_pasted_into_next_tab(self):
        select.refine(self.card)
        panel = self.ws._refiner
        panel.press(SimpleNamespace(x=110, y=40))
        panel.release(SimpleNamespace(x=120, y=65))
        self.pc["documentKey"] = "different"
        panel.submit()
        self.service.client.run.assert_not_called()
        self.assertFalse(panel.dirty)
        self.assertIsNone(panel.source)
        self.assertIsNone(panel.base)
        self.card.cleanup()

    def test_no_mask_starts_point_picker(self):
        self.pc.pop("selection")
        self.service.selection.matte = None
        select.refine(self.card)
        panel = self.ws._refiner
        self.assertEqual(panel.tool, "click")
        panel.press(SimpleNamespace(x=100, y=40))
        panel.submit()
        self.assertEqual(self.service.start.call_args.args[1]["action"], "click")
        self.card.cleanup()
