# SPDX-License-Identifier: Apache-2.0
"""Edit on empty canvas (the area beside the picture after the canvas was grown) carries the picture on into it: as many
results as were asked for, each band with the picture beside it at the picture's own resolution, in parts where it is
long, and with a soft edge that lies on the picture, not on the empty canvas. FIBO's results alternate between a wide
view of the picture (a draft, redrawn at full resolution) and a close one."""

import itertools
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "photocraft"), str(ROOT / "gimp-openfill"), str(Path(__file__).resolve().parent)]

import test_removal_plan_selection as plan  # noqa: E402
from openfill_photocraft import outpaint  # noqa: E402
from openfill_photocraft.bridge import PCImage, PCLayer  # noqa: E402
from openfill_photocraft.edit_plan import AUTO_EDIT  # noqa: E402
from openfill_photocraft.service import JobState, Service  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

from openfill import png, workflow  # noqa: E402
from openfill.app import App  # noqa: E402
from openfill.backend import GenerationResult, ModelSpec  # noqa: E402
from openfill.config import Settings  # noqa: E402
from openfill.geometry import Rect  # noqa: E402
from openfill.remote_models import DEV_ID, FLUX3_KLEIN_ID, QWEN21_LIGHTNING_ID, TURBO_ID  # noqa: E402

WHITE = (255, 255, 255, 255)
FIBO = outpaint.working(TURBO_ID)  # FIBO's own working size for a crop: what the job plans its parts by


def grown(size, kept, fill=WHITE):
    """A striped picture in the box ``kept`` on a canvas of ``size`` whose other area is ``fill`` (clear: alpha 0)."""
    canvas = Image.new("RGBA", size, fill)
    left, top, right, bottom = kept
    picture = Image.new("RGBA", (right - left, bottom - top), (120, 130, 140, 255))
    draw = ImageDraw.Draw(picture)
    for x in range(0, picture.width, 12):
        draw.line((x, 0, x, picture.height), fill=(90, 100, 110, 255))
    canvas.paste(picture, (left, top))
    return canvas


def chosen(size, *boxes):
    selection = Image.new("L", size, 0)
    for box in boxes:
        selection.paste(255, box)
    return selection


# The case this was found on: 3376 x 1440 grown by 263 on the right, the marquee drawn from 3369.
SIZE, KEPT = (3639, 1440), (0, 0, 3376, 1440)
ARTIST = grown(SIZE, KEPT), chosen(SIZE, (3369, 0, 3639, 1440))


class FindTests(unittest.TestCase):
    def test_the_selected_band_of_a_grown_canvas_is_found_whatever_fills_it(self):
        found = outpaint.find(*ARTIST)
        self.assertEqual((found.size, found.kept), (SIZE, KEPT))
        self.assertEqual(
            found.bands, (outpaint.Band("right", (3376, 0, 3639, 1440)),)
        )  # the band, not the marquee's 7 px of picture
        self.assertEqual((found.bands[0].depth, found.bands[0].length, found.bands[0].upright), (263, 1440, True))
        for fill in ((0, 0, 0, 0), (20, 30, 40, 255), (0, 0, 0, 255)):  # nothing at all, or another background colour
            with self.subTest(fill=fill):
                again = outpaint.find(grown(SIZE, KEPT, fill), ARTIST[1])
                self.assertEqual(again.bands, found.bands)

    def test_every_side_is_found_and_the_sides_come_last_with_the_corners(self):
        size, kept = (1000, 800), (100, 80, 900, 700)
        everything = chosen(size, (0, 0, 1000, 80), (0, 700, 1000, 800), (0, 0, 100, 800), (900, 0, 1000, 800))
        found = outpaint.find(grown(size, kept), everything)
        self.assertEqual([band.side for band in found.bands], ["top", "bottom", "left", "right"])
        boxes = {band.side: band.box for band in found.bands}
        # Top and bottom along the picture's own columns; the sides over the whole height, corners included.
        self.assertEqual(
            boxes,
            {
                "top": (100, 0, 900, 80),
                "bottom": (100, 700, 900, 800),
                "left": (0, 0, 100, 800),
                "right": (900, 0, 1000, 800),
            },
        )
        one = outpaint.find(grown(size, kept), chosen(size, (100, 0, 900, 80)))
        self.assertEqual([band.side for band in one.bands], ["top"])

    def test_selected_empty_canvas_outside_the_bands_is_counted(self):
        # Grown on every side, the top strip selected over the full width: the band is the picture's columns, and the
        # two corners (they go with the sides, which are not selected) are left.
        size, kept = (2400, 1600), (200, 150, 2200, 1450)
        found = outpaint.find(grown(size, kept), chosen(size, (0, 0, 2400, 150)))
        self.assertEqual(found.bands, (outpaint.Band("top", (200, 0, 2200, 150)),))
        self.assertEqual(found.spare, 2 * 200 * 150)
        self.assertEqual(outpaint.find(*ARTIST).spare, 0)
        both = outpaint.find(
            grown(size, kept), chosen(size, (0, 0, 2400, 150), (0, 0, 200, 1600), (2200, 0, 2400, 1600))
        )
        self.assertEqual(([band.side for band in both.bands], both.spare), (["top", "left", "right"], 0))

    def test_other_edits_are_not_taken_for_an_outpaint(self):
        canvas, size = ARTIST[0], SIZE
        cases = {
            "nothing selected": None,
            "an empty selection": Image.new("L", size, 0),
            "a selection in the picture": chosen(size, (1000, 400, 1400, 900)),
            "a spot drawn in the band": chosen(size, (3400, 600, 3600, 800)),
            "a short piece of the band": chosen(size, (3376, 0, 3639, 600)),
            "mostly picture": chosen(size, (2800, 0, 3639, 1440)),
            "a band that stops short of the canvas's edge": chosen(size, (3376, 0, 3600, 1440)),
        }
        for name, selection in cases.items():
            with self.subTest(name):
                self.assertIsNone(outpaint.find(canvas, selection))
        plain = grown(SIZE, (0, 0, *SIZE))  # a canvas that was not grown: the picture fills it
        self.assertIsNone(outpaint.find(plain, ARTIST[1]))
        self.assertIsNone(outpaint.find(Image.new("RGBA", SIZE, WHITE), ARTIST[1]))  # no picture to carry on
        self.assertIsNone(outpaint.find(canvas, Image.new("L", (10, 10), 255)))  # not this canvas's selection

    def test_picture_of_the_fill_colour_beside_the_band_is_not_part_of_it(self):
        # A blown-out sky is as white as the new canvas above it: only what is selected is painted.
        size, kept = (800, 700), (0, 100, 800, 700)
        canvas = grown(size, kept)
        canvas.paste(WHITE, (0, 100, 800, 220))
        found = outpaint.find(canvas, chosen(size, (0, 0, 800, 100)))
        self.assertEqual(found.bands, (outpaint.Band("top", (0, 0, 800, 100)),))

    def test_a_soft_edged_selection_counts_where_it_is_half_selected(self):
        soft = ARTIST[1].copy()
        soft.paste(100, (3369, 0, 3376, 1440))
        self.assertEqual(outpaint.find(ARTIST[0], soft).bands, outpaint.find(*ARTIST).bands)


