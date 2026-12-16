# SPDX-License-Identifier: Apache-2.0
"""An interrupted download can resume without submitting another prompt."""

import io
import sys
import unittest
from http.client import IncompleteRead
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "gimp-openfill"))

from openfill.comfy_api import ComfyApiError, ComfyClient


class Download(unittest.TestCase):
    def test_one_repeat_for_interrupted_reads_only(self):
        for error in (URLError(TimeoutError()), ConnectionResetError(), IncompleteRead(b"part")):
            with self.subTest(exc=error), patch("openfill.comfy_api.urlopen") as fetch:
                fetch.side_effect = [error, io.BytesIO(b"complete")]
                self.assertEqual(ComfyClient().view("file #3.png", "run 2", "temp"), b"complete")
                self.assertEqual(fetch.call_count, 2)
                first, retry = fetch.call_args_list
                self.assertEqual(first.args[0].get_method(), "GET")
                self.assertEqual(retry.args[0].get_method(), "GET")
                self.assertEqual(first.args[0].full_url, retry.args[0].full_url)
                self.assertIn("/view?filename=file+%233.png&subfolder=run+2&type=temp", first.args[0].full_url)
                self.assertLessEqual(retry.kwargs["timeout"], 30)

    def test_never_requeues_prompt(self):
        with patch("openfill.comfy_api.urlopen", side_effect=URLError(TimeoutError())) as fetch:
            with self.assertRaises(ComfyApiError):
                ComfyClient().queue_prompt({})
            self.assertEqual(fetch.call_count, 1)

    def test_no_third_attempt(self):
        with patch("openfill.comfy_api.urlopen", side_effect=URLError(TimeoutError())) as fetch:
            with self.assertRaises(ComfyApiError):
                ComfyClient().view("file.png")
            self.assertEqual(fetch.call_count, 2)

    def test_no_repeat_on_http_errors_or_bad_config(self):
        for error in (
            HTTPError("url", 404, "missing", {}, io.BytesIO(b"missing")),
            URLError("unknown url type"),
            ConnectionRefusedError(),
        ):
            with self.subTest(exc=error), patch("openfill.comfy_api.urlopen", side_effect=error) as fetch:
                with self.assertRaises(ComfyApiError):
                    ComfyClient().view("file.png")
                self.assertEqual(fetch.call_count, 1)

    def test_no_second_full_timeout(self):
        with (
            patch("openfill.comfy_api.urlopen", side_effect=TimeoutError()) as fetch,
            patch("openfill.comfy_api.time.monotonic", side_effect=[2, 122]),
        ):
            with self.assertRaises(ComfyApiError):
                ComfyClient().view("file.png")
            self.assertEqual(fetch.call_count, 1)
