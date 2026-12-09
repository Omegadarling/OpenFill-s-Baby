# SPDX-License-Identifier: Apache-2.0
"""A first Edit is checked against its document like a removal and added results: a change made while it ran stops
its result, and so does another tab brought to the front. Keep, Undo, Discard, Cancel and added results still work,
and Automatic Edit's room does not count as a change (``Service._same_document``, ``Service._check_document``)."""

import itertools
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "photocraft"), str(ROOT / "gimp-openfill")]

from openfill_photocraft import removal_table  # noqa: E402
from openfill_photocraft.bridge import BridgeError, PCImage, PCLayer  # noqa: E402
from openfill_photocraft.edit_plan import AUTO_EDIT  # noqa: E402
from openfill_photocraft.removal_plan import AUTO_REMOVAL  # noqa: E402
from openfill_photocraft.service import DOCUMENT_CHANGED, JobState, Service  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

from openfill.geometry import Rect  # noqa: E402
from openfill.remote_models import (  # noqa: E402
    FLUX3_KLEIN_ID,
    H3_IMAGE_ID,
    QWEN21_LIGHTNING_ID,
    ROREM_ID,
    TURBO_ID,
)

SIZE = (240, 200)
EDIT = {"prompt": "Make the sofa mustard yellow.", "model": "active", "variations": 2, "seed": 7}
AUTOMATIC = dict(EDIT, model=AUTO_EDIT, variations=1)   # three edits: Qwen, then FIBO in both its modes
GENERATE = {"prompt": "A red kite", "model": "flux3", "width": 1024, "height": 1024, "variations": 1, "seed": -1}
REMOVAL = {"remove": True, "removal": ROREM_ID, "cast": False, "variations": 1, "seed": 7}
# removal_table.SIZES as 0.27.0 shipped it, so the cascade tested here holds when new ratings rewrite the table.
TABLE = (
    (0.01, (("rorem", 2), ("qwen", 1), ("lama", 1))),
    (0.05, (("flux3", 1), ("rorem", 2), ("qwen", 1))),
    (1.01, (("flux3", 1), ("rorem", 2), ("qwen", 1))),
)


def selection(box=(100, 80, 140, 120)):
    chosen = Image.new("L", SIZE)
    ImageDraw.Draw(chosen).rectangle(box, fill=255)
    return chosen


class Document:
    """One PhotoCraft tab: its history (step labels), the revision PhotoCraft counts every change with, its layers."""

    def __init__(self, index, name, cap=None):
        self.index, self.name = index, name
        self.history = ["Open", "Brush Tool"]
        self.revision = 2
        self.layers = [{"id": 1, "name": "Background", "visible": True, "step": 0}]
        self.cap = cap   # PhotoCraft's limit of history states (performance.historyStates, 50 by default)

    def step(self, label):
        self.history.append(label)
        self.revision += 1
        if self.cap is not None and len(self.history) > self.cap:
            del self.history[0]   # the oldest state goes