class PlanTests(unittest.TestCase):
    def parts(self, size, kept, selection, megapixel=outpaint.ONE_MEGAPIXEL):
        found = outpaint.find(grown(size, kept), selection)
        return found, outpaint.plan(found, megapixel)

    def holds(self, part):
        """The part's selection, fade included, lies inside the crop the model is shown."""
        left, top, right, bottom = part.box
        west, north, east, south = part.reach
        x, y, width, height = part.context
        return x <= left - west and y <= top - north and right + east <= x + width and bottom + south <= y + height

    def test_the_artists_band_is_one_part_at_nearly_the_pictures_resolution(self):
        _found, parts = self.parts(SIZE, KEPT, ARTIST[1])
        (part,) = parts
        self.assertEqual(part.box, (3376, 0, 3639, 1440))
        self.assertEqual(part.reach, (33, 0, 0, 0))  # fades in over 33 px of picture, on its left only
        x, y, width, height = part.context
        self.assertEqual((x + width, y, height), (3639, 0, 1440))
        self.assertGreaterEqual(width - 263, 2 * 263)  # at least twice the band's depth of picture beside it
        self.assertGreaterEqual(part.scale, outpaint.MIN_SCALE)  # 0.44 to 0.64 before
        self.assertTrue(self.holds(part))
        # A model that draws at four megapixels is shown more of the picture, at the picture's own pixels.
        _found, (wide,) = self.parts(SIZE, KEPT, ARTIST[1], 4.0)
        self.assertEqual(wide.scale, 1.0)
        self.assertGreater(wide.context[2], width)
        self.assertLessEqual(wide.context[2] * wide.context[3], 4_000_000)

    def test_a_long_band_is_painted_in_parts_that_each_see_the_end_of_the_one_before(self):
        size, kept = (2796, 1664), (300, 0, 2796, 1664)
        _found, parts = self.parts(size, kept, chosen(size, (0, 0, 300, 1664)))
        self.assertGreater(len(parts), 1)
        self.assertEqual(parts[0].box[1], 0)
        self.assertEqual(parts[-1].box[3], 1664)
        for before, part in itertools.pairwise(parts):
            self.assertEqual(part.box[1], before.box[3])  # no gap and no part painted twice
            self.assertEqual(part.context[1], part.box[1] - outpaint.LAP)  # shown the end of the part before
            self.assertGreater(part.reach[1], 0)  # and fades in over it
        for part in parts:
            self.assertEqual(part.reach[2], outpaint._reach(300))  # the picture is on the right of a left band
            self.assertEqual(part.context[1] + part.context[3], part.box[3])  # never shown band that is still empty
            self.assertTrue(self.holds(part))
            self.assertGreaterEqual(part.scale, outpaint.MIN_SCALE)
        self.assertEqual(parts[0].reach[1], 0)

    def test_a_top_band_is_shown_the_picture_below_it(self):
        size, kept = (1067, 1840), (0, 240, 1067, 1840)
        _found, parts = self.parts(size, kept, chosen(size, (0, 0, 1067, 240)))
        for part in parts:
            self.assertEqual((part.box[1], part.box[3], part.context[1]), (0, 240, 0))
            self.assertEqual(part.reach[3], outpaint._reach(240))  # fades in downwards, over the picture
            self.assertGreaterEqual(part.context[3] - 240, 2 * 240)
            self.assertTrue(self.holds(part))

    def test_a_band_too_deep_for_parts_is_painted_in_one_and_says_how_coarsely(self):
        size, kept = (4000, 2000), (0, 0, 2400, 2000)
        _found, parts = self.parts(size, kept, chosen(size, (2400, 0, 4000, 2000)))
        (part,) = parts
        self.assertLess(part.scale, outpaint.MIN_SCALE)
        self.assertTrue(self.holds(part))

    def test_bands_on_two_sides_are_planned_one_after_the_other(self):
        size, kept = (2756, 1864), (0, 200, 2496, 1864)
        found, parts = self.parts(size, kept, chosen(size, (0, 0, 2756, 200), (2496, 0, 2756, 1864)))
        self.assertEqual([band.side for band in found.bands], ["top", "right"])
        tops = [part for part in parts if part.box[3] == 200 and part.box[2] <= 2496]
        rights = [part for part in parts if part.box[0] == 2496]
        self.assertEqual(parts, tops + rights)  # the side after the top, so its corner has the top to carry on from
        self.assertEqual(rights[0].box[1], 0)  # the corner is the side band's
        self.assertTrue(
            all(part.context[0] + part.context[2] <= 2496 for part in tops)
        )  # the top is not shown the empty side

    def test_a_part_is_planned_by_the_size_the_model_really_draws_at(self):
        # FIBO picks a trained size of 0.9 to 1.1 megapixels by the crop's shape. Going by one megapixel a tall, thin
        # crop of 524 x 2469 counted as 0.9 of the picture's resolution and was drawn at 448 x 2112: 0.855.
        from openfill.workflow import fibo_trained_size

        size, kept = (1124, 2469), (0, 0, 1000, 2469)
        found = outpaint.find(grown(size, kept), chosen(size, (1000, 0, 1124, 2469)))
        (assumed,) = outpaint.plan(found, outpaint.ONE_MEGAPIXEL)
        self.assertEqual((assumed.context, round(assumed.scale, 2)), ((600, 0, 524, 2469), 0.9))
        self.assertEqual(fibo_trained_size(524, 2469), (448, 2112))
        parts = outpaint.plan(found, outpaint.ONE_MEGAPIXEL, sized=outpaint.working(TURBO_ID))
        self.assertEqual(len(parts), 2)  # so it is painted in two parts instead
        for part in parts:
            drawn = fibo_trained_size(part.context[2], part.context[3])
            self.assertEqual(part.scale, min(1.0, drawn[0] / part.context[2], drawn[1] / part.context[3]))
            self.assertGreaterEqual(part.scale, outpaint.MIN_SCALE)
            self.assertTrue(self.holds(part))
        # The case this was found on is one part either way, and its scale is the one the engine reports: 0.93.
        (part,) = outpaint.plan(outpaint.find(*ARTIST), outpaint.ONE_MEGAPIXEL, sized=outpaint.working(TURBO_ID))
        self.assertEqual((part.context, round(part.scale, 2)), ((2817, 0, 822, 1440), 0.93))

    def test_a_wide_results_draft_is_shown_more_of_the_picture_at_a_coarser_scale(self):
        found, (close,) = self.parts(SIZE, KEPT, ARTIST[1])
        (draft,) = outpaint.plan(found, outpaint.ONE_MEGAPIXEL, draft=True)
        self.assertEqual((draft.box, draft.reach), (close.box, close.reach))  # the same band and the same fade
        self.assertEqual(draft.context, (2291, 0, 1348, 1440))  # four times the band's depth of picture
        self.assertGreater(draft.context[2], close.context[2])
        self.assertTrue(outpaint.DRAFT_SCALE <= draft.scale < outpaint.MIN_SCALE)
        self.assertTrue(self.holds(draft))
        # A long band's draft is in parts too, but fewer: only where one would fall below the coarsest scale allowed.
        size, kept = (2796, 3200), (300, 0, 2796, 3200)
        found = outpaint.find(grown(size, kept), chosen(size, (0, 0, 300, 3200)))
        drafts, parts = (
            outpaint.plan(found, outpaint.ONE_MEGAPIXEL, draft=True),
            outpaint.plan(found, outpaint.ONE_MEGAPIXEL),
        )
        self.assertTrue(1 < len(drafts) < len(parts))
        self.assertTrue(all(part.scale >= outpaint.DRAFT_SCALE - 0.01 and self.holds(part) for part in drafts))


