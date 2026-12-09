# SPDX-License-Identifier: Apache-2.0
"""Generate as the service and the browser API run it: who may start it, what the job asks the app for, its route and
the first model /api/models offers for it."""

import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "photocraft"), str(ROOT / "gimp-openfill")]

from openfill_photocraft import generate  # noqa: E402
from openfill_photocraft.service import JobState, Service  # noqa: E402
from openfill_photocraft.web import Api  # noqa: E402

from openfill.remote_models import FLUX3_KLEIN_ID, QWEN21_FULL_ID  # noqa: E402

BODY = {
    "prompt": "A red kite over the sea",
    "negative": "",
    "width": 1216,
    "height": 832,
    "variations": 2,
    "seed": 5,
    "model": FLUX3_KLEIN_ID,
}


def service(remote=True):
    svc = Service.__new__(Service)
    svc._operation_lock = threading.Lock()
    svc._thread, svc._switching, svc._warm = None, False, None
    svc.state = JobState()
    svc.app = Mock()
    svc.app.settings.remote_fibo = remote
    svc.app.settings.fibo_source = "studio"
    svc.layers, svc.image, svc._choice_kind = [], None, ""
    svc._job_base, svc._expected_history, svc._expected_revision, svc._collapsed = [], [], None, False
    return svc


class GateTests(unittest.TestCase):
    def started(self, svc, kind, body):
        svc._job = Mock()
        svc.start(kind, body)
        svc._thread.join(5)
        return svc._job

    def test_an_existing_server_accepts_generate(self):
        svc = service()
        job = self.started(svc, "generate", dict(BODY, engineSource="studio"))
        kind, params = job.call_args.args
        self.assertEqual(kind, "generate")
        self.assertEqual(params["prompt"], BODY["prompt"])
        self.assertNotIn("engineSource", params)
        self.assertEqual((svc.state.state, svc.state.kind, svc.state.title), ("running", "generate", generate.TITLE))

    def test_the_managed_engine_accepts_generate(self):
        svc = service(remote=False)
        self.started(svc, "generate", BODY)
        self.assertEqual(svc.state.title, "Generate")

    def test_a_blank_prompt_is_refused_on_either_engine_before_a_thread_starts(self):
        for remote in (True, False):
            for prompt in ("", "   "):
                with self.subTest(remote=remote, prompt=prompt):
                    svc = service(remote)
                    with self.assertRaisesRegex(RuntimeError, generate.PROMPT_NEEDED):
                        svc.start("generate", dict(BODY, prompt=prompt))
                    self.assertIsNone(svc._thread)

    def test_expand_and_create_stay_refused_on_an_existing_server(self):
        for kind in ("expand", "txt2img"):
            with self.subTest(kind=kind):
                svc = service()
                with self.assertRaisesRegex(RuntimeError, "Choose Generate, Select, Edit, or Remove"):
                    svc.start(kind, BODY)
                self.assertIsNone(svc._thread)


class JobTests(unittest.TestCase):
    def run_job(self, image):
        svc = service()
        svc.bridge = Mock()
        svc.bridge.active_image.return_value = image
        svc.bridge.history.return_value = ["Open"]
        svc._job_app = svc.app
        svc._revision_now = Mock(return_value=3)
        svc._same_document = Mock(return_value=True)
        svc._one_step = Mock()
        svc._job("generate", BODY)
        return svc

    def test_the_job_passes_the_prompt_size_variations_seed_and_model(self):
        svc = self.run_job(None)
        self.assertEqual(svc.state.state, "done", svc.state.message)
        svc.app.text_to_image.assert_called_once_with(
            None, BODY["prompt"], "", 1216, 832, 2, 5, FLUX3_KLEIN_ID, "generate"
        )
        svc.bridge.finish.assert_not_called()  # no document: the app made a new image
        self.assertEqual(svc.layers, [])

    def test_without_a_picked_model_the_job_uses_the_one_the_menu_starts_on(self):
        svc = service()
        svc.bridge = Mock()
        svc.bridge.active_image.return_value = None
        svc._job_app = svc.app
        svc.app.settings.hidden_models = ["hidden"]
        offered = [SimpleNamespace(id=model) for model in ("hidden", QWEN21_FULL_ID, FLUX3_KLEIN_ID)]
        svc.app.installed_models.side_effect = lambda operation: offered if operation == "txt2img" else []
        svc._job("generate", dict(BODY, model="active"))
        self.assertEqual(svc.app.text_to_image.call_args.args[7], FLUX3_KLEIN_ID)
        offered.clear()  # nothing on the engine can: the app is asked as before and says so
        svc._job("generate", dict(BODY, model=""))
        self.assertEqual(svc.app.text_to_image.call_args.args[7], "active")

    def test_with_an_image_open_the_result_goes_in_through_the_checked_commit(self):
        image = SimpleNamespace(index=0, name="photo.png", excluded_layers=())
        svc = self.run_job(image)
        self.assertEqual(svc.state.state, "done", svc.state.message)
        self.assertIs(svc.app.text_to_image.call_args.args[0], image)
        svc._same_document.assert_called_once_with(image, ["Open"], 3, False)
        svc.bridge.finish.assert_called_once_with(image)
        svc._one_step.assert_called_once_with(image, ["Open"])