class FakeBridge:
    """``PhotoCraftBridge`` as the service uses it, on documents held here. Like PhotoCraft's, ``history`` brings the
    document to the front and ``_revision`` finds it without doing so."""

    def __init__(self):
        self.profile = None
        self.documents = [Document(0, "photo.png"), Document(1, "other.png")]
        self.active = 0
        self.ids = itertools.count(100)
        self.picture = Image.new("RGBA", SIZE, (120, 130, 140, 255))
        self.selection = selection()
        self.reading = None   # what the artist does whenever the history is read

    def document(self, image):
        for doc in self.documents:   # where it was, else by its name (PhotoCraftBridge._find)
            if (doc.index, doc.name) == (image.index, image.name):
                return doc
        for doc in self.documents:
            if doc.name == image.name:
                image.index = doc.index
                return doc
        raise BridgeError(f"the document '{image.name}' is no longer open in PhotoCraft")

    def front(self):
        return next(doc for doc in self.documents if doc.index == self.active)

    def active_image(self):
        doc = self.front()
        return PCImage(self, doc.name, doc.index)

    def has_image(self, image):
        try:
            self.document(image)
        except BridgeError:
            return False
        return True

    def _revision(self, image):
        return self.document(image).revision

    def history(self, image):
        doc = self.document(image)
        self.active = doc.index
        if self.reading is not None:
            self.reading()
        return list(doc.history)

    def track(self, image):
        return image

    def _snapshot(self, image):
        return self.picture, image.widened if image.widened is not None else self.selection

    def finish(self, image):
        """The results go in as one step."""
        doc = self.document(image)
        self.active = doc.index
        if image.pending:
            for layer in image.pending:
                layer.id = next(self.ids)
                doc.layers.append({"id": layer.id, "name": layer.name, "visible": layer.visible, "step": len(doc.history)})
            doc.step(image.pending_group or image.pending[0].name)
        image.pending, image.pending_group, image.widened = [], "", None

    def discard(self, image):
        image.pending, image.pending_group, image.widened = [], "", None

    def collapse(self, image, since, name):
        doc = self.document(image)
        for row in doc.layers:
            row["step"] = min(row["step"], since)
        doc.history = [*doc.history[:since], name]
        doc.revision += 1

    def rewind(self, image, state):
        doc = self.document(image)
        doc.history = doc.history[:state]
        doc.layers = [row for row in doc.layers if row["step"] < state]
        doc.revision += 1

    def keep_one(self, image, since, layers, chosen, name):
        self.rewind(image, since)
        doc = self.document(image)
        chosen.id, chosen.group, chosen.visible, chosen.name = next(self.ids), None, True, name
        doc.layers.append({"id": chosen.id, "name": name, "visible": True, "step": len(doc.history)})
        doc.step(name)

    def show_variation(self, image, layers, index):
        doc = self.document(image)
        for i, layer in enumerate(layers):
            if layer.visible != (i == index) and layer.id is not None:
                layer.visible = i == index
                doc.step("Layer Visibility")

    def _flat_layers(self, image):
        return [dict(row) for row in self.document(image).layers]

    # What the artist does in PhotoCraft --------------------------------------------------------

    def move_layer(self):
        self.front().step("Move")

    def draw_selection(self):
        self.front().step("Lasso")
        self.selection = selection((20, 20, 60, 60))

    def undo_and_paint_again(self):
        """Undo the last step and paint once more: the same history labels, a later revision."""
        doc = self.front()
        doc.history.pop()
        doc.revision += 1
        doc.step("Brush Tool")

    def switch_tab(self):
        self.active = 1

    def undo(self):
        doc = self.front()
        doc.layers = [row for row in doc.layers if row["step"] < len(doc.history) - 1]
        doc.history.pop()
        doc.revision += 1

    def pick_openfill(self, watcher, taken_out=True):
        """Filter > Plug-ins > OpenFill, picked to bring the panel forward: it leaves a step named after it, which the
        menu watcher takes out again and counts (``menu.Watcher.poll``). The history is as before, the revision moved."""
        doc = self.front()
        doc.step("OpenFill")
        if taken_out:
            self.take_out_pick(watcher)

    def take_out_pick(self, watcher):
        doc = self.front()
        assert doc.history[-1] == "OpenFill"
        before = doc.revision - 1
        doc.history.pop()
        doc.revision += 1
        key = (doc.index, doc.name)
        watcher.own[key] = watcher.own.get(key, 0) + doc.revision - before


class FakeWatcher:
    """``menu.Watcher`` as the service uses it: how far picks of OpenFill's menu entry moved each document's revision."""

    def __init__(self):
        self.own = {}

    def own_revisions(self, index, name):
        return self.own.get((index, name), 0)


class FakeClient:
    """Only what Keep and Discard send when the document changed after the job: deleting the job's own layers."""

    def __init__(self, bridge):
        self.bridge = bridge

    def run(self, name, **options):
        assert name == "layer.delete", name
        for doc in self.bridge.documents:
            if any(row["id"] == options["layer"] for row in doc.layers):
                doc.layers = [row for row in doc.layers if row["id"] != options["layer"]]
                doc.step("Delete Layer")

    def call(self, name, **options):
        raise AssertionError(f"not expected here: {name}")