class ViewTests(unittest.TestCase):
    def test_fibos_results_alternate_between_the_views_and_another_model_has_the_close_one(self):
        self.assertEqual(outpaint.views(TURBO_ID, 1), ["wide"])
        self.assertEqual(outpaint.views(TURBO_ID, 4), ["wide", "close", "wide", "close"])
        self.assertEqual(outpaint.views(DEV_ID, 2), ["wide", "close"])
        self.assertEqual(outpaint.views(FLUX3_KLEIN_ID, 3), ["close"] * 3)
        self.assertEqual(
            (outpaint.view_label(TURBO_ID, "wide"), outpaint.view_label(DEV_ID, "close")),
            ("Wide · FIBO Turbo", "Close · FIBO Dev"),
        )
        self.assertEqual(outpaint.view_label(FLUX3_KLEIN_ID, "close"), "FLUX 3")  # one view: nothing to tell apart
        # The view comes first: under four thumbnails in a row a label has 11 characters, number included.
        from openfill_photocraft.bar import thumb_caption

        self.assertEqual(
            [
                thumb_caption(index, outpaint.view_label(TURBO_ID, view), 80)
                for index, view in enumerate(("wide", "close"))
            ],
            ["1 · Wide ·…", "2 · Close …"],
        )

    def test_both_views_only_where_the_wide_one_shows_more(self):
        sized = outpaint.working(TURBO_ID)
        self.assertTrue(outpaint.two_views(outpaint.find(*ARTIST), outpaint.ONE_MEGAPIXEL, sized))
        # A picture of about a megapixel: the close crop is already the whole picture, and the wide one no more.
        size, kept = (1224, 1024), (0, 0, 1024, 1024)
        small = outpaint.find(grown(size, kept), chosen(size, (1024, 0, 1224, 1024)))
        (close,), (wide,) = (
            outpaint.plan(small, outpaint.ONE_MEGAPIXEL, draft=draft, sized=sized) for draft in (False, True)
        )
        self.assertLess(wide.context[2], outpaint.MORE * close.context[2])
        self.assertFalse(outpaint.two_views(small, outpaint.ONE_MEGAPIXEL, sized))
        self.assertIsNone(outpaint.working(FLUX3_KLEIN_ID))  # FLUX 3 goes by its megapixels
        self.assertEqual(outpaint.REDRAW, {**outpaint.SETTINGS, "fibo_edit_mode": "redraw"})

    def test_a_band_still_mostly_the_canvass_fill_colour_was_left_empty(self):
        canvas, selection = ARTIST
        band = (3376, 0, 3639, 1440)
        found = outpaint.find(canvas, selection)
        self.assertEqual(found.fill, (255, 255, 255))
        self.assertTrue(outpaint.left_empty(canvas, found))  # nothing drawn at all
        drawn = canvas.copy()
        drawn.paste((200, 90, 60, 255), band)
        self.assertFalse(outpaint.left_empty(drawn, found))
        nearly = canvas.copy()
        nearly.paste((251, 252, 250, 255), band)  # the off-white a model returns for white
        self.assertTrue(outpaint.left_empty(nearly, found))
        partly = drawn.copy()
        partly.paste(WHITE, (3376, 0, 3639, 500))  # a third of it white: a cloud, a speech bubble
        self.assertFalse(outpaint.left_empty(partly, found))
        # Nothing there at all (no Background layer): what comes back empty is white or black.
        clear = grown(SIZE, KEPT, (0, 0, 0, 0))
        found = outpaint.find(clear, selection)
        self.assertIsNone(found.fill)
        for colour, empty in (((255, 255, 255, 255), True), ((0, 0, 0, 255), True), ((90, 120, 200, 255), False)):
            filled = clear.copy()
            filled.paste(colour, band)
            self.assertEqual(outpaint.left_empty(filled, found), empty, colour)


