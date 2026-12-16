# OpenFill for PhotoCraft
# SPDX-License-Identifier: Apache-2.0
"""Exercise real, withdrawn Tk cards with the Canvas tests' in-memory editor."""

import unittest
from types import SimpleNamespace

from PIL import Image

if __package__:
    from . import test_canvas_bar as canvas
else:
    import test_canvas_bar as canvas

from openfill_photocraft import canvas_recents, ui


class ReadabilityTests(unittest.TestCase):
    def setUp(self):
        self.fixture = canvas.CanvasTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()

    def buttons(self, card):
        return self.fixture._widgets(card.body, canvas.tk.Button)

    def resize(self, width):
        self.fixture.tether.rect.return_value = (0, 0, width, 880)
        self.fixture.canvas.sync()
        self.assertFalse(self.fixture.bar.canvas_waiting)

    def assert_fits(self, card):
        self.assertLessEqual(card.body.winfo_reqwidth() + 14, card.ws.width)
        self.assertFalse(card.horizontal.winfo_manager())

    def test_recent_count_and_five_targets_survive_reflow(self):
        bar, ws = self.fixture.bar, self.fixture.canvas
        ws.navigate("generate")
        ws.target = "image"
        bar.model_choice.set("FLUX 3 Image Klein NVFP4 · Studio")
        canvas_recents.record(self.fixture.service, [Image.new("RGB", (8, 8))] * 5, "A red teapot")
        self.fixture.service._canvas_batch = SimpleNamespace(key=ws.document_key, shown=4, layers=range(5))
        for width in (420, 799, 800, 1440):
            with self.subTest(width=width):
                self.resize(width)
                self.assert_fits(ws.main)
                labels = self.fixture._widgets(ws.main.body, canvas.tk.Label)
                self.assertIn("Recent  5/5", [label["text"] for label in labels])
                tiles = [b for b in self.buttons(ws.main) if str(getattr(b, "tip_text", "")).startswith("Show picture")]
                self.assertEqual(len(tiles), 5)
                self.assertTrue(all(b.winfo_manager() == "pack" and b.winfo_reqwidth() >= 32 for b in tiles))
        self.fixture.service.start.assert_not_called()

    def test_full_model_name_in_generate_edit_advanced_and_choices(self):
        bar, ws = self.fixture.bar, self.fixture.canvas
        label = "FLUX 3 Image Klein NVFP4 · Studio"
        longer = "Studio " + "texture_" * 12 + " · Studio"
        canvas_recents.record(self.fixture.service, [Image.new("RGB", (8, 8))] * 5, "Saved draft")
        for mode in ("generate", "fill"):
            ws.navigate(mode)
            for width, name in ((1440, label), (420, longer), (799, label), (800, longer)):
                with self.subTest(mode=mode, width=width):
                    bar._model_ids = {name: "test"}
                    bar.model_choice.set(name)
                    self.resize(width)
                    self.assert_fits(ws.main)
                    model = next(b for b in self.buttons(ws.main) if b["text"].startswith(name.split()[0]))
                    self.assertEqual(model.tip_text(None), name)
                    self.assertEqual(model["text"].replace("\n", "").replace(" ", ""), name.replace(" ", "") + "▾")
                    if width == 1440:
                        self.assertIn(label, model["text"])
                    for key in ("method", "advanced"):
                        ws.panel(key)
                        self.assert_fits(ws.side)
                        text = "".join(b["text"] for b in self.buttons(ws.side))
                        self.assertIn("".join(name.split()), "".join(text.split()))
                        ws.side.close()
        self.fixture.service.start.assert_not_called()

    def test_clipped_prompt_tip_tracks_current_draft_without_changing_it(self):
        ws = self.fixture.canvas
        for mode in ("generate", "fill", "expand", "select"):
            ws.navigate(mode)
            for width in (420, 1440):
                with self.subTest(mode=mode, width=width):
                    self.resize(width)
                    draft = self.fixture.bar.select_view_panel.query if mode == "select" else ws.drafts[mode]
                    field = ws.main.field
                    draft.set("")
                    hint = ui.tip_of(field)
                    self.assertIn("Describe", hint)
                    draft.set("Teapot")
                    self.assertEqual(ui.tip_of(field), hint)
                    text = "Preserve  detail, " * 25 + "keep the far edge"
                    draft.set(text)
                    for start in (0, 1):
                        field.xview_moveto(start)
                        before = field.xview()
                        self.assertEqual(ui.tip_of(field), text)
                        self.assertEqual(field.xview(), before)
                    draft.set("Two lines\n  with spaces")
                    self.assertEqual(ui.tip_of(field), draft.get())
                    draft.set("Cup")
                    self.assertEqual(ui.tip_of(field), hint)
        self.fixture.service.start.assert_not_called()

    def test_advanced_avoid_tip_only_shows_clipped_text(self):
        ws = self.fixture.canvas
        ws.navigate("generate")
        ws.panel("advanced")
        seed, avoid = self.fixture._widgets(ws.side.body, canvas.tk.Entry)
        avoid.insert(0, "Snow")
        self.assertEqual(ui.tip_of(avoid), "")
        avoid.insert("end", ", fog and haze" * 25)
        self.assertEqual(ui.tip_of(avoid), avoid.get())
        self.assertEqual(ui.tip_of(seed), "")
        self.fixture.service.start.assert_not_called()

    def test_history_rewraps_and_recalls_the_original_prompt(self):
        bar, ws = self.fixture.bar, self.fixture.canvas
        prompt = "First  line,  preserve spacing.\n" + "rose petals, " * 15 + "W" * 90 + " 🌿"
        bar.prefs["prompts"] = [prompt] * 30
        ws.navigate("generate")
        ws.panel("history")
        for width in (1440, 420, 800):
            self.resize(width)
            self.assert_fits(ws.side)
            self.assertTrue(ws.side.vertical.winfo_manager())
            button = next(b for b in self.buttons(ws.side) if b["text"].startswith("First"))
            self.assertEqual("".join(button["text"].split()), "".join(prompt.split()))
            self.assertEqual(button.tip_text, prompt)
        button.invoke()
        self.assertEqual(ws.drafts["generate"].get(), prompt)
        self.assertIsNone(ws.side)
        self.fixture.service.start.assert_not_called()
