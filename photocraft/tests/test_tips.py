"""Every control, model and removal method has a tooltip, and both panels show them."""

import gc
import re
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "photocraft"), str(ROOT / "gimp-openfill")]

from openfill_photocraft import tips, ui  # noqa: E402
from openfill_photocraft.removal_advice import AUTO, SCENE_PLACEHOLDER, TEXTURE_REMOVAL, removal_scenes  # noqa: E402
from openfill_photocraft.removal_plan import AUTO_REMOVAL, FAMILIES  # noqa: E402

from openfill import catalog, remote_models  # noqa: E402

PAGE = Path(tips.__file__).with_name("static") / "index.html"
REMOTE_IDS = [value for name, value in vars(remote_models).items() if name.endswith("_ID") and isinstance(value, str)]


class TipTextTests(unittest.TestCase):
    def test_every_control_tip_is_one_short_sentence_or_two(self):
        for key, text in tips.CONTROLS.items():
            with self.subTest(key):
                self.assertTrue(text.strip())
                self.assertLessEqual(len(text), 330)

    def test_every_model_an_engine_can_offer_lists_pros_and_cons(self):
        for model_id in REMOTE_IDS:
            with self.subTest(model_id):
                text = tips.model_tip(model_id)
                self.assertIn("\nPros: ", text)
                self.assertIn("\nCons: ", text)

    def test_every_downloadable_model_lists_pros_and_cons(self):
        rows = [{"id": entry.id, "template": entry.template, "installed": True}
                for entry in catalog.load_catalog() if entry.template]
        self.assertGreater(len(rows), 10)
        for row in rows:
            with self.subTest(row["id"]):
                text = tips.model_tip(row["id"], rows)
                self.assertIn("\nPros: ", text)
                self.assertIn("\nCons: ", text)

    def test_every_removal_method_lists_pros_and_cons(self):
        rows = [{"id": "lama-big", "installed": True}]
        methods = {method for family in FAMILIES.values() for method in family} | {"default", TEXTURE_REMOVAL, AUTO_REMOVAL}
        for method in methods:
            with self.subTest(method):
                text = tips.model_tip(method, rows)
                self.assertIn("\nPros: ", text)
                self.assertIn("\nCons: ", text)
        self.assertIn("own resolution", tips.model_tip("default", rows))

    def test_a_model_that_can_remove_says_how_it_rated_for_removal(self):
        for model_id in (remote_models.QWEN21_LIGHTNING_ID, remote_models.DEV_ID, remote_models.H3_IMAGE_ID,
                         remote_models.MOSS_ANYPAINT_ID, remote_models.FLUX3_KLEIN_ID):
            self.assertIn("\nFor Remove: ", tips.model_tip(model_id))
        self.assertIn("not offered for Remove", tips.model_tip(remote_models.QWEN21_FULL_ID))

    def test_an_unknown_model_has_no_tip(self):
        self.assertEqual(tips.model_tip("somebody-elses-checkpoint", [{"id": "somebody-elses-checkpoint"}]), "")

    def test_kind_of_removal_entries_say_what_they_pick(self):
        self.assertIn("two repairs", tips.scene_tip(AUTO))
        self.assertIn("choose the Method yourself", tips.scene_tip(SCENE_PLACEHOLDER))
        scenes = removal_scenes([remote_models.LAMA_ID, remote_models.ROREM_ID], True)
        wire = next(scene for scene in scenes if scene["scene"] == "Wire or repeating pattern")
        self.assertTrue(tips.scene_tip(wire["scene"], wire, "LaMa").startswith("Picks LaMa. "))
        lettering = next(scene for scene in scenes if scene["scene"] == "Covered lettering")
        self.assertTrue(tips.scene_tip(lettering["scene"], lettering).startswith("Picks no method"))

    def test_in_generate_a_models_tip_is_about_drawing_not_editing(self):
        from openfill_photocraft import generate

        can = [
            remote_models.FLUX3_KLEIN_ID,
            remote_models.QWEN21_FULL_ID,
            remote_models.QWEN21_LIGHTNING_ID,
            remote_models.H3_IMAGE_ID,
            remote_models.DEV_ID,
            remote_models.TURBO_ID,
            remote_models.DEV_HERETIC_ID,
            remote_models.TURBO_HERETIC_ID,
            remote_models.MOSS_IMAGE_ID,
        ]
        ideograms = [
            remote_models.IDEOGRAM46_INT8_ID,
            remote_models.IDEOGRAM46_BF16_ID,
            remote_models.IDEOGRAM46_INT8_MAGIC_ID,
            remote_models.IDEOGRAM46_BF16_MAGIC_ID,
        ]
        can += ideograms
        for model_id in can:
            with self.subTest(model_id):
                text = tips.model_tip(model_id, (), generate.KIND)
                self.assertTrue(text)
                for wrong in ("For Remove", "the change", "edits the selection", "rated"):
                    self.assertNotIn(wrong, text)
                if model_id not in (remote_models.MOSS_IMAGE_ID, *ideograms):  # these have a tip of their own for Generate
                    self.assertIn("Describe the whole picture.", text)
                    self.assertNotEqual(text, tips.model_tip(model_id))
        # The steps each tip names are the ones the app runs the model with: asked of the sampler, not written twice.
        from types import SimpleNamespace

        from openfill.app import App
        from openfill.backend import (
            FLUX3_KLEIN_EDIT_TEMPLATE,
            H3_IMAGE_EDIT_TEMPLATE,
            IDEOGRAM46_TEMPLATE,
            QWEN21_EDIT_TEMPLATE,
            QWEN21_LIGHTNING_FILE,
            ModelSpec,
        )

        app = SimpleNamespace(
            settings=SimpleNamespace(steps=20, cfg=7.0, sampler="euler", scheduler="normal", denoise=1.0)
        )
        specs = {
            remote_models.FLUX3_KLEIN_ID: ModelSpec(
                arch="flux3_klein", template=FLUX3_KLEIN_EDIT_TEMPLATE, unet="klein.safetensors"
            ),
            remote_models.QWEN21_FULL_ID: ModelSpec(
                arch="qwen21", template=QWEN21_EDIT_TEMPLATE, unet="qwen_image_2.1.safetensors"
            ),
            remote_models.QWEN21_LIGHTNING_ID: ModelSpec(
                arch="qwen21", template=QWEN21_EDIT_TEMPLATE, unet=QWEN21_LIGHTNING_FILE
            ),
            remote_models.H3_IMAGE_ID: ModelSpec(
                arch="h3_image", template=H3_IMAGE_EDIT_TEMPLATE, unet="h3.safetensors"
            ),
            remote_models.DEV_ID: ModelSpec(arch="fibo2", unet="fibo2_dev_nvfp4.safetensors"),
            remote_models.TURBO_ID: ModelSpec(arch="fibo2", unet="fibo2_edit_turbo.safetensors"),
            **{
                model_id: ModelSpec(arch="ideogram46", template=IDEOGRAM46_TEMPLATE, unet="ideogram.safetensors")
                for model_id in ideograms
            },
        }
        for model_id, spec in specs.items():
            steps = App.sampling(app, spec, 1, 42).steps
            self.assertIn(f"in {steps} steps", tips.GENERATE[model_id], model_id)
        self.assertEqual({App.sampling(app, spec, 1, 42).steps for spec in specs.values()}, {16, 25, 4, 6, 30, 12})
        sdxl = App.sampling(app, ModelSpec(arch="sdxl", template="sdxl_edit", checkpoint="x.safetensors"), 1, 42).steps
        self.assertIn(f"in {sdxl} steps", tips.GENERATE_TEMPLATES["sdxl_edit"])
        rows = [
            {"id": "remote-sdxl-a", "template": "sdxl_edit", "capabilities": ["fill", "edit", "txt2img"]},
            {"id": "catalog-model", "template": "sd15_inpaint", "capabilities": ["fill", "txt2img"]},
            {"id": "edit-only", "template": "sdxl_inpaint_edit", "capabilities": ["fill", "edit"]},
        ]
        self.assertIn("SDXL checkpoint", tips.model_tip("remote-sdxl-a", rows, generate.KIND))
        self.assertEqual(tips.model_tip("catalog-model", rows, generate.KIND), tips.GENERATE_ANY)
        self.assertEqual(set(tips.generate_tips(rows)), {"remote-sdxl-a", "catalog-model"})  # only what can generate
        self.assertIn("75% change strength", tips.model_tip("remote-sdxl-a", rows))  # the Edit tip is unchanged

    def test_ideograms_times_depend_on_the_card(self):
        small, full = tips.MODELS[remote_models.IDEOGRAM46_INT8_ID], tips.MODELS[remote_models.IDEOGRAM46_BF16_ID]
        self.assertIn("Depending on the card it takes the same time as the full one or about half of it.", small)
        self.assertIn("Depending on the card it takes the same time as INT8 or about twice as long.", full)
        for magic in (remote_models.IDEOGRAM46_INT8_MAGIC_ID, remote_models.IDEOGRAM46_BF16_MAGIC_ID):
            self.assertIn("about 15 s to each job on a fast card and over a minute on a slow one", tips.MODELS[magic])
        # No tip gives a time as if it held on every card.
        for model_id in (
            remote_models.IDEOGRAM46_INT8_ID,
            remote_models.IDEOGRAM46_BF16_ID,
            remote_models.IDEOGRAM46_INT8_MAGIC_ID,
            remote_models.IDEOGRAM46_BF16_MAGIC_ID,
        ):
            self.assertNotIn("in about half the time", tips.MODELS[model_id])
            self.assertNotIn("in about twice the time", tips.MODELS[model_id])

    def test_generates_variations_tip_promises_no_picker(self):
        self.assertIn("pick one", tips.CONTROLS["variations"])
        self.assertNotIn("pick", tips.CONTROLS["variations.generate"])
        self.assertIn("Layers panel", tips.CONTROLS["variations.generate"])
        from openfill_photocraft import generate

        self.assertEqual(tips.page()["generateNone"], [generate.NO_MODELS_TITLE, generate.NO_MODELS])
        self.assertIn("Manage Models", generate.NO_MODELS)  # the managed engine: what to do next
        self.assertIn("a new image when none is open", tips.CONTROLS["mode.generate"])


