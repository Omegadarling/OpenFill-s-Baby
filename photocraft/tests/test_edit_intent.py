# SPDX-License-Identifier: Apache-2.0
"""Automatic Edit ranking, prompt safety and mask preparation. No engine or recorded pictures required."""

import itertools
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "photocraft"), str(ROOT / "gimp-openfill")]

from openfill_photocraft import edit_plan as edit  # noqa: E402

MODELS = {edit.TURBO_ID, edit.QWEN21_LIGHTNING_ID, edit.H3_IMAGE_ID}
LOOK = ["Qwen", "FIBO Preserve", "FIBO Replace"]
REPLACE = ["FIBO Replace", "FIBO Preserve", "Qwen"]


def rectangle(box=(40, 30, 140, 130)):
    mask = Image.new("L", (400, 300))
    mask.paste(255, box)
    return mask


class IntentTests(unittest.TestCase):
    def check_plan(self, prompt, expected, shape="look"):
        for selection in (None, rectangle()):
            with self.subTest(prompt=prompt, box=selection is not None):
                plan = edit.plan(prompt, 0.12, MODELS, selection)
                self.assertEqual([s.label for s in plan], expected)
                self.assertEqual(edit.shape(prompt, 0.12, selection), shape)
                self.assertEqual(plan[0].model, edit.steps(prompt, 0.12, MODELS)[0])
                self.assertTrue(all(not s.prompt and not s.seed and "context_padding" not in s.settings for s in plan))
                self.assertEqual(
                    {
                        s.settings.get("fibo_edit_mode"): s.settings.get("fibo_context_mode")
                        for s in plan
                        if s.model == edit.TURBO_ID
                    },
                    {"replace": "local", "preserve": "full"},
                )

    def test_probable_replacements_keep_both_modes_without_expanding_the_mask(self):
        for prompt in (
            "Change the china jug to a blue and white porcelain vase.",
            "Please CHANGE the raincoat to a denim jacket!",
            "Change all the tulips to sunflowers.",
            "Change the flowers to scarlet poppies.",
            "Convert the sailboat to an old wooden dinghy on the same water.",
            "Change the t-shirt to a navy hoodie.",
            "Change it to a bicycle with a wicker basket.",
            "Change the apple to an orange.",
            "Change a crate to a box and leave the floor untouched.",
            "Change the boots to two black shoes.",
            "Change her glasses to a visor. Keep the lighting.",
        ):
            self.check_plan(prompt, REPLACE)

    def test_modifiers_do_not_change_the_subject_of_a_swap(self):
        for prompt in (
            "Replace the bicycle with a car that is red.",
            "Replace the bicycle with that blue motorcycle.",
            "Replace the bicycle with a car made of wood.",
            "Replace the teapot with a house and make it red.",
            "Make it a little brighter and replace the bicycle with a car.",
        ):
            self.check_plan(prompt, ["FIBO Replace", "Qwen", "FIBO Preserve"], "swap")
        for prompt in ("Replace the table with a table made of glass.", "Replace the coat with a coat that is blue."):
            self.check_plan(prompt, LOOK)

    def test_recolour_material_style_or_same_subject(self):
        for prompt in (
            "Change the bag to brown leather.",
            "Change the paint to a deep shade of indigo.",
            "Change the field to a brighter green.",
            "Give the bottle a frosted finish.",
            "Change the dress to blue and white stripes.",
            "Change the tiles to green tiles.",
            "Change the rug to a green rug with white dots.",
            "Change a glove to two gloves.",
            "Change a poppy to two poppies.",
            "Change one box to two boxes.",
            "Change the jug to a vibrant magenta.",
            "Change the desk to a wooden desk and keep the walls.",
            "Replace the blue balloons with yellow ones.",
            "Turn the photo into a watercolor.",
            "Make the sculpture into polished bronze.",
            "Replace the fabric with blue velvet.",
            "Change the red coat to a lighter shade of vermilion.",
            "Add contrast here.",
            "Leave the bicycle in place, change the seat to brown.",
            "Change the sofa to mustard.",
        ):
            self.check_plan(prompt, LOOK)

    def test_negation_cannot_trigger_a_swap_or_here_rewrite(self):
        for prompt in (
            "Don't replace the house. Make it blue.",
            "Don’t turn it into a truck.",
            "Never swap the laptop for a tablet.",
            "Do NOT add a plant here!",
            "Keep it red without replacing it. Avoid any request to put a plant here.",
            "Instead of replacing it, turn it white.",
            "Rather than replace it, make it white.",
            "Make it bright red and don't turn it into a flower.",
            "Add nothing here.",
            "Make the cabin red. Put nothing here.",
            "Make the cabin red. Walk into the room.",
            "Change the car to red, not into a truck.",
            "change " * 3000 + "into a chair",
        ):
            self.check_plan(prompt, LOOK)

    def test_printed_commands_and_emphatic_prohibitions_do_not_widen_the_selection(self):
        for prompt in (
            "Do not, ever, replace the bike with a truck.",
            "Do anything but replace the bike with a truck.",
            "Never, under any circumstances, replace the sky with mountains.",
            "Don't, please, add another house here.",
            "Paint 'ADD A MUG' here.",
            "The sign reads 'ADD A MUG' here.",
            "Put nothing here.",
            "Stencil ‘PLACE AN ORDER’ on the counter.",
        ):
            self.check_plan(prompt, LOOK)
            self.assertEqual(edit.shape(prompt, 0.1, rectangle()), "look")

    def test_an_affirmative_swap_still_gets_room(self):
        for prompt in (
            "Replace the pump with a bicycle.",
            "Swap the vase for a drinking glass.",
            "Don't change the sky, replace the boat with a yacht.",
            "Turn the lemons into oranges. Keep the table as it is.",
            "Change the coffee mug into a glass of orange juice.",
            "Transform it into a dragon.",
        ):
            self.check_plan(prompt, ["FIBO Replace", "Qwen", "FIBO Preserve"], "swap")

    def test_an_accessory_keeps_the_subject_even_in_a_box(self):
        for prompt in (
            "Give the dog a red bandana around its neck.",
            "Give the fox a scarf.",
            "Give her a silver bracelet on her left wrist.",
        ):
            self.check_plan(prompt, ["FIBO Preserve", "Qwen", "FIBO Replace"])

    def test_letters_are_not_transformed_into_a_replacement(self):
        for prompt in (
            "Change the word COFFEE to MATCHA.",
            'Replace "Summer" with "Autumn".',
            "Replace SEND with SAVE.",
            "Replace 'Rain' with 'Snow'.",
            "Change the sign to a label reading Welcome Here.",
            "Swap the caption to a new slogan.",
            "Replace ‘Open’ with ‘Closed’.",
        ):
            self.check_plan(prompt, LOOK)

    def test_every_installed_subset_keeps_available_families_and_whole_picture_exclusion(self):
        choices = tuple(itertools.chain.from_iterable(edit.FAMILIES.values()))
        for n in range(len(choices) + 1):
            for installed in itertools.combinations(choices, n):
                best = {
                    family: next((m for m in models if m in installed), None)
                    for family, models in edit.FAMILIES.items()
                }
                self.assertEqual(edit.offered(installed), sum(bool(m) for m in best.values()) >= 2)
                for share in (0.04, 0.98, 1.0):
                    plan = edit.plan("Change the coat to a jacket.", share, installed)
                    expected = [best["qwen"], best["h3"]]
                    if share < 0.98 and best["fibo"]:
                        expected = [best["fibo"], best["fibo"], best["qwen"] or best["h3"]]
                    self.assertEqual([s.model for s in plan], [m for m in expected if m], (installed, share))


