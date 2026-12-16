# SPDX-License-Identifier: Apache-2.0
"""Withdrawn Tk surfaces with a fake editor, no network and no input to desktop windows."""

import gc
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

try:
    import tkinter as tk
except ImportError as exc:
    raise unittest.SkipTest("Tk not installed") from exc

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT.parent / "gimp-openfill")]
from openfill_photocraft import canvas_layout, ui  # noqa: E402
from openfill_photocraft.bar import Bar  # noqa: E402
from openfill_photocraft.canvas_strip import SIZES, moved  # noqa: E402
from openfill_photocraft.engine_routes import EngineRoutes  # noqa: E402
from openfill_photocraft.references import ReferenceImages  # noqa: E402
from openfill_photocraft.service import TEXTURE_REMOVAL  # noqa: E402
from openfill_photocraft.tether import Tether  # noqa: E402

from openfill.config import Settings  # noqa: E402


def event(x, y, dx=0, dy=0):
    return SimpleNamespace(x=x, y=y, x_root=100 + dx, y_root=200 + dy, state=0)


class ShortcutTests(unittest.TestCase):
    def setUp(self):
        self.keys = set()
        self.t = t = Tether.__new__(Tether)
        t.available = True
        t.hwnd = 11
        t.wintypes = SimpleNamespace(HWND=int)
        t.kernel32 = Mock()
        t.kernel32.GetCurrentThreadId.return_value = 4
        self.user = user = t.user32 = Mock()
        user.GetForegroundWindow.return_value = 11
        user.GetWindowThreadProcessId.return_value = 5
        user.IsIconic.return_value = False
        user.GetAsyncKeyState.side_effect = lambda k: 0x8000 if k in self.keys else 0

    def mock_editors(self):
        # Only simulated windows. Another PhotoCraft process has the larger canvas.
        sizes = {11: 800, 12: 1600, 13: 300, 14: 2000}
        self.owners = {11: 101, 12: 202, 13: 101, 14: 101}

        def thread_id(hwnd, pid):
            if pid is not None:
                pid.value = self.owners[hwnd]
            return 5

        def rect(hwnd, out):
            out.left = out.top = 0
            out.right = out.bottom = sizes[hwnd]
            return True

        t = self.t
        t.hwnd = 0
        t.ctypes = SimpleNamespace(WINFUNCTYPE=lambda *_: lambda fn: fn, byref=lambda obj: obj)
        t.wintypes = SimpleNamespace(BOOL=bool, HWND=int, LPARAM=int, DWORD=SimpleNamespace, RECT=SimpleNamespace)
        t._exe_of = Mock(return_value="PhotoCraft.exe")
        self.user.EnumWindows.side_effect = lambda visit, data: all(visit(h, data) for h in self.owners)
        self.user.IsWindow.return_value = True
        self.user.IsWindowVisible.return_value = True
        self.user.GetWindow.side_effect = lambda h, _: 11 if h == 14 else 0
        self.user.GetWindowThreadProcessId.side_effect = thread_id
        self.user.GetWindowRect.side_effect = rect

    def test_launched_editor_owns_canvas_and_shortcut_even_if_smaller(self):
        self.mock_editors()
        self.t.editor_pid = 101
        self.assertEqual(self.t.find(), 11)
        self.t._exe_of.assert_not_called()
        self.keys.update((0x11, 0xA4, 0x4F))
        self.assertTrue(self.t.toggle_pressed())
        self.user.GetForegroundWindow.return_value = 12
        self.user.GetAsyncKeyState.reset_mock()
        self.assertFalse(self.t.toggle_pressed())
        self.user.GetAsyncKeyState.assert_not_called()

    def test_reused_handle_cannot_take_shortcut_or_replace_missing_editor(self):
        self.mock_editors()
        self.t.editor_pid = 101
        self.assertEqual(self.t.find(), 11)
        self.owners[11] = 202
        self.keys.update((0x11, 0xA4, 0x4F))
        self.assertFalse(self.t.toggle_pressed())
        self.user.GetAsyncKeyState.assert_not_called()
        self.assertEqual(self.t.find(), 13)
        self.owners[13] = 202
        self.assertEqual(self.t.find(), 0)
        self.t._exe_of.assert_not_called()

    def test_attach_without_pid_keeps_largest_photocraft_window(self):
        self.mock_editors()
        self.assertEqual(self.t.find(), 12)
        self.t._exe_of.assert_any_call(12)

    def test_editor_and_tk_have_one_toggle_per_press(self):
        self.keys.update((0x11, 0xA4, 0x4F))
        self.assertTrue(self.t.toggle_pressed())
        self.assertFalse(self.t.toggle_pressed())
        self.keys.remove(0x4F)
        self.assertFalse(self.t.toggle_pressed())
        self.user.GetForegroundWindow.return_value = 12
        self.user.GetWindowThreadProcessId.return_value = 4
        self.keys.add(0x4F)
        self.assertTrue(self.t.toggle_pressed())

    def test_foreign_windows_minimized_and_altgr_never_toggle(self):
        self.keys.update((0x11, 0xA4, 0x4F))
        self.user.GetForegroundWindow.return_value = 300
        self.assertFalse(self.t.toggle_pressed())
        self.user.GetAsyncKeyState.assert_not_called()
        self.user.GetForegroundWindow.return_value = 11
        self.assertFalse(self.t.toggle_pressed())
        self.user.IsIconic.return_value = True
        self.assertFalse(self.t.toggle_pressed())
        self.user.IsIconic.return_value = False
        for extra in (0xA5, 0x10, 0x01, 0x5B, 0x5C):
            self.keys = {0x11, 0xA4, extra}
            self.assertFalse(self.t.toggle_pressed())
            self.keys.add(0x4F)
            self.assertFalse(self.t.toggle_pressed())
        self.keys = set()
        self.assertFalse(self.t.toggle_pressed())
        self.keys = {0x4F}
        self.assertFalse(self.t.toggle_pressed())


class CanvasTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(self.free_widgets)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        (folder / "bar.json").write_text('{"canvasEnabled":false,"collapsed":false,"canvasFolded":true}', encoding="utf-8")
        service = self.service = Mock()
        service.app.settings = Settings(remote_fibo=True, active_model="test")
        service.app.paths.config = folder / "openfill/config.json"
        service.app.source_label.return_value = "Studio"
        service.routes = EngineRoutes(service.app, folder)
        service.app_for.side_effect = service.routes.app_for
        service.engine = "ready"
        service.layers = []
        service.selection.grow_pixels = 6
        service.busy.return_value = False
        service.state.lock = threading.Lock()
        service.state.preview = None
        service.selection_preview.side_effect = ValueError("No preview for this test")
        service.state.snapshot.return_value = {"state": "idle", "variations": []}
        service.references = ReferenceImages()
        service.generate_references = ReferenceImages()
        service.reference_rows.side_effect = lambda mode="fill": (
            service.generate_references if mode == "generate" else service.references).rows()
        service.removal_advice.return_value = {
            "status": "ready", "method": TEXTURE_REMOVAL, "displayMethod": TEXTURE_REMOVAL,
            "key": "sel", "source": "test", "tip": "Repair the background.",
        }
        pc = self.pc = {
            "connected": True, "document": {"name": "Lake.pcraft", "width": 2000, "height": 1500},
            "selection": [120, 380, 300, 180], "selectionKey": "sel", "documentKey": "doc",
        }
        watcher = Mock()
        watcher.snapshot.return_value = pc
        refresher = Mock()
        refresher.get.return_value = {"comfy_ok": True, "models": {"fill": [], "remove": []},
                                      "rows": [], "active": "test", "source": "test"}
        native = tk.Tk

        def hidden(*a, **kw):
            try:
                w = native(*a, **kw)
            except tk.TclError as exc:
                raise unittest.SkipTest("Tk needs a display") from exc
            w.withdraw()
            self.addCleanup(self.dispose, w)
            return w

        def stub(*args, **kwargs):
            p = patch(*args, **kwargs)
            self.addCleanup(p.stop)
            return p.start()

        stub("tkinter.Tk", side_effect=hidden)
        stub("tkinter.Wm.deiconify")
        stub("openfill_photocraft.bar.Refresher", return_value=refresher)
        # The editor has no preview in these tests. Avoid a daemon thread
        # retaining the mock service and its Tk callbacks past teardown.
        stub("openfill_photocraft.canvas_expand._thumbnail", side_effect=lambda _svc, _key, done: done(None))
        stub("openfill_photocraft.ui.message")
        stub("openfill_photocraft.canvas_bar.work_area", side_effect=lambda r: r)
        self.tether = stub("openfill_photocraft.tether.Tether").return_value
        self.tether.available, self.tether.hwnd = True, 123
        self.tether.attach.return_value = True
        self.tether.rect.return_value = (0, 0, 1920, 1080)
        self.bar = Bar(service, watcher, "", folder)
        self.canvas = self.bar.canvas_bars
        self.assertTrue(self.canvas.active)

    def free_widgets(self):
        # Run last, after destroying the window and releasing the mocks.
        # Tk interpreter cycles must be collected here on their owning thread.
        for name in ("bar", "canvas", "service", "tether"):
            vars(self).pop(name, None)
        gc.collect()

    @staticmethod
    def dispose(root):
        root.update_idletasks()
        for job in root.tk.splitlist(root.tk.call("after", "info")):
            root.after_cancel(job)
        ui._cache.clear()
        ui.FONTS = None
        root.destroy()

    def test_default_paint(self):
        self.bar._update()
        self.canvas.sync()
        self.assertEqual(set(self.canvas.strips), set(SIZES))
        points = {n: s.point for n, s in self.canvas.strips.items()}
        self.assertTrue(canvas_layout.fits(self.canvas.bounds, SIZES, points))
        for s in self.canvas.strips.values():
            self.assertEqual(s.window.state(), "withdrawn")
            for item in s.cv.find_all():
                if s.cv.type(item) == "text":
                    x, y, right, bottom = s.cv.bbox(item)
                    self.assertTrue(x >= 0 and y >= 0 and right <= s.width and bottom <= s.height,
                                    s.cv.itemcget(item, "text"))
        self.assertEqual(self.canvas.strips["selection"].state.selection, "300 × 180 · Measure")
        self.service.start.assert_not_called()

    def test_selection_area_is_current_and_remains_legible(self):
        self.service.bridge.selection_area = ("doc", "0.9%")
        self.canvas.sync()
        badge = self.canvas.strips["selection"]
        self.assertEqual(badge.state.selection, "300 × 180 · 0.9%")
        self.assertIn("opacity", badge._tip(event(15, 10)))
        self.pc["documentKey"] = "another"
        self.canvas.sync()
        self.assertEqual(badge.state.selection, "300 × 180 · Measure")
        self.assertIn("measure", badge._tip(event(15, 10)))
        self.assertEqual(badge._hit(event(15, 10))[0], "refine")
        self.service.selection_preview.assert_not_called()

    def test_move_all_and_reset(self):
        for name, s in self.canvas.strips.items():
            s._down(event(11, 11))
            s._drag(event(11, 11, 15, 23))
            s._up(event(11, 11, 15, 23))
            self.assertIn(name, self.canvas.pins)
        self.service.start.assert_not_called()
        pins = dict(self.canvas.pins)
        self.assertEqual(json.loads(self.bar.settings_file.read_text(encoding="utf-8"))["canvasPins"], pins)
        self.tether.rect.return_value = (-1800, -200, 0, 820)
        self.canvas.sync()
        points = {n: s.point for n, s in self.canvas.strips.items()}
        self.assertTrue(canvas_layout.fits(self.canvas.bounds, SIZES, points))
        self.assertEqual(pins, self.canvas.pins)
        self.canvas.reset("remove")
        self.assertEqual(len(self.canvas.pins), 5)
        self.canvas.reset("engine", all_bars=True)
        self.assertFalse(self.canvas.pins)
        self.assertFalse(moved((0, 0), (3, 3)))

    def test_dragging_remove_never_submits(self):
        s = self.canvas.strips["remove"]
        s._down(event(541, 30))
        s._up(event(541, 30, 6, 0))
        self.service.start.assert_not_called()
        s._down(event(541, 30))
        s._up(event(541, 30))
        self.service.start.assert_called_once()
        kind, body = self.service.start.call_args.args
        self.assertEqual(kind, "fill")
        self.assertTrue(body["remove"])
        self.assertEqual(body["adviceKey"], "sel")
        self.assertEqual(body["removal"], TEXTURE_REMOVAL)

    def test_stale_and_missing_selection(self):
        self.pc["documentKey"] = "another"
        self.canvas.invoke("go", None, None)
        self.service.start.assert_not_called()
        self.pc["selection"] = None
        self.canvas.sync()
        self.assertFalse(self.canvas.strips["remove"].state.can_remove)
        self.assertIsNone(self.canvas.strips["selection"].point)
        self.pc.clear()
        self.canvas.sync()
        self.assertEqual({k for k, s in self.canvas.strips.items() if s.point}, {"operations", "engine"})

    def test_amount_picker_does_not_grow_until_clicked(self):
        self.canvas._amount(12)
        self.service.start.assert_not_called()
        self.canvas.invoke("grow", None, None)
        self.service.start.assert_called_once_with("select", {"action": "grow", "key": "doc", "pixels": 12})

    def test_hide_during_drag_restores_button_without_pinning_or_submitting(self):
        from openfill_photocraft import canvas_widgets as cw

        ws = self.canvas
        ws.panel("engine")
        card = ws.side
        button = cw.button(card.body, "Action", self.service.start)
        pins = dict(ws.pins)
        for state in ("normal", "disabled"):
            button.configure(state=state)
            down = event(2, 2)
            down.widget = button
            card.down(down)
            card.motion(event(2, 2, dx=17))
            self.assertEqual(button["state"], "disabled")
            self.bar.toggle_gui()
            self.bar.toggle_gui()
            card.up(down)
            self.assertEqual(button["state"], state)
            self.assertIsNone(card.press)
            self.assertEqual(ws.pins, pins)
        self.service.start.assert_not_called()

    def test_mac_multiline_method_button_with_current_tk(self):
        from openfill_photocraft import canvas_widgets as cw

        b = cw._AquaButton(self.bar.root, text="Automatic", command=self.service.start, enabled=True,
                           bg=cw.ACTIVE, fg=cw.MINT, font=self.bar.fonts.body)
        b.configure(anchor="w", width=32)
        b.configure(text="Automatic\nChoose from available methods", justify="left")
        self.assertEqual(b["anchor"], "w")
        self.assertIn("Choose from", b["text"])
        self.service.start.assert_not_called()

    def test_mac_menu_navigates_without_starting_or_interrupting_a_job(self):
        from openfill_photocraft import mac_menu

        mac_menu.activate(self.bar, "generate")
        self.assertEqual(self.canvas.mode, "generate")
        self.service.busy.return_value = True
        mac_menu.activate(self.bar, "remove")
        self.assertEqual(self.canvas.mode, "generate")
        self.service.busy.return_value = False
        mac_menu.activate(self.bar, "remove")
        self.assertEqual(self.canvas.mode, "remove")
        self.service.start.assert_not_called()

    def test_mac_add_server_reuses_form_and_preserves_routes(self):
        from openfill_photocraft import mac_menu

        def fields(parent):
            return [child for widget in parent.winfo_children()
                    for child in ([widget] if isinstance(widget, tk.Entry) else fields(widget))]

        before = self.service.routes.describe()
        mac_menu.activate(self.bar, "server")
        self.assertEqual(self.canvas.side_key, "engine")
        inputs = fields(self.canvas.side.body)
        self.assertEqual(len(inputs), 2)
        inputs[0].insert(0, "example.local")
        mac_menu.activate(self.bar, "server")
        self.assertEqual(inputs, fields(self.canvas.side.body))
        self.assertEqual(inputs[0].get(), "example.local")
        self.assertEqual(self.service.routes.describe(), before)

    def test_nav_does_not_start_a_removal(self):
        with patch.object(self.bar.root, "deiconify") as show:
            for action in ("generate", "fill", "select", "expand", "remove"):
                self.canvas.invoke(action, None, None)
                self.assertTrue(self.canvas.active)
                self.assertEqual(self.canvas.mode, action)
                if action != "remove":
                    self.assertEqual(self.canvas.main.name, action)
                    self.assertEqual(self.canvas.main.window.state(), "withdrawn")
            show.assert_not_called()
        self.service.start.assert_not_called()

    def test_shadow_switch_updates_shared_option(self):
        old = self.bar.remove_cast.get()
        self.canvas.invoke("cast", None, None)
        self.assertEqual(self.bar.remove_cast.get(), not old)
        self.assertEqual(self.bar.api.option("removeCast", old), not old)

    def test_joey_keeps_a_keyboard_target_on_aqua(self):
        bar = self.bar
        with patch.object(bar, "_aqua_toggle", object()), patch.object(bar.pill_canvas, "focus_set") as focus:
            bar.hide()
            focus.assert_called_once_with()
            if sys.platform == "darwin":
                self.assertFalse(bar.pill.overrideredirect())
            bar.toggle_gui()
            self.assertFalse(bar.gui_hidden)
            self.service.start.assert_not_called()

    def test_joey_and_hotkey_suspend_without_recreating_controls(self):
        bar, ws = self.bar, self.canvas
        ws.navigate("generate")
        ws.drafts["generate"].set("keep this prompt")
        ws.panel("advanced")
        main, side = ws.main, ws.side
        strip = ws.strips["operations"]
        point, pins = strip.point, dict(ws.pins)
        self.assertEqual(strip._hit(event(22, 21))[0], "visibility")
        chord = "Control+Option+O" if sys.platform == "darwin" else "Ctrl+Alt+O"
        self.assertIn(chord, strip._tip(event(22, 21)))
        self.assertEqual(strip._hit(event(64, 21))[0], "visibility")
        strip._down(event(21, 20))
        strip._up(event(21, 20))
        self.assertTrue(bar.gui_hidden)
        self.assertTrue(ws.active)
        self.assertFalse(bar.canvas_waiting)
        self.assertEqual(int(bar.pill_canvas.cget("width")), 42)
        self.assertTrue(all(s.point is None for s in ws.strips.values()))
        self.assertIsNone(side.point)
        self.assertIsNone(main.point)
        ws.sync()
        self.assertIsNone(strip.point)
        self.tether.toggle_pressed.return_value = True
        bar._drain()
        self.assertFalse(bar.gui_hidden)
        self.assertIs(ws.side, side)
        self.assertIs(ws.main, main)
        self.assertIsNotNone(main.point)
        self.assertIsNotNone(side.point)
        self.assertEqual(ws.drafts["generate"].get(), "keep this prompt")
        self.assertEqual(strip.point, point)
        self.assertEqual(ws.pins, pins)
        self.assertEqual(int(bar.pill_canvas.cget("width")), 42)
        self.service.start.assert_not_called()

    def test_hidden_joey_follows_editor_and_click_restores_during_pending_work(self):
        bar, ws = self.bar, self.canvas
        ws.pending = True
        bar.toggle_gui()
        self.tether.rect.return_value = (-1600, 10, -60, 900)
        bar._follow()
        self.assertTrue(bar.gui_hidden)
        self.assertTrue(0 <= bar._joey_offset[0] <= 1498)
        bar._pill_grab = (100, 200, 10, 10)
        bar._pill_release(event(2, 2))
        self.assertFalse(bar.gui_hidden)
        self.assertTrue(ws.pending)
        self.assertTrue(ws.active)
        self.service.cancel.assert_not_called()
        self.service.start.assert_not_called()

    def test_joey_drag_and_menu_reopen(self):
        ws, bar = self.canvas, self.bar
        self.tether.rect.return_value = (0, 0, 970, 650)
        ws.sync()
        strip = ws.strips["operations"]
        self.assertEqual(strip._hit(event(22, 20))[0], "visibility")
        strip._down(event(22, 20))
        strip._up(event(22, 20, 40, 5))
        self.assertFalse(bar.gui_hidden)
        bar.toggle_gui()
        self.assertTrue(bar.gui_hidden)
        bar.show("models")
        self.assertFalse(bar.gui_hidden)
        self.assertEqual(ws.side_key, "models")
        self.service.start.assert_not_called()

    def test_name_and_engine_close_use_the_same_joey(self):
        bar, ws = self.bar, self.canvas
        ws.navigate("fill")
        ws.drafts["fill"].set("a new skyline")
        field = ws.main.field
        for name, x in (("operations", 64), ("engine", 187)):
            strip = ws.strips[name]
            strip._down(event(x, 23))
            strip._up(event(x, 23))
            self.assertTrue(bar.gui_hidden)
            self.assertTrue(all(s.point is None for s in ws.strips.values()))
            bar._pill_press(event(10, 10))
            bar._pill_release(event(10, 10))
            self.assertFalse(bar.gui_hidden)
            self.assertIs(ws.main.field, field)
            self.assertEqual(ws.drafts["fill"].get(), "a new skyline")
        self.service.start.assert_not_called()

    def test_resize_preserves_prompt_editing_state(self):
        ws = self.canvas
        for mode in ("generate", "fill", "expand"):
            with self.subTest(mode=mode):
                self.tether.rect.return_value = (0, 0, 900, 925)
                ws.navigate(mode)
                ws.drafts[mode].set("abcdefghij" * 40)
                window, field = ws.main.window, ws.main.field
                field.icursor(77)
                field.selection_from(45)
                field.selection_to(77)
                field.xview(40)
                for width in (899, 799, 559, 800):
                    self.tether.rect.return_value = (0, 0, width, 925)
                    ws.sync()
                    self.assertIs(ws.main.window, window)
                    new = ws.main.field
                    if width in (899, 559):
                        self.assertIs(new, field)
                    self.assertEqual(new.index("insert"), 77)
                    self.assertEqual(new.index("anchor"), 45)
                    self.assertEqual((new.index("sel.first"), new.index("sel.last")), (45, 77))
                    self.assertEqual(new.index("@0"), 40)
                    field = new
        self.service.start.assert_not_called()

    def test_resize_keeps_selection_request_until_real_navigation(self):
        from openfill_photocraft import canvas_select

        ws = self.canvas
        ws.navigate("select")
        self.bar.select_view_panel.query.set("green suitcase")
        key = self.pc["documentKey"]
        with patch.object(canvas_select, "_run") as run:
            canvas_select._submit(ws.main, "describe", key)
            ready = run.call_args.args[-1]
            card = ws.main
            request = ws._selecting
            card.field.icursor(5)
            card.field.selection_range(2, 5)
            self.tether.rect.return_value = (0, 0, 799, 925)
            ws.sync()
            self.assertIs(card, ws.main)
            self.assertIs(ws._selecting, request)
            self.assertEqual((card.field.get(), card.field.index("insert")), ("green suitcase", 5))
            self.assertEqual((card.field.index("sel.first"), card.field.index("sel.last")), (2, 5))
            ready(None, "")
            self.service.start.assert_called_once_with("select", request)
            self.assertIsNone(ws._selecting)
            self.service.start.reset_mock()
            canvas_select._submit(ws.main, "describe", key)
            ready = run.call_args.args[-1]
            ws.navigate("generate")
            self.assertIsNone(ws._selecting)
            ready(None, "")
            self.service.start.assert_not_called()

    def test_resize_preserves_numeric_edits_on_the_same_field(self):
        ws = self.canvas
        ws.target = "image"
        for mode, values in (("generate", ("1.87",)), ("expand", ("128", "256", "384", "512"))):
            ws.navigate(mode)
            for index, value in enumerate(values):
                with self.subTest(mode=mode, index=index):
                    field = ws.main.numeric_fields[index]
                    field.delete(0, "end")
                    field.insert(0, value)
                    field.selection_from(1)
                    field.selection_to(3)
                    field.icursor(2)
                    self.tether.rect.return_value = (0, 0, 799 if ws.width >= 800 else 900, 925)
                    with patch.object(ws.main.window, "focus_get", return_value=field), \
                            patch.object(tk.Entry, "focus_set", autospec=True) as focus:
                        ws.sync()
                    new = ws.main.numeric_fields[index]
                    self.assertIsNot(new, field)
                    focus.assert_called_once_with(new)
                    self.assertEqual((new.get(), new.index("insert")), (value, 2))
                    self.assertEqual((new.index("sel.first"), new.index("sel.last")), (1, 3))
        self.service.start.assert_not_called()

    def test_expand_incomplete_margins_survive_resize_and_navigation_for_same_document(self):
        ws = self.canvas
        ws.navigate("expand")
        panel = ws.main.refresh.__self__
        panel.values[0].set("128")
        panel.values[0].set("")
        panel.values[2].set("256")
        self.tether.rect.return_value = (0, 0, 799, 925)
        ws.sync()
        self.assertIsNone(ws.main.refresh.__self__.margins())
        ws.navigate("fill")
        ws.navigate("expand")
        panel = ws.main.refresh.__self__
        self.assertEqual([v.get() for v in panel.values], ["", "0", "256", "0"])
        with patch.object(ws, "submit") as submit:
            panel.submit()
            submit.assert_not_called()
            panel.values[0].set("0")
            panel.submit()
            submit.assert_called_once_with(margins=(0, 0, 256, 0))
        self.pc["documentKey"] = "other"
        ws.sync()
        self.assertEqual(ws.main.refresh.__self__.margins(), (0, 0, 0, 0))

    def test_completion_never_reopens_hidden_controls(self):
        bar, ws = self.bar, self.canvas
        ws.fold()
        self.service.layers = ["ready"]
        self.service.state.snapshot.return_value.update(state="done", variations=["result"])
        with patch.object(bar, "_update_job"):
            bar._tick()
        self.assertTrue(bar.gui_hidden)
        self.assertFalse(bar.canvas_waiting)
        self.assertTrue(all(s.point is None for s in ws.strips.values()))
        self.assertEqual(bar.root.state(), "withdrawn")
        self.service.layers = []
        self.service.state.snapshot.return_value.update(state="idle", variations=[])
        bar.show("panel")
        self.assertTrue(ws.active)
        self.assertFalse(bar.gui_hidden)
        self.service.start.assert_not_called()

    def test_layout_failure_recovers_to_canvas_via_joey(self):
        bar, ws = self.bar, self.canvas
        with patch.object(ws, "_layout", side_effect=RuntimeError("lost window")), patch("traceback.print_exc"):
            ws.sync()
        self.assertTrue(bar.gui_hidden)
        self.assertFalse(ws.active)
        self.assertEqual(bar.root.state(), "withdrawn")
        bar.toggle_gui()
        self.assertTrue(ws.active)
        self.assertFalse(bar.gui_hidden)
        self.assertIsNotNone(ws.strips["operations"].point)

    def test_menu_routes_do_not_reveal_a_second_window(self):
        bar, ws = self.bar, self.canvas
        bar.show("txt2img")
        self.assertEqual(ws.mode, "generate")
        bar.show("settings")
        self.assertEqual(ws.side_key, "settings")
        buttons = [b.cget("text") for b in ws.side.body.winfo_children() if isinstance(b, tk.Button)]
        self.assertNotIn("Classic panel", buttons)
        self.assertTrue(any("Generation" in b for b in buttons))
        bar.show("unknown")
        self.assertEqual(bar.root.state(), "withdrawn")
        self.service.start.assert_not_called()

    def test_new_panels_drag_and_close(self):
        ws = self.canvas
        for name in ("view", "method", "pixels", "settings", "layout", "engine", "models", "reconnect"):
            ws.panel(name)
            self.assertTrue(ws.active)
            group = ws.side
            ws.drag(group, (710, 360))
            ws.pin(group)
            self.assertIn("panel:" + name, ws.pins)
            self.assertEqual(group.window.state(), "withdrawn")
            group.close()
            self.assertIsNone(ws.side)
        self.service.start.assert_not_called()

    def test_variation_press_with_small_motion_keeps_card_in_place(self):
        ws = self.canvas
        for mode in ("generate", "fill"):
            ws.navigate(mode)
            card = ws.main
            start, pins = card.point, dict(ws.pins)
            buttons = {b["text"]: b for b in self._widgets(card.body, tk.Button) if b["text"].isdigit()}
            self.assertEqual(set(buttons), set("12345"))
            for n in (4, 2, 5, 1, 3):
                button = buttons[str(n)]
                down, shift = event(12, 13), event(18, 13, dx=6)
                down.widget = shift.widget = button
                card.down(down)
                card.motion(shift)
                self.assertEqual(card.point, start)
                self.assertIsNone(card.press)
                button.invoke()
                card.up(shift)
                self.assertEqual(self.bar.variations.get(), n)
                self.assertEqual(ws.pins, pins)
        self.service.start.assert_not_called()

    def test_single_result_edit_keeps_requested_count_for_other_methods(self):
        from openfill_photocraft import canvas_widgets as cw
        from openfill_photocraft.edit_plan import AUTO_EDIT

        ws, bar = self.canvas, self.bar
        ws.navigate("fill")
        bar.pick_variations(4)
        buttons = {b["text"]: b for b in self._widgets(ws.main.body, tk.Button) if b["text"].isdigit()}
        for model in ("lama-big", "mat-places512"):
            with patch.object(bar, "_model", return_value=model):
                ws.main.refresh()
                self.assertEqual(bar.variation_count("fill"), 1)
                self.assertEqual(buttons["1"]["bg"], cw.MINT)
                self.assertTrue(all(str(b["state"]) == "disabled" for b in buttons.values()))
                buttons["2"].invoke()
                self.assertEqual(bar.variations.get(), 4)
                self.assertEqual(bar.variation_count("generate"), 4)
        with patch.object(bar, "_model", return_value=AUTO_EDIT):
            ws.main.refresh()
            self.assertEqual(bar.variation_count("fill"), 4)
            self.assertEqual(buttons["4"]["bg"], cw.MINT)
            self.assertTrue(all(str(b["state"]) != "disabled" for b in buttons.values()))
            self.assertIn("Automatic", buttons["1"].tip_text(None))
        self.service.start.assert_not_called()

    def test_variation_buttons_commit_without_submitting(self):
        from openfill_photocraft import canvas_widgets as cw

        ws = self.canvas
        for mode in ("fill", "generate"):
            ws.navigate(mode)
            buttons = {b["text"]: b for b in self._widgets(ws.main.body, tk.Button) if b["text"].isdigit()}
            self.assertEqual(set(buttons), set("12345"))
            for n in (5, 1, 4, 2, 3, 5):
                buttons[str(n)].invoke()
                self.assertEqual(self.bar.variations.get(), n)
                self.assertEqual(self.bar.prefs["variations"], n)
                self.assertEqual([k for k, b in buttons.items() if b.cget("bg") == cw.MINT], [str(n)])
            self.service.start.assert_not_called()
        ws.drafts["generate"].set("A flowering tree")
        self.bar.go.disabled = False
        ws.submit()
        self.assertEqual(self.service.start.call_args.args[1]["variations"], 5)

    def test_hidden_batch_size_does_not_multiply_removals_or_outpaints(self):
        from openfill_photocraft import canvas_bar

        ws, bar = self.canvas, self.bar
        ws.navigate("generate")
        bar.pick_variations(5)
        ws.navigate("expand")
        bar.go.disabled = False
        with patch.object(bar.settings_view, "generation_options", return_value={}):
            ws.submit(margins=(128, 0, 0, 0))
        self.assertEqual(self.service.start.call_args.args[1]["variations"], 1)
        ws.navigate("remove")
        name = next(n for n, i in bar._model_ids.items() if i == TEXTURE_REMOVAL)
        for method in (name, "Automatic"):
            ws._method(method)
            self.service.start.reset_mock()
            self.assertEqual(canvas_bar.describe(bar, self.pc, ws.pixels, False).count, "1 variation")
            ws.submit()
            self.service.start.assert_called_once()
            body = self.service.start.call_args.args[1]
            self.assertTrue(body["remove"])
            self.assertEqual(body["variations"], 1)
        ws.navigate("generate")
        self.assertEqual(bar.variations.get(), 5)
        self.assertEqual(bar.prefs["variations"], 5)

    def test_windows_menu_commands_survive_popup_return_until_idle(self):
        from openfill_photocraft.canvas_engine import _pick

        def buttons(parent):
            for child in parent.winfo_children():
                if isinstance(child, tk.Button):
                    yield child
                yield from buttons(child)

        def select(button, index):
            # Windows queues the selected command after tk_popup returns.
            with patch.object(tk.Menu, "tk_popup", autospec=True) as popup:
                button.invoke()
            menu = popup.call_args.args[0]
            self.assertTrue(menu.winfo_exists())
            menu.invoke(index)
            self.bar.root.update_idletasks()
            self.assertFalse(menu.winfo_exists())

        ws = self.canvas
        ws.navigate("generate")
        destination = next(b for b in buttons(ws.main.body) if b["text"].startswith("New layer"))
        select(destination, 0)
        self.assertEqual(ws.target, "image")

        picked = []
        button = _pick(ws.main.body, "Engine", [("Local", "local"), ("Studio", "studio")], picked.append)
        select(button, 1)
        self.assertEqual(picked, ["studio"])

    def _widgets(self, parent, kind):
        for child in parent.winfo_children():
            if isinstance(child, kind):
                yield child
            yield from self._widgets(child, kind)

    def test_advanced_values_survive_reference_and_model_links(self):
        ws = self.canvas
        ws.navigate("generate")
        ws.panel("advanced")
        seed, avoid = self._widgets(ws.side.body, tk.Entry)
        seed.delete(0, "end")
        seed.insert(0, "74")
        avoid.insert(0, "snow")
        next(b for b in self._widgets(ws.side.body, tk.Button) if b["text"].startswith("Reference images")).invoke()
        self.assertEqual(ws.side_key, "references")
        self.assertEqual(ws.settings["generate"], {"seed": 74, "negative": "snow"})
        ws.panel("advanced")
        seed, avoid = self._widgets(ws.side.body, tk.Entry)
        self.assertEqual((seed.get(), avoid.get()), ("74", "snow"))
        seed.insert("end", "1")
        next(b for b in self._widgets(ws.side.body, tk.Button) if b["text"].endswith("▾")).invoke()
        self.assertEqual(ws.side_key, "method")
        self.assertEqual(ws.settings["generate"]["seed"], 741)

    def test_submit_uses_visible_advanced_values_after_hiding_gui(self):
        ws = self.canvas
        ws.navigate("generate")
        ws.drafts["generate"].set("A flowering tree")
        ws.panel("advanced")
        card = ws.side
        seed, avoid = self._widgets(card.body, tk.Entry)
        seed.delete(0, "end")
        seed.insert(0, "0")
        avoid.insert(0, "snow")
        self.bar.toggle_gui()
        self.assertFalse(ws.settings["generate"])
        self.bar.toggle_gui()
        self.assertIs(ws.side, card)
        self.bar.go.disabled = False
        ws.submit()
        kind, body = self.service.start.call_args.args
        self.assertEqual((kind, body["seed"], body["negative"]), ("generate", 0, "snow"))

    def _open_mask(self, mode="select"):
        from PIL import Image

        self.canvas.navigate(mode)
        service = self.service
        service.selection_preview.side_effect = None
        service.selection.key = service.selection.matte_key = self.pc["documentKey"]
        service.selection.source = Image.new("RGB", (200, 100), "blue")
        service.selection.matte = Image.new("L", (200, 100), 0)
        self.bar._quick_remove = self.pc["selectionKey"]
        with patch("openfill_photocraft.canvas_select._run", side_effect=lambda card, work, ready: ready(work(), "")):
            self.canvas.invoke("refine", None, None)
        self.assertFalse(self.bar._quick_remove)
        return self.canvas._refiner

    def test_mask_strokes_survive_navigation_and_editor_remove(self):
        from openfill_photocraft import mac_menu

        panel = self._open_mask()
        ws = self.canvas
        for x in (100, 120, 130):
            point = SimpleNamespace(x=x, y=60)
            panel.press(point)
            panel.release(point)
        ws.panel("settings")
        self.assertIsNotNone(ws.toast)
        self.assertFalse(ws.navigate("generate"))
        mac_menu.activate(self.bar, "server")
        self.bar.show("remove")
        self.bar.toggle_gui()
        self.bar.toggle_gui()
        self.assertEqual((ws.mode, ws.side_key), ("select", "refine"))
        self.assertIs(ws._refiner, panel)
        self.assertEqual(len(panel.strokes), 3)
        self.assertFalse(self.bar._quick_remove)
        self.service.start.assert_not_called()
        panel.reset()
        self.assertTrue(ws.navigate("remove"))
        self.assertIsNone(ws._refiner)

    def test_mask_slider_protects_remove_and_editor_actions_until_explicit_close(self):
        panel = self._open_mask("remove")
        panel.feather.set(2)
        ws = self.canvas
        with patch.object(ws, "_editor") as editor, patch.object(self.bar, "generate") as generate:
            for action in ("undo", "redo", "add", "subtract", "grow", "go"):
                ws.invoke(action, None, None)
            ws.submit()
            self.bar.show("remove")
            self.assertFalse(self.bar._quick_remove)
            editor.assert_not_called()
            generate.assert_not_called()
            self.service.start.assert_not_called()
            ws.invoke("edges", None, None)
            editor.assert_called_once_with("edges", self.pc["documentKey"])
        self.assertEqual(panel.feather.get(), 2)
        ws.side.close()
        self.assertIsNone(ws._refiner)
        ws.panel("settings")
        self.assertEqual(ws.side_key, "settings")

    def test_mask_waits_for_apply_and_preserves_failed_draft(self):
        from openfill_photocraft import canvas_select

        panel = self._open_mask()
        ws = self.canvas
        panel.grow.set(5)
        with patch.object(canvas_select, "_run") as worker:
            panel.submit()
            self.assertTrue(panel.saving)
            ws.side.close()
            ws.panel("settings")
            self.assertFalse(ws.navigate("remove"))
            self.assertIs(ws._refiner, panel)
            worker.call_args.args[-1](None, "Editor unavailable")
            self.assertFalse(panel.saving)
            self.assertTrue(panel.dirty)
            panel.submit()
            worker.call_args.args[-1](None, "")
        self.assertIsNone(ws._refiner)
        self.assertTrue(ws.navigate("fill"))

    def test_changed_document_does_not_block_switch_from_refine(self):
        panel = self._open_mask()
        panel.grow.set(5)
        self.pc["documentKey"] = "other"
        self.assertTrue(self.canvas.navigate("remove"))
        self.assertIsNone(self.canvas._refiner)
        self.service.start.assert_not_called()

    def test_bad_seed_blocks_navigation_and_submit_until_cancelled(self):
        ws = self.canvas
        ws.navigate("generate")
        ws.drafts["generate"].set("A flowering tree")
        ws.settings["generate"] = {"seed": 74, "negative": "snow"}
        ws.panel("advanced")
        card = ws.side
        seed, avoid = self._widgets(card.body, tk.Entry)
        seed.insert("end", "x")
        avoid.delete(0, "end")
        self.bar.go.disabled = False
        ws.submit()
        self.service.start.assert_not_called()
        ws.panel("method")
        ws.navigate("fill")
        self.assertIs(ws.side, card)
        self.assertEqual(ws.mode, "generate")
        self.assertEqual(ws.settings["generate"], {"seed": 74, "negative": "snow"})
        card.close()
        ws.navigate("fill")
        self.assertEqual(ws.mode, "fill")
        self.assertEqual(ws.settings["generate"], {"seed": 74, "negative": "snow"})

    def test_advanced_edit_strength_stays_with_edit(self):
        ws = self.canvas
        ws.navigate("fill")
        ws.panel("advanced")
        next(self._widgets(ws.side.body, tk.Checkbutton)).select()
        next(self._widgets(ws.side.body, tk.Scale)).set(0.48)
        ws.navigate("generate")
        self.assertAlmostEqual(ws.settings["fill"]["strength"], 0.48)
        self.assertNotIn("strength", ws.settings["generate"])

    def test_pin_button_matches_panel_behavior(self):
        ws = self.canvas
        ws.panel("settings")
        self.assertFalse(hasattr(ws.side, "pin_button"))
        ws.panel("layout")
        layout = ws.side
        layout.pin_button.invoke()
        ws.navigate("generate")
        self.assertIs(ws.side, layout)
        ws.panel("method")
        ws.side.pin_button.invoke()
        ws.navigate("fill")
        self.assertIsNone(ws.side)

    def test_prompt_settings_and_expansion_are_distinct(self):
        ws = self.canvas
        ws.navigate("generate")
        ws.drafts["generate"].set("Pine tree on a hill")
        for name in ("advanced", "history"):
            ws.panel(name)
            self.assertTrue(ws.active)
            ws.side.close()
        ws.navigate("fill")
        ws.panel("references")
        self.assertTrue(ws.active)
        self.assertFalse(ws.drafts["fill"].get())
        ws.drafts["fill"].set("Add wispy clouds")
        ws.navigate("generate")
        self.assertEqual(ws.drafts["generate"].get(), "Pine tree on a hill")
        self.bar.go.disabled = False
        ws.target = "image"
        self.bar.refresher.get()["rows"] = [{"id": "test", "name": "Studio", "template": "sdxl_edit"}]
        self.bar._model_ids = {"Studio": "test"}
        self.bar.model_choice.set("Studio")
        ws.settings["generate"] = {"seed": 74, "negative": "snow"}
        ws.submit()
        kind, body = self.service.start.call_args.args
        self.assertEqual(kind, "generate")
        self.assertTrue(body["_canvas_request"].new_image)
        self.assertEqual((body["seed"], body["negative"]), (74, "snow"))
        self.assertEqual((body["width"], body["height"]), (1024, 1024))
        ws.navigate("expand")
        self.bar.go.disabled = False
        with patch.object(self.bar.settings_view, "generation_options", return_value={}):
            ws.submit(margins=(0, 0, 288, 0))
        kind, body = self.service.start.call_args.args
        self.assertEqual(kind, "fill")
        self.assertEqual(body["_canvas_request"].margins, (0, 0, 288, 0))

    def test_generate_reference_card_limits_order_visibility_and_destination(self):
        from openfill_photocraft.web import Api
        from PIL import Image

        def buttons(parent):
            for child in parent.winfo_children():
                if isinstance(child, tk.Button):
                    yield child
                yield from buttons(child)

        ws = self.canvas
        self.bar.api = Api(self.service)
        facts = self.bar.refresher.get()
        facts["models"]["txt2img"] = [("test", "Painter"), ("basic", "Basic")]
        facts["rows"] = [
            {"id": ident, "name": name, "active": ident == "test", "installed": True, "runnable": True,
             "partial": [], "template": "qwen21_edit", "generateReferenceLimit": 2 if ident == "test" else 0, "generateReferenceSyntax": "<imageN>"}
            for ident, name in facts["models"]["txt2img"]]
        file = self.service.app.paths.config.parent.parent / "sample.png"
        Image.new("RGB", (12, 12), "red").save(file)
        self.service.generate_references.add_files([file])
        self.service.references.add_files([file, file])
        ws.navigate("generate")
        ws.drafts["generate"].set("Use <image1> as a style reference.")
        self.assertLessEqual(ws.main.body.winfo_reqwidth(), 850)
        next(b for b in buttons(ws.main.body) if b["text"] == "Reference · 1").invoke()
        self.assertEqual(ws.side_key, "references")
        self.assertLessEqual(ws.side.body.winfo_reqwidth(), 405)
        self.assertEqual(self.bar.references.token(0), "<image1>")
        long_file = file.with_name("second-reference-with-a-very-long-descriptive-filename.png")
        Image.new("RGB", (12, 12), "blue").save(long_file)
        self.service.generate_references.add_files([long_file])
        self.bar._fill_models()
        ws.sync()
        self.assertLessEqual(ws.side.body.winfo_reqwidth(), 405)
        next(b for b in buttons(ws.side.body) if b["text"] == "↓").invoke()
        ws.sync()
        self.assertEqual(self.service.generate_references.rows()[0]["name"], long_file.name)
        next(b for b in buttons(ws.side.body) if b["text"] == "×").invoke()
        ws.sync()
        self.assertEqual([row["name"] for row in self.service.generate_references.rows()], [file.name])
        ws.target = "image"
        ws.submit()
        self.assertTrue(self.service.start.call_args.args[1]["useReferences"])
        self.assertTrue(self.service.start.call_args.args[1]["_canvas_request"].new_image)
        ws.target = "auto"
        ws.submit()
        self.assertTrue(self.service.start.call_args.args[1]["useReferences"])
        self.assertFalse(self.service.start.call_args.args[1]["_canvas_request"].new_image)
        self.bar._model_picked("Basic")
        ws.sync()
        self.assertTrue(self.bar.go.disabled)
        self.assertEqual(str(next(b for b in buttons(ws.side.body) if b["text"] == "+ Add image")["state"]), "disabled")
        next(b for b in buttons(ws.side.body) if b["text"] == "Clear list").invoke()
        self.assertEqual(self.service.generate_references.rows(), [])
        self.assertEqual(len(self.service.references.rows()), 2)
        self.assertFalse(self.bar.go.disabled)

    def test_prompt_width_at_compact_boundary(self):
        ws = self.canvas
        for width in (420, 799, 800):
            self.tether.rect.return_value = (0, 0, width, 880)
            ws.sync()
            for mode in ("generate", "fill"):
                with self.subTest(width=width, mode=mode):
                    ws.navigate(mode)
                    ws.sync()
                    self.assertEqual(ws.width, width)
                    self.assertEqual(ws.mode, mode)
                    self.assertLessEqual(ws.main.body.winfo_reqwidth(), width - 14)

    def test_unavailable_panels_explain_progress_and_review_without_closing_compare(self):
        from openfill_photocraft import mac_menu

        ws, service = self.canvas, self.service
        state = service.state.snapshot.return_value
        for running in (True, False):
            service.busy.return_value = running
            if running:
                state.update(state="running", fraction=0.3, elapsed=4, text="Painting", kind="fill",
                             title="Edit", previewSeq=1)
                reason = "Wait for the current operation"
            else:
                service.layers = [SimpleNamespace(label="Edit")]
                state.update(state="done", variations=["Edit"], variationSet=1, shown=0)
                reason = "Keep or discard"
            ws.sync()
            self.assertEqual(ws.main.name, "progress" if running else "results")
            ws.invoke("settings", None, None)
            self.assertIsNone(ws.side)
            self.assertIn(reason, next(self._widgets(ws.toast.body, tk.Label))["text"])
            with patch("openfill_photocraft.canvas_results.threading.Thread"):
                ws.panel("compare")
                compare = ws.side
                self.assertIsNotNone(compare)
                mac_menu.activate(self.bar, "server")
                self.assertIs(ws.side, compare)
                self.assertIn(reason, next(self._widgets(ws.toast.body, tk.Label))["text"])
                compare.close()
            self.assertIsNone(ws.side)
        service.layers = []
        state.update(state="idle", variations=[])
        ws.panel("engine")
        self.assertEqual(ws.side_key, "engine")
        self.assertIsNotNone(ws.side)
        service.start.assert_not_called()

    def test_compact_mode_and_progress(self):
        ws = self.canvas
        self.tether.rect.return_value = (0, 0, 820, 640)
        ws.sync()
        self.assertEqual(ws.strips["operations"].width, 264)
        self.assertEqual(ws.strips["remove"].width, 401)
        self.service.state.snapshot.return_value.update(
            state="running", fraction=0.3, elapsed=4, text="Painting", kind="fill", title="Edit")
        self.service.busy.return_value = True
        ws.sync()
        self.assertTrue(ws.active)
        self.assertEqual(ws.main.name, "progress")
        self.assertIsNone(ws.strips["remove"].point)
        ws.navigate("generate")
        self.assertEqual(ws.mode, "remove")
        self.service.busy.return_value = False
        self.service.state.snapshot.return_value["state"] = "done"
        ws.sync()
        self.assertIsNone(ws.main)
        self.assertIsNotNone(ws.strips["remove"].point)

    def test_tiny_host(self):
        bar, ws = self.bar, self.canvas
        ws.navigate("generate")
        main = ws.main
        self.tether.rect.return_value = (10, 20, 460, 300)
        bar._follow()
        ws.sync()
        self.assertTrue(ws.active)
        self.assertTrue(bar.canvas_waiting)
        self.assertTrue(all(s.point is None for s in ws.strips.values()))
        self.tether.rect.return_value = (10, 20, 1290, 740)
        bar._follow()
        ws.sync()
        self.assertFalse(bar.canvas_waiting)
        self.assertIs(ws.main, main)
        self.assertIsNotNone(main.point)
        ws.fold()
        self.tether.rect.return_value = (0, 0, 1920, 1080)
        bar._follow()
        ws.sync()
        self.assertTrue(bar.gui_hidden)
        self.assertIsNone(main.point)
        self.service.start.assert_not_called()

    def test_launch_before_editor_then_minimize(self):
        self.canvas.close()
        self.bar.prefs["collapsed"] = False
        self.tether.attach.return_value = False
        self.bar._place()
        self.assertTrue(self.bar.canvas_waiting)
        self.tether.attach.return_value = True
        self.bar._follow()
        active = self.bar.canvas_bars
        self.assertTrue(active.active)
        points = {k: s.point for k, s in active.strips.items()}
        self.tether.rect.return_value = None
        active.sync()
        self.assertEqual(points, {k: s.point for k, s in active.strips.items()})
        self.assertTrue(active.active)

    def test_selection_change_during_click(self):
        for x in (541, 360):
            s = self.canvas.strips["remove"]
            s._down(event(x, 30))
            self.pc["selectionKey"] += "!"
            self.canvas.sync()
            s._up(event(x, 30))
        self.service.start.assert_not_called()

    def test_retired_layout_preferences_have_no_effect(self):
        self.assertTrue(self.canvas.active)
        self.assertEqual(self.bar.root.state(), "withdrawn")
        self.bar._save_prefs()
        saved = json.loads(self.bar.settings_file.read_text(encoding="utf-8"))
        self.assertTrue({"canvasEnabled", "collapsed", "canvasFolded"}.isdisjoint(saved))
        self.assertFalse(hasattr(self.canvas, "classic"))

    def test_manual_method_then_automatic(self):
        bar = self.bar
        name = next(n for n, i in bar._model_ids.items() if i == TEXTURE_REMOVAL)
        self.canvas._method(name)
        self.assertEqual(bar.model_choice.get(), name)
        self.assertEqual(bar.prefs["removalGuide"], "")
        self.canvas._method("Automatic")
        self.assertEqual(bar.prefs["removalGuide"], "Automatic")
        self.service.start.assert_not_called()

    @unittest.skipUnless(sys.platform == "win32", "Native window ownership requires Windows")
    def test_windows_owned_by_withdrawn_test_window(self):
        # Only test-owned Tk handles. Never enumerate or alter desktop windows.
        t = Tether()
        owner = self.bar.pill
        owner.update_idletasks()
        t.hwnd = int(owner.wm_frame(), 16)
        self.assertTrue(t.hwnd)
        t.find = lambda: t.hwnd
        self.bar.tether = t
        for strip in self.canvas.strips.values():
            strip.attach()
            hwnd = int(strip.window.wm_frame(), 16)
            self.assertTrue(hwnd)
            self.assertEqual(t.user32.GetWindowLongPtrW(hwnd, -8), t.hwnd)
            self.assertEqual(strip.window.state(), "withdrawn")