class FakeApp:
    """Stages red results as App does; ``during`` is what the artist does while generation number ``when`` runs. Like
    App's, each generation first reads the document's size and selection, which brings it to the front."""

    def __init__(self, bridge, during=None, installed=(QWEN21_LIGHTNING_ID, TURBO_ID, H3_IMAGE_ID, ROREM_ID), when=1):
        self.bridge, self.during, self.installed, self.when = bridge, during, installed, when
        self.settings = SimpleNamespace(remote_fibo=True, fibo_source="studio", hidden_models=[], auto_feather=True,
                                        auto_feather_percent=10.0)
        self.log = Mock()
        self.roomy = []   # whether each generation saw a selection Automatic Edit had given room
        self.images = []   # the documents the jobs staged their results on
        self.generations = 0
        self.pictures = []  # (image, target) each text-to-image call was given
        self._active_backend = None

    def installed_models(self, mode):
        return [SimpleNamespace(id=model, name=model) for model in self.installed]

    def artist(self):
        self.generations += 1
        if self.during is not None and self.generations == self.when:
            during, self.during = self.during, None
            during()

    def meanwhile(self, during):
        """What the artist does during the next generation."""
        self.during, self.when = during, self.generations + 1

    def staged(self, image, count, name):
        made = [PCLayer(None, name if count == 1 else f"{name} ({index + 1})", Rect(0, 0, *SIZE),
                        Image.new("RGBA", SIZE, "red").tobytes(), None, index == 0, "selection", 0, 0.0, None, None)
                for index in range(count)]
        image.pending, image.pending_group = made, name if count > 1 else ""
        image.layers.extend(made)
        self.images.append(image)
        return made

    def generative_fill(self, image, prompt, negative, variations, strength, seed, model, remove=False, as_picked=False):
        self.bridge.active = self.bridge.document(image).index   # image_rect -> PCImage._inspect -> activate
        self.roomy.append(image.widened is not None)
        self.artist()
        return self.staged(image, variations, "Object Removal" if remove else "Generative Fill")

    def text_to_image(self, image, prompt, negative, width, height, variations, seed, model, target):
        self.pictures.append((image, target))
        self.artist()
        if image is not None and target in ("layer", "generate"):
            self.staged(image, variations, "Generate" if target == "generate" else "Text to Image")

    def generative_expand(self, image, prompt, negative, left, top, right, bottom, variations, seed, model):
        self.artist()
        self.bridge.document(image).step("Canvas Size")   # an expand grows the canvas itself before its layers come
        return self.staged(image, variations, "Generative Expand")


def service(during=None, bridge=None, **app):
    bridge = bridge or FakeBridge()
    svc = Service.__new__(Service)
    svc.bridge, svc.client = bridge, FakeClient(bridge)
    svc.app = svc._job_app = FakeApp(bridge, during, **app)
    svc.state = JobState()
    svc._warm, svc._thread, svc._switching = None, None, False
    svc._operation_lock = threading.Lock()
    svc.layers, svc.image, svc._choice_kind = [], None, ""
    svc._job_base, svc._expected_history, svc._expected_revision, svc._collapsed = [], [], None, False
    return svc