class MaskTests(unittest.TestCase):
    def test_the_selection_is_the_box_and_a_fade_over_the_picture(self):
        part = outpaint.Part((3376, 0, 3639, 1440), (33, 0, 0, 0), (2817, 0, 822, 1440), 0.94)
        mask = outpaint.mask(SIZE, part)
        self.assertEqual(mask.getbbox(), (3343, 0, 3639, 1440))
        row = [mask.getpixel((x, 700)) for x in range(3340, 3380)]
        self.assertEqual(row[:3], [0, 0, 0])
        self.assertEqual(row[36:], [255] * 4)  # the band itself is wholly selected, to the canvas's edge
        fade = row[3:36]
        self.assertEqual(fade, sorted(fade))
        self.assertTrue(0 < fade[0] < 16 and fade[-1] > 240)
        self.assertEqual(mask.getpixel((3638, 0)), 255)
        self.assertEqual(mask.getpixel((3638, 1439)), 255)

    def test_a_later_part_fades_in_over_the_one_before_too(self):
        part = outpaint.Part((0, 832, 300, 1664), (0, 38, 38, 0), (0, 576, 938, 1088), 1.0)
        mask = outpaint.mask((2796, 1664), part)
        self.assertEqual(mask.getbbox(), (0, 794, 338, 1664))
        self.assertEqual(mask.getpixel((150, 793)), 0)
        self.assertTrue(0 < mask.getpixel((150, 800)) < mask.getpixel((150, 825)) < 255)
        self.assertEqual(mask.getpixel((320, 800)), 0)  # the corner between the two fades is the picture's


class WordsTests(unittest.TestCase):
    def test_words_that_only_ask_for_the_outpaint_add_nothing(self):
        for words in (
            "outpaint",
            "Outpaint.",
            "out-paint",
            "outpainting",
            "extend the image",
            "fill in the empty area",
            "please expand the canvas",
            "continue the picture",
            "uncrop",
            "fill",
            "",
            "  ",
        ):
            with self.subTest(words):
                self.assertEqual(outpaint.described(words), "")
                self.assertEqual(outpaint.instruction(words), outpaint.CONTINUE)

    def test_what_the_artist_says_the_new_area_shows_is_passed_on(self):
        for words in ("more beach and a palm tree", "a red barn", "extend the beach with dunes"):
            with self.subTest(words):
                self.assertEqual(outpaint.described(words), words)
                self.assertEqual(outpaint.instruction(words), f"{outpaint.CONTINUE}. In it: {words}")
        self.assertEqual(outpaint.described("  a   red\nbarn "), "a red barn")


def result(context, colour):
    x, y, width, height = context
    return PCLayer(
        None,
        "Generative Fill: words",
        Rect(x, y, width, height),
        Image.new("RGBA", (width, height), colour).tobytes(),
        None,
        True,
        "selection",
        0,
        0.0,
        None,
        None,
    )


class MergeTests(unittest.TestCase):
    def test_parts_become_one_layer_masked_by_all_their_selections(self):
        size = (2796, 1664)
        first = outpaint.Part((0, 0, 300, 832), (0, 0, 38, 0), (0, 0, 938, 832), 1.0)
        second = outpaint.Part((0, 832, 300, 1664), (0, 38, 38, 0), (0, 576, 938, 1088), 1.0)
        red, blue = (200, 0, 0, 255), (0, 0, 200, 255)
        parts = [
            (outpaint.mask(size, first), result(first.context, red)),
            (outpaint.mask(size, second), result(second.context, blue)),
        ]
        layer = outpaint.merged(parts, "Generative Fill: outpaint", "FIBO Turbo")
        self.assertEqual(
            (layer.origin, layer.name, layer.label, layer.mask_kind),
            (Rect(0, 0, 338, 1664), "Generative Fill: outpaint", "FIBO Turbo", "pixels"),
        )
        pixels = Image.frombytes("RGBA", (338, 1664), layer.rgba)
        mask = Image.frombytes("L", (338, 1664), layer.mask)
        self.assertEqual((pixels.getpixel((150, 400)), pixels.getpixel((150, 1200))), (red, blue))
        self.assertEqual(
            (mask.getpixel((150, 400)), mask.getpixel((150, 1200)), mask.getpixel((299, 0))), (255, 255, 255)
        )
        mixed = pixels.getpixel((150, 813))  # where the second part fades in over the first: both
        self.assertTrue(0 < mixed[0] < 200 and 0 < mixed[2] < 200)
        self.assertEqual(mask.getpixel((150, 813)), 255)  # and nothing of the empty canvas shows through there
        self.assertEqual(pixels.getpixel((320, 400)), red)  # the fade into the picture is the mask's, not the pixels'
        self.assertTrue(0 < mask.getpixel((320, 400)) < 255)

    def test_a_later_part_carries_on_from_the_canvas_with_the_earlier_one_on_it(self):
        size = (2796, 1664)
        first = outpaint.Part((0, 0, 300, 832), (0, 0, 38, 0), (0, 0, 938, 832), 1.0)
        canvas = grown(size, (300, 0, 2796, 1664))
        after = outpaint.painted(canvas, result(first.context, (200, 0, 0, 255)), outpaint.mask(size, first))
        self.assertEqual(after.size, size)
        self.assertEqual(after.getpixel((150, 400)), (200, 0, 0, 255))
        self.assertEqual(after.getpixel((150, 1200)), WHITE)  # the rest of the band is still empty
        self.assertEqual(after.getpixel((600, 400)), canvas.getpixel((600, 400)))  # the picture is as it was
        self.assertEqual(canvas.getpixel((150, 400)), WHITE)  # and the job's own copy is untouched


class FakeBridge:
    def __init__(self, visible, selection):
        self.visible, self.selection = visible, selection

    def _snapshot(self, image):
        visible = image.painted if image.painted is not None else self.visible
        return visible, image.widened if image.widened is not None else self.selection


