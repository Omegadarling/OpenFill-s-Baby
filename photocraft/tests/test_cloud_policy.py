# SPDX-License-Identifier: Apache-2.0
"""Offline checks for cloud consent, routing and bounded transport, with disposable credentials."""

from __future__ import annotations

import base64
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT.parent / "gimp-openfill")]

from openfill_photocraft import cloud_http, cloud_route  # noqa: E402
from openfill_photocraft import cloud_settings as cfg  # noqa: E402

from openfill.backend import GenerationCancelled  # noqa: E402


class ConsentTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.settings = cfg.CloudSettings(self.root)
        values = {env: f"dummy-{provider}" for provider, (_, env) in cfg.PROVIDERS.items()}
        context = patch.dict(os.environ, values)
        context.start()
        self.addCleanup(context.stop)

    def test_two_permissions_and_individual_provider(self):
        self.assertFalse(self.settings.status()["enabled"])
        self.assertFalse(self.settings.snapshot()[1])
        self.settings.configure({"enabled": True})
        self.assertFalse(self.settings.snapshot()[1])
        self.settings.configure({"providers": {"openai": {"enabled": True}}})
        self.assertEqual(self.settings.snapshot()[1], {"openai": "dummy-openai"})
        self.assertFalse(self.settings.snapshot(images=True)[1])
        self.settings.configure({"allow_images": True})
        self.assertEqual(cfg.CloudSettings(self.root).snapshot(images=True)[1], {"openai": "dummy-openai"})
        self.settings.configure({"enabled": False})
        self.assertFalse(cfg.CloudSettings(self.root).snapshot()[1])
        self.assertNotIn("dummy-", self.settings.path.read_text("utf8"))
        self.assertNotIn("dummy-", json.dumps(self.settings.status()))

    def test_unknown_and_malformed_options_fail_closed(self):
        for change in [
            {"enabled": "false"},
            {"allow_images": 1},
            {"providers": {"new": {}}},
            {"providers": {"openai": {"url": "https://other"}}},
            {"providers": []},
            {"providers": {"openai": {"key": "invalid\nkey"}}},
        ]:
            with self.assertRaises(ValueError):
                self.settings.configure(change)
        self.assertFalse(self.settings.path.exists())
        self.settings.path.write_text('{"enabled":true,"providers":{"openai":{"enabled":"yes"}}}', encoding="utf8")
        self.assertFalse(cfg.CloudSettings(self.root).status()["enabled"])

    def test_failed_write_leaves_permissions_unchanged(self):
        with patch.object(cfg, "write_json", side_effect=OSError), self.assertRaises(OSError):
            self.settings.configure({"enabled": True})
        self.assertFalse(self.settings.status()["enabled"])

    @unittest.skipUnless(os.name == "nt", "per-user Windows key storage")
    def test_real_dpapi_reopen_blank_and_forget(self):
        secret = "unit-only-no-account"
        patch1 = {"openai": {"enabled": True, "key": secret}}
        status = self.settings.configure({"enabled": True, "providers": patch1})
        self.assertNotIn(secret, self.settings.path.read_text("utf8"))
        self.assertNotIn(secret, repr(status))
        self.assertTrue(status["can_save"])
        self.assertEqual(status["providers"]["openai"]["source"], "saved")
        config = cfg.CloudSettings(self.root)
        config.configure({"providers": {"openai": {"key": ""}}})
        self.assertEqual(config.snapshot()[1]["openai"], secret)
        config.configure({"providers": {"openai": {"clear": True}}})
        self.assertNotIn("protected", config.path.read_text("utf8"))
        self.assertEqual(config.snapshot()[1]["openai"], "dummy-openai")

    def test_never_write_unprotected_key(self):
        with patch.object(cfg, "_protect", side_effect=OSError), self.assertRaises(OSError):
            self.settings.configure({"providers": {"fal": {"key": "test-secret"}}})
        self.assertFalse(self.settings.path.exists())


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.client = cloud_http.Client("openai", lambda: None)
        self.client.opener = Mock()
        self.url = "https://api.openai.com/v1/images/generations"

    def test_only_expected_api_receives_key(self):
        for uri in (
            "http://api.openai.com",
            "https://api.openai.com:444",
            "https://api.openai.com.invalid/",
            "https://api.openai.com@invalid/",
            "https://api.magnific.com",
        ):
            with self.assertRaises(cloud_http.CloudError):
                self.client.json(uri, headers={"Authorization": "dummy"})
        self.client.opener.open.assert_not_called()
        self.assertIsNone(cloud_http._NoRedirects().redirect_request(None, None, 302, "", {}, self.url))

    def test_body_and_content_type(self):
        self.client.opener.open.return_value = io.BytesIO(b'{"ok":1}')
        self.assertEqual(self.client.json(self.url, data={"x": "abc"}), {"ok": 1})
        req = self.client.opener.open.call_args.args[0]
        self.assertEqual(req.get_header("Content-type"), "application/json")
        self.assertEqual(json.loads(req.data), {"x": "abc"})

    def test_inline_image_and_clean_asset_get(self):
        out = io.BytesIO()
        Image.new("RGB", (24, 24), "yellow").save(out, "PNG")
        b64 = base64.b64encode(out.getvalue()).decode()
        for prefix in ("", "data:image/png;base64,"):
            self.assertEqual(self.client.image(prefix + b64).size, (24, 24))
        self.client.opener.open.return_value = io.BytesIO(out.getvalue())
        self.client.image("https://a.fal.media/test.png", hosts=("fal.media",))
        self.assertEqual(self.client.opener.open.call_args.args[0].headers, {})
        with self.assertRaises(cloud_http.CloudError):
            self.client.image("https://notfal.media/test.png", hosts=("fal.media",))

    def test_size_limit(self):
        self.client.opener.open.return_value = io.BytesIO(b'{"key":100}')
        with patch.object(cloud_http, "MAX_JSON", 5), self.assertRaises(cloud_http.CloudError):
            self.client.json(self.url)

    def test_cancel_while_waiting_releases_job(self):
        ready, release = threading.Event(), threading.Event()

        def blocked(*_args, **_kwargs):
            ready.set()
            release.wait(4)
            return io.BytesIO(b"{}")

        def cancelled():
            if ready.is_set():
                raise GenerationCancelled("cancel")

        self.client.check = cancelled
        self.client.opener.open.side_effect = blocked
        try:
            with self.assertRaises(GenerationCancelled):
                self.client.json(self.url, data={})
            self.client.opener.open.assert_called_once()
        finally:
            release.set()


class RoutingTests(unittest.TestCase):
    def test_preferences_are_capability_aware(self):
        cases = [
            ("generate", "photograph of a bird", "magnific"),
            ("generate", "watercolor illustration of a bridge", "openrouter"),
            ("generate", 'Poster with text "A B C"', "openai"),
            ("edit", "Replace the bench with an antique trolley", "fal"),
            ("edit", "Make the woman smile", "openai"),
            ("remove", "", "fal"),
            ("outpaint", "", "magnific"),
            ("select", "", "local"),
        ]
        for task, prompt, expected in cases:
            pool, chosen = cloud_route.options(cfg.PROVIDERS, task, prompt)
            self.assertIn(chosen, pool)
            self.assertEqual(chosen, expected, task)
            self.assertNotIn("anthropic", pool)

    def test_capability_and_shape_guards(self):
        self.assertEqual(cloud_route.options({"magnific"}, "outpaint", "", rectangular=False)[1], "local")
        self.assertEqual(cloud_route.options({"fal"}, "edit", "a", shape=(100, 500))[1], "local")
        self.assertEqual(cloud_route.options({"anthropic"}, "generate", "test")[1], "local")
        self.assertEqual(cloud_route.options({"openrouter"}, "remove", "a")[1], "local")
