# SPDX-License-Identifier: Apache-2.0
"""Generate in the app: a picture from the prompt alone goes into a new layer, the whole canvas or the selection."""

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from openfill import workflow
from openfill.app import GENERATE_SIZE, App
from openfill.backend import (
    FLUX3_KLEIN_EDIT_TEMPLATE,
    H3_IMAGE_EDIT_TEMPLATE,
    GenerationResult,
    ModelMissing,
    ModelSpec,
)
from openfill.config import Settings
from openfill.geometry import Rect

KLEIN = ModelSpec(
    arch="flux3_klein",
    template=FLUX3_KLEIN_EDIT_TEMPLATE,
    unet="klein.safetensors",
    clip1="encoder.safetensors",
    vae="vae.safetensors",
)
PROMPT = "A red fox on a mossy log"


def entry(model_id="klein", capabilities=("fill", "edit", "remove", "txt2img")):
    return SimpleNamespace(id=model_id, name="FLUX 3 Image Klein NVFP4 · Studio", capabilities=capabilities)


class ImmediateRunner:
    def __init__(self, app, title, *args, **kwargs):
        app.titles.append(title)

    def run(self, job):
        return job(None, None, None)

    def done(self, message):
        pass

    def fail(self, error):
        pass


class FakeIO:
    """The document as the app sees it. ``order`` records what happened, in turn."""

    def __init__(self, canvas=(3000, 2000), selection=None, can_capture=True):
        self.canvas, self.selection, self.order = canvas, selection, []
        self.inserted = self.new_image = None
        if can_capture:
            self.capture_selection = self._capture

    def is_indexed(self, image):
        return False

    def image_rect(self, image):
        return Rect(0, 0, *self.canvas)

    def selection_rect(self, image):
        return self.selection

    def _capture(self, image):
        self.order.append("capture_selection")
        return True

    def export_selection_mask(self, image, rect):
        self.order.append(("export_selection_mask", rect))
        return b"", b""

    def insert_results(
        self, image, images, origin, name, feather, temp, use_selection_mask=True, scale_to_origin=False
    ):
        self.order.append("insert_results")
        self.inserted = SimpleNamespace(
            images=images, origin=origin, name=name, feather=feather, masked=use_selection_mask, scaled=scale_to_origin
        )
        return []

    def new_image_from_pngs(self, images, name, temp, size=None):
        self.order.append("new_image")
        self.new_image = SimpleNamespace(images=images, name=name, size=size)


def app_with(io, model=KLEIN, model_entry=None, *, remote=True):
    app = App.__new__(App)
    app.settings = Settings(remote_fibo=remote)
    app.io, app.runner_cls, app.interactive, app.titles = io, ImmediateRunner, False, []
    app.log, app.server = Mock(), Mock()
    app.paths = SimpleNamespace(temp=Path("."))
    app.resolve_model = Mock(return_value=(model_entry or entry(), model))
    app.requests = []

    def txt2img(request, progress, preview, cancel):
        io.order.append("engine")
        app.requests.append(request)
        return GenerationResult([b"picture"], 7, {})

    app.backend = lambda progress=None, cancel=None: SimpleNamespace(txt2img=txt2img)
    return app


def generate(app, image="doc", width=0, height=0, model="klein", target="generate"):
    app.text_to_image(image, PROMPT, "", width, height, 2, 7, model, target)
    return app.requests[-1]


