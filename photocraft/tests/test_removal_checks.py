# SPDX-License-Identifier: Apache-2.0
"""Automatic Remove's shared checks and first-visible repair, with no engine required."""

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image, ImageChops, ImageDraw

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "photocraft"), str(ROOT / "gimp-openfill")]
sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_auto_removal as auto  # noqa: E402
from openfill_photocraft import removal_check as check  # noqa: E402
from openfill_photocraft import removal_table  # noqa: E402
from openfill_photocraft.bridge import PCImage, PCLayer  # noqa: E402

from openfill import quality  # noqa: E402
from openfill.geometry import Rect, plan_native_removal  # noqa: E402
from openfill.remote_models import FLUX3_KLEIN_ID, IDEOGRAM46_INT8_ID, ROREM_ID  # noqa: E402

TRIO = [FLUX3_KLEIN_ID, IDEOGRAM46_INT8_ID, ROREM_ID]


def reference_score(before, after, selection):
    """Whole context for comparison with the tighter crop and one-pixel gradient halo."""
    left, top, right, bottom = selection.getbbox()
    ctx = plan_native_removal(Rect(left, top, right - left, bottom - top), Rect(0, 0, *before.size)).context
    crop = ctx.x, ctx.y, ctx.right, ctx.bottom
    scale = min(1.0, check.SIDE / max(ctx.width, ctx.height))
    size = max(8, round(ctx.width * scale)), max(8, round(ctx.height * scale))

    def reduced(picture):
        small = picture.crop(crop).convert("RGB").resize(size, Image.Resampling.BOX)
        return quality.Buffer(*size, small.tobytes(), 3)

    mask = check.removal_mask(selection.crop(crop)).resize(size, Image.Resampling.BOX)
    return quality.edge_persistence(reduced(before), reduced(after), quality.signed_distance(*size, mask.tobytes()))