class FakeApp:
    """An engine double: it records what each fill was asked and stages one flat result for the crop it was given."""

    choosing = App.choosing
    option = App.option

    def __init__(
        self, installed=(TURBO_ID, QWEN21_LIGHTNING_ID), hidden=(), active=QWEN21_LIGHTNING_ID, fail=(), blank=()
    ):
        self.job_options, self.seen, self.fail, self.blank = (
            {},
            [],
            set(fail),
            set(blank),
        )  # calls that fail or draw nothing
        self.settings = SimpleNamespace(remote_fibo=True, hidden_models=list(hidden), fibo_source="studio")
        self.installed, self.active, self.log = installed, active, Mock()

    def installed_models(self, mode):
        return [SimpleNamespace(id=model, name=model) for model in self.installed]

    def active_model_id(self):
        return self.active

    def generative_fill(self, image, prompt, negative, variations, strength, seed, how, remove=False):
        number = len(self.seen)
        visible, selection = image.bridge._snapshot(image)
        self.seen.append(
            SimpleNamespace(
                how=how,
                prompt=prompt,
                seed=seed,
                variations=variations,
                remove=remove,
                options=dict(self.job_options),
                selection=selection,
                visible=visible,
            )
        )
        if number in self.fail:
            raise RuntimeError("the engine fell over")
        assert not image.pending, "an earlier part must not reach the document before the result is whole"
        layer = result(
            self.job_options["context_rect"], WHITE if number in self.blank else (10 + 60 * number, 200, 50, 255)
        )
        image.pending, image.pending_group = [layer], ""
        image.layers.append(layer)
        return [layer]


def service(app, visible, selection):
    svc = Service.__new__(Service)
    svc.state = JobState(state="running")
    svc.bridge = FakeBridge(visible, selection)
    svc.app = app
    return svc, PCImage(svc.bridge, "picture.png", 0)