class BrowserViewTests(unittest.TestCase):
    def setUp(self):
        self.html = PAGE.read_text(encoding="utf-8")

    def test_every_key_the_page_asks_for_has_a_tip(self):
        keys = set(re.findall(r'data-tip="([^"$]+)"', self.html))
        self.assertGreater(len(keys), 50)
        self.assertEqual(keys - set(tips.CONTROLS), set())

    def test_the_page_gets_control_tips_once_and_model_tips_with_the_models(self):
        page = tips.page()
        self.assertIs(page["controls"], tips.CONTROLS)
        self.assertEqual(page["manage"], tips.MANAGE)
        self.assertIn('get("/api/tips")', self.html)
        self.assertIn("modelTips=m.tips||{}", self.html)
        rows = [{"id": remote_models.ROREM_ID, "template": "sdxl_eraser"}, {"id": "other", "template": "sdxl_edit"}]
        listed = tips.model_tips(rows)
        self.assertEqual(listed[remote_models.ROREM_ID], tips.MODELS[remote_models.ROREM_ID])
        self.assertEqual(listed["other"], tips.TEMPLATES["sdxl_edit"])
        self.assertIn(TEXTURE_REMOVAL, listed)

    def test_the_go_button_and_dropdowns_are_tipped_for_the_current_mode(self):
        for needle in ('c[mode==="remove"?"method":"model"]', '$("go").title=c["go."+mode]', "TIPS.manage"):
            self.assertIn(needle, self.html)
        for mode in ("generate", "select", "fill", "remove", "expand", "txt2img"):
            self.assertIn(f"go.{mode}", tips.CONTROLS)

    def test_every_mode_and_tool_the_page_offers_has_a_mode_and_go_tip(self):
        from openfill_photocraft.bar import EDIT_TOOLS, TABS

        modes = set(re.findall(r'data-mode="([^"$]+)"', self.html)) | {key for key, _label in TABS}
        tools = set(re.findall(r'data-tool="([^"$]+)"', self.html)) | {key for key, _label in EDIT_TOOLS}
        self.assertIn("generate", modes)
        for mode in modes:
            self.assertIn(f"mode.{mode}", tips.CONTROLS)
            self.assertIn(f"go.{mode}", tips.CONTROLS)
        for tool in tools:
            self.assertIn(f"tool.{tool}", tips.CONTROLS)
            self.assertIn(f"go.{tool}", tips.CONTROLS)


