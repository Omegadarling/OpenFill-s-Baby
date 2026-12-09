# SPDX-License-Identifier: Apache-2.0
"""Select mode reads the canvas only when the artist is at the panel, and an automatic read stays quiet.

Each read exports the document from PhotoCraft, which shows a notice over the artist's work; deleting or
moving layers in PhotoCraft must not cause one. Runs on a withdrawn Tk root with fakes."""

import base64
import gc
import io
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image

try:
    import tkinter as tk
except ImportError as err:
    raise unittest.SkipTest("Tk is unavailable") from err

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "photocraft"), str(ROOT / "gimp-openfill")]

from openfill_photocraft import ui  # noqa: E402
from openfill_photocraft.bar import Bar  # noqa: E402
from openfill_photocraft.select_view import AWAY, AWAY_CLICK, pointer_is_followed  # noqa: E402
from openfill_photocraft.selection import STALE  # noqa: E402

from openfill.config import Settings  # noqa: E402


def png() -> str:
    out = io.BytesIO()
    Image.new("RGB", (64, 48), "teal").save(out, format="PNG")
    return base64.b64encode(out.getvalue()).decode()


class LazySelectPreviewTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(self.free_widgets)  # runs last, after close_root
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        profile = Path(tmp.name)
        self.service = service = Mock()
        service.app.settings = Settings(remote_fibo=True)
        del service.routes
        service.app_for.return_value = service.app
        service.app.source_label.return_value = "Studio"
        service.engine = "ready"
        service.busy.return_value = False
        service.layers = []
        service.reference_rows.return_value = []
        service.state.snapshot.return_value = {"state": "idle", "variations": []}
        service.selection_preview.return_value = {"image": png(), "maskShown": False}
        self.snapshot = {
            "connected": True,
            "document": {"name": "A.png", "width": 64, "height": 48},
            "documentKey": "k1",
            "selection": [0, 0, 8, 8],
        }
        watcher = Mock()
        watcher.snapshot.side_effect = lambda: dict(self.snapshot)
        refresher = Mock()
        refresher.get.return_value = {"comfy_ok": True, "models": {}, "rows": []}
        native_tk = tk.Tk

        def hidden_root(*args, **kwargs):
            try:
                root = native_tk(*args, **kwargs)
            except tk.TclError as err:
                self.skipTest(f"Tk cannot open a test window: {err}")
            root.withdraw()
            self.addCleanup(self.close_root, root)
            return root

        followed = patch("openfill_photocraft.select_view.pointer_is_followed", return_value=True)
        followed.start()  # as on Windows, macOS and X11, whatever session the tests run in
        self.addCleanup(followed.stop)
        message = patch("openfill_photocraft.ui.message")  # a dialog must never open in a test
        self.message = message.start()
        self.addCleanup(message.stop)
        with (
            patch("tkinter.Tk", side_effect=hidden_root),
            patch("openfill_photocraft.bar.Refresher", return_value=refresher),
            patch("openfill_photocraft.tether.Tether"),
            patch("openfill_photocraft.ui.make_borderless", return_value=False),
            patch.object(Bar, "_tick", lambda self: None),
            patch.object(Bar, "_drain", lambda self: None),
            patch.object(Bar, "_place", lambda self: self.root.withdraw()),
        ):
            self.bar = Bar(service, watcher, "http://127.0.0.1/test", profile)
        self.bar.tab.set("select")
        self.bar._say = Mock()
        self.view = self.bar.select_view_panel
        self.here = False
        self.view._artist_here = lambda: self.here

    def free_widgets(self):
        """Free the bar and its root here, on the main thread. A Tk interpreter that the garbage
        collector frees on another thread (a later test's server) aborts the whole run with
        "Tcl_AsyncDelete: async handler deleted by the wrong thread"."""
        for name in ("bar", "view", "service", "watcher", "refresher"):  # the mocks keep the bar's callbacks
            vars(self).pop(name, None)
        gc.collect()

    @staticmethod
    def close_root(root):
        if getattr(root, "closed", False):
            return
        root.closed = True
        root.update_idletasks()
        for callback in root.tk.splitlist(root.tk.call("after", "info")):
            root.after_cancel(callback)
        ui._cache.clear()
        ui.FONTS = None
        root.destroy()

    def finish_read(self):
        """Run what the read thread hands back to the UI thread."""
        callback, args = self.bar.calls.get(timeout=5)
        callback(*args)

    def first_read(self):
        """The first picture, read while the artist is at the panel; they then go back to PhotoCraft."""
        self.here = True
        self.view.update_view()
        self.finish_read()
        self.here = False
        self.assertEqual(self.service.selection_preview.call_count, 1)
        self.assertEqual(self.view.key, "k1")

    def hint(self):
        view = self.view
        return [view.canvas.itemcget(item, "text") for item in view.canvas.find_withtag("hint")]

    def test_the_artist_is_at_the_panel_with_the_pointer_over_it_or_the_keyboard_in_it(self):
        view, root = self.view, self.bar.root
        del view._artist_here  # the real check, on what Tk reports
        cases = (
            (root, None, True),  # the pointer is over one of the panel's windows
            (None, root, True),  # the panel has the keyboard
            (None, None, False),  # the artist is in PhotoCraft
            (KeyError("popdown"), None, False),  # a window Tk made itself is under the pointer
            (None, tk.TclError("gone"), False),
        )
        for under, focus, expected in cases:
            with (
                self.subTest(under=under, focus=focus),
                patch("openfill_photocraft.select_view.pointer_is_followed", return_value=True),
                patch.object(root, "winfo_pointerxy", return_value=(5, 5)),
                patch.object(root, "winfo_containing", side_effect=[under]),
                patch.object(root, "focus_displayof", side_effect=[focus]),
            ):
                self.assertIs(view._artist_here(), expected)

    def test_with_the_real_check_a_change_is_read_only_once_the_pointer_is_over_the_panel(self):
        view, root = self.view, self.bar.root
        del view._artist_here
        with (
            patch("openfill_photocraft.select_view.pointer_is_followed", return_value=True),
            patch.object(root, "winfo_pointerxy", return_value=(5, 5)),
            patch.object(root, "focus_displayof", return_value=None),
            patch.object(root, "winfo_containing", return_value=root) as under,
        ):
            view.update_view()
            self.finish_read()
            self.assertEqual(self.service.selection_preview.call_count, 1)
            under.return_value = None  # the artist goes back to PhotoCraft
            self.snapshot["documentKey"] = "k2"  # a layer deleted in PhotoCraft
            view.update_view()
            self.assertEqual(self.service.selection_preview.call_count, 1)
            under.return_value = root  # the artist comes back
            view.update_view()
            self.finish_read()
            self.assertEqual(self.service.selection_preview.call_count, 2)
            self.assertEqual(view.key, "k2")

    def test_under_wayland_a_stale_pointer_does_not_count_and_the_keyboard_does(self):
        # XWayland keeps reporting the pointer just inside the panel after it has moved into PhotoCraft's window.
        view, root = self.view, self.bar.root
        del view._artist_here
        with (
            patch("openfill_photocraft.select_view.pointer_is_followed", return_value=False),
            patch.object(root, "winfo_pointerxy", return_value=(5, 5)),
            patch.object(root, "winfo_containing", return_value=root) as under,
            patch.object(root, "focus_displayof", return_value=None) as focus,
        ):
            self.assertIs(view._artist_here(), False)
            under.assert_not_called()
            for _ in range(3):
                view.update_view()
            self.service.selection_preview.assert_not_called()
            self.assertEqual(self.hint(), [AWAY_CLICK])  # hovering will not do there: the hint says to click
            with patch.object(view.canvas, "focus_force") as force:
                view._press(SimpleNamespace(x=10, y=10))  # the click on the hint takes the keyboard
            force.assert_called_once_with()
            focus.return_value = root  # a click in the panel gave it the keyboard
            self.assertIs(view._artist_here(), True)
            view.update_view()
            self.finish_read()
            self.assertEqual(self.service.selection_preview.call_count, 1)

    def test_where_the_pointer_is_followed_a_click_on_the_hint_takes_nothing(self):
        with (
            patch.object(self.view.canvas, "focus_force") as force,
            patch.object(self.view.canvas, "focus_set") as focus,
        ):
            self.view._press(SimpleNamespace(x=10, y=10))  # no picture yet: nothing to click
        force.assert_not_called()
        focus.assert_not_called()

    def test_the_pointer_is_followed_everywhere_but_in_a_wayland_session(self):
        # pointer_is_followed here is the function itself, imported before setUp patched the module's name.
        cases = (
            ("win32", {"WAYLAND_DISPLAY": "wayland-0"}, True),
            ("darwin", {}, True),
            ("linux", {}, True),  # X11
            ("linux", {"XDG_SESSION_TYPE": "x11"}, True),
            ("linux", {"WAYLAND_DISPLAY": "wayland-0"}, False),
            ("linux", {"XDG_SESSION_TYPE": "wayland"}, False),
            ("freebsd14", {"WAYLAND_DISPLAY": "wayland-0"}, False),
        )
        for platform, environment, expected in cases:
            with (
                self.subTest(platform=platform, environment=environment),
                patch("openfill_photocraft.select_view.sys.platform", platform),
                patch.dict("os.environ", environment, clear=True),
            ):
                self.assertIs(pointer_is_followed(), expected)

    def test_nothing_is_read_while_the_artist_is_away_not_even_the_first_picture(self):
        # A read puts a copy of a layered document in front in PhotoCraft: never while the artist works there.
        view = self.view
        for _ in range(3):
            view.update_view()
        self.service.selection_preview.assert_not_called()
        self.assertIsNone(view.photo)
        self.assertEqual(self.hint(), [AWAY])
        self.here = True
        view.update_view()
        self.assertEqual(self.hint(), ["Reading the canvas…"])
        self.finish_read()
        self.assertEqual(self.service.selection_preview.call_count, 1)
        self.assertIsNotNone(view.photo)
        view.update_view()
        self.assertEqual(self.service.selection_preview.call_count, 1)  # read once

    def test_a_document_change_while_away_keeps_the_old_picture_and_reads_when_the_artist_is_back(self):
        view = self.view
        self.first_read()
        picture = view.photo
        self.snapshot["documentKey"] = "k2"  # a layer deleted or moved in PhotoCraft
        for _ in range(3):
            view.update_view()
        self.assertEqual(self.service.selection_preview.call_count, 1)
        self.assertIs(view.photo, picture)
        self.assertEqual(view.canvas.find_withtag("hint"), ())  # no "Reading the canvas" over the old picture
        self.assertEqual(view.key, "")  # the old picture takes no clicks
        self.assertTrue(self.bar.go.disabled)
        self.here = True
        view.update_view()
        self.finish_read()
        view.update_view()
        self.assertEqual(self.service.selection_preview.call_count, 2)
        self.assertEqual(self.service.selection_preview.call_args.args, ("k2",))
        self.assertEqual(view.key, "k2")

    def test_another_document_is_read_once_the_artist_is_at_the_panel(self):
        self.first_read()
        self.snapshot.update(document={"name": "B.png", "width": 64, "height": 48}, documentKey="b1")
        self.view.update_view()  # the artist chose another tab and is still in PhotoCraft
        self.assertEqual(self.service.selection_preview.call_count, 1)
        self.assertIsNone(self.view.photo)  # the other document's picture is gone
        self.assertEqual(self.hint(), [AWAY])
        self.here = True
        self.view.update_view()
        self.finish_read()
        self.assertEqual(self.service.selection_preview.call_count, 2)
        self.assertEqual(self.view.key, "b1")

    def test_show_selection_overlay_reads_even_while_away(self):
        self.first_read()
        self.service.selection_preview.return_value = {"image": png(), "maskShown": True}
        self.view.update_view(show_mask=True)
        self.finish_read()
        self.assertEqual(self.service.selection_preview.call_args.kwargs, {"show_mask": True})
        self.assertTrue(self.view.mask_shown)

    def test_a_document_that_moved_on_during_a_read_is_not_reported(self):
        self.service.selection_preview.side_effect = ValueError(STALE)
        self.here = True
        self.view.update_view()
        self.finish_read()
        self.bar._say.assert_not_called()
        self.assertGreater(self.view.retry_at, 0)  # the 2 s back-off still holds

    def test_another_read_error_shows_on_the_panel_only_while_the_tools_are_open(self):
        self.service.selection_preview.side_effect = RuntimeError("PhotoCraft did not answer.")
        self.here = True
        self.view.update_view()
        self.finish_read()
        self.bar._say.assert_called_once_with("PhotoCraft did not answer.", ui.BAD)
        self.bar._say.reset_mock()
        self.bar.sections.collapsed = {"edit"}  # folded while the read ran
        self.view._ready("k1", None, "PhotoCraft did not answer.")
        self.bar._say.assert_not_called()
        self.message.assert_not_called()

    def test_an_error_after_the_artist_asked_is_still_said(self):
        self.first_read()
        self.service.selection_preview.side_effect = ValueError(STALE)
        self.view.update_view(show_mask=True)
        self.finish_read()
        self.bar._say.assert_called_once_with(STALE, ui.BAD)


if __name__ == "__main__":
    unittest.main()
