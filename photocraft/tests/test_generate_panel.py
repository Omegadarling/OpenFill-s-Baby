# SPDX-License-Identifier: Apache-2.0
"""Generate in the native panel: a picture from a description alone, on a withdrawn Tk root with fakes
(no PhotoCraft, no engine)."""

import gc
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

try:
    import tkinter as tk
except ImportError as err:
    raise unittest.SkipTest("Tk is unavailable") from err

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "photocraft"), str(ROOT / "gimp-openfill")]

from openfill_photocraft import generate, tips, ui  # noqa: E402
from openfill_photocraft.bar import NO_MODELS, Bar  # noqa: E402

from openfill.config import Settings  # noqa: E402
from openfill.remote_models import FLUX3_KLEIN_ID, MOSS_IMAGE_ID, QWEN21_LIGHTNING_ID  # noqa: E402


class GeneratePanelTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(self.free_widgets)  # runs last, after close_root
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.profile = Path(tmp.name)
        self.service = service = Mock()
        service.app.settings = Settings(remote_fibo=True, active_model=QWEN21_LIGHTNING_ID)
        from openfill_photocraft.engine_routes import EngineRoutes

        service.routes = EngineRoutes(service.app, self.profile)
        service.app_for.side_effect = service.routes.app_for
        service.configure_engines.side_effect = service.routes.save
        service.app.paths.config = self.profile / "openfill" / "config.json"
        service.app.source_label.return_value = "Studio"
        service.engine = "ready"
        service.busy.return_value = False
        service.layers = []
        service.state.snapshot.return_value = {"state": "idle", "variations": []}
        service.reference_rows.return_value = []
        self.snapshot = {
            "connected": True,
            "document": {"name": "Beach.png", "width": 1600, "height": 900},
            "selection": None,
        }
        self.watcher = Mock()
        self.watcher.snapshot.side_effect = lambda: dict(self.snapshot)
        self.names = {FLUX3_KLEIN_ID: "FLUX 3 Klein · Studio", MOSS_IMAGE_ID: "MOSS-Image · Studio"}
        rows = [
            {
                "id": i,
                "name": n,
                "runnable": True,
                "installed": True,
                "active": False,
                "partial": [],
                "remote": True,
                "capabilities": ["txt2img"],
            }
            for i, n in self.names.items()
        ]
        rows.append(
            {
                "id": QWEN21_LIGHTNING_ID,
                "name": "Qwen Lightning · Studio",
                "runnable": True,
                "installed": True,
                "active": True,
                "partial": [],
                "remote": True,
                "capabilities": ["fill", "edit"],
            }
        )
        self.facts = {
            "comfy_ok": True,
            "source": "Studio",
            "rows": rows,
            "models": {
                "fill": [(QWEN21_LIGHTNING_ID, "Qwen Lightning · Studio")],
                "txt2img": [(MOSS_IMAGE_ID, self.names[MOSS_IMAGE_ID]), (FLUX3_KLEIN_ID, self.names[FLUX3_KLEIN_ID])],
            },
            "active": QWEN21_LIGHTNING_ID,
            "active_name": "Qwen Lightning · Studio",
        }
        self.refresher = Mock()
        self.refresher.get.side_effect = lambda: self.facts
        self.native_tk = tk.Tk
        message = patch("openfill_photocraft.ui.message")  # a dialog must never open in a test
        self.message = message.start()
        self.addCleanup(message.stop)
        self.bar = self.make_bar()

    def free_widgets(self):
        """Free the bar and its root here, on the main thread. A Tk interpreter that the garbage
        collector frees on another thread (a later test's server) aborts the whole run with
        "Tcl_AsyncDelete: async handler deleted by the wrong thread"."""
        for name in ("bar", "view", "service", "watcher", "refresher"):  # the mocks keep the bar's callbacks
            vars(self).pop(name, None)
        gc.collect()

    def make_bar(self):
        def hidden_root(*args, **kwargs):
            try:
                root = self.native_tk(*args, **kwargs)
            except tk.TclError as err:
                self.skipTest(f"Tk cannot open a test window: {err}")
            root.withdraw()
            self.addCleanup(self.close_root, root)
            return root

        with (
            patch("tkinter.Tk", side_effect=hidden_root),
            patch("openfill_photocraft.bar.Refresher", return_value=self.refresher),
            patch("openfill_photocraft.tether.Tether"),
            patch("openfill_photocraft.ui.make_borderless", return_value=False),
            patch.object(Bar, "_tick", lambda self: None),
            patch.object(Bar, "_drain", lambda self: None),
            patch.object(Bar, "_place", lambda self: self.root.withdraw()),
        ):
            return Bar(self.service, self.watcher, "http://127.0.0.1/test", self.profile)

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

    def test_generate_comes_first_and_the_panel_still_opens_on_edit(self):
        bar = self.bar
        self.assertEqual(
            bar.modes.items, [("generate", "Generate"), ("select", "Select"), ("fill", "Edit"), ("remove", "Remove")]
        )
        self.assertEqual((bar.tab.get(), bar.modes.value), ("fill", "fill"))
        bar.select_tab("generate")
        self.assertEqual((bar.modes.value, bar.go.label), ("generate", "Generate"))
        self.assertEqual(bar.prompt.placeholder, "Describe the picture you want.")  # not the edit instructions

    def test_an_existing_server_keeps_generate_but_not_expand_or_create(self):
        bar = self.bar
        bar.select_tab("generate")
        self.assertEqual(bar.tab.get(), "generate")
        self.assertEqual(bar.model_label.get(), "Model")
        self.assertNotIn("references", bar.sections.hidden)
        self.assertIn("generation", bar.sections.hidden)
        self.assertNotIn(bar.edit_tools, bar._shown["parts"])
        self.assertIn(bar.prompt, bar._shown["parts"])
        self.assertIn(bar.options, bar._shown["parts"])
        self.assertEqual(ui.tip_of(bar.go), tips.CONTROLS["go.generate"])
        for key in ("expand", "txt2img"):
            bar.select_tab(key)
            self.assertEqual(bar.tab.get(), "fill")

    def test_the_model_menu_lists_text_to_image_models_and_remembers_its_own_pick(self):
        bar = self.bar
        bar.select_tab("generate")
        self.assertEqual(set(bar.model_box.values), set(self.names.values()))
        self.assertEqual(bar._model(), generate.default_model(self.names, ""))
        self.assertEqual(bar._model(), FLUX3_KLEIN_ID)
        self.assertEqual(bar.model_box.item_tip(self.names[MOSS_IMAGE_ID]), tips.MODELS[MOSS_IMAGE_ID])
        # In Generate a model's tip is about drawing a picture, not its Edit and Remove advice.
        self.assertEqual(bar.model_box.item_tip(self.names[FLUX3_KLEIN_ID]), tips.GENERATE[FLUX3_KLEIN_ID])
        self.assertEqual(ui.tip_of(bar.var_seg, SimpleNamespace(x=10)), tips.CONTROLS["variations.generate"])
        bar.select_tab("fill")
        self.assertEqual(ui.tip_of(bar.var_seg, SimpleNamespace(x=10)), tips.CONTROLS["variations"])
        bar.select_tab("generate")
        app = self.service.routes.app_for("generate")
        bar._model_picked(self.names[MOSS_IMAGE_ID])
        self.assertEqual(bar.prefs["generateModel"], MOSS_IMAGE_ID)
        self.assertIn('"generateModel": "' + MOSS_IMAGE_ID, (self.profile / "bar.json").read_text(encoding="utf-8"))
        app.set_active.assert_not_called()
        self.assertEqual(bar._model(), MOSS_IMAGE_ID)
        bar.select_tab("fill")
        bar.select_tab("generate")
        self.assertEqual(bar._model(), MOSS_IMAGE_ID)  # the saved pick, while the engine offers it

    def test_automatic_reference_limit_uses_only_visible_eligible_models(self):
        from openfill.remote_models import IDEOGRAM46_INT8_ID, IDEOGRAM46_INT8_MAGIC_ID

        bar = self.bar
        for ident, name, limit in ((IDEOGRAM46_INT8_ID, "Plain", 1), (IDEOGRAM46_INT8_MAGIC_ID, "Magic", 9)):
            self.facts["models"]["txt2img"].append((ident, name))
            self.facts["rows"].append(dict(self.facts["rows"][0], id=ident, name=name, generateReferenceLimit=limit))
        self.facts["rows"][0]["generateReferenceLimit"] = 4
        bar.select_tab("generate")
        bar._model_picked("Automatic")
        self.assertEqual(bar._reference_options(self.facts), (4, ""))
        self.service.app.settings.model_modes[FLUX3_KLEIN_ID] = ["edit"]
        bar._fill_models()
        self.assertEqual(bar._model(), generate.AUTO)
        self.assertEqual(bar._reference_options(self.facts), (1, ""))
        bar._model_picked("Magic")
        self.assertEqual(bar._reference_options(self.facts), (9, ""))

    def test_multi_engine_gives_generate_an_engine_of_its_own(self):
        assignments = self.bar.settings_view.engine.assignments
        self.assertEqual(list(assignments.pickers), ["generate", "select", "edit", "remove"])
        self.assertTrue(ui.tip_of(assignments.pickers["generate"]).startswith(tips.CONTROLS["engine.generate"]))
        routes = self.service.routes
        assignments.save(True, "generate", "http://localhost:19903")
        self.assertEqual(routes.describe()["routes"]["generate"], "http://localhost:19903")
        self.assertEqual(routes.app_for("generate").server.url(), "http://localhost:19903")
        self.assertIs(routes.app_for("fill"), self.service.app)  # Edit stays on the shared engine
        assignments.refresh()
        self.assertEqual(assignments.pickers["generate"].get(), "localhost:19903")
        self.assertTrue(assignments.pickers["edit"].get().startswith("Shared"))
        self.bar.select_tab("generate")
        self.assertEqual(self.bar.refresher.mode, "generate")  # the panel lists that engine's models
        self.bar.select_tab("fill")
        self.assertEqual(self.bar.refresher.mode, "edit")

    def test_no_text_to_image_model_shows_no_models_and_disables_go(self):
        bar = self.bar
        self.facts["models"].pop("txt2img")
        bar.select_tab("generate")
        self.assertEqual(bar.model_box.get(), NO_MODELS)
        self.assertTrue(bar.go.disabled)
        bar._update()
        # The card speaks of Generate's models, not Edit's; on an existing server it says where to add one.
        self.assertEqual(tuple(bar._setup_key[3:5]), (generate.NO_MODELS_TITLE, generate.NO_MODELS_SERVER))
        self.assertNotIn("Manage Models", generate.NO_MODELS_SERVER)  # nothing can be installed on a server from here
        self.service.app.settings.remote_fibo = False
        bar._update()
        self.assertEqual(tuple(bar._setup_key[3:5]), (generate.NO_MODELS_TITLE, generate.NO_MODELS))

    def test_the_cards_words_follow_the_engine_generate_runs_on(self):
        bar = self.bar
        self.facts["models"].pop("txt2img")
        bar.select_tab("generate")
        routed = Mock()  # Generate's own engine, apart from the shared one
        self.service.app_for.side_effect = lambda tool: routed if tool == "generate" else self.service.app
        for own, shared, text in ((False, True, generate.NO_MODELS), (True, False, generate.NO_MODELS_SERVER)):
            routed.settings = Settings(remote_fibo=own)
            self.service.app.settings.remote_fibo = shared
            bar._update()
            self.assertEqual(bar._setup_key[4], text)

    def test_go_needs_a_prompt(self):
        bar = self.bar
        bar.select_tab("generate")
        bar.prompt.set("   ")
        bar.generate()
        self.service.start.assert_not_called()
        self.assertEqual(bar.context.cget("text"), generate.PROMPT_NEEDED)
        self.assertEqual(str(bar.context.cget("fg")), ui.BAD)

    def test_go_starts_generate_with_the_size_and_model(self):
        bar = self.bar
        bar.select_tab("generate")
        self.snapshot["document"] = None
        next(r for r in self.facts["rows"] if r["id"] == FLUX3_KLEIN_ID)["template"] = "flux3_klein_edit"
        bar.pick_size("16:9")
        bar.megapixels.set("1.5")
        bar._update()
        self.assertIn("1632 × 912", bar.size_px.cget("text"))
        bar.prompt.set("A lighthouse at dusk")
        bar.generate()
        self.service.start.assert_called_once_with(
            "generate",
            {
                "variations": 1,
                "seed": -1,
                "model": FLUX3_KLEIN_ID,
                "prompt": "A lighthouse at dusk",
                "negative": "",
                "ratio": "16:9", "megapixels": "1.5", "width": 1632,
                "height": 912,
                "engineSource": "Studio",
            },
        )
        self.assertEqual(bar.prefs["prompts"][0], "A lighthouse at dusk")

    def test_the_size_row_shows_only_while_no_image_is_open(self):
        bar = self.bar
        bar.select_tab("generate")
        self.assertNotIn(bar.create_rows, bar._shown["parts"])
        self.snapshot["document"] = None
        bar._update()  # the tick: no mode switch needed
        self.assertIn(bar.create_rows, bar._shown["parts"])
        self.assertFalse(bar.target_row.winfo_manager())  # no "Result as" in Generate
        self.snapshot["document"] = {"name": "New.png", "width": 512, "height": 512}
        bar._update()
        self.assertNotIn(bar.create_rows, bar._shown["parts"])
        bar.service.app.settings.remote_fibo = False  # the managed engine has Create, with its "Result as"
        bar.select_tab("txt2img")
        self.assertIn(bar.create_rows, bar._shown["parts"])
        self.assertTrue(bar.target_row.winfo_manager())

    def test_the_context_line_says_where_the_picture_goes(self):
        bar = self.bar
        bar.select_tab("generate")
        self.assertEqual(bar.context.cget("text"), "Beach.png · new layer, 1600 × 900 px")
        self.snapshot["selection"] = [10, 20, 300, 200]
        bar._update_context()
        self.assertEqual(bar.context.cget("text"), "Beach.png · new layer in the selection (300 × 200 px)")
        self.snapshot.update(document=None, selection=None)
        bar._update_context()
        self.assertEqual(bar.context.cget("text"), "Makes a new image")

    def test_the_context_line_has_no_icon_except_for_a_status_note(self):
        bar = self.bar
        for tab in ("generate", "fill", "select"):
            bar.select_tab(tab)
            self.assertFalse(bar.context_icon.winfo_manager(), tab)
            self.assertEqual(bar.context.pack_info()["padx"], 0)
        bar.select_tab("fill")
        bar._say("Check the selection.", ui.WARN)
        self.assertEqual(bar.context_icon.winfo_manager(), "pack")
        self.assertEqual(bar.context_row.pack_slaves(), [bar.context_icon, bar.context])
        bar._say("")
        self.assertFalse(bar.context_icon.winfo_manager())


if __name__ == "__main__":
    unittest.main()
