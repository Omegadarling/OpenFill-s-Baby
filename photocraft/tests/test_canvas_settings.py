# SPDX-License-Identifier: Apache-2.0
"""Exercise the movable settings cards without writing a profile or contacting an engine."""
import sys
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
from openfill_photocraft import canvas_engine as ce  # noqa: E402
from openfill_photocraft import ui  # noqa: E402

from openfill.config import Settings  # noqa: E402


def children(frame):
    for widget in frame.winfo_children():
        yield widget
        yield from children(widget)


class CanvasSettingsTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            raise unittest.SkipTest("Tk needs a display") from exc
        self.root.withdraw()
        self.addCleanup(self.dispose)
        self.errors = []
        self.root.report_callback_exception = lambda _type, value, tb: self.errors.append(value)
        self.bar = bar = Mock()
        bar.fonts = ui.fonts(self.root)
        self.facts = bar.refresher.get.return_value = {"comfy_ok": True, "rows": []}
        bar.call_soon.side_effect = lambda f, *args: f(*args)
        self.service = svc = bar.service
        svc.busy.return_value = False
        svc.app_for.return_value = svc.app
        svc.app.settings = Settings(remote_fibo=False, comfy_dir="old", steps=21, idle_timeout_minutes=12)
        svc.routes.describe.return_value = {"enabled": False, "routes": {}, "shared": "Managed", "choices": []}
        ws = SimpleNamespace(mode="fill", width=1280, height=720, panel=Mock())
        self.card = SimpleNamespace(bar=bar, body=tk.Frame(self.root, bg=ce.cw.BG), ws=ws, close=Mock())
        self.card.body.pack()

    def dispose(self):
        self.root.update_idletasks()
        for job in self.root.tk.splitlist(self.root.tk.call("after", "info")):
            self.root.after_cancel(job)
        ui._cache.clear()
        ui.FONTS = None
        self.root.destroy()
        self.assertEqual(self.errors, [])

    def all(self, cls):
        return [w for w in children(self.card.body) if isinstance(w, cls)]

    def find(self, text, cls=tk.Button):
        return next(w for w in self.all(cls) if w.cget("text").strip() == text)

    def measure(self):
        self.root.update_idletasks()
        self.assertLessEqual(self.card.body.winfo_reqwidth(), 425)
        self.assertLessEqual(self.card.body.winfo_reqheight(), 590)

    def test_managed_setup_button_tracks_current_route(self):
        refresh = ce.engine(self.card)
        self.measure()
        self.find("Local setup").invoke()
        self.card.ws.panel.assert_called_once_with("local_engine")
        self.service.app_for.return_value = Mock()
        refresh()
        self.assertFalse(any("setup" in w.cget("text").lower() or "More settings" in w.cget("text")
                             for w in self.all(tk.Button)))

    def test_managed_folder_and_idle_timeout(self):
        ce.local_engine(self.card)
        self.measure()
        with patch.object(ce.filedialog, "askdirectory", return_value="chosen"):
            self.find("Browse").invoke()
        folder, idle, _ = self.all(tk.Entry)
        self.assertEqual(folder.get(), "chosen")
        idle.delete(0, "end")
        idle.insert(0, "-5")
        self.find("Save settings").invoke()
        self.service.app.use_comfy_dir.assert_not_called()
        self.bar.api.post.assert_not_called()
        idle.delete(0, "end")
        idle.insert(0, "18")
        self.find("Save settings").invoke()
        self.service.app.use_comfy_dir.assert_called_once_with("chosen")
        self.service.rescan_models.assert_called_once()
        self.service.warm_up.assert_called_once()
        self.bar.api.post.assert_called_once_with("/api/settings", {"idle_timeout_minutes": 18})
        self.card.close.assert_called_once()

    def test_setup_obeys_preflight_and_shows_progress(self):
        self.facts.update(comfy_ok=False, preflight={"blocked": True, "text": "Cannot install here"})
        refresh = ce.local_engine(self.card)
        self.find("How to install")
        self.assertFalse(any(w.cget("text") == "Download ComfyUI" for w in self.all(tk.Button)))
        self.facts["preflight"] = {"blocked": False, "folder": "setup", "size": "5 GB"}
        refresh()
        self.measure()
        with patch.object(ce.threading, "Thread") as thread:
            self.find("Download ComfyUI").invoke()
            thread.call_args.kwargs["target"]()
        self.service.setup_comfy.assert_called_once()
        self.facts["setup"] = {"text": "Unpacking"}
        refresh()
        self.find("Unpacking", tk.Label)
        self.facts.update(comfy_ok=True, setup=None)
        self.service.app.settings.comfy_dir = "setup"
        refresh()
        self.assertEqual(self.all(tk.Entry)[0].get(), "setup")

    def test_stop_and_save_are_guarded(self):
        ce.local_engine(self.card)
        self.service.busy.return_value = True
        self.find("Stop engine").invoke()
        self.service.busy.return_value = False
        self.service.app_for.return_value = Mock()
        self.find("Stop engine").invoke()
        self.find("Save settings").invoke()
        self.service.app.stop_backend.assert_not_called()
        self.card.close.assert_not_called()
        self.service.app_for.return_value = self.service.app
        self.service.app.stop_backend.return_value = "Stopped"
        self.find("Stop engine").invoke()
        self.service.app.stop_backend.assert_called_once()

    def test_generation_validates_before_saving_changed_values_only(self):
        ce.generation(self.card)
        self.measure()
        steps = self.all(tk.Entry)[0]
        steps.delete(0, "end")
        self.find("Save settings").invoke()
        self.bar.api.post.assert_not_called()
        self.bar.settings_view.generation_submitted.assert_not_called()
        steps.insert(0, "32")
        self.find("Save settings").invoke()
        self.bar.api.post.assert_called_once_with("/api/settings", {"steps": 32})
        self.bar.settings_view.generation_submitted.assert_called_once()
        self.card.close.assert_called_once()

    def test_generate_context_controls_do_not_change_local_profile_fields(self):
        self.service.app.settings.remote_fibo = True
        with patch.object(ce, "_pick", wraps=ce._pick) as select:
            refresh = ce.generation(self.card)
        self.measure()
        self.assertFalse(self.all(tk.Entry))
        self.assertEqual(len(self.all(tk.Scale)), 3)
        self.assertEqual(len(select.call_args_list), 2)
        select.call_args_list[1].args[3]("full")
        self.assertEqual(self.all(tk.Scale)[1]["state"], "disabled")
        self.find("Auto-feather selection", tk.Checkbutton).deselect()
        refresh()
        self.assertEqual(self.all(tk.Scale)[0]["state"], "disabled")
        self.find("Save settings").invoke()
        self.bar.api.post.assert_called_once_with("/api/settings", {"auto_feather": False, "fibo_context_mode": "full"})

    def test_cancel_generation_preserves_settings(self):
        ce.generation(self.card)
        self.all(tk.Entry)[0].delete(0, "end")
        self.find("Cancel").invoke()
        self.card.close.assert_called_once()
        self.bar.api.post.assert_not_called()
        self.bar.settings_view.generation_submitted.assert_not_called()

    def test_managed_key_dialog_masks_input_and_never_echoes_secrets(self):
        ce.models(self.card)
        self.find("Available").invoke()
        self.bar.api.post.side_effect = RuntimeError("test-secret")
        with patch.object(ce.simpledialog, "askstring", return_value="test-secret") as dialog:
            self.find("Hugging Face key…").invoke()
            self.assertEqual(dialog.call_args.kwargs["show"], "*")
        self.bar.api.post.assert_called_once_with("/api/models/token", {"token": "test-secret"})
        for label in self.all(tk.Label):
            self.assertNotIn("test-secret", label.cget("text"))

    def test_uninstall_requires_explicit_confirmation(self):
        self.facts["rows"] = [{"id": "example", "name": "Example", "runnable": True,
                               "installed": True, "capabilities": ["fill"]}]
        ce.models(self.card)
        self.measure()
        trash = next(b for b in self.all(tk.Button) if ui.tip_of(b, None) == ce.CONTROLS["models.uninstall"])
        with patch.object(ce.messagebox, "askyesno", return_value=False) as ask:
            trash.invoke()
            self.assertEqual(ask.call_args.kwargs["default"], "no")
        self.service.uninstall.assert_not_called()
        with patch.object(ce.messagebox, "askyesno", return_value=True), patch.object(ce.threading, "Thread") as thread:
            trash.invoke()
            thread.call_args.kwargs["target"]()
        self.service.uninstall.assert_called_once_with("example")
