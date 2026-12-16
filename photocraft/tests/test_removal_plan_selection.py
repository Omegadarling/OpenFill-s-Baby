# SPDX-License-Identifier: Apache-2.0
"""Automatic Remove plans for the selection that was made. An engine with only some of the rated methods gets the
rated plan for the sizes of selection they are rated for, the advice says how many repairs it makes for a selection of
each size (the panel knows only the selection's bounds), and elsewhere the older advice applies as before. With every
method installed, the plan is 0.27.0's."""

import itertools
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "photocraft"), str(ROOT / "gimp-openfill")]

from openfill_photocraft import removal_plan, removal_table  # noqa: E402
from openfill_photocraft.bridge import PCImage, PCLayer  # noqa: E402
from openfill_photocraft.removal_advice import H3_TIP, TEXTURE_REMOVAL, recommend  # noqa: E402
from openfill_photocraft.removal_plan import AUTO_REMOVAL, TIP  # noqa: E402
from openfill_photocraft.service import LAST_METHOD, JobState, Service, selection_share  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

from openfill.geometry import Rect  # noqa: E402
from openfill.remote_models import (  # noqa: E402
    DEV_ID,
    FLUX3_KLEIN_ID,
    H3_IMAGE_ID,
    LAMA_ID,
    MOSS_ANYPAINT_ID,
    QWEN21_LIGHTNING_ID,
    ROREM_ID,
)

# removal_table.SIZES as 0.27.0 shipped it (rated 2026-11-24): the tests hold when new ratings rewrite the table.
TABLE = (
    (0.01, (("rorem", 2), ("qwen", 1), ("lama", 1))),
    (0.05, (("flux3", 1), ("rorem", 2), ("qwen", 1))),
    (1.01, (("flux3", 1), ("rorem", 2), ("qwen", 1))),
)
SIZE = (240, 200)   # 48 000 pixels
BOXES = {0.005: (110, 90, 16, 15), 0.03: (100, 80, 40, 36), 0.2: (60, 60, 120, 80)}   # (x, y, width, height)
EVERY = frozenset({ROREM_ID, LAMA_ID, QWEN21_LIGHTNING_ID, FLUX3_KLEIN_ID, H3_IMAGE_ID, MOSS_ANYPAINT_ID, DEV_ID})
FLUX3_AND_QWEN = frozenset({FLUX3_KLEIN_ID, QWEN21_LIGHTNING_ID})
UNRATED = frozenset({H3_IMAGE_ID, MOSS_ANYPAINT_ID, DEV_ID})
NAMES = {ROREM_ID: "RORem (SDXL)", LAMA_ID: "LaMa", QWEN21_LIGHTNING_ID: "Qwen Image 2.1 Lightning", FLUX3_KLEIN_ID: "FLUX 3 Klein",
         H3_IMAGE_ID: "MiniMax H3 Image", MOSS_ANYPAINT_ID: "AnyPaint", DEV_ID: "FIBO", "lama-big": "LaMa"}
# What the panel's samples around a selection might say (selection_advice.inspect_pixels).
FEATURES = {"samples": 28, "coverage": 0.03, "aspect": 1.1, "detail": 0.14, "edge": 0.23, "jump": 0.35, "bend": 0.10,
            "chroma": 0.3, "range": 0.4, "highlights": 0, "cool": 0}
# What FLUX 3 and Qwen are told, in full: the plan for a selection of each size.
FLUX3_AND_QWEN_TIP = (
    "Automatic makes one repair, with Qwen, for a selection covering under 1% of the picture and two, with FLUX 3 and "
    "Qwen, for a selection covering 1% or more. Local makes one more where the surroundings are plain. Keep the best one."
)


