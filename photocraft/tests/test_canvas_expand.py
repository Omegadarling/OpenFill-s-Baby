# SPDX-License-Identifier: Apache-2.0
"""Geometry and withdrawn Expand controls. No editor or engine."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image

try:
    import tkinter as tk
except ImportError as exc:
    raise unittest.SkipTest("Tk unavailable") from exc

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT.parent / "gimp-openfill")]
from openfill_photocraft import canvas_expand as expand  # noqa: E402
from openfill_photocraft import ui  # noqa: E402


class FrameTests(unittest.TestCase):
    def test_margin_parser(self):
        self.assertEqual(expand._parse(("0", "0", "384", "8")), (0, 0, 384, 8))
        for each in ("", "1.0", "-50", "1e3", "99999", " 2", "4097"):
            self.assertIsNone(expand._parse(("0", "0", each, "0")))

    def test_drag_adds_space_and_never_crops(self):
        view = SimpleNamespace(scale=0.25)
        self.assertEqual(expand._drag(view, expand.ZERO, "right", 96, 0), (0, 0, 384, 0))
        self.assertEqual(expand._drag(view, expand.ZERO, "top-left", -8, -10), (32, 40, 0, 0))
        self.assertEqual(expand._drag(view, expand.ZERO, "top-left", 40, 40), expand.ZERO)
        self.assertEqual(expand.thumb_size((3200, 1600)), (640, 320))


class CardTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            raise unittest.SkipTest("Tk needs a display") from exc
        self.root.withdraw()
        self.addCleanup(self.dispose)
        self.pc = {"connected": True, "documentKey": "d", "document": {"width": 1536, "height": 1024}}
        service = Mock()
        service.busy.return_value = False
        service.layers = []
        service.app_for.return_value.settings.remote_fibo = True
        self.bar = SimpleNamespace(service=service, watcher=SimpleNamespace(snapshot=lambda: self.pc.copy()),
                                   call_soon=lambda fn, *args: fn(*args), fonts=ui.fonts(self.root))
        self.ws = SimpleNamespace(width=1200, draft={}, submit=Mock(), panel=Mock(), navigate=Mock(), notice=Mock(),
                                  drafts={"expand": tk.StringVar(self.root, "sky")})
        self.card = SimpleNamespace(ws=self.ws, bar=self.bar, body=tk.Frame(self.root))
        self.card.body.pack()
        load = patch.object(expand, "_thumbnail")
        self.load = load.start()
        self.addCleanup(load.stop)

    def dispose(self):
        self.root.update_idletasks()
        ui._cache.clear()
        ui.FONTS = None
        self.root.destroy()

    def test_controls_and_dispatch(self):
        panel = expand._Expand(self.card)
        self.load.call_args.args[2](Image.new("RGB", (320, 213), "blue"))
        self.root.update_idletasks()
        self.assertLessEqual(self.card.body.winfo_reqwidth(), 738)
        self.assertLessEqual(self.card.body.winfo_reqheight(), 292)
        self.assertIsNotNone(panel.photo)
        panel.values[2].set("384")
        self.assertIn("1920 × 1024 px", panel.size_label["text"])
        panel.step(0, 8)
        self.ws.submit.assert_not_called()
        panel.submit()
        self.ws.submit.assert_called_once_with(margins=(8, 0, 384, 0))
        panel.close()

    def test_steppers_and_action_fit_at_layout_boundary(self):
        def steppers(widget):
            for child in widget.winfo_children():
                if isinstance(child, tk.Button) and child["text"] in ("+", "−"):
                    yield child
                yield from steppers(child)

        for width in (420, 799, 800, 900):
            with self.subTest(width=width):
                self.ws.width = width
                panel = expand._Expand(self.card)
                self.root.update_idletasks()
                # Leave room for the card border and both workspace margins.
                self.assertLessEqual(self.card.body.winfo_reqwidth(), width - 14)
                buttons = list(steppers(self.card.body))
                self.assertEqual(len(buttons), 8)
                for button in buttons:
                    self.assertGreaterEqual(button.winfo_reqwidth(), 24)
                    self.assertGreaterEqual(button.winfo_reqheight(), 24)
                    self.assertEqual(str(button["takefocus"]), "1")
                buttons[-1].invoke()
                self.assertEqual(panel.margins(), (0, 0, 0, 8))
                buttons[-2].invoke()
                self.assertEqual(panel.margins(), expand.ZERO)
                self.ws.submit.assert_not_called()
                panel.close()
                for child in self.card.body.winfo_children():
                    child.destroy()

    def test_validation_and_document_switch(self):
        panel = expand._Expand(self.card)
        for invalid in ("0", "7", "oops", "-2"):
            panel.values[0].set(invalid)
            panel.submit()
        self.assertEqual(self.ws.notice.call_count, 4)
        panel.values[0].set("120")
        old = self.load.call_args.args[2]
        self.pc["documentKey"] = "e"
        panel.submit()
        self.ws.submit.assert_not_called()
        panel.refresh()
        old(Image.new("RGB", (320, 213), "red"))
        self.assertIsNone(panel.thumbnail)
        self.assertEqual(panel.margins(), expand.ZERO)
        panel.close()

    def test_compact_drag_and_destroy(self):
        self.ws.width = 600
        refresh = expand.build(self.card)
        panel = refresh.__self__
        self.root.update_idletasks()
        self.assertLessEqual(self.card.body.winfo_reqwidth(), 390)
        self.assertLessEqual(self.card.body.winfo_reqheight(), 292)
        x, y = expand.geometry.handle_points(panel.view)["right"]
        panel.press(SimpleNamespace(x=x, y=y))
        panel.release(SimpleNamespace(x=x + 16, y=y))
        self.assertGreater(panel.margins()[2], 0)
        self.ws.submit.assert_not_called()
        self.card.cleanup()
        self.load.call_args.args[2](Image.new("RGB", (320, 213), "blue"))
        self.assertIsNone(panel.thumbnail)