class ServiceTests(unittest.TestCase):
    def outpaint(self, app, variations=2, model=AUTO_EDIT, canvas=ARTIST, **job):
        svc, image = service(app, *canvas)
        layers = svc._outpaint(image, app, {"prompt": "outpaint", **job}, 7, variations, model)
        return svc, image, layers

    def test_two_variations_are_two_results_one_with_each_view_of_the_picture(self):
        app = FakeApp()
        svc, image, layers = self.outpaint(app)
        self.assertEqual(len(layers), 2)  # as many as were asked for: Automatic made three before
        self.assertEqual([layer.label for layer in layers], ["Wide · FIBO Turbo", "Close · FIBO Turbo"])
        self.assertEqual(
            [layer.name for layer in layers], ["Generative Fill: outpaint (1)", "Generative Fill: outpaint (2)"]
        )
        self.assertEqual([layer.visible for layer in layers], [True, False])
        self.assertEqual(
            (image.pending, image.pending_group, image.layers), (layers, "Generative Fill: outpaint", layers)
        )
        # The wide result is drawn twice (a draft, then redrawn over it), the close one once; a result keeps its seed.
        self.assertEqual(
            [(call.how, call.prompt, call.seed, call.variations, call.remove) for call in app.seen],
            [(TURBO_ID, outpaint.CONTINUE, 7, 1, False)] * 2 + [(TURBO_ID, outpaint.CONTINUE, 8, 1, False)],
        )
        found = outpaint.find(*ARTIST)
        (part,) = outpaint.plan(found, outpaint.ONE_MEGAPIXEL, sized=FIBO)
        (rough,) = outpaint.plan(found, outpaint.ONE_MEGAPIXEL, draft=True, sized=FIBO)
        draft, redraw, close = app.seen
        self.assertEqual(
            draft.options, {**outpaint.SETTINGS, "context_rect": rough.context}
        )  # much of the picture in view
        self.assertEqual(
            redraw.options, {**outpaint.REDRAW, "context_rect": part.context}
        )  # at the picture's resolution
        self.assertEqual(close.options, {**outpaint.SETTINGS, "context_rect": part.context})
        for call in app.seen:
            self.assertEqual(call.selection.getbbox(), (3343, 0, 3639, 1440))  # the band and its fade over the picture
        self.assertIs(draft.visible, ARTIST[0])
        self.assertEqual(
            redraw.visible.getpixel((3500, 700)), (10, 200, 50, 255)
        )  # the redraw sees the draft in the band
        self.assertIs(close.visible, ARTIST[0])  # the close result starts from the document
        shown = [Image.frombytes("RGBA", (296, 1440), layer.rgba).getpixel((150, 700)) for layer in layers]
        self.assertEqual(shown, [(70, 200, 50, 255), (130, 200, 50, 255)])  # the redraw is the result, not the draft
        self.assertEqual(layers[0].origin, Rect(3343, 0, 296, 1440))
        self.assertEqual(
            svc.state.notices,
            [
                "The selection is empty canvas, so FIBO Turbo carried the picture on into it. Results marked Wide were drawn with "
                "more of the picture in view: closer to its style, though something in it may turn up twice. Those marked Close "
                "saw only what is beside the new area. To steer what it draws, type what the new area shows."
            ],
        )
        self.assertEqual(
            (image.widened, image.painted, app.job_options), (None, None, {})
        )  # nothing of the job stays behind
        self.assertEqual(svc._edit_share, round(270 * 1440 / (3639 * 1440), 5))

    def test_a_random_seed_stays_random_and_words_about_the_new_area_are_passed_on(self):
        app = FakeApp()
        svc, image = service(app, *ARTIST)
        layers = svc._outpaint(image, app, {"prompt": "more hills", "negative": "text"}, -1, 2, AUTO_EDIT)
        self.assertEqual([call.seed for call in app.seen], [-1, -1, -1])
        self.assertEqual({call.prompt for call in app.seen}, {outpaint.CONTINUE + ". In it: more hills"})  # both passes
        self.assertEqual(layers[0].name, "Generative Fill: more hills (1)")
        # Words for the new area were given: nothing more to say about steering it.
        self.assertEqual(
            svc.state.notices,
            ["The selection is empty canvas, so FIBO Turbo carried the picture on into it. " + outpaint.VIEWS],
        )

    def test_a_draft_that_drew_nothing_gives_way_to_the_close_view(self):
        app = FakeApp(blank={0})  # the wide view's draft comes back as white as the canvas was
        _svc, image, layers = self.outpaint(app, 1)
        self.assertEqual([layer.label for layer in layers], ["Close · FIBO Turbo"])
        _draft, close = app.seen  # no redraw over nothing
        (part,) = outpaint.plan(outpaint.find(*ARTIST), outpaint.ONE_MEGAPIXEL, sized=FIBO)
        self.assertEqual(close.options, {**outpaint.SETTINGS, "context_rect": part.context})
        self.assertIs(close.visible, ARTIST[0])  # and not carried on from the blank draft
        self.assertEqual(Image.frombytes("RGBA", (296, 1440), layers[0].rgba).getpixel((150, 700)), (70, 200, 50, 255))
        self.assertEqual((image.pending, image.widened, image.painted), (layers, None, None))

    def test_a_small_picture_is_drawn_once_a_result_and_says_nothing_of_views(self):
        size, kept = (1224, 1024), (0, 0, 1024, 1024)
        canvas = grown(size, kept), chosen(size, (1017, 0, 1224, 1024))
        app = FakeApp()
        svc, _image, layers = self.outpaint(app, 2, canvas=canvas)
        self.assertEqual([layer.label for layer in layers], ["FIBO Turbo", "FIBO Turbo"])  # no view to tell apart
        self.assertEqual(
            [(call.seed, call.options["fibo_edit_mode"]) for call in app.seen], [(7, "replace"), (8, "replace")]
        )
        self.assertEqual(
            svc.state.notices,
            ["The selection is empty canvas, so FIBO Turbo carried the picture on into it. " + outpaint.STEER],
        )

    def test_corners_left_unpainted_are_said_to_be(self):
        size, kept = (2400, 1600), (200, 150, 2200, 1450)
        app = FakeApp()
        svc, _image, layers = self.outpaint(app, 1, canvas=(grown(size, kept), chosen(size, (0, 0, 2400, 150))))
        self.assertEqual(len(layers), 1)
        self.assertEqual(svc.state.notices[1], outpaint.SPARE_NOTE)
        self.assertIn("select that side too", outpaint.SPARE_NOTE)

    def test_a_model_with_one_view_is_drawn_once_and_says_nothing_of_views(self):
        app = FakeApp((FLUX3_KLEIN_ID,))
        svc, _image, layers = self.outpaint(app)
        self.assertEqual([layer.label for layer in layers], ["FLUX 3", "FLUX 3"])
        self.assertEqual(
            [(call.seed, call.options["fibo_edit_mode"]) for call in app.seen], [(7, "replace"), (8, "replace")]
        )
        self.assertEqual(
            svc.state.notices,
            ["The selection is empty canvas, so FLUX 3 carried the picture on into it. " + outpaint.STEER],
        )

    def test_which_model_runs(self):
        for installed, hidden, model, active, expected in (
            ((TURBO_ID, FLUX3_KLEIN_ID), (), AUTO_EDIT, QWEN21_LIGHTNING_ID, TURBO_ID),
            ((DEV_ID, FLUX3_KLEIN_ID), (), AUTO_EDIT, QWEN21_LIGHTNING_ID, DEV_ID),
            (
                (TURBO_ID, FLUX3_KLEIN_ID),
                (TURBO_ID,),
                AUTO_EDIT,
                QWEN21_LIGHTNING_ID,
                FLUX3_KLEIN_ID,
            ),  # a hidden model is not used
            ((QWEN21_LIGHTNING_ID, FLUX3_KLEIN_ID), (), AUTO_EDIT, QWEN21_LIGHTNING_ID, FLUX3_KLEIN_ID),
            ((QWEN21_LIGHTNING_ID,), (), AUTO_EDIT, QWEN21_LIGHTNING_ID, None),  # none of them here
            ((TURBO_ID, FLUX3_KLEIN_ID), (), FLUX3_KLEIN_ID, QWEN21_LIGHTNING_ID, FLUX3_KLEIN_ID),  # picked by hand
            ((TURBO_ID, FLUX3_KLEIN_ID), (), "active", DEV_ID, None),  # not installed
            ((TURBO_ID, FLUX3_KLEIN_ID), (), "active", TURBO_ID, TURBO_ID),
            (
                (TURBO_ID, QWEN21_LIGHTNING_ID),
                (),
                QWEN21_LIGHTNING_ID,
                TURBO_ID,
                None,
            ),  # the artist's own choice stands
        ):
            with self.subTest(installed=installed, hidden=hidden, model=model, active=active):
                app = FakeApp(installed, hidden, active)
                _svc, _image, layers = self.outpaint(app, 1, model)
                if expected is None:
                    self.assertIsNone(layers)
                    self.assertEqual(app.seen, [])
                else:
                    self.assertEqual({call.how for call in app.seen}, {expected})
                    self.assertEqual(layers[0].label, outpaint.view_label(expected, "wide"))
        flux = FakeApp((FLUX3_KLEIN_ID,))
        self.outpaint(flux, 1)
        (wide,) = outpaint.plan(outpaint.find(*ARTIST), 4.0)
        self.assertEqual(
            flux.seen[0].options["context_rect"], wide.context
        )  # the crop is planned for the model that runs

    def test_any_other_edit_is_left_to_run_as_it_did(self):
        inside = chosen(SIZE, (1000, 400, 1400, 900))
        for name, canvas, job in (
            ("a selection in the picture", (ARTIST[0], inside), {}),
            ("a removal", ARTIST, {"remove": True}),
            ("an edit with reference images", ARTIST, {"_reference_images": (b"png",)}),
        ):
            with self.subTest(name):
                app = FakeApp()
                svc, image, layers = self.outpaint(app, canvas=canvas, **job)
                self.assertIsNone(layers)
                self.assertEqual((app.seen, svc.state.notices, image.pending, image.widened), ([], [], [], None))
        managed = FakeApp()
        managed.settings.remote_fibo = False
        self.assertIsNone(self.outpaint(managed)[2])
        # Telling an outpaint apart must never stop an edit: a failure there leaves the edit to run as any other.
        app = FakeApp()
        svc, image = service(app, *ARTIST)
        with patch.object(outpaint, "find", side_effect=ValueError("an odd picture")):
            self.assertIsNone(svc._outpaint(image, app, {"prompt": "outpaint"}, 7, 2, AUTO_EDIT))
        self.assertEqual((app.seen, svc.state.notices, image.widened), ([], [], None))

    def test_a_long_band_is_painted_in_parts_and_shown_as_one_layer(self):
        size, kept = (2796, 1664), (300, 0, 2796, 1664)
        canvas = grown(size, kept), chosen(size, (0, 0, 300, 1664))
        parts = outpaint.plan(outpaint.find(*canvas), outpaint.ONE_MEGAPIXEL, sized=FIBO)
        self.assertEqual(len(parts), 2)
        (rough,) = outpaint.plan(outpaint.find(*canvas), outpaint.ONE_MEGAPIXEL, draft=True, sized=FIBO)  # one piece
        app = FakeApp()
        _svc, image, layers = self.outpaint(app, 2, canvas=canvas)
        self.assertEqual([layer.label for layer in layers], ["Wide · FIBO Turbo", "Close · FIBO Turbo"])
        first, second = (part.context for part in parts)
        self.assertEqual(
            [call.options["context_rect"] for call in app.seen], [rough.context, first, second, first, second]
        )
        self.assertEqual(
            [call.options["fibo_edit_mode"] for call in app.seen], ["replace", "redraw", "redraw", "replace", "replace"]
        )
        self.assertEqual([call.seed for call in app.seen], [7, 7, 7, 8, 8])
        colours = [(10 + 60 * number, 200, 50, 255) for number in range(5)]  # what each call drew
        draft, one, two, three, four = app.seen
        self.assertIs(draft.visible, canvas[0])  # the draft sees the document
        self.assertEqual(
            (one.visible.getpixel((150, 400)), one.visible.getpixel((150, 1200))), (colours[0], colours[0])
        )
        # The second part is redrawn with the first part's redraw above it and the draft still in its own area.
        self.assertEqual(
            (two.visible.getpixel((150, 400)), two.visible.getpixel((150, 1200))), (colours[1], colours[0])
        )
        self.assertIs(three.visible, canvas[0])  # the close result starts from the document again
        self.assertEqual((four.visible.getpixel((150, 400)), four.visible.getpixel((150, 1200))), (colours[3], WHITE))
        self.assertEqual(two.selection.getbbox(), (0, 794, 338, 1664))
        for layer in layers:
            self.assertEqual((layer.origin, layer.mask_kind), (Rect(0, 0, 338, 1664), "pixels"))
        wide, close = (Image.frombytes("RGBA", (338, 1664), layer.rgba) for layer in layers)
        self.assertEqual((wide.getpixel((150, 400)), wide.getpixel((150, 1200))), (colours[1], colours[2]))
        self.assertEqual((close.getpixel((150, 400)), close.getpixel((150, 1200))), (colours[3], colours[4]))
        self.assertEqual(image.layers, layers)  # neither the parts nor the draft are results

    def test_a_band_painted_coarsely_is_said_to_be(self):
        size, kept = (4000, 2000), (0, 0, 2400, 2000)
        app = FakeApp()
        svc, _image, layers = self.outpaint(app, 1, canvas=(grown(size, kept), chosen(size, (2400, 0, 4000, 2000))))
        self.assertEqual(len(layers), 1)
        self.assertIn("The new area is deep, so it was painted at", svc.state.notices[0])
        self.assertIn("growing the canvas in smaller steps keeps it sharp", svc.state.notices[0])

    def test_a_result_that_fails_leaves_the_ones_already_whole(self):
        app = FakeApp(fail={2})  # the first result's two passes are whole; the second result's fill fails
        svc, image, layers = self.outpaint(app, 3)
        self.assertEqual([layer.label for layer in layers], ["Wide · FIBO Turbo"])
        self.assertEqual(layers[0].name, "Generative Fill: outpaint")
        self.assertTrue(svc.state.notices[1].startswith("FIBO Turbo could not make result 2 ("))
        self.assertTrue(svc.state.notices[1].endswith("), so the job stopped there."))  # result 3 was not tried
        self.assertEqual(len(app.seen), 3)
        self.assertEqual((image.widened, image.painted, image.pending), (None, None, layers))
        failing = FakeApp(fail={0})
        svc, image = service(failing, *ARTIST)
        with self.assertRaisesRegex(RuntimeError, "the engine fell over"):
            svc._outpaint(image, failing, {"prompt": "outpaint"}, 7, 2, AUTO_EDIT)
        self.assertEqual((image.widened, image.painted), (None, None))


