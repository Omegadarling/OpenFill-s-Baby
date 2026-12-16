# SPDX-License-Identifier: Apache-2.0
"""Discovery shares metadata only during one fresh scan."""

import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event, Lock
from types import SimpleNamespace
from unittest.mock import Mock, patch

from openfill import remote_models
from openfill.app import App
from openfill.backend import BackendUnavailable, ModelMissing


class DiscoveryTests(unittest.TestCase):
    def test_each_schema_once_including_overlapping_lookups(self):
        start = Barrier(6)
        client = Mock()

        def query(name):
            time.sleep(0.01)
            return {name: {}}

        client.object_info.side_effect = query
        scan = remote_models._Scan(client)

        def look(_):
            start.wait(timeout=5)
            return scan.object_info("UNETLoader")

        with ThreadPoolExecutor(6) as pool:
            results = list(pool.map(look, range(6)))
        self.assertEqual(results, [{"UNETLoader": {}}] * 6)
        client.object_info.assert_called_once_with("UNETLoader")
        remote_models._Scan(client).object_info("UNETLoader")
        self.assertEqual(client.object_info.call_count, 2)

    def test_a_transient_lookup_error_is_not_cached(self):
        client = Mock()
        client.object_info.side_effect = [OSError("transient"), {"other": 1}]
        scan = remote_models._Scan(client)
        with self.assertRaises(OSError):
            scan.object_info("other")
        self.assertEqual(scan.object_info("other"), {"other": 1})

    def test_waiters_share_one_retry_if_a_loader_query_fails_transiently(self):
        for error, retries in (
            (OSError("reset"), 1),
            (remote_models.ComfyApiError("busy", 503), 1),
            (remote_models.ComfyApiError("not installed", 404), 0),
        ):
            client = Mock()
            scan = remote_models._Scan(client)

            def query(name, client=client, scan=scan, error=error):
                if client.object_info.call_count == 1:
                    end = time.monotonic() + 2
                    while name not in scan.shared and time.monotonic() < end:
                        time.sleep(0.001)
                    raise error
                return {"ok": True}

            client.object_info.side_effect = query
            with ThreadPoolExecutor(2) as pool:
                results = [pool.submit(scan.object_info, "UNETLoader") for _ in range(2)]
                for result in results:
                    if retries:
                        self.assertEqual(result.result(), {"ok": True})
                    else:
                        self.assertIsInstance(result.exception(), type(error))
            self.assertEqual(client.object_info.call_count, 1 + retries)

    def test_prefetch_has_one_owner_and_one_shared_retry_at_most(self):
        for status, recover, attempts in ((503, True, 2), (503, False, 2), (404, False, 1)):
            with self.subTest(status=status, recover=recover):
                self._shared_failure(status, recover, attempts)

    def _shared_failure(self, status, recover, attempts):
        client = Mock()
        started = Event()
        name = "Schema"

        def query(key):
            if client.object_info.call_count == 1:
                started.set()
                end = time.monotonic() + 3
                while key not in scan.shared and time.monotonic() < end:
                    time.sleep(0.001)
                self.assertIn(key, scan.shared)
            elif recover:
                return {"available": True}
            raise remote_models.ComfyApiError("unavailable", status)

        client.object_info.side_effect = query
        with ThreadPoolExecutor(1) as reads, ThreadPoolExecutor(2) as consumers:
            scan = remote_models._Scan(client, reads, {name})
            scan.prefetch([name, name])
            self.assertTrue(started.wait(3))
            results = [consumers.submit(scan.object_info, name) for _ in range(2)]
            for result in results:
                if recover:
                    self.assertEqual(result.result(timeout=5), {"available": True})
                else:
                    self.assertIsInstance(result.exception(timeout=5), remote_models.ComfyApiError)
            self.assertEqual(client.object_info.call_count, attempts)
            self.assertFalse(scan.pending)
            if not recover:
                client.object_info.side_effect = None
                client.object_info.return_value = {"fresh": True}
                self.assertEqual(scan.object_info(name), {"fresh": True})

    def test_foreground_and_prefetched_reads_share_four_slots(self):
        client = Mock()
        lock = Lock()
        prefetched, full, release = Event(), Event(), Event()
        active = peak = 0

        def query(name):
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
                if active == 3:
                    prefetched.set()
                if active == 4:
                    full.set()
            try:
                self.assertTrue(release.wait(5))
                return {name: True}
            finally:
                with lock:
                    active -= 1

        client.object_info.side_effect = query
        with ThreadPoolExecutor(3) as reads, ThreadPoolExecutor(4) as consumers:
            scan = remote_models._Scan(client, reads, {"a", "b", "c"})
            try:
                scan.prefetch(["a", "b", "c", "unknown"])
                self.assertTrue(prefetched.wait(3))
                results = [consumers.submit(scan.object_info, name) for name in "defg"]
                self.assertTrue(full.wait(3))
            finally:
                release.set()
            for name, result in zip("defg", results, strict=True):
                self.assertEqual(result.result(timeout=3), {name: True})
            for name in "abc":
                self.assertEqual(scan.object_info(name), {name: True})
        self.assertEqual((active, peak, client.object_info.call_count), (0, 4, 7))

    def test_full_refresh_adapts_to_missing_nodes_without_reusing_replies(self):
        m = remote_models
        base, removal = m.IDEOGRAM46_NODES, m.IDEOGRAM46_REMOVAL_NODES
        missing = set()
        client = Mock()

        def query(name):
            fields = {
                "UNETLoader": {"unet_name": [m.IDEOGRAM46_INT8_FILE]},
                "CLIPLoader": {"clip_name": [m.IDEOGRAM46_INT8_ENCODER], "type": ["ideogram4"]},
                "VAELoader": {"vae_name": [m.IDEOGRAM46_VAE_FILE]},
            }
            if name in missing or name not in (*base, *removal, *fields):
                return {}
            return {name: {"input": {"required": {k: [v] for k, v in fields.get(name, {}).items()}}}}

        client.object_info.side_effect = query
        remote = m.RemoteModels("http://a", client, source_label="Studio")

        def refresh(server):
            client.object_info.reset_mock()
            rows = server.refresh(force=True)
            requests = [call.args[0] for call in client.object_info.call_args_list]
            self.assertCountEqual(requests, set(requests))
            return rows, set(requests)

        rows, _ = refresh(remote)
        self.assertEqual([entry.id for entry in rows], [m.IDEOGRAM46_INT8_ID])
        self.assertIn("remove", rows[0].capabilities)
        missing.add(removal[3])
        rows, calls = refresh(remote)
        self.assertEqual(rows[0].capabilities, ("txt2img",))
        self.assertTrue(set(removal[:6]) <= calls)  # Warm lookahead reached two beyond the missing node.
        self.assertFalse(set(removal[6:]) & calls)
        # Only requested names become hints. A different endpoint starts cold too.
        for server in (remote, m.RemoteModels("http://b", client, source_label="Studio")):
            _, calls = refresh(server)
            self.assertFalse(set(removal[4:]) & calls)
        missing.clear()
        rows, _ = refresh(remote)
        self.assertIn("remove", rows[0].capabilities)
        missing.add(base[0])
        rows, calls = refresh(remote)
        self.assertEqual(rows, [])
        self.assertFalse(remote.entries)
        self.assertTrue(remote.error)
        self.assertFalse(remote._recent)
        # FLUX probes ReferenceMultiLatent too, without entering the removal group.
        self.assertIn(removal[0], calls)
        self.assertFalse(set(removal[1:]) & calls)

    def test_errors_do_not_hide_other_families_or_change_preference_order(self):
        def slow(*args):
            time.sleep(0.02)
            return ["first"]

        client = Mock()
        client.object_info.return_value = {}
        with (
            patch.object(remote_models, "_discover_fibo", side_effect=slow),
            patch.object(remote_models, "_discover_qwen21", side_effect=ValueError("unavailable")),
            patch.object(remote_models, "_discover_ideogram46", return_value=["middle"]),
            patch.object(remote_models, "_discover_rorem", return_value=["last"]),
        ):
            self.assertEqual(remote_models.discover(client), ["first", "middle", "last"])

    def test_even_expired_catalog_is_rechecked_only_once_and_cannot_be_used_if_stale(self):
        app = Mock()
        app.settings.remote_fibo = True
        app.remote_models.error = "offline"
        app.catalog = [SimpleNamespace(id="wanted")]

        def offline(force):
            self.assertTrue(force)
            app.catalog = []

        app.refresh_remote_models.side_effect = offline
        with self.assertRaisesRegex(BackendUnavailable, "offline"):
            App.resolve_model(app, "wanted")
        app.require_backend_install.assert_not_called()
        app.refresh_remote_models.assert_called_once_with(force=True)
        app.remote_models.error = ""
        app.refresh_remote_models.side_effect = None
        app.catalog = [SimpleNamespace(id="another")]
        with self.assertRaises(ModelMissing):
            App.resolve_model(app, "wanted")

    def test_managed_install_is_still_checked_before_model_lookup(self):
        app = Mock()
        app.settings.remote_fibo = False
        app.require_backend_install.side_effect = BackendUnavailable("missing installation")
        with self.assertRaisesRegex(BackendUnavailable, "missing installation"):
            App.resolve_model(app, "active")
        app.require_backend_install.assert_called_once_with()
        app.refresh_remote_models.assert_not_called()