class GenerateTests(unittest.TestCase):
    def test_without_a_selection_the_layer_is_the_whole_canvas_and_nothing_is_read_from_the_document(self):
        io = FakeIO(canvas=(3000, 2000))
        app = app_with(io)
        request = generate(app)
        self.assertEqual(io.order, ["engine", "insert_results"])
        self.assertEqual(io.inserted.origin, Rect(0, 0, 3000, 2000))
        self.assertFalse(io.inserted.masked)
        self.assertTrue(io.inserted.scaled)
        self.assertEqual(io.inserted.name, f"Generate: {PROMPT}")
        self.assertEqual((request.width, request.height), workflow.txt2img_size(KLEIN, 3000, 2000))
        self.assertEqual((request.prompt, request.sampling.batch, request.sampling.seed), (PROMPT, 2, 7))
        self.assertEqual(app.titles, ["Generate"])

    def test_with_a_selection_the_layer_sits_on_it_and_takes_it_as_its_mask(self):
        selection = Rect(400, 300, 900, 600)
        io = FakeIO(selection=selection)
        app = app_with(io)
        request = generate(app)
        # The selection is taken before the engine runs: it is this one whatever is selected afterwards.
        self.assertEqual(io.order, ["capture_selection", "engine", "insert_results"])
        self.assertEqual(io.inserted.origin, selection)
        self.assertTrue(io.inserted.masked)
        self.assertTrue(io.inserted.scaled)
        self.assertEqual(io.inserted.feather, 0.0)
        self.assertEqual((request.width, request.height), workflow.txt2img_size(KLEIN, 900, 600))

    def test_a_selection_dropped_before_it_could_be_taken_leaves_the_layer_unmasked(self):
        io = FakeIO(selection=Rect(400, 300, 900, 600))
        io.capture_selection = lambda image: False
        generate(app_with(io))
        self.assertFalse(io.inserted.masked)
        self.assertEqual(io.inserted.origin, Rect(400, 300, 900, 600))

    def test_a_size_sent_by_the_panel_is_ignored_while_an_image_is_open(self):
        io = FakeIO(canvas=(800, 600))
        generate(app_with(io), width=1216, height=832)
        self.assertEqual(io.inserted.origin, Rect(0, 0, 800, 600))

    def test_an_editor_without_the_selection_only_read_uses_its_mask_export(self):
        selection = Rect(10, 20, 300, 200)
        io = FakeIO(selection=selection, can_capture=False)
        generate(app_with(io))
        self.assertEqual(io.order, [("export_selection_mask", selection), "engine", "insert_results"])
        self.assertTrue(io.inserted.masked)

    def test_with_no_image_open_it_makes_a_new_image_of_the_picked_size(self):
        io = FakeIO()
        app = app_with(io)
        request = generate(app, image=None, width=1216, height=832)
        self.assertEqual(io.order, ["engine", "new_image"])
        self.assertEqual(io.new_image.name, f"Generate: {PROMPT}")
        self.assertEqual(io.new_image.size, (1216, 832))  # the document is the picked size
        self.assertEqual((request.width, request.height), (1216, 832))  # which this model draws as it is
        request = generate(app, image=None)
        self.assertEqual((request.width, request.height), workflow.txt2img_size(KLEIN, *GENERATE_SIZE))
        self.assertEqual(io.new_image.size, GENERATE_SIZE)

    def test_a_model_that_draws_larger_still_gives_a_new_image_of_the_picked_size(self):
        h3 = ModelSpec(
            arch="h3_image",
            template=H3_IMAGE_EDIT_TEMPLATE,
            unet="h3.safetensors",
            clip1="encoder.safetensors",
            vae="vae.safetensors",
        )
        io = FakeIO()
        request = generate(app_with(io, model=h3), image=None, width=1024, height=1024)
        self.assertEqual((request.width, request.height), (2048, 2048))  # H3 is made for about 4 megapixels
        self.assertEqual(io.new_image.size, (1024, 1024))  # the editor fits each picture to the picked size

    def test_a_model_that_only_repaints_is_refused_in_plain_words(self):
        app = app_with(FakeIO(), model_entry=entry(capabilities=("fill", "edit")))
        with self.assertRaisesRegex(ModelMissing, "cannot make a picture from a prompt alone"):
            generate(app)
        self.assertEqual(app.requests, [])

    def test_no_model_picked_means_the_first_shown_one_that_can_generate(self):
        app = app_with(FakeIO())
        offered = [entry("hidden-one"), entry("klein"), entry("other")]
        app.installed_models = lambda operation: offered if operation == "txt2img" else []
        app.source_label = lambda: "Studio"
        app.settings.hidden_models = ["hidden-one"]
        for choice in ("active", "", None):
            generate(app, model=choice)
            app.resolve_model.assert_called_with("klein")
        generate(app, model="other")
        app.resolve_model.assert_called_with("other")
        offered.clear()
        with self.assertRaisesRegex(ModelMissing, "No model on Studio"):
            generate(app, model="active")

    def test_a_server_that_does_not_answer_is_named_as_the_reason(self):
        app = app_with(FakeIO())
        app.installed_models = lambda operation: []
        app.source_label = lambda: "Studio"
        app.remote_models = SimpleNamespace(error="Cannot use editing models on Studio: Studio is not answering.")
        with self.assertRaisesRegex(ModelMissing, "Studio is not answering"):
            generate(app, model="active")
        app.remote_models.error = ""  # it answered, and has no model that starts from a prompt
        with self.assertRaisesRegex(ModelMissing, "No model on Studio"):
            generate(app, model="active")
        self.assertEqual(app.requests, [])

    def test_a_catalog_checkpoint_keeps_its_profiles_size(self):
        sd15 = ModelSpec(arch="sd15", checkpoint="v1-5.safetensors")
        io = FakeIO(canvas=(2000, 1000))
        app = app_with(io, model=sd15, model_entry=entry("sd15", ("fill", "txt2img")), remote=False)
        request = generate(app, model="sd15")
        self.assertEqual((request.width % 8, request.height % 8), (0, 0))
        self.assertLessEqual(max(request.width, request.height), app.settings.max_side_sd15)
        self.assertEqual(io.inserted.origin, Rect(0, 0, 2000, 1000))


class CreateIsUnchangedTests(unittest.TestCase):
    """Edit > Create (the managed engine's tool) keeps its own rule."""

    def test_a_layer_on_the_selection_fills_its_box_without_a_mask(self):
        selection = Rect(100, 100, 640, 480)
        io = FakeIO(selection=selection)
        app = app_with(io)
        generate(app, target="layer")
        self.assertEqual(io.order, ["engine", "insert_results"])
        self.assertEqual(io.inserted.origin, selection)
        self.assertFalse(io.inserted.masked)
        self.assertEqual(io.inserted.name, f"Text to Image: {PROMPT}")
        self.assertEqual(app.titles, ["Text to Image"])

    def test_a_new_image_ignores_the_open_document(self):
        io = FakeIO(selection=Rect(0, 0, 50, 50))
        generate(app_with(io), width=1024, height=1024, target="image")
        self.assertEqual(io.order, ["engine", "new_image"])
        self.assertIsNone(io.new_image.size)  # Create's image stays the size the model drew, as before


if __name__ == "__main__":
    unittest.main()