class MaskTests(unittest.TestCase):
    def test_hard_box_growth_counts_only_exposed_edges(self):
        pairs = [
            ((40, 30, 140, 130), (37, 27, 143, 133)),  # 396 exposed pixels
            ((0, 0, 100, 100), (0, 0, 106, 106)),  # 199 exposed pixels
            ((300, 200, 400, 300), (294, 194, 400, 300)),
            ((120, 55, 121, 56), (119, 54, 122, 57)),
        ]
        with patch.object(edit, "_firm", side_effect=AssertionError("hard box reached matte analysis")):
            for box, expected in pairs:
                mask = rectangle(box)
                fitted, room = edit.roomy(mask, "look", 10.0)
                self.assertFalse(room)
                self.assertEqual(fitted.tobytes(), rectangle(expected).tobytes(), box)
                self.assertEqual(mask.getbbox(), box)

    def test_a_near_rectangle_is_never_treated_as_a_hard_box(self):
        with patch.object(edit, "_roomy_box", side_effect=AssertionError("shortcut would destroy matte detail")):
            for point, value in (((52, 75), 0), ((40, 30), 254), ((4, 4), 23), ((202, 70), 127)):
                mask = rectangle()
                mask.putpixel(point, value)
                self.assertTrue(edit.drawn_box(mask))
                edit.roomy(mask, "look", 10.0)
            edit.roomy(rectangle(), "swap", 10.0)

    def test_surroundings_are_checked_on_the_full_canvas_at_half_strength(self):
        mask = rectangle((0, 0, 400, 16))
        self.assertEqual(edit.roomy(mask, "look", 10.0), (None, False))
        self.assertEqual(edit.roomy(rectangle((0, 0, 350, 210)), "swap", 10.0), (None, False))
        mask = rectangle()
        mask.paste(127, (0, 0, 400, 3))
        fitted, room = edit.roomy(mask, "look", 10.0)
        self.assertFalse(room)
        self.assertIsNotNone(fitted)
        self.assertEqual(fitted.getpixel((0, 1)), 127)


if __name__ == "__main__":
    unittest.main()