class ChangedDuringTheEditTests(unittest.TestCase):
    """What the artist does in PhotoCraft while a first Edit generates stops its result, with the removal's message."""

    CHANGES = ("move_layer", "draw_selection", "undo_and_paint_again", "switch_tab")

    def run_edit(self, change, params, when=1):
        bridge = FakeBridge()
        svc = service(lambda: getattr(bridge, change)(), bridge, when=when)
        before = [list(doc.history) for doc in bridge.documents], [list(doc.layers) for doc in bridge.documents]
        svc._job("fill", params)
        return svc, bridge, before

    def assert_stopped(self, svc, bridge, layers):
        self.assertEqual(svc.state.state, "error")
        self.assertIn(DOCUMENT_CHANGED, svc.state.message)
        self.assertEqual((svc.layers, svc.image, svc.state.variations), ([], None, []))
        self.assertTrue(svc.app.images)
        self.assertTrue(all(image.pending == [] for image in svc.app.images))   # dropped, not staged
        self.assertFalse(svc.state.committing)
        for doc, rows in zip(bridge.documents, layers, strict=True):
            self.assertEqual(doc.layers, rows)   # no result reached any document
        self.assertEqual(svc._expected_history, [])

    def test_each_change_stops_the_result_and_leaves_nothing_staged(self):
        for params in (EDIT, AUTOMATIC):
            for change in self.CHANGES:
                with self.subTest(model=params["model"], change=change):
                    svc, bridge, (_histories, layers) = self.run_edit(change, params)
                    self.assert_stopped(svc, bridge, layers)

    def test_a_change_during_any_of_automatic_edits_three_steps_stops_it(self):
        # Each step reads the document first, which brings its tab back to the front: a switch during the first step
        # is seen before the second starts, and the steps after a change do not run for nothing.
        for when in (1, 2, 3):
            for change in self.CHANGES:
                with self.subTest(when=when, change=change):
                    svc, bridge, (_histories, layers) = self.run_edit(change, AUTOMATIC, when)
                    self.assert_stopped(svc, bridge, layers)
                    self.assertEqual(svc.app.generations, when)
                    if change == "switch_tab":
                        self.assertEqual(bridge.active, 1)   # the artist's tab stays in front

    def test_the_undo_and_the_second_stroke_leave_the_same_labels_only_the_revision_tells(self):
        svc, bridge, (histories, _layers) = self.run_edit("undo_and_paint_again", EDIT)
        self.assertEqual(bridge.documents[0].history, histories[0])
        self.assertEqual(svc.state.state, "error")

    def test_another_tab_in_front_is_left_in_front(self):
        svc, bridge, _before = self.run_edit("switch_tab", EDIT)
        self.assertEqual(svc.state.state, "error")
        self.assertEqual(bridge.active, 1)   # the check did not bring the job's document back over the artist's tab

    def test_a_cancel_pressed_while_the_document_is_checked_is_honoured(self):
        svc = service()
        # Cancel pressed while the finished job reads the document's history, before the result goes in.
        svc.bridge.reading = lambda: svc.app.generations and not svc.state.cancel_requested and svc.cancel()
        before = list(svc.bridge.documents[0].history)
        svc._job("fill", EDIT)
        self.assertEqual((svc.state.state, svc.state.message), ("cancelled", "Cancelled - the image was left unchanged."))
        self.assertEqual(svc.state.notices, [])   # not told the result is going in
        self.assertEqual((svc.bridge.documents[0].history, svc.layers), (before, []))

    def test_an_unchanged_document_takes_the_result_in_one_step(self):
        for params in (EDIT, AUTOMATIC):
            with self.subTest(model=params["model"]):
                svc = service()
                base = list(svc.bridge.documents[0].history)
                svc._job("fill", params)
                self.assertEqual(svc.state.state, "done", svc.state.message)
                doc = svc.bridge.documents[0]
                self.assertEqual(len(doc.history), len(base) + 1)
                self.assertEqual((svc._expected_history, svc._expected_revision), (doc.history, doc.revision))
                self.assertEqual(len(svc.layers), 2 if params is EDIT else 3)
                self.assertLessEqual({layer.id for layer in svc.layers}, {row["id"] for row in doc.layers})

    def test_automatic_edits_own_room_is_not_a_change(self):
        svc = service()
        svc._job("fill", AUTOMATIC)
        self.assertEqual(svc.state.state, "done", svc.state.message)
        self.assertEqual(svc.app.roomy, [True, True, True])   # each model saw the selection with the room it was given
        self.assertEqual(svc.bridge.documents[0].history, ["Open", "Brush Tool", "Generative Fill"])

    def test_a_removal_and_text_to_image_on_a_layer_are_checked_too(self):
        layer = {"prompt": "A red kite", "model": "active", "target": "layer", "variations": 1, "seed": 7}
        for kind, params in (("fill", REMOVAL), ("txt2img", layer)):
            for change in ("move_layer", "draw_selection", "undo_and_paint_again"):
                with self.subTest(kind=kind, change=change):
                    bridge = FakeBridge()
                    svc = service(lambda change=change, bridge=bridge: getattr(bridge, change)(), bridge)
                    svc._job(kind, params)
                    self.assertEqual(svc.state.state, "error")
                    self.assertIn(DOCUMENT_CHANGED, svc.state.message)
                    self.assertEqual(len(bridge.documents[0].layers), 1)
            with self.subTest(kind=kind, change=None):
                svc = service()
                svc._job(kind, params)
                self.assertEqual(svc.state.state, "done", svc.state.message)
                self.assertEqual(len(svc.bridge.documents[0].layers), 2)

    def test_a_removal_and_added_results_still_go_into_their_document_after_a_tab_switch(self):
        # As in 0.27.0: only a first Edit is held to its tab. The result lands in the job's own document, found by its
        # tab and name, and that document comes to the front with it.
        bridge = FakeBridge()
        svc = service(bridge.switch_tab, bridge)
        svc._job("fill", REMOVAL)
        self.assertEqual(svc.state.state, "done", svc.state.message)
        self.assertEqual((len(bridge.documents[0].layers), len(bridge.documents[1].layers), bridge.active), (2, 1, 0))
        svc = service()
        svc._job("fill", EDIT)
        svc.app.meanwhile(svc.bridge.switch_tab)
        svc._job("fill", EDIT)
        self.assertEqual(svc.state.state, "done", svc.state.message)
        self.assertEqual((len(svc.layers), len(svc.bridge.documents[0].layers)), (4, 5))

    def test_a_change_during_automatic_remove_stops_the_methods_after_it(self):
        bridge = FakeBridge()
        svc = service(bridge.move_layer, bridge, installed=(FLUX3_KLEIN_ID, QWEN21_LIGHTNING_ID))
        with patch.object(removal_table, "SIZES", TABLE):
            svc._job("fill", dict(REMOVAL, removal=AUTO_REMOVAL))
        self.assertEqual(svc.state.state, "error")
        self.assertIn(DOCUMENT_CHANGED, svc.state.message)
        self.assertEqual(svc.app.generations, 1)   # FLUX 3 ran; Qwen was not asked for a repair that could not go in
        self.assertEqual(len(bridge.documents[0].layers), 1)
        svc = service(installed=(FLUX3_KLEIN_ID, QWEN21_LIGHTNING_ID))
        with patch.object(removal_table, "SIZES", TABLE):
            svc._job("fill", dict(REMOVAL, removal=AUTO_REMOVAL))
        self.assertEqual(svc.state.state, "done", svc.state.message)
        self.assertEqual([layer.label for layer in svc.layers], ["FLUX 3", "Qwen"])

    def test_an_expand_changes_the_canvas_itself_and_is_not_held_to_it(self):
        svc = service()
        base = list(svc.bridge.documents[0].history)
        svc._job("expand", {"prompt": "", "model": "active", "left": 40, "variations": 1, "seed": 7})
        self.assertEqual(svc.state.state, "done", svc.state.message)
        self.assertEqual(svc.bridge.documents[0].history, [*base, "OpenFill"])   # its two steps made one