class JobTests(unittest.TestCase):
    """The whole job, as a panel starts it (the harness of the removal plan's tests: its engine stages plain repairs)."""

    def job(self, selection, model=AUTO_EDIT, installed=(TURBO_ID, QWEN21_LIGHTNING_ID)):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        named = patch.dict(plan.NAMES, {TURBO_ID: "FIBO 2.0 Edit Turbo"})
        named.start()
        self.addCleanup(named.stop)
        size, kept = (280, 200), (0, 0, 240, 200)
        sized = patch.object(plan, "SIZE", size)  # the harness's engine then draws over the whole grown canvas
        sized.start()
        self.addCleanup(sized.stop)
        svc = plan.service(set(installed), (240, 0, 40, 200))
        svc.bridge.picture, svc.bridge.selection, svc.bridge.profile = grown(size, kept), selection, Path(folder.name)
        svc.app.active_model_id = lambda: QWEN21_LIGHTNING_ID
        svc._edit_auto = Mock(
            return_value=[
                plan.repair(selection, "Qwen"),
                plan.repair(selection, "FIBO Preserve"),
                plan.repair(selection, "FIBO Replace"),
            ]
        )
        svc._job("fill", {"model": model, "prompt": "outpaint", "variations": 2, "seed": 7})
        self.assertEqual(svc.state.state, "done", svc.state.message)
        return svc

    def test_an_automatic_edit_of_empty_canvas_is_two_outpaints_not_automatics_three_edits(self):
        svc = self.job(chosen((280, 200), (238, 0, 280, 200)))
        svc._edit_auto.assert_not_called()
        # The harness's canvas is small (280 x 200), so one view serves: a fill a result, and no word of views.
        self.assertEqual(svc.calls, [(TURBO_ID, 1)] * 2)
        self.assertEqual(svc.state.variation_labels, ["FIBO Turbo", "FIBO Turbo"])
        self.assertEqual(svc.state.variations, ["Generative Fill: outpaint (1)", "Generative Fill: outpaint (2)"])
        self.assertEqual(
            svc.state.notices,
            ["The selection is empty canvas, so FIBO Turbo carried the picture on into it. " + outpaint.STEER],
        )
        self.assertEqual(svc.bridge.history_labels[-1], "Generative Fill: outpaint")  # in the document as one step
        self.assertEqual(svc._choice_info, {"edit": True, "automatic": True, "share": round(42 * 200 / (280 * 200), 5)})

    def test_an_automatic_edit_of_the_picture_runs_as_it_did(self):
        svc = self.job(chosen((280, 200), (60, 40, 140, 120)))
        svc._edit_auto.assert_called_once()
        self.assertEqual(svc.calls, [])
        self.assertEqual(svc.state.variation_labels, ["Qwen", "FIBO Preserve", "FIBO Replace"])