class ServedTipTests(unittest.TestCase):
    def test_the_companion_serves_the_tips_and_adds_model_tips_to_the_models(self):
        import json
        import urllib.request
        from unittest.mock import Mock

        from openfill_photocraft.web import Api, serve

        api = Api(Mock())
        rows = [
            {"id": remote_models.ROREM_ID, "template": "sdxl_eraser"},
            {"id": remote_models.FLUX3_KLEIN_ID, "capabilities": ["fill", "txt2img"]},
        ]
        api.models = lambda mode="edit": {"rows": rows}
        server, url = serve(api, 0)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base, key = url.split("/?key=")

        def get(path):
            request = urllib.request.Request(base + path, headers={"X-OpenFill-Key": key})
            with urllib.request.urlopen(request, timeout=5) as response:
                return json.load(response)

        self.assertEqual(get("/api/tips")["controls"], tips.CONTROLS)
        models = get("/api/models?mode=remove")
        self.assertEqual(models["tips"][remote_models.ROREM_ID], tips.MODELS[remote_models.ROREM_ID])
        self.assertEqual(len(models["rows"]), 2)
        # Generate's own tips come with the list, only for the models that can start from a description.
        self.assertEqual(models["generateTips"], tips.generate_tips(rows))
        self.assertEqual(
            models["generateTips"], {remote_models.FLUX3_KLEIN_ID: tips.GENERATE[remote_models.FLUX3_KLEIN_ID]}
        )


class NativeTipTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk

        # Runs last: free the root here, on the main thread. A Tk interpreter that the garbage
        # collector frees on another thread (a later test's server) aborts the whole run with
        # "Tcl_AsyncDelete: async handler deleted by the wrong thread".
        self.addCleanup(gc.collect)
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.close)

    def close(self):
        ui._tips(self.root).hide()
        ui._cache.clear()
        ui.FONTS = None
        self.root.destroy()
        del self.root

    def test_a_segment_shows_its_own_tip_and_the_gap_shows_none(self):
        seg = ui.Seg(self.root, (("a", "First"), ("b", "Second")), width=200)
        seg.set_tips(lambda key: {"a": "one", "b": "two"}.get(key, ""))
        self.assertEqual(ui.tip_of(seg, SimpleNamespace(x=20)), "one")
        self.assertEqual(ui.tip_of(seg, SimpleNamespace(x=180)), "two")
        self.assertEqual(ui.tip_of(seg, SimpleNamespace(x=500)), "")

    def test_a_select_explains_itself_and_its_current_choice(self):
        select = ui.Select(self.root, 200)
        select.set_values(["RORem", "LaMa"])
        select.set("LaMa")
        select.set_tips(lambda: "The method.", {"RORem": "best rated", "LaMa": "fast"}.get)
        self.assertEqual(ui.tip_of(select), "The method.\n\nfast")
        self.assertEqual(select.item_tip("RORem"), "best rated")

    def test_the_tip_window_appears_after_the_pointer_rests_and_goes_on_leave(self):
        label = ui.small(self.root, "Model")
        ui.tip(label, "What it does.\nPros: fast.\nCons: soft.")
        tips_window = ui._tips(self.root)
        label.event_generate("<Enter>")
        tips_window.wait(label, ui.tip_of(label))
        self.assertIsNone(tips_window.window)  # not before the pointer has rested
        tips_window.show()
        self.assertEqual(tips_window.window.winfo_children()[0].cget("text"), "What it does.\nPros: fast.\nCons: soft.")
        tips_window.hide()
        self.assertIsNone(tips_window.window)

    def test_a_new_text_replaces_the_tip_without_binding_twice(self):
        label = ui.small(self.root, "Model")
        ui.tip(label, "first")
        bound = label.bind("<Enter>")
        ui.tip(label, "second")
        self.assertEqual(ui.tip_of(label), "second")
        self.assertEqual(label.bind("<Enter>"), bound)


if __name__ == "__main__":
    unittest.main()