class ApiTests(unittest.TestCase):
    def test_post_generate_starts_the_job(self):
        svc = SimpleNamespace(start=Mock(), app=Mock())
        api = Api(svc)
        self.assertEqual(api.post("/api/generate", dict(BODY)), {"started": True})
        svc.start.assert_called_once_with("generate", BODY)

    @staticmethod
    def row(model_id, capabilities=("fill", "txt2img"), **extra):
        return dict(
            id=model_id,
            name=model_id,
            capabilities=list(capabilities),
            installed=True,
            runnable=True,
            missing_nodes=[],
            missing_models=[],
            **extra,
        )

    def models(self, rows, mode="edit", remote=True):
        app = Mock()
        app.settings.remote_fibo = remote
        app.settings.fibo_source = "studio"
        app.model_rows.return_value = rows
        app.task_status.return_value = {}
        app.server.pending_tasks.return_value = []
        app.source_label.return_value = "Studio"
        api = Api(SimpleNamespace(app=app, start=Mock()))
        with patch("openfill_photocraft.web.cat.row_status", return_value=""):
            return api.models(mode)

    def test_models_offer_the_preferred_generate_model_first(self):
        rows = [self.row(QWEN21_FULL_ID), self.row(FLUX3_KLEIN_ID), self.row("edit-only", ("fill",))]
        payload = self.models(rows)
        self.assertEqual(payload["generateDefault"], FLUX3_KLEIN_ID)
        self.assertEqual(len(payload["rows"]), 3)  # the rows themselves are as before
        self.assertIn("removalScenes", payload)

    def test_a_hidden_preferred_model_is_not_the_default(self):
        rows = [self.row(QWEN21_FULL_ID), self.row(FLUX3_KLEIN_ID, visible=False)]
        self.assertEqual(self.models(rows)["generateDefault"], QWEN21_FULL_ID)

    def test_no_model_that_starts_from_text_gives_an_empty_default(self):
        self.assertEqual(self.models([self.row("edit-only", ("fill",))])["generateDefault"], "")
        self.assertEqual(self.models([])["generateDefault"], "")

    def test_the_generate_cards_words_come_with_the_models_and_fit_the_engine(self):
        from openfill_photocraft import generate

        rows = [self.row("edit-only", ("fill",))]
        self.assertEqual(self.models(rows)["generateNone"], [generate.NO_MODELS_TITLE, generate.NO_MODELS_SERVER])
        self.assertIn("server", generate.NO_MODELS_SERVER)  # an existing server: the model is added there
        with patch("openfill.hardware.detect", side_effect=RuntimeError("no hardware in a test")):
            local = self.models(rows, remote=False)
        self.assertEqual(local["generateNone"], [generate.NO_MODELS_TITLE, generate.NO_MODELS])
        app = Mock()
        app.settings.remote_fibo = True
        app.model_rows.side_effect = RuntimeError("offline")  # the list failed: the words still come
        failed = Api(SimpleNamespace(app=app, start=Mock())).models("generate")
        self.assertEqual(failed["generateNone"][1], generate.NO_MODELS_SERVER)

    def test_select_has_no_generate_default(self):
        self.assertNotIn("generateDefault", self.models([self.row(FLUX3_KLEIN_ID)], mode="select"))


class NewImageSizeTests(unittest.TestCase):
    """With no image open, Generate's new image is the size that was picked, whatever size the model drew at."""

    @staticmethod
    def png(width, height):
        import io

        from PIL import Image

        out = io.BytesIO()
        Image.new("RGB", (width, height), "teal").save(out, "PNG")
        return out.getvalue()

    def size_of(self, data):
        import io

        from PIL import Image

        with Image.open(io.BytesIO(data)) as picture:
            return picture.size

    def test_a_picture_of_another_size_is_fitted_and_one_of_the_right_size_is_left_alone(self):
        from openfill_photocraft.bridge import PhotoCraftBridge

        large, right = self.png(2048, 2048), self.png(1024, 1024)
        self.assertEqual(self.size_of(PhotoCraftBridge._sized_png(large, (1024, 1024))), (1024, 1024))
        self.assertIs(PhotoCraftBridge._sized_png(right, (1024, 1024)), right)

    def test_the_new_document_opens_at_the_picked_size(self):
        import tempfile

        from openfill_photocraft.bridge import PhotoCraftBridge
        from PIL import Image

        with tempfile.TemporaryDirectory() as folder:
            exchange, profile = Path(folder) / "exchange", Path(folder) / "profile"
            profile.mkdir()
            opened = []

            def call(method, **params):
                if method == "app.open":
                    for file in exchange.glob("*.png"):
                        with Image.open(file) as picture:
                            opened.append(picture.size)
                    return {"name": "Generate A fox.png"}
                return {"session": {"active": 0, "documents": [{"index": 0, "name": "Generate A fox.png"}]}}

            client = Mock()
            client.call.side_effect = call
            client.run.return_value = {"activeLayer": 7}
            bridge = PhotoCraftBridge(client, exchange, profile)
            for size, expected in (((1024, 1024), (1024, 1024)), (None, (2048, 2048))):
                opened.clear()
                bridge.new_image_from_pngs(
                    [self.png(2048, 2048)], "Generate: A fox", None, **({"size": size} if size else {})
                )
                self.assertEqual(opened, [expected])
            # Every variation is fitted, not only the first: the others become hidden layers of the same document.
            built = []
            with (
                patch.object(
                    PhotoCraftBridge,
                    "_build",
                    side_effect=lambda image, layers, name: (built.extend(layers), (9, [], 1))[1],
                ),
                patch.object(PhotoCraftBridge, "_copy_in"),
                patch.object(PhotoCraftBridge, "activate"),
                patch.object(PhotoCraftBridge, "_close"),
            ):
                opened.clear()
                bridge.new_image_from_pngs([self.png(2048, 2048)] * 3, "Generate: A fox", None, size=(1024, 768))
            self.assertEqual(opened, [(1024, 768)])
            self.assertEqual([(layer.origin.width, layer.origin.height) for layer in built], [(1024, 768)] * 2)
            self.assertEqual([len(layer.rgba) for layer in built], [1024 * 768 * 4] * 2)


if __name__ == "__main__":
    unittest.main()
