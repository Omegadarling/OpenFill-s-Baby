# OpenFill for PhotoCraft
# SPDX-License-Identifier: Apache-2.0
"""Check model routing and wire payloads without accounts, network access or paid requests."""

import base64
import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]
from openfill_photocraft import cloud_images as api  # noqa: E402
from openfill_photocraft.cloud_http import Client, CloudError  # noqa: E402


def png(data):
    image = Image.open(io.BytesIO(data))
    image.load()
    return image


def embedded(url):
    return png(base64.b64decode(url.split(",")[-1], validate=True))


class CloudImageTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.frame = Image.new("RGBA", (832, 416), "#523442")
        self.frame.paste((247, 11, 33, 0), (0, 0, 320, 416))
        self.frame.info["exif"] = b"private"
        self.mask = Image.new("L", self.frame.size, 0)
        self.mask.paste(255, (0, 0, 320, 416))
        self.mask.info["exif"] = b"private"
        self.client.image.return_value = Image.new("RGB", (1024, 512), "green")

    def invoke(self, provider, task="edit", key="dummy"):
        return api.render(
            provider,
            key,
            task,
            "natural light",
            self.frame.size,
            None if task == "generate" else self.frame,
            None if task == "generate" else self.mask,
            self.client,
        )

    def test_openai_generation(self):
        self.client.json.return_value = {"data": [{"b64_json": "imagebytes"}]}
        self.assertEqual(self.invoke("openai", "generate").size, self.frame.size)
        self.client.multipart.assert_not_called()
        args, kwargs = self.client.json.call_args
        self.assertEqual(args, ("https://api.openai.com/v1/images/generations",))
        self.assertEqual(kwargs["headers"], {"Authorization": "Bearer dummy"})
        data = kwargs["data"]
        self.assertEqual(data["model"], "gpt-image-2.5-flare")
        self.assertEqual(data["prompt"], "natural light")
        self.assertNotIn("response_format", data)
        self.client.image.assert_called_once_with("imagebytes")

    def test_openai_mask_alpha_and_canvas(self):
        self.client.multipart.return_value = {"data": [{"b64_json": "imagebytes"}]}
        for task in ("edit", "remove", "outpaint"):
            with self.subTest(task=task):
                self.assertEqual(self.invoke("openai", task).size, self.frame.size)
                args, kwargs = self.client.multipart.call_args
                self.assertEqual(args, ("https://api.openai.com/v1/images/edits",))
                self.assertEqual(kwargs["headers"], {"Authorization": "Bearer dummy"})
                self.assertEqual(kwargs["fields"]["model"], "gpt-image-2.5-sunburst")
                canvas, mask = [png(kwargs["files"][k][1]) for k in ("image[]", "mask")]
                self.assertEqual(canvas.size, mask.size)
                self.assertEqual(kwargs["fields"]["size"], f"{canvas.width}x{canvas.height}")
                self.assertEqual(mask.mode, "RGBA")
                self.assertEqual(mask.getpixel((0, 0))[3], 0)
                self.assertEqual(mask.getpixel((mask.width - 1, 0))[3], 255)
                self.assertNotIn("exif", canvas.info)
                self.assertNotIn("exif", mask.info)
                self.assertEqual(canvas.getpixel((0, 0)), (128, 128, 128))
        self.assertIn("exif", self.frame.info)
        self.assertIn("exif", self.mask.info)
        self.assertEqual(self.mask.getpixel((0, 0)), 255)
        self.client.json.assert_not_called()

    def test_fal_generate(self):
        self.client.json.return_value = {"images": [{"url": "data:image/png;base64,AA=="}]}
        self.assertEqual(self.invoke("fal", "generate").size, self.frame.size)
        args, kwargs = self.client.json.call_args
        self.assertEqual(args, ("https://fal.run/fal-ai/flux-2-pro",))
        self.assertIn("image_size", kwargs["data"])
        self.assertNotIn("image_url", kwargs["data"])
        self.assertTrue(kwargs["data"]["sync_mode"])

    def test_fal_fill_uses_inline_white_selection(self):
        self.client.json.return_value = {"images": [{"url": "data:image/png;base64,AA=="}]}
        for task in ("edit", "remove", "outpaint"):
            self.invoke("fal", task)
            args, kwargs = self.client.json.call_args
            self.assertEqual(args, ("https://fal.run/fal-ai/flux-pro/v1/fill",))
            self.assertEqual(kwargs["headers"], {"Authorization": "Key dummy", "X-Fal-Store-IO": "0"})
            data = kwargs["data"]
            self.assertTrue(data["sync_mode"])
            self.assertTrue(data["image_url"].startswith("data:image/png;base64,"))
            mask, canvas = embedded(data["mask_url"]), embedded(data["image_url"])
            self.assertEqual(mask.size, canvas.size)
            self.assertEqual(mask.getpixel((0, 0)), 255)
            self.assertEqual(mask.getpixel((mask.width - 1, 0)), 0)
            self.assertNotIn("exif", mask.info)
            self.assertEqual(canvas.getpixel((1, 3)), (128, 128, 128))

    @staticmethod
    def task(status="COMPLETED", uid="test-123"):
        return {"data": {"status": status, "task_id": uid, "generated": ["https://ai-statics.freepik.com/output.jpg"]}}

    def test_mystic_polls_fixed_host_and_downloads_without_key(self):
        self.client.json.side_effect = [self.task("CREATED"), self.task("IN_PROGRESS"), self.task()]
        self.assertEqual(self.invoke("magnific", "generate").size, self.frame.size)
        first, *polls = self.client.json.call_args_list
        url = "https://api.magnific.com/v1/ai/mystic"
        self.assertEqual(first.args, (url,))
        self.assertEqual(first.kwargs["data"]["aspect_ratio"], "horizontal_2_1")
        self.assertEqual(first.kwargs["data"]["model"], "realism")
        self.assertNotIn("image", first.kwargs["data"])
        self.assertEqual(len(polls), 2)
        self.assertEqual(self.client.pause.call_count, 2)
        for poll in polls:
            self.assertEqual(poll.args, (url + "/test-123",))
            self.assertEqual(poll.kwargs, {"headers": {"x-magnific-api-key": "dummy"}})
        self.assertEqual(self.client.image.call_args.args, ("https://ai-statics.freepik.com/output.jpg",))
        self.assertIn("ai-statics.freepik.com", self.client.image.call_args.kwargs["hosts"])
        self.assertNotIn("dummy", repr(self.client.image.call_args))

    def test_expand_crops_retained_rectangle_and_sets_all_sides(self):
        self.mask.paste(255, (320, 0, 832, 64))
        self.client.json.return_value = self.task()
        result = self.invoke("magnific", "outpaint")
        self.assertEqual(result.size, self.frame.size)
        args, kwargs = self.client.json.call_args
        self.assertEqual(args, ("https://api.magnific.com/v1/ai/image-expand/flux-pro",))
        data = kwargs["data"]
        self.assertEqual([data[k] for k in ("left", "top", "right", "bottom")], [320, 64, 0, 0])
        self.assertEqual(embedded(data["image"]).size, (512, 352))
        self.assertNotIn("exif", embedded(data["image"]).info)

    def test_reject_unusable_input_before_upload(self):
        for provider, task, key in [
            ("magnific", "edit", "x"),
            ("x", "generate", "x"),
            ("openai", "generate", "\ninvalid"),
            ("fal", "edit", ""),
        ]:
            with self.assertRaises(ValueError):
                self.invoke(provider, task, key)
        with self.assertRaises(ValueError):
            api.render("fal", "x", "generate", "text", self.frame.size, self.frame, self.mask, self.client)
        self.mask.putpixel((500, 77), 255)
        with self.assertRaises(ValueError):
            self.invoke("magnific", "outpaint")
        self.mask = Image.new("L", self.frame.size)
        with self.assertRaises(ValueError):
            self.invoke("openai", "edit")
        self.mask = Image.new("L", (10, 12), 255)
        with self.assertRaises(ValueError):
            self.invoke("fal", "edit")
        self.assertFalse(self.client.mock_calls)

    def test_never_follow_arbitrary_task_urls_or_ids(self):
        self.client.json.return_value = self.task("IN_PROGRESS", "../../other")
        with self.assertRaises(ValueError):
            self.invoke("magnific", "generate")
        self.client.json.assert_called_once()
        self.client.image.assert_not_called()

    def test_cancel_poll_without_resubmitting(self):
        self.client.json.return_value = self.task("CREATED")
        self.client.pause.side_effect = InterruptedError
        with self.assertRaises(InterruptedError):
            self.invoke("magnific", "generate")
        self.client.json.assert_called_once()

    def test_failures_do_not_retry_or_leak_raw_errors(self):
        for provider, result in [
            ("magnific", self.task("FAILED")),
            ("fal", {"error": "private message"}),
            ("openai", {"data": []}),
        ]:
            self.client.json.reset_mock()
            self.client.json.return_value = result
            with self.assertRaisesRegex(ValueError, "^No usable cloud image was returned"):
                self.invoke(provider, "generate")
            self.client.json.assert_called_once()
        self.client.image.assert_not_called()

    def test_unaligned_edit_is_rejected(self):
        self.client.image.return_value = Image.new("RGB", (640, 640))
        self.client.json.return_value = {"images": [{"url": "data:image/png;base64,AA=="}]}
        with self.assertRaisesRegex(ValueError, "proportions"):
            self.invoke("fal", "edit")

    def test_openai_actual_form_and_image_decode_offline(self):
        self.client = Client("openai", lambda: None)
        self.client.opener = Mock()
        fake_image = api._base64(Image.new("RGB", (1024, 512), "#52aa24"))
        self.client.opener.open.return_value = io.BytesIO(json.dumps({"data": [{"b64_json": fake_image}]}).encode())
        output = self.invoke("openai")
        self.assertEqual(output.size, self.frame.size)
        self.assertEqual(output.getpixel((25, 25))[:3], (82, 170, 36))
        request = self.client.opener.open.call_args.args[0]
        self.assertEqual(request.get_header("Authorization"), "Bearer dummy")
        self.assertEqual(request.full_url, "https://api.openai.com/v1/images/edits")
        self.assertIn(b'name="mask"; filename="mask.png"', request.data)
        self.assertIn(b'name="image[]"; filename="canvas.png"', request.data)
        self.assertNotIn(b"dummy", request.data)

    def test_magnific_rejects_unrelated_download_host_offline(self):
        self.client = Client("magnific", lambda: None)
        self.client.opener = Mock()
        answer = self.task()
        answer["data"]["generated"] = ["https://ai-statics.freepik.com.example.invalid/test.png"]
        self.client.opener.open.return_value = io.BytesIO(json.dumps(answer).encode())
        with self.assertRaises(CloudError):
            self.invoke("magnific", "generate")
        self.client.opener.open.assert_called_once()

    def test_model_size_constraints(self):
        for w, h in [(1, 1), (8000, 3000), (3000, 8000), (100, 300), (1920, 1080), (997, 1248), (1024, 1024)]:
            a, b = api._working_size((w, h))
            self.assertEqual((a % 16, b % 16), (0, 0))
            self.assertGreaterEqual(a * b, 655360)
            self.assertLessEqual(a * b, 1600000)
            self.assertLessEqual(max(a, b), 3 * min(a, b))
            self.assertAlmostEqual((a / b) / (w / h), 1.0, delta=0.03)
        with self.assertRaises(ValueError):
            api._working_size((900, 100))
