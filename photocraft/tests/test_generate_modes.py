# SPDX-License-Identifier: Apache-2.0
"""Visibility, attachments and the Generate route across both panels."""
import base64
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from openfill_photocraft import generate
from openfill_photocraft.engine_routes import RoutedSettings
from openfill_photocraft.references import ReferenceImages
from openfill_photocraft.web import Api
from test_generate_service import BODY, service

from openfill import png
from openfill.backend import FLUX3_KLEIN_EDIT_TEMPLATE, QWEN21_EDIT_TEMPLATE
from openfill.config import Settings, model_visible, supported_modes
from openfill.remote_models import FLUX3_KLEIN_ID, QWEN21_FULL_ID


class VisibilityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "config.json"
        self.path.write_text(json.dumps({"hidden_models": ["old"], "active_model": "old"}))
        self.settings = Settings.load(self.path)
        self.svc = service()
        self.svc.app.settings = self.settings
        self.svc.app.paths = SimpleNamespace(config=self.path)
        self.api = Api(self.svc)

    def update(self, **values):
        return self.api.post("/api/models/visibility", {"id": "old", **values})

    def test_migration_and_routed_settings(self):
        routed = RoutedSettings(self.settings, SimpleNamespace(id="remote", url="http://localhost:8188"),
                                self.path.with_name("remote.json"))
        self.assertFalse(model_visible(routed, "old", "generate"))
        self.update(modes=["generate", "generate"])
        for s in (routed, Settings.load(self.path)):
            self.assertEqual(s.model_modes, {"old": ["generate"]})
            self.assertTrue(model_visible(s, "old", "txt2img"))
            for mode in ("edit", "fill", "expand", "remove"):
                self.assertFalse(model_visible(s, "old", mode))
        self.update(visible=True)
        s = Settings.load(self.path)
        self.assertEqual((s.active_model, s.hidden_models, s.model_modes), ("old", [], {}))
        self.assertTrue(model_visible(s, "old", "edit"))

    def test_empty_override_and_global_reset(self):
        self.api.post("/api/models/visibility", {"id": "other", "modes": ["remove"]})
        self.update(modes=[])
        self.assertEqual(Settings.load(self.path).model_modes["old"], [])
        self.update(visible=False)
        self.assertEqual(Settings.load(self.path).model_modes, {"other": ["remove"]})

    def test_invalid_settings_and_failed_disk_write(self):
        for values in ({"modes": ["select"]}, {"modes": True}, {"visible": False, "modes": []}, {"modes": [1]}):
            with self.assertRaises(ValueError):
                self.update(**values)
        self.update(modes=["edit"])
        with patch.object(Settings, "save", side_effect=OSError("write failed")), self.assertRaises(OSError):
            self.update(visible=True)
        self.assertEqual(self.settings.model_modes, {"old": ["edit"]})
        self.assertEqual(self.settings.hidden_models, ["old"])

    def test_scopes_follow_each_engine(self):
        self.assertEqual(supported_modes(["txt2img", "remove"]), ["generate", "remove"])
        self.assertEqual(supported_modes(["fill", "txt2img"], remote=False), ["generate", "edit", "remove"])
        self.assertEqual(supported_modes(["remove"], remote=False), ["edit", "remove"])
        self.assertEqual(supported_modes(["expand"]), ["edit"])

    def test_picker_visibility_takes_precedence_over_global(self):
        rows = [dict(id="a", name="A", capabilities=["txt2img"], runnable=True, installed=True,
                     visible=False, visibleModes=["generate"]),
                dict(id="b", name="B", capabilities=["txt2img"], runnable=True, installed=True,
                     visible=True, visibleModes=["remove"])]
        self.assertEqual(generate.models(rows), [("a", "A")])


class AttachmentTests(unittest.TestCase):
    def setUp(self):
        self.svc = service()
        self.svc.references = ReferenceImages()
        self.svc.generate_references = ReferenceImages()
        self.svc.app.settings.hidden_models = []
        self.svc.app.settings.model_modes = {}
        self.svc.bridge = Mock()
        self.svc.bridge.active_image.return_value = None
        self.api = Api(self.svc)

    def add(self, value, mode="generate"):
        data = base64.b64encode(png.encode(1, 1, bytes([value, 2, 4]), 3)).decode()
        return self.api.post("/api/references", dict(name=str(value), data=data, mode=mode))

    def test_snapshot_is_ordered_and_separate(self):
        self.add(10, "fill")
        self.add(20)
        a, b = self.add(30)
        self.api.post("/api/references/order", dict(mode="generate", ids=[b["id"], a["id"]]))
        self.assertEqual([r["name"] for r in self.svc.reference_rows("generate")], ["30", "20"])
        self.svc._job = Mock()
        self.svc.start("generate", dict(BODY, useReferences=True))
        self.svc._thread.join(5)
        frozen = self.svc._job.call_args.args[1]["_reference_images"]
        self.assertEqual(frozen, self.svc.generate_references.snapshot())
        self.api.post("/api/references/clear", {"mode": "generate"})
        self.assertEqual(len(frozen), 2)
        self.assertEqual(self.svc.reference_rows("generate"), [])
        self.assertEqual([r["name"] for r in self.svc.reference_rows()], ["10"])

    def test_no_empty_or_misrouted_uploads(self):
        self.add(10, "fill")
        with self.assertRaisesRegex(ValueError, "Generate"):
            self.svc.start("generate", dict(BODY, useReferences=True))
        with self.assertRaises(ValueError):
            self.add(20, "remove")

    def generate(self, count):
        self.svc.app.installed_models.return_value = [
            SimpleNamespace(id=FLUX3_KLEIN_ID, template=FLUX3_KLEIN_EDIT_TEMPLATE),
            SimpleNamespace(id=QWEN21_FULL_ID, template=QWEN21_EDIT_TEMPLATE),
        ]
        references = (b"ref",) * count
        with patch("openfill_photocraft.cloud_jobs.generation") as cloud:
            self.svc._job("generate", dict(BODY, model=generate.AUTO, _reference_images=references))
            cloud.assert_not_called()
        return self.svc.app.text_to_image

    def test_automatic_filters_capacity_and_passes_all_bytes(self):
        job = self.generate(5)
        self.assertEqual(job.call_args.args[7], QWEN21_FULL_ID)
        self.assertEqual(job.call_args.kwargs["reference_images"], (b"ref",) * 5)

    def test_automatic_filters_hidden_models(self):
        self.svc.app.settings.model_modes = {FLUX3_KLEIN_ID: ["edit", "remove"]}
        self.assertEqual(self.generate(1).call_args.args[7], QWEN21_FULL_ID)

    def test_no_text_only_fallback(self):
        self.svc.app.settings.model_modes = {QWEN21_FULL_ID: ["edit"]}
        self.generate(5).assert_not_called()
        self.assertIn("references", self.svc.state.message)