class GenerateTests(unittest.TestCase):
    """Generate makes a new layer in the open image, checked against the document like an Edit, or a new image."""

    def test_an_open_image_gets_one_new_layer_in_one_step(self):
        svc = service()
        base = list(svc.bridge.documents[0].history)
        svc._job("generate", GENERATE)
        self.assertEqual(svc.state.state, "done", svc.state.message)
        doc = svc.bridge.documents[0]
        self.assertEqual(len(doc.layers), 2)
        self.assertEqual(doc.history, [*base, "Generate"])
        self.assertEqual(svc.app.pictures[0][1], "generate")
        self.assertEqual(svc.layers, [])  # no picker: the layer simply goes in

    def test_a_change_while_it_generates_stops_it_and_adds_nothing(self):
        for change in ("move_layer", "draw_selection", "undo_and_paint_again"):
            with self.subTest(change=change):
                bridge = FakeBridge()
                svc = service(lambda change=change, bridge=bridge: getattr(bridge, change)(), bridge)
                svc._job("generate", GENERATE)
                self.assertEqual(svc.state.state, "error")
                self.assertIn(DOCUMENT_CHANGED, svc.state.message)
                self.assertEqual(len(bridge.documents[0].layers), 1)
                self.assertTrue(all(image.pending == [] for image in svc.app.images))

    def test_with_no_image_open_it_makes_a_new_one(self):
        svc = service()
        svc.bridge.documents, svc.bridge.active = [], None
        svc.bridge.active_image = lambda: None
        svc._job("generate", GENERATE)
        self.assertEqual(svc.state.state, "done", svc.state.message)
        self.assertEqual(svc.app.pictures, [(None, "generate")])

    def test_choices_left_from_an_edit_must_be_kept_or_discarded_first(self):
        svc = service()
        svc._job("fill", EDIT)
        layers = list(svc.layers)
        svc._job("generate", GENERATE)
        self.assertEqual(svc.state.state, "error")
        self.assertIn("Keep or discard the current choices", svc.state.message)
        self.assertEqual(svc.layers, layers)