class SharedCheckTests(unittest.TestCase):
    def test_an_empty_core_has_no_span_at_either_end(self):
        for size in ((1, 1), (100, 20), (8, 90)):
            for axis in (0, 1):
                self.assertEqual(check._span(Image.new("L", size), axis), 0)

    def test_cropped_composite_matches_full_document_with_offset_and_alpha(self):
        visible = Image.new("RGBA", (940, 620), (210, 40, 70, 223))
        selection = Image.new("L", visible.size)
        selection.paste(182, (17, 72, 91, 119))
        checks = check.RemovalChecks(visible, selection)
        self.assertNotEqual(checks.crop, (0, 0, *visible.size))
        for x, y in [(-42, 50), (52, -17), (42, 83), (887, 600)]:
            rect = Rect(x, y, 184, 130)
            pixels = Image.new("RGBA", (rect.width, rect.height), (127, 130, 129, 221))
            pixels.paste((20, 150, 40, 128), (70, 40, 100, 104))
            for kind in ("", "selection", "pixels"):
                with self.subTest(origin=(x, y), kind=kind):
                    mask = Image.new("L", pixels.size, 153 if kind == "pixels" else 255)
                    layer = PCLayer(None, "test", rect, pixels.tobytes(), mask_kind=kind, mask=mask.tobytes())
                    if kind == "selection":
                        mask = selection.crop((rect.x, rect.y, rect.right, rect.bottom))
                    reference = visible.convert("RGB")
                    reference.paste(pixels.convert("RGB"), (x, y), ImageChops.multiply(pixels.getchannel("A"), mask))
                    self.assertEqual(check.composite(visible, selection, layer), reference)
                    self.assertEqual(
                        check._composite_crop(visible, selection, layer, checks.crop), reference.crop(checks.crop)
                    )
                    self.assertEqual(
                        checks.guide_left(layer), check.guide_share(visible, reference, selection) > check.GUIDE_LEFT
                    )

    def test_shared_context_preserves_score_at_image_edge_and_interior(self):
        before = Image.linear_gradient("L").resize((537, 314)).convert("RGBA")
        ImageDraw.Draw(before).line((0, 1, 536, 292), fill="red", width=8)
        after = before.copy()
        ImageDraw.Draw(after).line((0, 4, 536, 297), fill="green", width=4)
        for box in [(0, 0, 64, 45), (256, 107, 330, 203), (450, 207, 537, 314), (0, 0, 537, 314)]:
            with self.subTest(box=box):
                selection = Image.new("L", before.size)
                ImageDraw.Draw(selection).ellipse(box, fill=255)
                self.assertEqual(check.persistence(before, after, selection), reference_score(before, after, selection))

    def test_three_alternatives_share_one_mask_and_distance_field(self):
        before, mask = auto.scene()
        with (
            patch.object(check, "removal_mask", wraps=check.removal_mask) as expand,
            patch.object(quality, "signed_distance", wraps=quality.signed_distance) as distance,
        ):
            checks = check.RemovalChecks(before, mask)
            self.assertEqual(
                [checks.object_remains(auto.staged(picture, mask)) for picture in (before, auto.wall(), before)],
                [True, False, True],
            )
            self.assertEqual((expand.call_count, distance.call_count), (1, 1))

    def test_empty_or_barely_visible_selection_does_not_discard_or_reorder(self):
        before, mask = auto.scene()
        for selection in (None, Image.new("L", before.size), mask.point(lambda v: v // 4)):
            checks = check.RemovalChecks(before, selection)
            unchanged = auto.staged(before, mask)
            self.assertFalse(checks.object_remains(unchanged))
            self.assertFalse(checks.guide_left(unchanged))
            layers = [unchanged, auto.staged(auto.wall(), mask), auto.staged(before, mask)]
            self.assertIs(checks.preferred_order(layers, TRIO), layers)

    def test_guide_can_survive_even_if_no_edge_score_is_available(self):
        before, mask = auto.scene((0, 0, 1, 1))
        layer = auto.staged(Image.new("RGB", auto.SIZE, (128, 128, 128)), mask)
        with patch.object(check, "SIDE", 8):  # at this reduction even the expanded mark vanishes
            checks = check.RemovalChecks(before, mask)
            self.assertIsNone(checks.window)
            self.assertFalse(checks.object_remains(layer))
            self.assertTrue(checks.guide_left(layer))


def diagonal():
    mask = Image.new("L", auto.SIZE)
    ImageDraw.Draw(mask).line((4, 4, 235, 195), fill=255, width=7)
    return mask


class PreferredOrderTests(unittest.TestCase):
    def test_widening_a_sparse_subject_keeps_its_shape_and_full_repair(self):
        # A broad shadow makes the subject look solid. Only its shape evidence
        # may come from the original mask, never the coverage of a repair.
        wide = self.mask.copy()
        wide.paste(255, (30, 110, 210, 190))
        layers = [auto.staged(self.wall, wide, name) for name in ("first", "second", "third", "extra")]
        checks = check.RemovalChecks(self.wall, wide)
        methods = [*TRIO, ROREM_ID]
        self.assertFalse(check._sparse_across_frame(wide, wide.getbbox()))
        self.assertTrue(check._sparse_across_frame(self.mask, self.mask.getbbox()))
        self.assertIsNot(checks.preferred_order(layers, methods)[0], layers[2])
        for original in (Image.new("L", wide.size), self.mask.resize((48, 40))):
            self.assertIsNot(checks.preferred_order(layers, methods, original_selection=original)[0], layers[2])
        picked = checks.preferred_order(layers, methods, original_selection=self.mask)
        self.assertEqual(picked, [layers[2], layers[1], layers[0], layers[3]])
        self.assertEqual(picked[0].mask, wide.tobytes())
        self.assertIs(checks.selection, wide)

    def test_original_shape_cannot_override_sparse_final_evidence(self):
        before = Image.new("L", auto.SIZE)
        before.paste(255, (100, 80, 108, 88))
        checks = check.RemovalChecks(self.wall, self.mask)
        self.assertIs(checks.preferred_order(self.layers, TRIO, original_selection=before)[0], self.layers[2])

    def test_automatic_uses_cached_document_mask_only_for_a_widened_job(self):
        wide = self.mask.copy()
        wide.paste(255, (30, 110, 210, 190))
        table = ((1.01, (("flux3", 1), ("rorem", 2))),)
        with tempfile.TemporaryDirectory() as profile, patch.object(removal_table, "SIZES", table):
            for expanded in (False, True):
                svc = auto.service(Path(profile), {method: self.wall for method in TRIO}, installed=())
                svc.app.installed_models = lambda mode: [SimpleNamespace(id=m, name=m) for m in TRIO]
                svc.bridge.picture, svc.bridge.selection = self.wall, wide
                image = PCImage(svc.bridge, "picture.png", 0)
                image._snapshot = (7, self.wall, self.mask if expanded else wide)
                image.widened = wide if expanded else None
                layers = svc._remove_auto(image, svc.app, 7, 1)
                self.assertEqual(layers[0].label == "RORem", expanded)
                self.assertEqual(layers[0].mask, wide.tobytes())
                self.assertEqual(len(svc.calls), 3)
                self.assertEqual([layer.visible for layer in layers], [True, False, False])

    def test_binary_rims_match_exact_morphology_at_corners_and_holes(self):
        mask = self.mask.copy()
        mask.paste(255, (0, 0, 75, 70))
        mask.putpixel((25, 23), 0)
        mask.putpixel((239, 0), 255)
        for inside, sample in ((False, mask), (True, ImageChops.invert(mask))):
            from PIL import ImageFilter

            exact = ImageChops.subtract(sample.filter(ImageFilter.MaxFilter(13)), sample.filter(ImageFilter.MaxFilter(5)))
            self.assertEqual(check._rim(mask, inside=inside).tobytes(), exact.tobytes())

    def test_quiet_halo_requires_agreement_inside_and_texture_preservation(self):
        core = Image.new("L", (160, 160))
        core.paste(255, (14, 20, 140, 120))
        outer = check._rim(core)

        def gray(value):
            return Image.new("RGB", core.size, (value,) * 3)

        def choose(a, b, c):
            return check._cleaner_fill(core, outer, 0.0, gray(120), a, b, c)

        self.assertTrue(choose(gray(124), gray(136), gray(120)))
        self.assertTrue(choose(gray(116), gray(104), gray(120)))
        self.assertFalse(choose(gray(120), gray(136), gray(124)))
        self.assertFalse(choose(gray(124), gray(126), gray(120)))
        self.assertFalse(choose(gray(135), gray(136), gray(120)))
        self.assertFalse(choose(gray(124), Image.new("RGB", core.size, (140, 112, 120)), gray(120)))
        bad = gray(120)
        bad.paste((160, 160, 160), (30, 30, 130, 110))
        self.assertFalse(choose(gray(124), gray(136), bad))

    def test_texture_recovery_must_not_add_a_color_seam(self):
        core = Image.new("L", (160, 160))
        core.paste(255, (15, 15, 145, 145))

        def stripes(level):
            tile = Image.new("RGB", core.size, (level,) * 3)
            for x in range(0, 160, 9):
                tile.paste((level + 48,) * 3, (x, 0, x + 1, 160))
            return tile

        dull = Image.new("RGB", core.size, (110, 110, 110))
        wall = stripes(110)
        self.assertTrue(check._texture_consensus(wall, core, dull, wall, dull))
        self.assertFalse(check._texture_consensus(wall, core, dull, wall, wall))
        self.assertFalse(check._restores_texture(wall, core, dull, stripes(131)))

    def test_large_surface_tint_needs_both_peers_rim_and_preserved_texture(self):
        core = Image.new("L", auto.SIZE)
        core.paste(255, (48, 45, 192, 155))

        def stripes(offset):
            base = Image.new("RGB", auto.SIZE, tuple(v + d for v, d in zip((60, 105, 150), offset, strict=True)))
            draw = ImageDraw.Draw(base)
            for x in range(0, base.width, 9):
                draw.line((x, 0, x, base.height - 1), fill=tuple(v + 48 for v in base.getpixel((x, 0))))
            return base

        wall = stripes((0, 0, 0))
        cool = stripes((-11, 0, 11))
        lighter = stripes((20, 20, 20))
        flat = Image.new("RGB", wall.size, wall.getpixel((1, 1)))
        middle = wall.copy()
        middle.paste(cool.crop((56, 53, 184, 147)), (56, 53))
        self.assertTrue(check._color_cast(wall, core, wall, cool, wall))
        self.assertFalse(check._color_cast(wall, core, wall, lighter, wall))
        self.assertFalse(check._color_cast(wall, core, lighter, cool, wall))
        self.assertFalse(check._color_cast(wall, core, wall, cool, cool))
        self.assertFalse(check._color_cast(wall, core, flat, cool, wall))
        self.assertFalse(check._color_cast(wall, core, wall, middle, wall))
        self.assertFalse(check._color_cast(flat, core, flat, cool, flat))
        self.assertFalse(check._color_cast(wall, Image.new("L", auto.SIZE, 255), wall, cool, wall))
        checks = check.RemovalChecks(wall, core)
        matte = check.removal_mask(core)
        layers = [auto.staged(picture, matte) for picture in (wall, cool, wall)]
        with patch.object(checks, "_outlier", return_value=False):
            self.assertIs(checks.preferred_order(layers, TRIO)[0], layers[0])
            self.assertIs(checks.preferred_order([layers[0], layers[1], layers[1]], TRIO)[0], layers[1])

    def test_smaller_compact_subject_only_on_moderate_texture(self):
        for box, texture, promote in (
            ((100, 70, 130, 100), 0.25, True),
            ((100, 70, 130, 100), 0.04, False),
            ((100, 70, 130, 100), None, False),
            ((100, 70, 130, 100), 0.6, False),
            ((100, 70, 110, 80), 0.25, False),
            ((100, 70, 199, 77), 0.25, False),
        ):
            mask = Image.new("L", auto.SIZE)
            mask.paste(255, box)
            checks = check.RemovalChecks(self.wall, mask)
            layers = [auto.staged(self.wall, mask, label) for label in ("a", "b", "c", "d")]
            with (
                self.subTest(box=box, texture=texture),
                patch.object(check, "_surrounding_detail", return_value=texture),
            ):
                result = checks.preferred_order(layers, [*TRIO, ROREM_ID])
                self.assertEqual([layer.label for layer in result], list("bacd" if promote else "abcd"))

    def test_faint_rim_only_loses_with_two_agreeing_repairs_on_a_quiet_background(self):
        mask = Image.new("L", auto.SIZE)
        mask.paste(255, (47, 75, 161, 129))
        wall = Image.new("RGB", auto.SIZE, (92, 92, 92))
        checks = check.RemovalChecks(wall, mask)
        expanded = check.removal_mask(mask).point([0] * 128 + [255] * 128)
        clean = auto.staged(wall, expanded)
        faint = auto.staged(Image.new("RGB", auto.SIZE, (101, 101, 101)), expanded)
        layers = [clean, faint, clean]
        self.assertTrue(checks.preferred_order(layers, TRIO)[0] is clean)
        self.assertTrue(checks.preferred_order([clean, faint, faint], TRIO)[0] is faint)
        with patch.object(check, "_surrounding_detail", return_value=0.2):
            self.assertTrue(checks.preferred_order(layers, TRIO)[0] is faint)

    def setUp(self):
        self.wall = Image.new("RGB", auto.SIZE, (20, 85, 160))
        self.mask = diagonal()
        self.layers = [auto.staged(self.wall, self.mask, label) for label in ("flux", "ideo", "one")]

    def test_a_tiny_core_with_a_distant_faint_pixel_has_no_span(self):
        mask = Image.new("L", (9, 9))
        mask.putpixel((1, 1), 255)
        mask.putpixel((8, 8), 1)
        self.assertFalse(check._sparse_across_frame(mask, mask.getbbox()))

    def test_reorders_only_known_prefix_preserves_ideogram_and_other_variations(self):
        checks = check.RemovalChecks(self.wall, self.mask)
        layers = self.layers + [auto.staged(self.wall, self.mask, label) for label in ("two", "last")]
        result = checks.preferred_order(layers, [*TRIO, ROREM_ID, "other"])
        self.assertEqual([layer.label for layer in result], ["one", "ideo", "flux", "two", "last"])
        self.assertEqual(layers[0].label, "flux")
        result = checks.preferred_order(self.layers, [FLUX3_KLEIN_ID, "rorem-sdxl", ROREM_ID])
        self.assertEqual([layer.label for layer in result], ["ideo", "flux", "one"])
        for methods in (
            ["FLUX 3", "Ideogram", "RORem"],
            TRIO[::-1],
            TRIO[:2],
            [FLUX3_KLEIN_ID, "other", ROREM_ID],
            [FLUX3_KLEIN_ID, FLUX3_KLEIN_ID, ROREM_ID],
        ):
            self.assertIs(checks.preferred_order(self.layers, methods), self.layers)

    def test_large_shadow_crossing_half_the_image_requires_texture_evidence(self):
        mask = Image.new("L", auto.SIZE)
        mask.paste(255, (15, 20, 225, 185))
        original = Image.new("L", auto.SIZE)
        original.paste(255, (50, 35, 190, 155))
        checks = check.RemovalChecks(self.wall, mask)
        repairs = [auto.staged(self.wall, mask, name) for name in ("first", "second", "third")]
        with patch.object(check, "_restores_texture", return_value=True) as restored:
            self.assertIs(checks.preferred_order(repairs, TRIO), repairs)
            self.assertIs(checks.preferred_order(repairs, TRIO, original_selection=mask), repairs)
            restored.assert_not_called()
            result = checks.preferred_order(repairs, TRIO, original_selection=original)
            self.assertIs(result[0], repairs[1])
            self.assertEqual(set(map(id, result)), set(map(id, repairs)))
        self.assertIs(checks.preferred_order(repairs, TRIO, original_selection=original), repairs)

    def test_large_repair_needs_matching_detail_interior_and_rim(self):
        core = Image.new("L", (120, 120))
        core.paste(255, (12, 12, 108, 108))
        textured = Image.new("RGB", core.size, "grey")
        for x in range(-120, 120, 10):
            ImageDraw.Draw(textured).line((x, 0, x + 30, 119), fill="white")
        plain = Image.new("RGB", core.size, "grey")
        self.assertTrue(check._restores_texture(textured, core, plain, textured))
        self.assertFalse(check._restores_texture(textured, core, textured, plain))
        blurred = textured.copy()
        blurred.paste(plain.crop((12, 12, 108, 108)), (12, 12))
        blurred.paste(textured.crop((20, 20, 100, 100)), (20, 20))
        self.assertFalse(check._restores_texture(textured, core, plain, blurred))
        self.assertFalse(check._restores_texture(plain, core, plain, textured))

    def test_a_broad_subject_promotes_only_an_accepted_ideogram_in_the_normal_trio(self):
        mask = Image.new("L", auto.SIZE)
        mask.paste(255, (47, 75, 161, 129))
        checks = check.RemovalChecks(self.wall, mask)
        layers = [auto.staged(self.wall, mask, label) for label in ("flux", "ideo", "one", "extra")]
        ordered = checks.preferred_order(layers, [*TRIO, ROREM_ID])
        self.assertEqual([item.label for item in ordered], ["ideo", "flux", "one", "extra"])
        self.assertIs(ordered[3], layers[3])
        self.assertEqual(layers[0].label, "flux")
        for ids in (TRIO[:2], TRIO[::2], TRIO[::-1], [TRIO[0], "unknown", TRIO[2]]):
            available = layers[: len(ids)]
            self.assertIs(checks.preferred_order(available, ids), available)
        layers[1].rgba = b""
        self.assertIs(checks.preferred_order(layers, [*TRIO, ROREM_ID]), layers)

    def test_faint_small_and_nearly_whole_subjects_keep_the_normal_trio(self):
        for box, alpha in (((60, 60, 120, 120), 160), ((10, 10, 42, 42), 255), ((10, 10, 232, 186), 255)):
            mask = Image.new("L", auto.SIZE)
            mask.paste(alpha, box)
            checks = check.RemovalChecks(self.wall, mask)
            self.assertIs(checks.preferred_order(self.layers, TRIO), self.layers)

    def test_a_disagreeing_leader_is_demoted_without_new_full_size_composites(self):
        mask = Image.new("L", auto.SIZE)
        mask.paste(255, (47, 75, 161, 129))
        checks = check.RemovalChecks(self.wall, mask)
        layers = [auto.staged(Image.new("RGB", auto.SIZE, (v, v, v)), mask) for v in (170, 25, 168)]
        with patch.object(check, "_composite_crop", wraps=check._composite_crop) as crop:
            for layer in layers:
                checks.object_remains(layer)
            self.assertIs(checks.preferred_order(layers, TRIO), layers)
            self.assertEqual(crop.call_count, 3)

    def test_small_differences_or_three_incompatible_repairs_leave_the_prior_choice_alone(self):
        mask = Image.new("L", auto.SIZE)
        mask.paste(255, (47, 75, 161, 129))
        for levels in ((121, 124, 121), (215, 101, 10), (100, 102, 222)):
            checks = check.RemovalChecks(self.wall, mask)
            layers = [auto.staged(Image.new("RGB", auto.SIZE, (v, v, v)), mask) for v in levels]
            self.assertIs(checks.preferred_order(layers, TRIO)[0], layers[1])

    def test_an_unusual_flux_repair_can_also_lose_its_place(self):
        mask = Image.new("L", auto.SIZE)
        mask.paste(255, (100, 60, 132, 92))
        checks = check.RemovalChecks(self.wall, mask)
        layers = [auto.staged(Image.new("RGB", auto.SIZE, (v, v, v)), mask) for v in (32, 210, 211)]
        self.assertIs(checks.preferred_order(layers, TRIO)[0], layers[1])
        self.assertIs(checks.preferred_order(layers[:2], TRIO[:2])[0], layers[0])

    def test_clear_detail_loss_keeps_a_matching_first_repair(self):
        striped = self.wall.copy()
        draw = ImageDraw.Draw(striped)
        for x in range(0, striped.width, 12):
            draw.line((x, 0, x, striped.height - 1), fill=(70, 135, 210))
        checks = check.RemovalChecks(striped, self.mask)
        matte = check.removal_mask(self.mask)
        sharp = auto.staged(striped, matte)
        soft = auto.staged(self.wall, matte)
        middle = self.layers[1]
        layers = [sharp, middle, soft]
        self.assertIs(checks.preferred_order(layers, TRIO), layers)
        self.assertEqual(checks.preferred_order([soft, middle, sharp], TRIO), [sharp, middle, soft])
        # When both repairs lose the texture, there is no matching first repair to protect.
        other_soft = auto.staged(self.wall, matte)
        self.assertEqual(checks.preferred_order([soft, other_soft], TRIO[::2]), [other_soft, soft])

    def test_quiet_background_skips_detail_comparison_and_missing_repairs_keep_order(self):
        checks = check.RemovalChecks(self.wall, self.mask)
        with patch.object(checks, "_repair_detail", side_effect=AssertionError):
            self.assertEqual(checks.preferred_order(self.layers, TRIO), self.layers[::-1])
            self.layers[2].mask = None
            self.assertIs(checks.preferred_order(self.layers, TRIO), self.layers)
            missing = [None, self.layers[1], self.layers[0]]
            self.assertIs(checks.preferred_order(missing, TRIO), missing)

    def test_solid_subject_tiny_marks_soft_masks_and_one_distant_speck_do_not_qualify(self):
        solid = Image.new("L", auto.SIZE)
        solid.paste(255, (30, 80, 192, 100))
        tiny = Image.new("L", auto.SIZE)
        ImageDraw.Draw(tiny).line((0, 0, 239, 199), fill=255)
        weak = diagonal().point(lambda v: min(v, 155))
        compact = Image.new("L", auto.SIZE)
        compact.paste(255, (6, 6, 43, 35))
        ImageDraw.Draw(compact).line((30, 22, 235, 191), fill=48, width=2)
        compact.putpixel((230, 190), 255)
        for mask in (solid, tiny, weak, compact):
            checks = check.RemovalChecks(self.wall, mask)
            self.assertIs(checks.preferred_order(self.layers, TRIO), self.layers)

    def test_fine_background_texture_keeps_original_order(self):
        surface = Image.frombytes("L", auto.SIZE, bytes((i * 125) % 256 for i in range(auto.SIZE[0] * auto.SIZE[1])))
        checks = check.RemovalChecks(surface.convert("RGB"), diagonal())
        self.assertIs(checks.preferred_order(self.layers, TRIO), self.layers)

    def test_automatic_preserves_render_count_and_selects_first_visible_after_guide_filter(self):
        table = ((1.01, (("flux3", 1), ("rorem", 2))),)
        for grey in (False, True):
            with (
                self.subTest(grey=grey),
                tempfile.TemporaryDirectory() as profile,
                patch.object(removal_table, "SIZES", table),
            ):
                results = {method: self.wall for method in TRIO}
                if grey:
                    results[IDEOGRAM46_INT8_ID] = Image.new("RGB", auto.SIZE, (128, 128, 128))
                svc = auto.service(Path(profile), results, installed=())
                svc.app.installed_models = lambda mode: [SimpleNamespace(id=m, name=m) for m in TRIO]
                svc.bridge.picture, svc.bridge.selection = self.wall, diagonal()
                image = PCImage(svc.bridge, "picture.png", 0)
                layers = svc._remove_auto(image, svc.app, 7, 1)
                expected = ["RORem", "FLUX 3", "RORem"] if grey else ["RORem", "Ideogram", "FLUX 3"]
                self.assertEqual([layer.label for layer in layers], expected)
                self.assertEqual([layer.visible for layer in layers], [True, False, False])
                self.assertEqual(image.pending, layers)
                self.assertEqual(
                    svc.calls, [(FLUX3_KLEIN_ID, 1), (IDEOGRAM46_INT8_ID, 1), (ROREM_ID, 2 if grey else 1)]
                )


if __name__ == "__main__":
    unittest.main()