def first_method_0270(available):
    """``removal_plan.first_method`` as 0.27.0 had it, to compare with."""
    shares = [0.0, *(below for below, _order in removal_table.SIZES[:-1])]
    if any(sum(count for _method, count in removal_plan.steps(share, available)) < removal_plan.RESULTS for share in shares):
        return None
    return removal_plan.steps(shares[len(shares) // 2], available)[0][0]


def picture(box):
    """A striped wall with a red object in ``box``, and the selection around the object."""
    wall = Image.new("RGBA", SIZE, (120, 130, 140, 255))
    draw = ImageDraw.Draw(wall)
    for x in range(0, SIZE[0], 12):
        draw.line((x, 0, x, SIZE[1]), fill=(105, 115, 125, 255))
    x, y, width, height = box
    draw.rectangle((x, y, x + width - 1, y + height - 1), fill=(220, 40, 30, 255))
    chosen = Image.new("L", SIZE)
    ImageDraw.Draw(chosen).rectangle((x, y, x + width - 1, y + height - 1), fill=255)
    return wall, chosen


def shape(draw):
    """A selection drawn by ``draw`` (given an ImageDraw), and the bounds the panel would report for it."""
    chosen = Image.new("L", SIZE)
    draw(ImageDraw.Draw(chosen))
    left, top, right, bottom = chosen.getbbox()
    return chosen, (left, top, right - left, bottom - top)


def share_of(chosen):
    return sum(level * count for level, count in enumerate(chosen.histogram())) / 255 / (SIZE[0] * SIZE[1])


# A round object whose bounds cover 1.19% of the picture and the selection itself 0.92%, and a cable whose bounds cover
# 82% and the selection 0.45%: the bounds and the selection fall in different sizes of the table.
ROUND = shape(lambda draw: draw.ellipse((100, 80, 125, 101), fill=255))
CABLE = shape(lambda draw: draw.line((10, 10, 229, 189), fill=255))


def repair(chosen, label=""):
    """A plain repair over the whole canvas, masked by the selection, as a remote removal stages it."""
    return PCLayer(None, "Object Removal", Rect(0, 0, *SIZE), Image.new("RGBA", SIZE, (120, 130, 140, 255)).tobytes(), None,
                   True, "pixels", 0, 0.0, chosen.tobytes(), None, label)


class FakeBridge:
    """The canvas, the selection and Local's repair; and, for a whole job, the one document they are in."""

    def __init__(self, box, chosen=None):
        self.profile = None
        self.picture, self.selection = picture(box)
        if chosen is not None:
            self.selection = chosen
        self.local = None    # what Local's repair gives: None where the surroundings are too textured to interpolate
        self.textures = []
        self.history_labels, self.revision = ["Open"], 1

    def _snapshot(self, image):
        return self.picture, image.widened if image.widened is not None else self.selection

    def remove_with_texture(self, image, variations, seed, progress, cancelled, *, smooth_only=False):
        self.textures.append((variations, smooth_only))
        if smooth_only and self.local is None:
            return []
        layer = repair(self.selection)
        image.pending, image.pending_group = [layer], ""
        image.layers.append(layer)
        return [layer]

    def active_image(self):
        return PCImage(self, "picture.png", 0)

    def has_image(self, image):
        return True

    def track(self, image):
        return image

    def history(self, image):
        return list(self.history_labels)

    def _revision(self, image):
        return self.revision

    def finish(self, image):
        if image.pending:
            self.history_labels.append(image.pending_group or image.pending[0].name)
            self.revision += 1
        image.pending, image.pending_group = [], ""

    def discard(self, image):
        image.pending, image.pending_group = [], ""


def service(installed, box=BOXES[0.03], remote=True, hidden=(), chosen=None, fail=()):
    """A Service on an engine with ``installed`` removal methods and a selection with bounds ``box`` (None: none), or the
    selection ``chosen`` with bounds ``box``. The methods in ``fail`` fail."""
    svc = Service.__new__(Service)
    svc.state = JobState(state="running")
    svc.bridge = FakeBridge(box or BOXES[0.03], chosen)
    svc.layers, svc.image, svc._choice_kind = [], None, ""
    svc._job_base, svc._expected_history, svc._expected_revision, svc._collapsed = [], [], None, False
    svc._operation_lock = threading.Lock()
    svc._thread, svc._switching, svc._warm = None, False, None
    svc.client = Mock(name="PhotoCraft")   # only for live_selection_key, which the tests that need it replace
    calls, stages = [], []

    def generative_fill(image, prompt, negative, variations, strength, seed, how, remove=False, as_picked=False):
        calls.append((how, variations))
        stages.append(svc.state.stage)
        if how in fail:
            raise RuntimeError("the engine fell over")
        made = [repair(svc.bridge.selection) for _ in range(variations)]
        image.pending, image.pending_group = made, "Object Removal" if variations > 1 else ""
        image.layers.extend(made)
        return made

    app = SimpleNamespace(settings=SimpleNamespace(remote_fibo=remote, fibo_source="studio" if remote else "faraway",
                                                   hidden_models=list(hidden)),
                          installed_models=lambda mode: [SimpleNamespace(id=i, name=NAMES[i]) for i in sorted(installed)],
                          generative_fill=generative_fill, log=Mock())
    app.job_state = svc.state
    svc.app = svc._job_app = app
    svc.app_for = lambda mode: app
    document = {"name": "picture.png", "width": SIZE[0], "height": SIZE[1], "mode": "RGB"}
    svc.photocraft = lambda: ({"connected": True, "document": document, "selection": list(box), "selectionKey": "selection-1"}
                              if box else {"connected": True, "document": document, "selection": None, "selectionKey": ""})

    def request(snapshot):   # the panel's samples, as SelectionSampler gives them once read
        if not snapshot.get("selectionKey"):
            return {"status": "empty", "tip": "Select the object and any shadow you want removed."}
        return {"status": "ready", "features": dict(FEATURES), "key": snapshot["selectionKey"]}

    svc.advice_sampler = SimpleNamespace(request=request)
    svc.calls, svc.stages = calls, stages
    return svc


def older_advice(svc, available):
    """What 0.27.0's removal_advice gave an engine without the rated plan: H3, or the scene's method."""
    app = svc.app
    if app.settings.remote_fibo and H3_IMAGE_ID in available and H3_IMAGE_ID not in app.settings.hidden_models:
        return {"status": "ready", "key": "selection-1", "method": H3_IMAGE_ID, "displayMethod": H3_IMAGE_ID,
                "source": app.settings.fibo_source, "tip": H3_TIP}
    advice = {"status": "ready", "key": "selection-1", **recommend(dict(FEATURES), available, app.settings.remote_fibo)}
    advice["source"] = app.settings.fibo_source if app.settings.remote_fibo else ""
    return advice


class Pinned(unittest.TestCase):
    def setUp(self):
        pinned = patch.object(removal_table, "SIZES", TABLE)
        pinned.start()
        self.addCleanup(pinned.stop)


class PlanTests(Pinned):
    def test_flux3_and_qwen_make_the_rated_two_from_one_percent_and_qwen_alone_below(self):
        self.assertIsNone(removal_plan.first_method(FLUX3_AND_QWEN))   # not for every size: 0.27.0 offered nothing
        for share in (0.01, 0.03, 0.2):
            self.assertEqual(removal_plan.first_method(FLUX3_AND_QWEN, share), FLUX3_KLEIN_ID)
            self.assertEqual(removal_plan.steps(share, FLUX3_AND_QWEN), [(FLUX3_KLEIN_ID, 1), (QWEN21_LIGHTNING_ID, 1)])
            self.assertEqual(removal_plan.made(share, FLUX3_AND_QWEN), ([FLUX3_KLEIN_ID, QWEN21_LIGHTNING_ID], 2))
            self.assertEqual(removal_plan.size_notice(share, FLUX3_AND_QWEN), "")
        self.assertEqual(removal_plan.first_method(FLUX3_AND_QWEN, 0.005), QWEN21_LIGHTNING_ID)
        self.assertEqual(removal_plan.made(0.005, FLUX3_AND_QWEN), ([QWEN21_LIGHTNING_ID], 1))
        self.assertEqual(removal_plan.repairs(0.005, FLUX3_AND_QWEN), 1)
        self.assertEqual(removal_plan.tip(FLUX3_AND_QWEN), FLUX3_AND_QWEN_TIP)
        self.assertEqual(removal_plan.size_notice(0.0046, FLUX3_AND_QWEN),
                         "This selection covers 0.46% of the picture, and for one that size only Qwen of the methods that "
                         "rated best is installed here.")

    def test_the_advice_names_each_size_by_what_this_engine_makes_for_it(self):
        self.assertEqual(removal_plan.by_size(FLUX3_AND_QWEN),
                         [(0.0, 0.01, [QWEN21_LIGHTNING_ID], 1), (0.01, None, [FLUX3_KLEIN_ID, QWEN21_LIGHTNING_ID], 2)])
        self.assertEqual(removal_plan.tip({QWEN21_LIGHTNING_ID, LAMA_ID}),
                         "Automatic makes two repairs, with Qwen and LaMa, for a selection covering under 1% of the picture and "
                         "one, with Qwen, for a selection covering 1% or more. Local makes one more where the surroundings are "
                         "plain. Keep the best one.")
        self.assertEqual(removal_plan.tip({QWEN21_LIGHTNING_ID, H3_IMAGE_ID}, "H3"),   # the same plan for every size
                         "Of the methods that rated best, only Qwen is installed here. Automatic makes one repair with it, and "
                         "Local one more where the surroundings are plain. Keep the best one.")
        self.assertEqual(removal_plan.tip({FLUX3_KLEIN_ID}, "H3"),
                         "Automatic makes one repair, with FLUX 3, for a selection covering 1% or more of the picture. Local "
                         "makes one more where the surroundings are plain. Keep the best one. For a selection covering under "
                         "1%, none of the methods that rated best is installed here, so Automatic uses H3.")
        self.assertTrue(removal_plan.tip({"lama-big"}).endswith(
            "For a selection covering 1% or more, none of the methods that rated best is installed here, so Automatic uses "
            "the method the colours and edges around it suggest."))
        self.assertEqual(removal_plan.tip({FLUX3_KLEIN_ID, LAMA_ID}),
                         "Automatic makes one repair, with LaMa, for a selection covering under 1% of the picture and one, with "
                         "FLUX 3, for a selection covering 1% or more. Local makes one more where the surroundings are plain. "
                         "Keep the best one.")

    def test_a_table_with_three_sizes_is_worded_for_each(self):
        table = ((0.01, (("qwen", 1),)), (0.05, (("flux3", 1), ("qwen", 1))), (1.01, (("lama", 1),)))
        with patch.object(removal_table, "SIZES", table):
            self.assertEqual(removal_plan.tip({FLUX3_KLEIN_ID, QWEN21_LIGHTNING_ID, LAMA_ID}),
                             "Automatic makes one repair, with Qwen, for a selection covering under 1% of the picture; two, "
                             "with FLUX 3 and Qwen, for a selection covering 1% to 5%; and one, with LaMa, for a selection "
                             "covering 5% or more. Local makes one more where the surroundings are plain. Keep the best one.")
            self.assertEqual(removal_plan.tip({FLUX3_KLEIN_ID, QWEN21_LIGHTNING_ID}, "H3"),
                             "Automatic makes one repair, with Qwen, for a selection covering under 1% of the picture and two, "
                             "with FLUX 3 and Qwen, for a selection covering 1% to 5%. Local makes one more where the "
                             "surroundings are plain. Keep the best one. For a selection covering 5% or more, none of the "
                             "methods that rated best is installed here, so Automatic uses H3.")

    def test_shares_are_cut_not_rounded_so_a_size_never_reads_as_the_next(self):
        for share, text in ((0.0046, "0.46%"), (0.0099999, "0.99%"), (0.01, "1%"), (0.012, "1.2%"), (0.0499, "4.9%"),
                            (0.05, "5%"), (0.2, "20%"), (1.0, "100%"), (0.0, "under 0.01%")):
            self.assertEqual(removal_plan.percent(share), text, share)

    def test_an_engine_with_nothing_rated_has_no_plan_at_any_size(self):
        for share in (0.0, 0.005, 0.03, 0.2, 1.0):
            self.assertIsNone(removal_plan.first_method(UNRATED, share))
            self.assertEqual((removal_plan.repairs(share, UNRATED), removal_plan.rated(share, UNRATED)), (0, []))
            self.assertEqual(removal_plan.size_notice(share, UNRATED), "")
        self.assertIn("None of the methods", removal_plan.tip(UNRATED))

    def test_a_method_rated_for_some_sizes_only_plans_for_those(self):
        self.assertIsNone(removal_plan.first_method({FLUX3_KLEIN_ID}, 0.005))
        self.assertEqual(removal_plan.first_method({FLUX3_KLEIN_ID}, 0.03), FLUX3_KLEIN_ID)
        self.assertEqual(removal_plan.first_method({"lama-big"}, 0.005), "lama-big")   # a managed install's own LaMa
        self.assertIsNone(removal_plan.first_method({"lama-big"}, 0.03))
        self.assertEqual(removal_plan.size_notice(0.03, {FLUX3_KLEIN_ID}), "")   # one repair, the most it makes anywhere

    def test_two_repairs_from_one_method_are_the_rated_two(self):
        self.assertEqual(removal_plan.repairs(0.005, {ROREM_ID}), 2)
        self.assertEqual(removal_plan.tip({ROREM_ID}), TIP)

    def test_without_a_share_first_method_is_still_0270s_on_every_engine(self):
        rated = (ROREM_ID, LAMA_ID, QWEN21_LIGHTNING_ID, FLUX3_KLEIN_ID, H3_IMAGE_ID, "rorem-sdxl", "lama-big")
        for size in range(len(rated) + 1):
            for engine in itertools.combinations(rated, size):
                self.assertEqual(removal_plan.first_method(set(engine)), first_method_0270(set(engine)), engine)
                if removal_plan.first_method(set(engine)) is not None:   # the full plan: told as 0.27.0 told it
                    self.assertEqual(removal_plan.tip(set(engine)), TIP, engine)

    def test_tiny_pair_diversifies_only_when_both_methods_are_visible(self):
        self.assertEqual(removal_plan.first_method(EVERY), FLUX3_KLEIN_ID)
        self.assertEqual(removal_plan.steps(0.005, EVERY), [(ROREM_ID, 1), (LAMA_ID, 1), (QWEN21_LIGHTNING_ID, 1)])
        self.assertEqual(removal_plan.made(0.005, EVERY), ([ROREM_ID, LAMA_ID], 2))
        self.assertEqual(removal_plan.steps(0.005, EVERY, 3), removal_plan._table_steps(0.005, EVERY))
        self.assertEqual(removal_plan.steps(0.005, EVERY - {LAMA_ID})[0], (ROREM_ID, 2))
        for share in (0.03, 0.2):
            self.assertEqual(removal_plan.steps(share, EVERY), [(FLUX3_KLEIN_ID, 1), (ROREM_ID, 2), (QWEN21_LIGHTNING_ID, 1)])
        for share in (0.005, 0.03, 0.2):
            self.assertEqual((removal_plan.repairs(share, EVERY), removal_plan.size_notice(share, EVERY)), (2, ""))
        self.assertEqual(removal_plan.tip(EVERY), TIP)

    def test_the_share_comes_from_the_selections_bounds(self):
        for share, box in BOXES.items():
            snapshot = {"document": {"width": SIZE[0], "height": SIZE[1]}, "selection": list(box)}
            self.assertAlmostEqual(selection_share(snapshot), share, places=6)
        for snapshot in ({}, {"document": {"width": 10, "height": 10}, "selection": None}, {"document": None, "selection": [0, 0, 4, 4]},
                         {"document": {"width": 0, "height": 10}, "selection": [0, 0, 4, 4]}):
            self.assertIsNone(selection_share(snapshot))
        for chosen, box in (ROUND, CABLE):   # the bounds and the selection itself fall in different sizes
            bounds = selection_share({"document": {"width": SIZE[0], "height": SIZE[1]}, "selection": list(box)})
            self.assertGreaterEqual(bounds, 0.01)
            self.assertLess(share_of(chosen), 0.01)


class AdviceTests(Pinned):
    def test_flux3_and_qwen_get_the_rated_plan_from_one_percent(self):
        for share in (0.03, 0.2):
            svc = service(FLUX3_AND_QWEN, BOXES[share])
            self.assertEqual(svc.removal_advice(sorted(FLUX3_AND_QWEN)),
                             {"status": "ready", "key": "selection-1", "method": AUTO_REMOVAL, "displayMethod": FLUX3_KLEIN_ID,
                              "source": "studio", "tip": FLUX3_AND_QWEN_TIP})

    def test_below_one_percent_they_get_qwens_one_repair_and_are_told_so(self):
        svc = service(FLUX3_AND_QWEN, BOXES[0.005])
        advice = svc.removal_advice(sorted(FLUX3_AND_QWEN))
        self.assertEqual((advice["status"], advice["method"], advice["displayMethod"]), ("ready", AUTO_REMOVAL, QWEN21_LIGHTNING_ID))
        self.assertEqual(advice["tip"], FLUX3_AND_QWEN_TIP)
        self.assertIn("one repair, with Qwen, for a selection covering under 1%", advice["tip"])

    def test_bounds_larger_than_the_selection_get_advice_that_holds_for_the_selection_itself(self):
        # The panel sees only the bounds (over 1%): the advice also says what a selection under 1% gets.
        for chosen, box in (ROUND, CABLE):
            svc = service(FLUX3_AND_QWEN, box, chosen=chosen)
            advice = svc.removal_advice(sorted(FLUX3_AND_QWEN))
            self.assertEqual((advice["method"], advice["displayMethod"], advice["tip"]), (AUTO_REMOVAL, FLUX3_KLEIN_ID, FLUX3_AND_QWEN_TIP))
            svc = service({FLUX3_KLEIN_ID, H3_IMAGE_ID}, box, chosen=chosen)
            advice = svc.removal_advice([FLUX3_KLEIN_ID, H3_IMAGE_ID])
            self.assertEqual((advice["method"], advice["displayMethod"]), (AUTO_REMOVAL, FLUX3_KLEIN_ID))
            self.assertIn("For a selection covering under 1%, none of the methods that rated best is installed here, so "
                          "Automatic uses H3.", advice["tip"])

    def test_an_engine_with_nothing_rated_still_gets_the_older_advice(self):
        for installed in (UNRATED, UNRATED - {H3_IMAGE_ID}):
            for share, box in BOXES.items():
                with self.subTest(installed=sorted(installed), share=share):
                    svc = service(installed, box)
                    self.assertEqual(svc.removal_advice(sorted(installed)), older_advice(svc, installed))

    def test_a_size_no_installed_method_is_rated_for_gets_the_older_advice(self):
        for installed in ({FLUX3_KLEIN_ID, H3_IMAGE_ID}, {FLUX3_KLEIN_ID}):
            svc = service(installed, BOXES[0.005])
            self.assertEqual(svc.removal_advice(sorted(installed)), older_advice(svc, installed))
            svc = service(installed, BOXES[0.03])
            advice = svc.removal_advice(sorted(installed))
            self.assertEqual((advice["method"], advice["displayMethod"]), (AUTO_REMOVAL, FLUX3_KLEIN_ID))
            self.assertIn("one repair, with FLUX 3, for a selection covering 1% or more", advice["tip"])
            older = "H3" if H3_IMAGE_ID in installed else "the method the colours and edges around it suggest"
            self.assertTrue(advice["tip"].endswith(f"so Automatic uses {older}."), advice["tip"])

    def test_a_hidden_h3_is_not_named(self):
        svc = service({FLUX3_KLEIN_ID, H3_IMAGE_ID}, BOXES[0.03], hidden=(H3_IMAGE_ID,))
        self.assertTrue(svc.removal_advice([FLUX3_KLEIN_ID, H3_IMAGE_ID])["tip"].endswith("colours and edges around it suggest."))

    def test_without_a_selection_nothing_changes(self):
        svc = service(FLUX3_AND_QWEN, None)
        self.assertEqual(svc.removal_advice(sorted(FLUX3_AND_QWEN))["status"], "empty")
        svc = service(EVERY, None)
        self.assertEqual(svc.removal_advice(sorted(EVERY))["status"], "empty")

    def test_a_managed_install_with_lama_alone_plans_for_small_selections(self):
        svc = service({"lama-big"}, BOXES[0.005], remote=False)
        advice = svc.removal_advice(["lama-big"])
        self.assertEqual((advice["method"], advice["displayMethod"], advice["source"]), (AUTO_REMOVAL, "default", ""))
        self.assertIn("one repair, with LaMa, for a selection covering under 1%", advice["tip"])
        svc = service({"lama-big"}, BOXES[0.03], remote=False)
        self.assertEqual(svc.removal_advice(["lama-big"]), older_advice(svc, {"lama-big"}))

    def test_every_method_installed_gives_0270s_advice_at_every_size(self):
        for share, box in BOXES.items():
            svc = service(EVERY, box)
            self.assertEqual(svc.removal_advice(sorted(EVERY)),
                             {"status": "ready", "key": "selection-1", "method": AUTO_REMOVAL,
                              "displayMethod": first_method_0270(EVERY), "source": "studio", "tip": TIP}, share)


class StartTests(Pinned):
    def started(self, svc, **params):
        with patch("openfill_photocraft.service.threading.Thread") as thread:
            svc._start("fill", {"remove": True, **params})
        return thread.call_args.kwargs["args"][1]["removal"]

    def test_a_removal_without_a_chosen_method_plans_for_the_selection(self):
        for installed, share, expected in (
            (FLUX3_AND_QWEN, 0.03, AUTO_REMOVAL), (FLUX3_AND_QWEN, 0.005, AUTO_REMOVAL), (EVERY, 0.005, AUTO_REMOVAL),
            ({FLUX3_KLEIN_ID}, 0.03, AUTO_REMOVAL), ({FLUX3_KLEIN_ID, H3_IMAGE_ID}, 0.005, H3_IMAGE_ID),
            ({FLUX3_KLEIN_ID}, 0.005, TEXTURE_REMOVAL), (UNRATED, 0.03, H3_IMAGE_ID), (UNRATED - {H3_IMAGE_ID}, 0.03, TEXTURE_REMOVAL),
        ):
            with self.subTest(installed=sorted(installed), share=share):
                self.assertEqual(self.started(service(installed, BOXES[share])), expected)

    def test_the_panels_automatic_passes_the_check_that_the_advice_is_unchanged(self):
        for share in (0.03, 0.005):
            svc = service(FLUX3_AND_QWEN, BOXES[share])
            with patch("openfill_photocraft.service.live_selection_key", return_value="selection-1"):
                removal = self.started(svc, removal=AUTO_REMOVAL, adviceKey="selection-1", adviceSource="studio")
            self.assertEqual(removal, AUTO_REMOVAL)


class CascadeTests(Pinned):
    def remove(self, svc, variations=1):
        image = PCImage(svc.bridge, "picture.png", 0)
        return image, svc._remove(image, {"removal": AUTO_REMOVAL, "cast": False}, 7, variations)

    def test_flux3_and_qwen_run_the_rated_two_from_one_percent(self):
        for share in (0.03, 0.2):
            svc = service(FLUX3_AND_QWEN, BOXES[share])
            image, layers = self.remove(svc)
            self.assertEqual(svc.calls, [(FLUX3_KLEIN_ID, 1), (QWEN21_LIGHTNING_ID, 1)])
            self.assertEqual([layer.label for layer in layers], ["FLUX 3", "Qwen"])
            self.assertEqual((image.pending, image.pending_group), (layers, "Object Removal"))
            self.assertEqual(svc.stages, [(0, 2), (1, 2)])
            self.assertEqual(svc.state.notices, [])

    def test_below_one_percent_qwen_makes_one_and_local_adds_one_where_the_surroundings_are_plain(self):
        svc = service(FLUX3_AND_QWEN, BOXES[0.005])
        _image, layers = self.remove(svc)
        self.assertEqual((svc.calls, [layer.label for layer in layers]), ([(QWEN21_LIGHTNING_ID, 1)], ["Qwen"]))
        self.assertEqual(svc.stages, [(0, 1)])   # the progress line counts the one repair, not "Repair 1 of 2"
        self.assertEqual(svc.state.notices, [removal_plan.size_notice(share_of(svc.bridge.selection), FLUX3_AND_QWEN)])
        svc = service(FLUX3_AND_QWEN, BOXES[0.005])
        svc.bridge.local = True
        _image, layers = self.remove(svc)
        self.assertEqual([layer.label for layer in layers], ["Qwen", "Local"])
        self.assertEqual(svc.bridge.textures, [(1, True)])

    def test_a_selection_under_its_bounds_size_gets_what_the_advice_said_for_it_and_is_told(self):
        for chosen, box in (ROUND, CABLE):
            svc = service(FLUX3_AND_QWEN, box, chosen=chosen)
            _image, layers = self.remove(svc)
            self.assertEqual((svc.calls, [layer.label for layer in layers]), ([(QWEN21_LIGHTNING_ID, 1)], ["Qwen"]))
            told = (f"This selection covers {removal_plan.percent(share_of(chosen))} of the picture, and for one that size only "
                    "Qwen of the methods that rated best is installed here.")
            self.assertEqual(svc.state.notices, [told])
            self.assertIn("one repair, with Qwen, for a selection covering under 1%", svc.removal_advice(sorted(FLUX3_AND_QWEN))["tip"])

    def test_a_selection_read_smaller_than_its_bounds_gets_the_older_advices_method(self):
        # The advice saw bounds over 1% and planned FLUX 3; the selection itself covers less, where FLUX 3 is not rated.
        svc = service({FLUX3_KLEIN_ID, H3_IMAGE_ID}, ROUND[1], chosen=ROUND[0])
        _image, layers = self.remove(svc, variations=2)
        self.assertEqual((svc.calls, [layer.label for layer in layers]), ([(H3_IMAGE_ID, 2)], ["H3", "H3"]))
        told = (f"This selection covers {removal_plan.percent(share_of(ROUND[0]))} of the picture, and none of the methods "
                "that rated best for one that size is installed here, so Automatic used H3.")
        self.assertEqual(svc.state.notices, [told])
        self.assertEqual(svc._removal_older, H3_IMAGE_ID)
        svc = service({FLUX3_KLEIN_ID}, BOXES[0.005])
        _image, layers = self.remove(svc)
        self.assertEqual((svc.calls, svc.bridge.textures), ([], [(1, False)]))   # Local's own repair, as the scene's advice says
        self.assertEqual([layer.label for layer in layers], ["Local"])

    def test_repairs_left_to_the_older_method_are_not_logged_or_summed_up_as_automatics(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for installed, chosen, box, automatic in (({FLUX3_KLEIN_ID, H3_IMAGE_ID}, *ROUND, False),
                                                  (FLUX3_AND_QWEN, None, BOXES[0.03], True)):
            svc = service(installed, box, chosen=chosen)
            svc.bridge.profile = Path(folder.name)
            svc._job("fill", {"remove": True, "removal": AUTO_REMOVAL, "cast": False, "variations": 2, "seed": 7})
            self.assertEqual(svc.state.state, "done", svc.state.message)
            self.assertEqual(svc._choice_info["automatic"], automatic)
            self.assertEqual(svc.state.removal_summary, "Two repairs: FLUX 3 and Qwen. Keep the better one." if automatic else "")
            svc._log_choice("selected")
        rows = [json.loads(line) for line in (Path(folder.name) / "removal-choices.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual([(row["offered"], row["automatic"]) for row in rows], [(["H3", "H3"], False), (["FLUX 3", "Qwen"], True)])

    def test_the_note_after_the_last_method_promises_no_next_one(self):
        svc = service(FLUX3_AND_QWEN, BOXES[0.03], fail={QWEN21_LIGHTNING_ID})
        _image, layers = self.remove(svc)
        self.assertEqual([layer.label for layer in layers], ["FLUX 3"])
        self.assertEqual(len(svc.state.notices), 1)
        self.assertTrue(svc.state.notices[0].startswith("Qwen could not make a repair ("), svc.state.notices[0])
        self.assertTrue(svc.state.notices[0].endswith(f"). {LAST_METHOD}"), svc.state.notices[0])
        svc = service(FLUX3_AND_QWEN, BOXES[0.03], fail={FLUX3_KLEIN_ID})
        _image, layers = self.remove(svc)
        self.assertEqual([layer.label for layer in layers], ["Qwen"])
        self.assertTrue(svc.state.notices[0].endswith("Automatic went on to the next method."), svc.state.notices[0])

    def test_tiny_fallback_takes_next_seed_only_after_a_successful_engine_call(self):
        for fail, expected in (
            ({LAMA_ID}, [(ROREM_ID, 7), (LAMA_ID, 7), (ROREM_ID, 8)]),
            ({ROREM_ID}, [(ROREM_ID, 7), (LAMA_ID, 7), (QWEN21_LIGHTNING_ID, 7)]),
        ):
            svc = service(EVERY, BOXES[0.005], fail=fail)
            with patch.object(svc.app, "generative_fill", wraps=svc.app.generative_fill) as render:
                _, layers = self.remove(svc)
            self.assertEqual([(c.args[6], c.args[5]) for c in render.call_args_list], expected)
            self.assertEqual(len(layers), 2)
        for count, hidden, expected in (
            (1, [LAMA_ID], [(ROREM_ID, 2)]),
            (3, [], [(ROREM_ID, 2), (QWEN21_LIGHTNING_ID, 1)]),
        ):
            svc = service(EVERY, BOXES[0.005], hidden=hidden)
            self.remove(svc, count)
            self.assertEqual(svc.calls, expected)

    def test_every_method_installed_runs_two_complementary_repairs(self):
        for share, expected, stages in ((0.005, [(ROREM_ID, 1), (LAMA_ID, 1)], [(0, 2), (1, 2)]),
                                        (0.03, [(FLUX3_KLEIN_ID, 1), (ROREM_ID, 1)], [(0, 2), (1, 2)]),
                                        (0.2, [(FLUX3_KLEIN_ID, 1), (ROREM_ID, 1)], [(0, 2), (1, 2)])):
            svc = service(EVERY, BOXES[share])
            _image, layers = self.remove(svc)
            self.assertEqual(svc.calls, expected, share)
            self.assertEqual(svc.stages, stages, share)
            self.assertEqual(len(layers), 2)
            self.assertEqual(svc.state.notices, [])

    def test_the_shadow_look_up_may_start_the_engine_only_for_a_method_that_runs_there(self):
        for installed, expected in ((FLUX3_AND_QWEN, True), ({FLUX3_KLEIN_ID, H3_IMAGE_ID}, True), ({FLUX3_KLEIN_ID}, False)):
            svc = service(installed, BOXES[0.005])
            visible, chosen = svc.bridge._snapshot(PCImage(svc.bridge, "picture.png", 0))
            self.assertIs(Service._may_start(svc.app, svc.app, AUTO_REMOVAL, chosen, visible), expected, sorted(installed))
        self.assertIs(Service._may_start(svc.app, svc.app, AUTO_REMOVAL, chosen), False)   # without the canvas it cannot tell


if __name__ == "__main__":
    unittest.main()
