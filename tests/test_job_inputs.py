# SPDX-License-Identifier: Apache-2.0
"""Exact transparent flattening and per-job reuse, without a running engine."""

import random
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch

from openfill import job_inputs, png
from openfill.geometry import Rect, flatten_over_mean


class Transparency(unittest.TestCase):
    def test_same_pixels_as_scalar_compositor(self):
        randomizer = random.Random(127)
        for count in (1, 1023, 1024, 1025, 4097, 131072):
            for mode in ("opaque", "empty", "binary", "soft", "one clear"):
                rgba = bytearray(randomizer.randbytes(count * 4))
                if mode == "binary":
                    rgba[3::4] = randomizer.choices((0, 255), k=count)
                elif mode in ("opaque", "one clear"):
                    rgba[3::4] = b"\xff" * count
                    if mode == "one clear":
                        rgba[3] = 0
                elif mode == "empty":
                    rgba[3::4] = bytes(count)
                pixels = bytes(rgba)
                with patch.dict(sys.modules, {"PIL": None}):
                    reference = flatten_over_mean(pixels)
                self.assertEqual(flatten_over_mean(pixels), reference, (mode, count))
                if mode == "opaque":
                    self.assertIs(flatten_over_mean(pixels), pixels)

    def test_mean_uses_half_even_ties(self):
        pixels = bytes([1, 2, 7, 128, 2, 3, 8, 128, 255, 99, 243, 0]) * 1024
        self.assertEqual(flatten_over_mean(pixels)[8:12], bytes((2, 2, 8, 255)))


class BatchConnectionTests(unittest.TestCase):
    def setUp(self):
        from openfill.server import ServerManager

        self.client = Mock(base_url="http://127.0.0.1:8188")
        source = patch("openfill.sources.get_source", return_value=Mock(ssh_alias=None, label="Engine"))
        source.start()
        self.addCleanup(source.stop)
        self.manager = ServerManager.__new__(ServerManager)
        self.manager.url = Mock(return_value=self.client.base_url)
        self.manager.settings = Mock(remote_fibo=True, fibo_source="local", comfy_servers=[])
        self.manager.touch = Mock()
        self.manager.is_healthy = Mock()
        self.manager.start = Mock()

    def upload(self):
        return job_inputs.upload(self.client, "crop.png", b"pixels")

    def test_only_a_previous_success_on_the_same_engine_allows_a_probe_retry(self):
        from openfill.backend import BackendUnavailable

        self.manager.is_healthy.side_effect = [False, True, False, True]
        self.client.upload_image.side_effect = ["old", "new"]
        with job_inputs.reuse_inputs():
            self.assertEqual(self.upload(), "old")
            self.assertEqual(self.manager.ensure_running(), self.client.base_url)
            self.assertEqual(self.upload(), "new")
            self.assertEqual(self.upload(), "new")
            with self.assertRaises(BackendUnavailable):
                self.manager.ensure_running()
        self.assertEqual(self.client.upload_image.call_count, 2)
        self.assertEqual(self.manager.is_healthy.call_count, 3)
        self.manager.start.assert_not_called()
        self.client.queue_prompt.assert_not_called()

    def test_fresh_job_another_engine_and_cancel_do_not_probe_again(self):
        from openfill.backend import BackendUnavailable, GenerationCancelled

        self.manager.is_healthy.return_value = False
        with job_inputs.reuse_inputs():
            with self.assertRaises(BackendUnavailable):
                self.manager.ensure_running()
            job_inputs.upload(Mock(base_url="http://other"), "crop.png", b"pixels")
            with self.assertRaises(BackendUnavailable):
                self.manager.ensure_running()
            self.upload()
            with self.assertRaises(GenerationCancelled):
                self.manager.ensure_running(cancel=lambda: True)
        with self.assertRaises(BackendUnavailable):
            self.manager.ensure_running()
        self.assertEqual(self.manager.is_healthy.call_count, 4)
        self.manager.start.assert_not_called()


class Reuse(unittest.TestCase):
    def test_crop_match_requires_position_pixels_geometry_and_channel_count(self):
        crop = Rect(10, 10, 2, 2)
        raw = bytes(16)
        mask = bytes(4)
        with patch.object(png, "encode", wraps=png.encode) as encode:
            with job_inputs.reuse_inputs():
                first = job_inputs.encode(crop, raw, 4)
                job_inputs.encode(crop, mask, 1)
                self.assertIs(job_inputs.encode(crop, raw, 4), first)
                job_inputs.encode(crop, mask, 1)
                self.assertEqual(encode.call_count, 2)
                job_inputs.encode(Rect(11, 10, 2, 2), raw, 4)
                job_inputs.encode(Rect(11, 10, 1, 4), raw, 4)
                job_inputs.encode(Rect(11, 10, 1, 4), b"B" * 16, 4)
                self.assertEqual(encode.call_count, 5)
            job_inputs.encode(crop, mask, 1)
            self.assertEqual(encode.call_count, 6)

    def test_upload_lifetime_failure_changes_endpoint_and_thread(self):
        a, b = Mock(base_url="http://a"), Mock(base_url="http://b")
        a.upload_image.side_effect = [ValueError("try again"), "a", "new", "thread", "after"]
        b.upload_image.return_value = "b"
        with self.assertRaisesRegex(RuntimeError, "abort"), job_inputs.reuse_inputs():
            with self.assertRaises(ValueError):
                job_inputs.upload(a, "x", b"source")
            self.assertEqual(job_inputs.upload(a, "x", b"source"), "a")
            self.assertEqual(job_inputs.upload(a, "x", b"source"), "a")
            self.assertEqual(job_inputs.upload(a, "x", b"changed"), "new")
            self.assertEqual(job_inputs.upload(b, "x", b"source"), "b")
            with ThreadPoolExecutor(max_workers=1) as pool:
                self.assertEqual(pool.submit(job_inputs.upload, a, "x", b"source").result(), "thread")
            raise RuntimeError("abort")
        with job_inputs.reuse_inputs():
            self.assertEqual(job_inputs.upload(a, "x", b"source"), "after")
        self.assertEqual(a.upload_image.call_count, 5)
