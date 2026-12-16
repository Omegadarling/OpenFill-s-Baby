# OpenFill for PhotoCraft
# SPDX-License-Identifier: Apache-2.0
"""New-image sizing must be stable when passed back to the actual generation code."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from openfill_photocraft import generate
from openfill_photocraft import generate_size as sizes
from openfill_photocraft.service import JobState, Service
from openfill_photocraft.web import Api

from openfill import geometry, workflow
from openfill.backend import ModelSpec
from openfill.remote_models import FLUX3_KLEIN_ID, H3_IMAGE_ID, IDEOGRAM46_INT8_ID


def entry(ident, template):
    return SimpleNamespace(id=ident, name=ident, template=template, arch="flux", capabilities=("txt2img",))


def inventory():
    app = Mock()
    app.settings = SimpleNamespace(remote_fibo=True, fibo_source="test", hidden_models=[], model_modes={})
    app.catalog = [entry(FLUX3_KLEIN_ID, "flux3_klein_edit"), entry(H3_IMAGE_ID, "h3_image_edit"),
                   entry(IDEOGRAM46_INT8_ID, "ideogram46_txt2img")]
    return app


class SizingTests(unittest.TestCase):
    def test_every_server_family_is_stable_in_the_real_sizing_path(self):
        self.assertEqual(len(set(sizes.RATIOS)), 21)
        for template, rule in workflow.TXT2IMG_SIZES.items():
            spec = ModelSpec(template=template)
            for ratio in sizes.RATIOS:
                a, b = map(float, ratio.split(":"))
                for mp in (0.1, 1, 1.5, 1.75, 2, 3.5, 4, 100):
                    with self.subTest(template=template, ratio=ratio, mp=mp):
                        p = sizes.dimensions(None, spec, ratio, mp)
                        w, h = p["width"], p["height"]
                        self.assertEqual((w % rule.multiple, h % rule.multiple), (0, 0))
                        self.assertEqual(workflow.txt2img_size(spec, w, h), (w, h))
                        self.assertLessEqual(max(w, h), 4 * min(w, h))
                        self.assertAlmostEqual(w / h / (a / b), 1, delta=0.065)
                        area = max(rule.low, min(rule.high, mp * sizes.MP))
                        self.assertAlmostEqual(w * h / area, 1, delta=0.1)
                        self.assertEqual(p["megapixels"], w * h / sizes.MP)
                        other = sizes.dimensions(None, spec, ":".join(reversed(ratio.split(":"))), mp)
                        self.assertEqual((w, h), (other["height"], other["width"]))

    def test_managed_checkpoints_follow_the_selected_side_limit(self):
        for profile in (geometry.SD15, geometry.SDXL, geometry.ModelProfile("sdxl", 768, 1536, 256)):
            app = SimpleNamespace(profile_for=lambda _, profile=profile: profile)
            spec = ModelSpec(arch=profile.name)
            for ratio in sizes.RATIOS:
                for value in (0.01, 0.75, 1, 1.5, 5):
                    p = sizes.dimensions(app, spec, ratio, value)
                    w, h = p["width"], p["height"]
                    self.assertLessEqual(max(w, h), profile.max_side)
                    actual = geometry.working_size(w, h, profile)
                    self.assertEqual((w, h), (actual.width, actual.height))

    def test_reject_bad_values(self):
        for bad in ("", 0, -1, "nan", "inf", "1e400", None, True, "1..4"):
            with self.assertRaisesRegex(ValueError, "megapixel"):
                sizes.parse("16:9", bad)
        for bad in ("0:1", "", "5:1", "1:0", None, [], "1"):
            with self.assertRaisesRegex(ValueError, "aspect"):
                sizes.parse(bad, 1)
        self.assertEqual(sizes.parse("1:1", "1,5"), 1.5)

    def test_preview_chooses_visible_model_for_prompt_and_reference_count(self):
        app = inventory()
        api = Api.__new__(Api)
        api.service = SimpleNamespace(app=app, app_for=lambda mode: app)
        body = {"model": generate.AUTO, "ratio": "16:9", "megapixels": "1.5", "engineSource": "test", "prompt": "a blue teapot"}
        path = "/api/generate/size"
        p = api.post(path, body)
        self.assertEqual((p["width"], p["height"], p["model"]), (1632, 912, FLUX3_KLEIN_ID))
        lettering = dict(body, prompt='A vintage poster with the words "The weather over Manhattan today is remarkably fine"')
        self.assertEqual(api.post(path, lettering)["model"], IDEOGRAM46_INT8_ID)
        with_refs = api.post(path, dict(body, referenceCount=5))
        self.assertEqual((with_refs["model"], with_refs["step"]), (H3_IMAGE_ID, 32))
        app.settings.model_modes[H3_IMAGE_ID] = ["edit"]
        with self.assertRaisesRegex(ValueError, "available"):
            api.post(path, dict(body, referenceCount=5))
        with self.assertRaisesRegex(ValueError, "engine"):
            api.post(path, dict(body, engineSource="old"))
        app.installed_models.assert_not_called()
        app.text_to_image.assert_not_called()

    def test_final_model_replans_dimensions_and_reports_five_returned_images(self):
        svc = Service.__new__(Service)
        svc.app = svc._job_app = inventory()
        svc.state = JobState(kind="generate")
        svc._warm = None
        svc.layers = []
        svc.bridge = Mock()
        svc.bridge.active_image.return_value = None
        svc.app.installed_models.return_value = [svc.app.catalog[1]]
        svc.app.text_to_image.side_effect = lambda *args: svc.bridge.on_canvas_image([b"png"] * args[5])
        svc._job("generate", {"model": generate.AUTO, "width": 1632, "height": 912, "ratio": "16:9",
                              "megapixels": "1.5", "prompt": "a blue teapot", "variations": 5})
        self.assertEqual(svc.state.state, "done", svc.state.message)
        args = svc.app.text_to_image.call_args.args
        self.assertEqual(args[3:6], (2720, 1536, 5))
        self.assertEqual(args[7], H3_IMAGE_ID)
        self.assertIn("5 of 5", svc.state.message)
        self.assertIsNone(svc.bridge.on_canvas_image)

    def test_invalid_batch_and_size_are_rejected_before_start(self):
        svc = Service.__new__(Service)
        svc.app = inventory()
        svc._thread = None
        for changes in ({"variations": 0}, {"variations": 6}, {"variations": 2.1},
                        {"megapixels": "0", "ratio": "1:1"}, {"ratio": "16:9"}):
            with self.assertRaises(ValueError):
                svc._start("generate", {"prompt": "a blue teapot", **changes})
            self.assertIsNone(svc._thread)