class ChoicesAfterAFirstEditTests(unittest.TestCase):
    """The picker's Keep, Discard and added results, the artist's Undo and Cancel, around a checked first Edit."""

    def edited(self):
        svc = service()
        self.base = list(svc.bridge.documents[0].history)
        svc._job("fill", EDIT)
        self.assertEqual(svc.state.state, "done", svc.state.message)
        return svc

    def test_keep_leaves_the_chosen_result_as_one_step_that_one_undo_takes_back(self):
        svc = self.edited()
        svc.show_variation(1)
        chosen = svc.layers[1]
        svc.keep("selected")
        doc = svc.bridge.documents[0]
        self.assertEqual(doc.history, [*self.base, "Generative Fill"])
        self.assertEqual([row["id"] for row in doc.layers], [1, chosen.id])
        self.assertEqual((svc.layers, svc.image), ([], None))
        svc.bridge.undo()
        self.assertEqual((doc.history, [row["id"] for row in doc.layers]), (self.base, [1]))

    def test_discard_takes_the_job_back_without_a_step(self):
        svc = self.edited()
        svc.keep("none")
        doc = svc.bridge.documents[0]
        self.assertEqual((doc.history, [row["id"] for row in doc.layers]), (self.base, [1]))
        self.assertEqual(svc.layers, [])

    def test_the_artists_undo_of_the_job_is_left_alone_by_discard(self):
        svc = self.edited()
        svc.bridge.undo()   # one Undo takes the whole job back
        doc = svc.bridge.documents[0]
        self.assertEqual((doc.history, [row["id"] for row in doc.layers]), (self.base, [1]))
        svc.keep("none")
        self.assertEqual(doc.history, self.base)   # nothing rewound or deleted beyond what the artist did
        self.assertEqual(svc.layers, [])

    def test_cancel_while_generating_leaves_the_image_unchanged(self):
        svc = service()
        svc.app.during = svc.cancel
        before = list(svc.bridge.documents[0].history)
        svc._job("fill", EDIT)
        self.assertEqual(svc.state.state, "cancelled")
        self.assertEqual(svc.state.message, "Cancelled - the image was left unchanged.")
        self.assertEqual((svc.bridge.documents[0].history, svc.layers), (before, []))

    def test_more_results_are_added_and_kept_as_one_step(self):
        svc = self.edited()
        first = list(svc.layers)
        svc._job("fill", EDIT)
        self.assertEqual(svc.state.state, "done", svc.state.message)
        self.assertEqual(svc.layers[:2], first)
        self.assertEqual([layer.name for layer in svc.layers[2:]], ["Generative Fill (3)", "Generative Fill (4)"])
        doc = svc.bridge.documents[0]
        self.assertEqual(len(doc.history), len(self.base) + 2)
        svc.show_variation(3)
        svc.keep("selected")
        self.assertEqual(doc.history, [*self.base, "Generative Fill"])
        self.assertEqual(len(doc.layers), 2)

    def test_a_change_while_more_results_generate_stops_them_and_keeps_the_earlier_ones(self):
        svc = self.edited()
        first = list(svc.layers)
        svc.app.meanwhile(svc.bridge.move_layer)
        svc._job("fill", EDIT)
        self.assertEqual(svc.state.state, "error")
        self.assertIn(DOCUMENT_CHANGED, svc.state.message)
        self.assertEqual((svc.layers, svc.state.variations), (first, [layer.name for layer in first]))


