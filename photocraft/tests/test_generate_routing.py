# SPDX-License-Identifier: Apache-2.0
"""Prompt and eligibility boundaries for the optional Automatic Generate entry."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "photocraft"), str(ROOT / "gimp-openfill")]

from openfill_photocraft import generate, tips  # noqa: E402
from openfill_photocraft.service import JobState, Service  # noqa: E402

from openfill.remote_models import FLUX3_KLEIN_ID as FLUX  # noqa: E402
from openfill.remote_models import IDEOGRAM46_BF16_ID as LARGE  # noqa: E402
from openfill.remote_models import IDEOGRAM46_INT8_ID as TYPE  # noqa: E402
from openfill.remote_models import IDEOGRAM46_INT8_MAGIC_ID as MAGIC  # noqa: E402
from openfill.remote_models import QWEN21_LIGHTNING_ID as QUICK  # noqa: E402
from openfill.remote_models import TURBO_ID as TURBO  # noqa: E402


class GenerateRoutingTests(unittest.TestCase):
    def test_vertical_titles_stay_on_the_lettering_model_in_shelf_photos(self):
        scene = 'Photo of three novels on a shelf. Vertical brass titles "Snow", "Rain", "Wind".'
        self.assertEqual(generate.choose([TYPE, FLUX], scene), TYPE)
        self.assertEqual(generate.choose([TYPE, QUICK], scene), TYPE)
        self.assertEqual(generate.choose([MAGIC, FLUX], scene), FLUX)
        for brief in (
            scene.replace("novels", "book spines"),
            scene.replace("shelf", "table"),
            scene.replace("Vertical brass titles", "Vertical gold type"),
            scene.replace("novels", "labels"),
            scene.replace("Wind", "Wind and Rain"),
            scene.replace("Wind", "Été"),
            scene.replace("Wind", "WIND"),
            scene.replace("Snow", "2026"),
            scene.replace("Snow", "雪"),
            "A poster using a " + scene,
            scene + " Two lines per title.",
            scene + " Titles on the spines.",
        ):
            with self.subTest(brief=brief):
                self.assertEqual(generate.choose([TYPE, FLUX], brief), TYPE)

    def test_a_glass_container_still_needs_its_printed_name(self):
        label = 'A product photo of a transparent glass perfume bottle with a label reading "Clarté".'
        self.assertEqual(generate.choose([TYPE, FLUX], label), TYPE)
        self.assertEqual(generate.choose([TYPE, QUICK], label), TYPE)
        self.assertEqual(generate.choose([TYPE, FLUX], label.replace("transparent", "clear")), TYPE)
        for brief in (
            label.replace("transparent", "frosted"),
            label.replace("transparent glass perfume bottle", "clear jam jar"),
            label.replace("Clarté", "Café Noir"),
            label.replace("Clarté", "Crème 牛"),
            label.replace("label", "calligraphic label"),
            label.replace("label", "two-line label"),
            'Photo of a sealed jar with a label reading "Clear glass bottle Étoile".',
        ):
            with self.subTest(brief=brief):
                self.assertEqual(generate.choose([TYPE, FLUX], brief), TYPE)

    def test_accented_product_names_keep_the_label_clean(self):
        for label in ("Léon", "Le\u0301on", "Café Noir"):
            prompt = f'A realistic studio photograph of a bottle with a label reading "{label}".'
            with self.subTest(label=label):
                self.assertEqual(generate.choose([TYPE, FLUX], prompt), TYPE)
                self.assertEqual(generate.choose([MAGIC, FLUX], prompt), FLUX)
        for prompt in (
            'A carton with a label "CAFÉ" photographed on a café table.',
            'Photo of a jar with a paper label saying "Spring".',
        ):
            self.assertEqual(generate.choose([TYPE, FLUX], prompt), FLUX)

    def test_separate_signs_and_oriented_letters(self):
        scene = 'Photo of three signs reading "CATS", "DOGS" and "BIRDS" above separate windows.'
        self.assertEqual(generate.choose([TYPE, FLUX], scene), TYPE)
        self.assertEqual(generate.choose([TYPE, QUICK], scene), TYPE)
        for prompt in (
            'A camera photographed with the word "Prêt" on its screen.',
            scene.replace("signs", "labels"),
            scene.replace("DOGS", "ALL DOGS"),
            scene.replace("CATS", "CAFÉ"),
            scene.replace("BIRDS", "OPEN 24"),
            "A poster featuring a " + scene,
            scene + " Use rotated red type.",
            'Photo of three volumes with vertical silver titles "Sun", "Moon", "Stars".',
        ):
            with self.subTest(prompt=prompt):
                self.assertEqual(generate.choose([TYPE, FLUX], prompt), TYPE)

    def test_short_printed_names_keep_the_scene_and_mixed_scripts_keep_precise_typesetting(self):
        for brief in (
            'Photo of a luggage tag with a printed label "Zürich".',
            'A realistic railway display with the letters "Café Sud".',
            'Photo of a paper label reading "E\u0301te\u0301".',
            'Small bronze plaque engraved with the number "No. 8".',
            'A metal display engraved with the number "№ 207".',
        ):
            with self.subTest(brief=brief):
                self.assertEqual(generate.choose([TYPE, FLUX], brief), FLUX)
                self.assertEqual(generate.choose([TYPE, QUICK], brief), TYPE)
        for brief in (
            'A photograph of a jar with a printed label "Milk 牛".',
            'A studio photo with a printed label "40%".',
            'A printed label reading "No. 2028".',
            'A poster with a photo of the display reading "Zürich".',
            'A photo of a handwritten label in script reading "Café".',
            'A photo of a label reading "Café au Lait".',
        ):
            with self.subTest(brief=brief):
                self.assertEqual(generate.choose([TYPE, FLUX], brief), TYPE)

    def test_rotated_curved_and_spaced_type(self):
        for brief in (
            'A photo of three book spines with titles "Sea", "Sky", "Stars".',
            'A tin printed with "NORTH" in capitals following an arc.',
            'White text "JUNE" in widely spaced black letters.',
            'Illustrate a vertical title "夢" in green.',
        ):
            with self.subTest(brief=brief):
                self.assertEqual(generate.choose([TYPE, FLUX], brief), TYPE)
        self.assertEqual(generate.choose([TYPE, FLUX], 'A poster reading "BOOK SPINES".'), FLUX)

    def test_capital_labels_in_a_list_or_assigned_to_separate_objects(self):
        together = 'A studio photo of ceramic bottles labelled "RED", "BLUE" and "GOLD".'
        separate = 'Photo with a tall bottle labelled "RED", a short one "BLUE", and a jar "GOLD".'
        self.assertEqual(generate.choose([TYPE, FLUX], together), TYPE)
        self.assertEqual(generate.choose([TYPE, FLUX], separate), FLUX)
        self.assertEqual(generate.choose([TYPE, FLUX], together.replace("BLUE", "Blue")), FLUX)
        self.assertEqual(generate.choose([MAGIC, FLUX], together), FLUX)

    def test_prohibiting_extra_words_preserves_required_copy(self):
        prompt = 'Poster with "Once in a lifetime" above "Friday 17 June". '
        for limit in ("Don't add extra text", "Do not print any other words", "Don’t use additional lettering"):
            self.assertEqual(generate.choose([FLUX, TYPE], prompt + limit), TYPE)
        self.assertEqual(generate.choose([FLUX, TYPE], "Watercolor poster. Don't add text."), FLUX)

    def test_type_briefs_and_literal_copy(self):
        for prompt in (
            "A two-line headline for a screen-printed poster",
            "A menu board with ‘Soup $5’ above ‘Pie $6’. No other words.",
            "A railway ticket. Route code ‘541’. Departure time ‘08:32’.",
            "A cream poster that says “Don’t let the music stop”",
            'White lettering on the wall reads "Make every day a little brighter".',
            "A book jacket. Set “Midnight” in a serif above “Jo Turner”.",
            "A departure board with two lines of lettering “DAY ONE”.",
            "A patch embroidered with “We’re Here” in yellow thread",
            "A store sign reading 'GOOD NIGHT', no extra text",
            "A painted sign that says “NO TEXT”",
            'A sign reading "COME IN". No logo or watermark.',
            "Write OPEN in red on the door",
            "A sign with text: OPEN",
            'Print "hi" in gold',
            'Inscribe "14:52" on a sundial',
            'A red book cover titled "STORM", no additional text.',
            "A label with the words “Tea & Co.”",
            "A typographic album cover",
            "设计夏季海报",
            "夜景イベントのポスターを作る",
        ):
            with self.subTest(prompt=prompt):
                self.assertTrue(generate.lettering(prompt))
                self.assertEqual(generate.choose([LARGE, QUICK], prompt), LARGE)

    def test_short_literal_copy_prefers_klein_while_multi_line_type_uses_the_specialist(self):
        for prompt in (
            "A store sign reading 'GOOD NIGHT', no extra text",
            "A painted sign that says “NO TEXT”",
            'Print "hi" in gold',
            "A patch embroidered with “We’re Here” in yellow thread",
        ):
            self.assertEqual(generate.choose([FLUX, LARGE, QUICK, MAGIC, TYPE], prompt), FLUX)
        for prompt in (
            "A menu board with ‘Soup $5’ above ‘Pie $6’. No other words.",
            "A railway ticket. Route code ‘541’. Departure time ‘08:32’.",
            "A cream poster that says “Don’t let the music stop”",
            "A departure board with two lines of lettering “DAY ONE”.",
            "A typographic album cover",
        ):
            self.assertEqual(generate.choose([FLUX, LARGE, QUICK, MAGIC, TYPE], prompt), TYPE)

    def test_short_copy_with_demanding_glyphs(self):
        for prompt in (
            "An enamel sign says „Straße“",
            "A red neon sign reading 『中央市場』",
            "A linen label printed with 'NIN\u0303O'",
            "A painted wall reads “Οδός”",
            "A street sign with the number '302'",
            "A storefront sign reading 'YOU & ME', no other copy",
            "A small sticker says '85%'",
            'A headline reading "NO TEXT + LOGOS"',
        ):
            with self.subTest(prompt=prompt):
                self.assertEqual(generate.choose([FLUX, LARGE, MAGIC, TYPE], prompt), TYPE)
                self.assertEqual(generate.choose([FLUX, LARGE], prompt), LARGE)
                self.assertEqual(generate.choose([FLUX, MAGIC], prompt), FLUX)
        for prompt in (
            "A shop sign reads 'Gate 5'",
            "A red neon sign reading 『市場』",
            "A digital clock displays the time '07:50'",
            "A silver label reads 'R&B'",
            "A till sticker reading '$12.50'",
            "A sign in Zürich reads 'HOME'",
            "A cat named ‘Émile’ sleeping on a windowsill",
            "A sign reads 'Dawn–Dusk', photographed on 35mm film",
        ):
            with self.subTest(prompt=prompt):
                self.assertEqual(generate.choose([TYPE, FLUX], prompt), FLUX)

    def test_photographs_with_several_simple_labels(self):
        poster = 'Poster with a photograph of dunes, title "Wind", tagline "A Storm", footer "Today".'
        self.assertEqual(generate.choose([TYPE, FLUX], poster), TYPE)
        for verb in ("labeled", "labelled"):
            text = f'Photograph three jars {verb} "Miel", "Crème" and "Vainilla".'
            self.assertEqual(generate.choose([TYPE, FLUX], text), TYPE)
        prompt = 'Photograph three ceramic jars labeled with the words "Oats", "Tea" and "Salt".'
        self.assertEqual(generate.choose([TYPE, FLUX], prompt), FLUX)
        self.assertEqual(generate.choose([TYPE, QUICK], prompt), TYPE)
        for layout in (
            prompt.replace("Photograph", "Illustrate"),
            prompt.replace("Tea", "Thé"),
            prompt.replace("Salt", "Oil 250 ml"),
            prompt.replace("Salt", "Freshly gathered from the sea"),
            prompt + " Use a three-line layout.",
            'Photograph two jars with the words "Tea" and "Salt".',
        ):
            with self.subTest(prompt=layout):
                self.assertEqual(generate.choose([TYPE, FLUX], layout), TYPE)

    def test_explicit_no_copy_overrides_art_format(self):
        for prompt in (
            "Textless travel poster",
            "A wordless book cover",
            "Illustrated flyer, no copy",
            "A book cover without logos or copy",
            "Poster, do not print any visible words",
            "Graphic novel poster, don’t render lettering",
            "Minimalist typography-free album cover",
        ):
            with self.subTest(prompt=prompt):
                self.assertFalse(generate.lettering(prompt))
                self.assertEqual(generate.choose([TYPE, FLUX], prompt), FLUX)

    def test_negative_space_and_quoted_subjects(self):
        for prompt in (
            "Create a city skyline with no text, no signs and no letters",
            "An illustrated poster without any lettering",
            "A cat named 'Bob' by a small stream",
            'Two pets named "Al" and "Bo" sitting beside each other',
            'No text. The title of the artwork is "With You" by "John".',
            "A woodblock print of a white orchid",
            "A kitten next to a pile of books",
            "A lighthouse at sunset. Text-free image",
            "A child learning to write by candlelight",
            "An old poster without logos or lettering",
            "A poster, no watermarks or text",
            "A scenic illustrated poster, without a single word.",
            "A poster, no symbols or text",
            "An art poster, no logo or typography",
            "A flyer without any logos, signatures, or captions.",
            "A flyer without watermarks, letters or numbers.",
            "An editorial photo of a loon's nest",
            "文字なしのポスター",
        ):
            with self.subTest(prompt=prompt):
                self.assertEqual(generate.choose([QUICK, TYPE, FLUX, LARGE], prompt), FLUX)
                self.assertEqual(generate.choose([TYPE, TURBO, MAGIC], prompt), TURBO)

    def test_visible_only_and_no_implicit_magic(self):
        self.assertFalse(generate.offered([MAGIC, FLUX]))
        self.assertFalse(generate.offered([LARGE, TYPE]))
        self.assertTrue(generate.offered([TYPE, TURBO]))
        self.assertEqual(generate.choose([MAGIC, FLUX], "Poster"), FLUX)
        self.assertEqual(generate.choose([MAGIC], "Poster"), "")
        self.assertEqual(generate.choose([LARGE, TYPE], "Poster"), TYPE)
        self.assertEqual(generate.default_model([TYPE, FLUX], TYPE), TYPE)
        row = dict(installed=True, runnable=True, capabilities=["txt2img"], name="generator")
        regular = dict(row, id=FLUX)
        for props in (
            dict(visible=False),
            dict(missing_models=["a"]),
            dict(missing_nodes=["b"]),
            dict(installed=False),
            dict(runnable=False),
            dict(capabilities=["fill"]),
        ):
            actual = tips.generate_tips([regular, dict(row, id=TYPE, **props)])
            self.assertNotIn(generate.AUTO, actual)
        self.assertIn(generate.AUTO, tips.generate_tips([regular, dict(row, id=TYPE)]))

    def test_service_resolves_actual_inventory_and_forwards_original_words(self):
        prompt = "An elegant headline 'A&B' on a postcard with subtitle 'Join us at noon'."
        for model, hidden, expected in (
            (generate.AUTO, [], TYPE),
            (generate.AUTO, [TYPE], FLUX),
            (FLUX, [], FLUX),
            (MAGIC, [], MAGIC),
            ("active", [], FLUX),
        ):
            svc = Service.__new__(Service)
            svc.app = svc._job_app = Mock()
            svc.state, svc._warm, svc.layers = JobState(), None, []
            svc.bridge = Mock()
            svc.bridge.active_image.return_value = None
            svc.app.settings.hidden_models = hidden
            svc.app.installed_models.return_value = [SimpleNamespace(id=m) for m in (TYPE, FLUX, MAGIC)]
            svc._job("generate", dict(prompt=prompt, negative="dull", seed=314, variations=2, model=model))
            self.assertEqual(svc.state.state, "done", svc.state.message)
            svc.app.text_to_image.assert_called_once_with(None, prompt, "dull", 0, 0, 2, 314, expected, "generate")