class Runner:
    def __init__(self, *args, **kwargs):
        pass

    def run(self, fn):
        return fn(None, None, None)

    def done(self, message):
        pass

    def fail(self, error):
        pass


class EngineTests(unittest.TestCase):
    """The engine's side: a job may choose its crop, and ask for the new area to be matched in tone across the edge."""

    def fill(self, **chosen_for_job):
        app = App.__new__(App)
        app.settings = Settings(
            remote_fibo=True,
            fibo_context_mode="full",
            fibo_context_percent=100,
            fibo_edit_mode="preserve",
            fibo_boundary_match=False,
            auto_feather=False,
            rank_variations=False,
            seam_correction=False,
        )
        app.io = Mock()
        app.io.image_rect.return_value = Rect(0, 0, 3639, 1440)
        app.io.selection_rect.return_value = Rect(3343, 0, 296, 1440)
        app.io.export_region.side_effect = lambda im, r: (b"image", bytes(r.area * 4))
        app.io.export_selection_mask.side_effect = lambda im, r: (
            png.encode(r.width, r.height, bytes(r.area), 1),
            bytes(r.area),
        )
        app.io.insert_results.return_value = []
        app._check_image = Mock()
        model = ModelSpec(
            arch="fibo2", template="fibo2_edit", unet="fibo2_edit_turbo_nvfp4.safetensors", clip1="encoder", vae="vae"
        )
        app.resolve_model = Mock(return_value=(None, model))
        app.log, app.server = Mock(), Mock()
        app.paths = SimpleNamespace(temp=Path("unused"))
        app.runner_cls, app.interactive = Runner, False
        engine = Mock()
        engine.inpaint.return_value = GenerationResult([], 123)
        app.backend = Mock(return_value=engine)
        app._after_generation, app._debug_dump, app._match_removal_edge = Mock(), Mock(), Mock()
        with app.choosing(**chosen_for_job):
            app.generative_fill(object(), outpaint.CONTINUE, "", 1, None, 123, "active")
        return app, engine.inpaint.call_args.args[0], app.io.export_region.call_args.args[1]

    def test_the_jobs_crop_is_the_one_the_model_gets_at_its_own_working_size(self):
        _app, request, crop = self.fill(**outpaint.SETTINGS, context_rect=(2817, 0, 822, 1440))
        self.assertEqual(crop, Rect(2817, 0, 822, 1440))  # not the whole canvas the saved Full context asks for
        self.assertEqual((request.width, request.height), (822, 1440))
        self.assertEqual((request.work_width, request.work_height), workflow.fibo_trained_size(822, 1440))
        self.assertEqual(request.fibo_edit_mode, "replace")
        self.assertFalse(request.tiles)
        _app, _request, usual = self.fill()
        self.assertEqual(usual, Rect(0, 0, 3639, 1440))  # without the choice: as before

    def test_a_crop_that_does_not_hold_the_selection_is_refused(self):
        from openfill.backend import BackendError

        with self.assertRaisesRegex(BackendError, "does not hold the selection"):
            self.fill(context_rect=(0, 0, 800, 1440))

    def test_a_redraw_hides_the_selection_from_the_reference_and_starts_from_what_is_there(self):
        from openfill.config import FIBO_EDIT_MODES

        graphs = {}
        for mode in ("replace", "preserve", "redraw"):
            _app, request, _crop = self.fill(
                **{**outpaint.SETTINGS, "fibo_edit_mode": mode}, context_rect=(2817, 0, 822, 1440)
            )
            self.assertEqual(request.fibo_edit_mode, mode)
            graphs[mode] = workflow.build_fibo2_edit(request, "image.png", "mask.png", 123, workflow.Capabilities())
        replace, preserve, redraw = graphs["replace"], graphs["preserve"], graphs["redraw"]
        # As Replace: the model's reference shows the selection grey, so a soft draft cannot be copied from it.
        self.assertEqual(redraw["encode"]["inputs"]["images.image_1"], ["selection_guide", 0])
        self.assertEqual(redraw["encode"]["inputs"]["prompt"], replace["encode"]["inputs"]["prompt"])
        # As Preserve: it starts from the picture as it is (the draft in the selection), with noise there only.
        self.assertEqual(redraw["sampler"]["inputs"]["latent_image"], ["latent_mask", 0])
        self.assertEqual(
            (redraw["original_latent"], redraw["latent_mask"]), (preserve["original_latent"], preserve["latent_mask"])
        )
        self.assertEqual(redraw["sampler"]["inputs"]["denoise"], workflow.FIBO_REDRAW_DENOISE)
        self.assertEqual(workflow.FIBO_REDRAW_DENOISE, 0.6)
        # The two older modes are as they were.
        self.assertEqual(
            (replace["sampler"]["inputs"]["denoise"], preserve["sampler"]["inputs"]["denoise"]), (1.0, 0.75)
        )
        self.assertEqual(replace["sampler"]["inputs"]["latent_image"], ["encode", 2])
        self.assertNotIn("original_latent", replace)
        self.assertNotIn("selection_guide", preserve)
        self.assertNotIn("redraw", FIBO_EDIT_MODES)  # a job's choice: never in the panel's menu or the saved settings

    def test_the_new_area_is_matched_across_the_edge_only_when_the_job_asks(self):
        app, _request, _crop = self.fill(**outpaint.SETTINGS, context_rect=(2817, 0, 822, 1440))
        app._match_removal_edge.assert_called_once()
        app, _request, _crop = self.fill(context_rect=(2817, 0, 822, 1440))
        app._match_removal_edge.assert_not_called()


if __name__ == "__main__":
    unittest.main()
