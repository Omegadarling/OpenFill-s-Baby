# SPDX-License-Identifier: Apache-2.0
"""Exercise Canvas engine cards with withdrawn widgets and in-memory services only."""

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


def widgets(parent):
    for child in parent.winfo_children():
        yield child
        yield from widgets(child)


def provider_state():
    return {
        "enabled": False, "allow_images": False, "can_save": True,
        "providers": {
            name.lower(): {"name": name, "enabled": False, "source": "", "configured": False, "env": "MOCK_KEY"}
            for name in ("Fal", "OpenRouter", "OpenAI", "Anthropic", "Magnific")
        },
    }


class EngineCardTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            raise unittest.SkipTest("Tk needs a display") from exc
        self.root.withdraw()
        self.addCleanup(self.dispose)
        self.errors = []
        self.root.report_callback_exception = lambda kind, value, tb: self.errors.append(value)
        self.bar = bar = Mock()
        bar.fonts = ui.fonts(self.root)
        bar.call_soon.side_effect = lambda fn, *args: fn(*args)
        bar.tab.get.return_value = "fill"
        bar.refresher.get.return_value = {"rows": [], "models": {}}
        service = self.service = bar.service
        service.busy.return_value = False
        service.cloud_status.return_value = provider_state()
        service.app.settings.remote_fibo = True
        service.app.settings.hidden_models = []
        service.app.settings.model_modes = {}
        service.app.source_label.return_value = "Studio"
        service.app_for.return_value = service.app
        self.data = {
            "enabled": False, "routes": dict.fromkeys(ce.MODES, "shared"), "shared": "Studio",
            "choices": [{"id": "shared", "name": "Shared · Studio", "modes": ce.MODES},
                        {"id": "studio", "name": "Studio", "modes": ce.MODES},
                        {"id": "other-pc", "name": "Other", "modes": ce.MODES}],
        }
        service.routes.describe.return_value = self.data
        service.routes.sources = {"studio": True, "other-pc": True}
        ws = SimpleNamespace(mode="fill", width=1920, height=1080, notice=Mock(), panel=Mock(), classic=Mock())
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

    def find(self, text, cls=tk.Button):
        return next(w for w in widgets(self.card.body) if isinstance(w, cls) and w.cget("text").strip() == text)

    def measure(self):
        self.root.update_idletasks()
        self.assertLessEqual(self.card.body.winfo_reqwidth(), 455)
        self.assertLessEqual(self.card.body.winfo_reqheight(), 590)

    def test_cloud_no_silent_consent(self):
        ce.cloud(self.card)
        self.measure()
        self.find("Use cloud services", tk.Checkbutton).invoke()
        self.find("OpenAI", tk.Checkbutton).invoke()
        self.service.configure_cloud.assert_not_called()
        self.find("Save settings").invoke()
        self.service.configure_cloud.assert_called_once_with(
            {"enabled": True, "providers": {"openai": {"enabled": True}}})
        self.card.close.assert_called_once()

    def test_cloud_pending_key_not_disclosed_on_error(self):
        self.service.configure_cloud.side_effect = RuntimeError("test-secret")
        ce.cloud(self.card)
        with patch.object(ce.simpledialog, "askstring", return_value="test-secret") as dialog:
            self.find("Add key").invoke()
            self.assertEqual(dialog.call_args.kwargs["show"], "*")
        self.service.configure_cloud.assert_not_called()
        self.find("Save settings").invoke()
        self.service.configure_cloud.assert_called_once_with({"providers": {"fal": {"key": "test-secret"}}})
        self.card.close.assert_not_called()
        self.card.ws.notice.assert_not_called()
        for child in widgets(self.card.body):
            if isinstance(child, (tk.Button, tk.Label, tk.Checkbutton)):
                self.assertNotIn("test-secret", child.cget("text"))
        self.card.cleanup()

    def test_cloud_local_only(self):
        self.service.cloud_status.return_value.update(enabled=True, allow_images=True)
        ce.cloud(self.card)
        self.find("Local engines only").invoke()
        self.find("Save settings").invoke()
        self.service.configure_cloud.assert_called_once_with({"enabled": False, "allow_images": False})

    def test_older_runtime_cloud_unavailable(self):
        self.service.cloud_status.side_effect = AttributeError
        ce.cloud(self.card)
        self.find("Computer settings").invoke()
        self.card.ws.panel.assert_called_once_with("engine")
        self.service.configure_cloud.assert_not_called()

    def test_model_visibility_and_search(self):
        rows = [{"name": f"Model {i}", "id": f"m{i}", "runnable": True,
                 "installed": True, "capabilities": ["fill"]} for i in range(8)]
        rows.append({"name": "New model", "id": "new", "runnable": True, "installed": False,
                     "capabilities": ["txt2img"]})
        self.bar.refresher.get.return_value["rows"] = rows
        refresh = ce.models(self.card)
        self.measure()
        self.find("›").invoke()
        self.find("Model 7", tk.Label)
        field = next(w for w in widgets(self.card.body) if isinstance(w, tk.Entry))
        field.insert(0, "model 4")
        refresh()
        self.find("Model 4", tk.Label)
        self.find("Show in dropdown", tk.Checkbutton).invoke()
        self.bar.api.post.assert_called_once_with("/api/models/visibility", {"id": "m4", "visible": False})
        field.delete(0, "end")
        self.find("Available").invoke()
        self.find("New model", tk.Label)
        self.find("Download").invoke()
        self.service.app.queue_download.assert_not_called()
        self.assertEqual(ce._visible_rows(rows, False, "Generate", ""), rows[-1:])

    def test_model_scope_picker_filters_supported_modes_and_handles_save_failure(self):
        rows = [{"name": f"Model {i}", "id": f"m{i}", "runnable": True, "installed": True,
                 "capabilities": ["txt2img", "fill", "remove"], "supportedModes": ["generate", "edit", "remove"]}
                for i in range(4)]
        rows[0]["supportedModes"] = ["generate", "edit"]
        self.bar.refresher.get.return_value["rows"] = rows
        settings = self.service.app.settings
        settings.model_modes = {"m0": ["generate"]}
        with patch.object(ce, "_pick", wraps=ce._pick) as select:
            ce.models(self.card)
        self.measure()
        self.assertEqual(ce._visible_rows(rows, True, "Remove", ""), rows[1:])
        self.assertEqual(len([w for w in widgets(self.card.body)
                              if isinstance(w, tk.Checkbutton) and w.cget("text") == "Remove"]), 0)
        self.find("Edit", tk.Checkbutton).invoke()
        self.bar.api.post.assert_called_with("/api/models/visibility", {"id": "m0", "modes": ["generate", "edit"]})
        change = next(c.args[3] for c in select.call_args_list if c.args[1] == "Global")
        change("Per mode")
        self.bar.api.post.assert_called_with("/api/models/visibility",
                                             {"id": "m1", "modes": ["generate", "edit", "remove"]})
        self.bar.api.post.side_effect = OSError("read only")
        self.find("Generate", tk.Checkbutton).invoke()
        self.find("Could not save the model preference.", tk.Label)
        self.assertEqual(settings.model_modes, {"m0": ["generate"]})

    def test_multi_engine_and_source_lists(self):
        refresh = ce.engine(self.card)
        self.measure()
        self.find("Choose a computer for each tool", tk.Checkbutton).invoke()
        self.service.configure_engines.assert_called_once_with(True, self.data["routes"])
        self.service.routes.describe.return_value = {**self.data, "enabled": True}
        refresh()
        self.measure()
        for mode in ce.MODES:
            self.find(mode.title(), tk.Label)
        self.find("Cloud services").invoke()
        self.card.ws.panel.assert_called_once_with("cloud")
        self.assertEqual(ce._computers(self.service, self.data), [("Studio", "studio"), ("Other", "other-pc")])
        self.data["servers"] = [{"id": "managed", "name": "Managed ComfyUI"}]
        self.assertEqual(ce._computers(self.service, self.data), [("Managed ComfyUI", "managed")])

    def test_save_named_server_populates_picker_without_switching(self):
        server = {"id": "server-1", "name": "Studio B", "address": "http://studio-b:8188"}
        self.data["servers"] = [{"id": "studio", "name": "Studio"}]

        def register(name, address):
            self.data["servers"].append(server)
            self.data["choices"].append({**server, "modes": ce.MODES})
            self.service.routes.sources[server["id"]] = True
            return server

        self.service.add_server.side_effect = register
        with patch.object(ce, "_pick", wraps=ce._pick) as pick, patch.object(ce.threading, "Thread") as thread:
            refresh = ce.engine(self.card)
            with patch.object(tk.Entry, "focus_set", autospec=True) as focus:
                self.find("Add server").invoke()
                host, name = [w for w in widgets(self.card.body) if isinstance(w, tk.Entry)]
                focus.assert_called_once_with(host)
            self.measure()
            host.insert(0, " studio-b:8188 ")
            name.insert(0, " Studio B ")
            refresh()
            save = self.find("Save server")
            save.invoke()
            save.invoke()
            thread.assert_called_once()
            self.service.add_server.assert_not_called()
            thread.call_args.kwargs["target"]()
            self.service.add_server.assert_called_once_with("Studio B", "studio-b:8188")
            self.assertFalse(host.winfo_exists())
            self.assertIn(("Studio B", "server-1"), pick.call_args.args[2])
            self.service.select_source.assert_not_called()
            self.service.configure_engines.assert_not_called()
            self.assertEqual(self.data["shared"], "Studio")
            self.measure()
            self.service.routes.describe.return_value = {**self.data, "enabled": True}
            refresh()
            for args in pick.call_args_list[-len(ce.MODES):]:
                self.assertIn(("Studio B", "server-1"), args.args[2])
            pick.call_args.args[3]("server-1")
            self.service.configure_engines.assert_called_once_with(
                True, {**self.data["routes"], ce.MODES[-1]: "server-1"})
            self.assertEqual(self.data["routes"], dict.fromkeys(ce.MODES, "shared"))

    def test_add_server_busy_errors_and_cancel_keep_assignments(self):
        self.data["enabled"] = True
        ce.engine(self.card)
        self.find("Add server").invoke()
        self.measure()
        host, name = [w for w in widgets(self.card.body) if isinstance(w, tk.Entry)]
        button = self.find("Save server")
        with patch.object(ce.threading, "Thread") as thread:
            button.invoke()
            self.find("Enter a ComfyUI address.", tk.Label)
            name.insert(0, "Studio")
            host.insert(0, "studio-b:8188")
            self.service.busy.return_value = True
            button.invoke()
            thread.assert_not_called()
            self.service.busy.return_value = False
            message = "That name already belongs to another server. Choose a different name."
            self.service.add_server.side_effect = [ValueError(message), OSError("private-path")]
            button.invoke()
            thread.call_args.kwargs["target"]()
            self.find(message, tk.Label)
            button.invoke()
            thread.call_args.kwargs["target"]()
        self.assertEqual(host.get(), "studio-b:8188")
        self.assertEqual(name.get(), "Studio")
        for child in widgets(self.card.body):
            if isinstance(child, tk.Label):
                self.assertNotIn("private-path", child["text"])
        self.find("Cancel").invoke()
        self.assertFalse(host.winfo_exists())
        self.find("Add server")
        self.service.configure_engines.assert_not_called()
        self.service.select_source.assert_not_called()

    def test_add_server_escape_keeps_panel_and_completion_after_close_is_safe(self):
        ce.engine(self.card)
        with patch.object(tk.Entry, "bind", autospec=True) as bind:
            self.find("Add server").invoke()
        escape = next(call.args[2] for call in bind.call_args_list if call.args[1] == "<Escape>")
        self.assertEqual(escape(None), "break")
        self.service.add_server.assert_not_called()
        self.card.close.assert_not_called()
        self.find("Add server").invoke()
        address = next(w for w in widgets(self.card.body) if isinstance(w, tk.Entry))
        address.insert(0, "studio:8188")
        self.service.add_server.return_value = {"id": "studio", "name": "Studio"}
        with patch.object(ce.threading, "Thread") as thread:
            self.find("Save server").invoke()
            self.card.body.destroy()
            thread.call_args.kwargs["target"]()
        self.service.add_server.assert_called_once_with("", "studio:8188")
        self.service.select_source.assert_not_called()

    def test_return_opens_one_form_and_escape_from_header_returns_to_add(self):
        self.card.window = Mock()
        with patch.object(tk.Button, "bind", autospec=True) as bind:
            refresh = ce.engine(self.card)
            add = self.find("Add server")
            event = next(c.args[2] for c in bind.call_args_list if c.args[:2] == (add, "<Return>"))
            self.assertEqual(event(None), "break")
            self.assertEqual(event(None), "break")
        host, name = [w for w in widgets(self.card.body) if isinstance(w, tk.Entry)]
        # Simulate Aqua choosing a header button during the redraw.
        with patch.object(host, "winfo_viewable", return_value=True), patch.object(
            host, "focus_get", return_value=self.find("Computer")
        ), patch.object(host, "focus_set") as focus:
            self.root.update_idletasks()
            focus.assert_called_once()
            refresh()
            refresh()
            self.root.update_idletasks()
            focus.assert_called_once()
        name.insert(0, "A draft")
        escape = self.card.window.bind.call_args.args[1]
        with patch.object(add, "focus_set") as focus:
            self.assertEqual(escape(None), "break")
            focus.assert_called_once()
        self.assertFalse(host.winfo_exists())
        self.assertTrue(add.winfo_exists())
        self.service.add_server.assert_not_called()
        self.card.close.assert_not_called()
        self.assertEqual(escape(None), "break")
        self.card.close.assert_called_once()

    def test_empty_address_return_refocuses_and_respects_later_tab(self):
        ce.engine(self.card)
        with patch.object(tk.Entry, "bind", autospec=True) as bind:
            self.find("Add server").invoke()
        host, name = [w for w in widgets(self.card.body) if isinstance(w, tk.Entry)]
        self.root.update_idletasks()
        name.insert(0, "Draft")
        submit = next(c.args[2] for c in bind.call_args_list if c.args[:2] == (name, "<KP_Enter>"))
        with patch.object(host, "winfo_viewable", return_value=True), patch.object(
            host, "focus_get", side_effect=[name, self.find("Computer"), host, name]
        ), patch.object(host, "focus_set") as focus:
            self.assertEqual(submit(None), "break")
            self.root.update_idletasks()
            self.assertEqual(focus.call_count, 2)
            self.find("Enter a ComfyUI address.", tk.Label)
            self.find("Save server").invoke()
            self.root.update_idletasks()
            self.assertEqual(focus.call_count, 3)
        self.assertEqual(name.get(), "Draft")
        self.service.add_server.assert_not_called()

    def test_check_return_invokes_once(self):
        with patch.object(tk.Button, "bind", autospec=True) as bind:
            ce.engine(self.card)
        check = self.find("Check")
        with patch.object(ce, "_connect") as connect:
            press = next(c.args[2] for c in bind.call_args_list if c.args[:2] == (check, "<Return>"))
            self.assertEqual(press(None), "break")
            connect.assert_called_once()

    def test_check_names_active_route_and_tracks_pinned_card_changes(self):
        refresh = ce.engine(self.card)
        self.find("Check")
        self.service.routes.describe.return_value = {**self.data, "enabled": True}
        self.service.check_backend.return_value = SimpleNamespace(ok=True, detail="Ready")
        with patch.object(ce.threading, "Thread") as thread:
            for tool, target in (("fill", "edit"), ("select", "select"), ("generate", "generate"),
                                 ("remove", "remove"), ("expand", "edit")):
                self.card.ws.mode = tool
                refresh()
                self.find("Check " + target.title()).invoke()
                thread.call_args.kwargs["target"]()
                self.service.check_backend.assert_called_with(target)
                self.measure()
        self.service.routes.describe.return_value = self.data
        refresh()
        self.find("Check")
        self.service.configure_engines.assert_not_called()

    def test_server_entry_picker_and_error_fit_long_inputs(self):
        title = "Very long name " * 6 + "GPU 002"
        self.data["shared"] = title
        self.data["servers"] = [{"name": title, "id": "studio"}]
        ce.engine(self.card)
        self.measure()
        button = next(w for w in widgets(self.card.body) if isinstance(w, tk.Button) and "GPU 002" in w["text"])
        with patch.object(ce.cw, "popup") as popup:
            button.invoke()
            menu = popup.call_args.args[1]
            shown = menu.entrycget(0, "label")
            self.assertTrue(shown.endswith("GPU 002"))
            self.assertLessEqual(self.bar.fonts.body.measure(shown), 340)
            menu.destroy()
        self.service.check_backend.return_value = SimpleNamespace(ok=False, detail="Unreachable " + "x" * 3000)
        with patch.object(ce.threading, "Thread") as thread:
            self.find("Check").invoke()
            thread.call_args.kwargs["target"]()
        self.measure()
        self.find("Add server").invoke()
        address, name = [w for w in widgets(self.card.body) if isinstance(w, tk.Entry)]
        address.insert(0, "http://example.invalid/" + "long" * 500)
        name.insert(0, title)
        self.measure()
        self.find("Cancel").invoke()
        self.measure()

    def test_reconnect_shows_computer_settings_even_with_saved_servers(self):
        ce.reconnect(self.card)
        self.measure()
        self.find("Choose another computer   ▾")
        self.find("Computer settings").invoke()
        self.card.ws.panel.assert_called_once_with("engine")
        self.service.check_backend.assert_not_called()
        self.service.select_source.assert_not_called()
        self.service.start.assert_not_called()

    def test_reconnect_never_resubmits(self):
        self.assertFalse(ce.unavailable(self.bar))
        self.bar.refresher.get.return_value.update(remote=True, comfy_ok=False)
        self.assertTrue(ce.unavailable(self.bar))
        self.bar.tab.get.return_value = "select"
        self.assertFalse(ce.unavailable(self.bar))
        self.bar.tab.get.return_value = "fill"
        ce.reconnect(self.card)
        self.measure()
        self.service.check_backend.return_value = SimpleNamespace(ok=True, detail="Back online")
        with patch.object(ce.threading, "Thread") as thread:
            self.find("Try again").invoke()
            thread.call_args.kwargs["target"]()
        self.service.check_backend.assert_called_once_with("edit")
        self.card.close.assert_called_once()
        self.service.start.assert_not_called()
        self.bar.generate.assert_not_called()