class PickOfOpenFillsEntryTests(unittest.TestCase):
    """Picking Filter > Plug-ins > OpenFill brings the panel forward. Its step is taken out again by the menu watcher,
    which moves the revision but changes nothing: a job, Keep and added results carry on (``Service._revision_now``)."""

    def watched(self, **app):
        bridge = FakeBridge()
        svc = service(bridge=bridge, **app)
        svc.watcher = FakeWatcher()
        return svc, bridge

    def test_a_pick_while_a_job_runs_is_not_a_change(self):
        for params in (EDIT, AUTOMATIC, REMOVAL):
            with self.subTest(params=params):
                svc, bridge = self.watched()
                base = list(bridge.documents[0].history)
                svc.app.meanwhile(lambda svc=svc, bridge=bridge: bridge.pick_openfill(svc.watcher))
                svc._job("fill", params)
                self.assertEqual(svc.state.state, "done", svc.state.message)
                self.assertEqual(len(bridge.documents[0].history), len(base) + 1)
                self.assertEqual(svc.app.generations, 3 if params is AUTOMATIC else 1)

    def test_a_pick_during_any_of_automatic_edits_steps_is_not_a_change(self):
        for when in (1, 2, 3):
            with self.subTest(when=when):
                svc, bridge = self.watched()
                svc.app.during, svc.app.when = (lambda svc=svc, bridge=bridge: bridge.pick_openfill(svc.watcher)), when
                svc._job("fill", AUTOMATIC)
                self.assertEqual(svc.state.state, "done", svc.state.message)
                self.assertEqual(len(svc.layers), 3)

    def test_a_pick_and_a_change_still_stop_the_result(self):
        for change in ChangedDuringTheEditTests.CHANGES:
            with self.subTest(change=change):
                svc, bridge = self.watched()

                def both(svc=svc, bridge=bridge, change=change):
                    bridge.pick_openfill(svc.watcher)
                    getattr(bridge, change)()

                svc.app.meanwhile(both)
                with patch("openfill_photocraft.service.time.sleep") as slept:
                    svc._job("fill", EDIT)
                self.assertEqual(svc.state.state, "error")
                self.assertIn(DOCUMENT_CHANGED, svc.state.message)
                self.assertEqual(len(bridge.documents[0].layers), 1)
                if change != "switch_tab":
                    slept.assert_called()   # it waited for the watcher once before calling it a change

    def test_a_pick_the_watcher_has_not_taken_out_yet_is_waited_for(self):
        svc, bridge = self.watched()
        svc.app.meanwhile(lambda: bridge.pick_openfill(svc.watcher, taken_out=False))
        with patch("openfill_photocraft.service.time.sleep", side_effect=lambda _s: bridge.take_out_pick(svc.watcher)):
            svc._job("fill", EDIT)
        self.assertEqual(svc.state.state, "done", svc.state.message)
        self.assertEqual(bridge.documents[0].history, ["Open", "Brush Tool", "Generative Fill"])

    def test_without_the_watcher_a_pick_is_a_change_as_before(self):
        bridge = FakeBridge()
        watcher = FakeWatcher()   # counts, but the service was not given it
        svc = service(lambda: bridge.pick_openfill(watcher), bridge)
        svc._job("fill", EDIT)
        self.assertEqual(svc.state.state, "error")

    def test_keep_and_more_results_after_a_pick(self):
        svc, bridge = self.watched()
        base = list(bridge.documents[0].history)
        svc._job("fill", EDIT)
        self.assertEqual(svc.state.state, "done", svc.state.message)
        bridge.pick_openfill(svc.watcher)
        self.assertTrue(svc._unchanged_since_job())   # Keep and Discard can take the job's step back
        svc._job("fill", EDIT)   # More: added results
        self.assertEqual(svc.state.state, "done", svc.state.message)
        self.assertEqual(len(svc.layers), 4)
        bridge.pick_openfill(svc.watcher)
        svc.show_variation(3)
        svc.keep("selected")
        self.assertEqual(bridge.documents[0].history, [*base, "Generative Fill"])   # still one step
        self.assertEqual(len(bridge.documents[0].layers), 2)

    def test_a_tab_closed_before_the_document_keeps_its_picks_with_it(self):
        # A pick on the second tab earlier; then the first tab closes while an Edit runs on the second, which moves to
        # tab 0. The watcher moves the count with it (menu.Watcher._follow); the service must look it up by the
        # document's new place, which finding the document gives it.
        svc, bridge = self.watched()
        bridge.active = 1
        bridge.pick_openfill(svc.watcher)
        self.assertEqual(svc.watcher.own, {(1, "other.png"): 2})

        def close_the_first_tab():
            del bridge.documents[0]
            bridge.documents[0].index, bridge.active = 0, 0
            svc.watcher.own = {(0, "other.png"): svc.watcher.own.pop((1, "other.png"))}

        svc.app.meanwhile(close_the_first_tab)
        with patch("openfill_photocraft.service.time.sleep") as slept:
            svc._job("fill", EDIT)
        self.assertEqual(svc.state.state, "done", svc.state.message)
        self.assertEqual(len(bridge.documents[0].layers), 3)
        slept.assert_not_called()   # right at the first read, not only after waiting for the watcher

    def test_a_pick_at_the_history_cap_is_not_a_change(self):
        # At PhotoCraft's limit of history states the pick's step drops the oldest state, and taking the step out does
        # not bring it back: the history is the job's with its oldest state gone, and the revision net of picks holds.
        for change, expected in ((None, "done"), ("move_layer", "error")):
            with self.subTest(change=change):
                bridge = FakeBridge()
                bridge.documents[0] = doc = Document(0, "photo.png", cap=4)
                doc.step("Lasso")
                doc.step("Brush Tool")   # four states: at the cap
                svc = service(bridge=bridge)
                svc.watcher = FakeWatcher()

                def pick_and_maybe_change(change=change, bridge=bridge, svc=svc):
                    bridge.pick_openfill(svc.watcher)
                    if change:
                        getattr(bridge, change)()

                svc.app.meanwhile(pick_and_maybe_change)
                with patch("openfill_photocraft.service.time.sleep"):
                    svc._job("fill", EDIT)
                self.assertEqual(svc.state.state, expected, svc.state.message)


class WatcherCountsItsOwnStepsTests(unittest.TestCase):
    """``menu.Watcher.poll`` takes the step a pick leaves out of the history and counts how far both moved the revision."""

    def test_a_count_follows_its_document_to_another_tab(self):
        from openfill_photocraft.menu import Watcher

        watcher = Watcher(Mock(), lambda _action: None)
        watcher._own = {(1, "b.png"): 2, (2, "c.png"): 4, (3, "x.png"): 2}
        watcher._follow([{"index": 0, "name": "b.png"}, {"index": 1, "name": "x.png"}, {"index": 2, "name": "x.png"}])
        # b.png moved to tab 0 and keeps its count; c.png closed; two open x.png tabs: which one is unknown, so neither.
        self.assertEqual(watcher._own, {(0, "b.png"): 2})
        self.assertEqual(watcher.own_revisions(0, "b.png"), 2)

    def test_each_look_moves_the_counts(self):
        from openfill_photocraft.menu import Watcher

        class Tabs:
            def __init__(self):
                self.docs = [{"index": 0, "name": "a.png", "revision": 1}, {"index": 1, "name": "b.png", "revision": 3}]

            def call(self, name, **options):
                return {"session": {"active": self.docs[-1]["index"], "documents": [dict(d) for d in self.docs]},
                        "document": {"history": ["Open"], "revision": self.docs[-1]["revision"]}}

            def run(self, name, **options):
                return {"history": ["Open"], "revision": self.docs[-1]["revision"]}

        client = Tabs()
        watcher = Watcher(client, lambda _action: None)
        watcher._own = {(1, "b.png"): 2}
        client.docs = [{"index": 0, "name": "b.png", "revision": 3}]   # a.png closed
        watcher.poll()
        self.assertEqual(watcher.own_revisions(0, "b.png"), 2)

    class Client:
        def __init__(self):
            self.history, self.revision = ["Open", "Brush Tool"], 5

        def document(self):
            return {"history": list(self.history), "revision": self.revision, "width": 10, "height": 10, "mode": "RGB"}

        def call(self, name, **options):
            assert name == "ui.inspect", name
            return {"session": {"active": 0, "documents": [{"index": 0, "name": "photo.png", "revision": self.revision}]},
                    "document": self.document()}

        def run(self, name, **options):
            if name == "history.deleteState":
                del self.history[options["state"]:]
                self.revision += 1
                return {}
            assert name == "document.inspect", name
            return self.document()

    def test_own_revisions_count_the_pick_and_its_deletion_only(self):
        from openfill_photocraft.menu import Watcher

        client, picks = self.Client(), []
        watcher = Watcher(client, picks.append)
        watcher.poll()
        self.assertEqual(watcher.own_revisions(0, "photo.png"), 0)
        client.history.append("Brush Tool")   # the artist paints: not the watcher's
        client.revision += 1
        watcher.poll()
        self.assertEqual(watcher.own_revisions(0, "photo.png"), 0)
        client.history.append("OpenFill")   # the pick
        client.revision += 1
        self.assertEqual(watcher.poll(), "panel")
        self.assertEqual(client.history, ["Open", "Brush Tool", "Brush Tool"])
        self.assertEqual(watcher.own_revisions(0, "photo.png"), 2)
        self.assertEqual(watcher.own_revisions(1, "other.png"), 0)
        self.assertEqual(picks, ["panel"])
        # A step made just before a pick, between two looks (a job's result going in, say), is not counted as the pick's.
        client.history.append("Duplicate Layer")
        client.revision += 1
        client.history.append("OpenFill")
        client.revision += 1
        self.assertEqual(watcher.poll(), "panel")
        self.assertEqual(client.history, ["Open", "Brush Tool", "Brush Tool", "Duplicate Layer"])
        self.assertEqual(watcher.own_revisions(0, "photo.png"), 4)


if __name__ == "__main__":
    unittest.main()
