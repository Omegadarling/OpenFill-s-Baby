# SPDX-License-Identifier: Apache-2.0
"""Generate attachments reach the chosen model in order without importing the canvas."""

import unittest
from dataclasses import replace
from unittest.mock import Mock

from openfill import catalog, png, remote_models, workflow
from openfill.backend import (
    BackendError,
    BackendUnavailable,
    GenerationCancelled,
    Sampling,
    Txt2ImgRequest,
    WorkflowRejected,
)
from openfill.backends.a1111 import A1111Backend
from openfill.backends.comfy import ComfyBackend
from openfill.comfy_api import ComfyApiError
from openfill.geometry import Rect
from tests.test_generate_app import FakeIO, app_with
from tests.test_txt2img_graphs import FIBO, H3, IDEOGRAM, IDEOGRAM_MAGIC, KLEIN, LIGHTNING, MOSS, QWEN, SDXL

REFS = (png.encode(1, 2, b"\xff\x00\x00" * 2, 3), png.encode(2, 1, b"\x00\xff\x00" * 2, 3))
PROMPT = "Take the color from the first picture and the material from the second."


def request(model, references=REFS):
    return Txt2ImgRequest(1216, 832, PROMPT, "", model, Sampling(seed=99, batch=2), reference_images=references)


def graph(model, count=2):
    refs = tuple(f"openfill/{i}.png" for i in range(1, count + 1))
    return workflow.build_txt2img(request(model, REFS[:count]), 99, reference_refs=refs)


class GenerateReferenceGraphTests(unittest.TestCase):
    def test_native_image_slots_start_at_one_and_use_the_requested_canvas(self):
        for model, limit, syntax in (
            (FIBO, 15, "<image_N>"),
            (QWEN, 15, "<imageN>"),
            (LIGHTNING, 15, "<imageN>"),
            (H3, 5, "<Picture N>"),
        ):
            with self.subTest(model=model.unet):
                self.assertEqual(workflow.generate_reference_options(model), (limit, syntax))
                g = graph(model)
                inputs = g["encode"]["inputs"]
                self.assertEqual(inputs["prompt"], PROMPT)
                self.assertEqual(inputs["vae"], ["vae", 0])
                for i in (1, 2):
                    self.assertEqual(inputs[f"images.image_{i}"], [f"reference_{i}", 0])
                    self.assertEqual(g[f"reference_{i}"]["inputs"]["image"], f"openfill/{i}.png")
                self.assertNotIn("load_image", g)
                self.assertNotIn("load_mask", g)
                if model in (QWEN, LIGHTNING):
                    self.assertEqual(g["sampler"]["inputs"]["latent_image"], ["latent", 0])
                    size = g["latent"]["inputs"]
                else:
                    size = inputs
                self.assertEqual((size["width"], size["height"]), (1216, 832))
                if model == H3:
                    self.assertEqual(g["sampler_2"]["inputs"]["seed"], 100)
                else:
                    self.assertEqual(size["batch_size"], 2)

    def test_klein_wires_both_prompts_and_keeps_an_empty_latent(self):
        g = graph(KLEIN)
        refs = g["reference"]["inputs"]
        self.assertEqual(refs["images.image0"], ["reference_1", 0])
        self.assertEqual(refs["images.image1"], ["reference_2", 0])
        self.assertEqual(refs["vae"], ["vae", 0])
        self.assertEqual(refs["negative"], ["prompt_negative", 0])
        sampler = g["sampler"]["inputs"]
        self.assertEqual(sampler["positive"], ["reference", 0])
        self.assertEqual(sampler["negative"], ["reference", 1])
        self.assertEqual(sampler["latent_image"], ["latent", 0])
        self.assertEqual(sampler["model"], ["shift", 0])
        self.assertEqual(g["latent"]["inputs"], {"width": 1216, "height": 832, "batch_size": 2})

    def test_ideogram_conditions_the_caption_after_any_magic_prompt(self):
        for model in (IDEOGRAM, IDEOGRAM_MAGIC):
            g = graph(model)
            self.assertEqual(g["reference"]["inputs"]["positive"], ["prompt_positive", 0])
            self.assertEqual(g["reference"]["inputs"]["images.image0"], ["reference_1", 0])
            self.assertEqual(g["reference"]["inputs"]["images.image1"], ["reference_2", 0])
            self.assertEqual(g["guider"]["inputs"]["conditioning"], ["reference", 0])
            self.assertEqual(g["prompt_positive"]["inputs"]["text"], ["magic", 0] if model.lora else PROMPT)
            self.assertEqual(g["sampler"]["inputs"]["latent_image"], ["latent", 0])
            if model.lora:
                self.assertEqual(g["magic"]["inputs"]["images.image1"], ["reference_1", 0])
                self.assertEqual(g["magic"]["inputs"]["images.image2"], ["reference_2", 0])

    def test_ideogram_reference_support_is_discovered_independently_of_removal(self):
        m = remote_models
        fields = {
            "UNETLoader": {"unet_name": [m.IDEOGRAM46_INT8_FILE]},
            "CLIPLoader": {"clip_name": [m.IDEOGRAM46_INT8_ENCODER], "type": ["ideogram4"]},
            "VAELoader": {"vae_name": [m.IDEOGRAM46_VAE_FILE]},
            "LoraLoader": {"lora_name": [m.IDEOGRAM46_MAGIC_LORA]},
        }
        nodes = {
            name: {name: {"input": {"required": {key: [value] for key, value in fields.get(name, {}).items()}}}}
            for name in (*m.IDEOGRAM46_NODES, *fields)
        }
        client = Mock()
        client.object_info.side_effect = lambda name: nodes.get(name, {})
        for plain_limit, magic_limit in ((0, 0), (4, 0), (4, 4)):
            if plain_limit:
                nodes["ReferenceMultiLatent"] = {"ReferenceMultiLatent": {"input": {}}}
            if magic_limit:
                names = ["image1", "image2", "image3", "image4"]
                slots = ["COMFY_AUTOGROW_V3", {"template": {"names": names}}]
                nodes["Ideogram46MagicPrompt"]["Ideogram46MagicPrompt"]["input"]["optional"] = {"images": slots}
            entries = m._discover_ideogram46(client, "Studio")
            self.assertEqual(len(entries), 2)
            for entry in entries:
                limit = magic_limit if entry.id.endswith("-magic") else plain_limit
                self.assertEqual(entry.capabilities, ("txt2img",))
                self.assertEqual(workflow.generate_reference_limit(entry), limit)
                self.assertEqual(workflow.generate_reference_limit(catalog.model_spec_for(entry)), limit)

    def test_never_silently_drops_unuploaded_or_unsupported_references(self):
        with self.assertRaisesRegex(ValueError, "uploaded"):
            workflow.build_txt2img(request(QWEN), 99, reference_refs=("one.png",))
        for model in (SDXL, MOSS, replace(IDEOGRAM, reference_multi_latent=False)):
            with self.assertRaisesRegex(ValueError, "does not support"):
                graph(model, 1)
        for model, limit in ((QWEN, 15), (FIBO, 15), (H3, 5), (KLEIN, 4), (IDEOGRAM, 4)):
            workflow.validate_generate_references(model, limit)
            with self.assertRaisesRegex(ValueError, f"at most {limit}"):
                workflow.validate_generate_references(model, limit + 1)


class GenerateReferenceTransportTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.client.upload_image.side_effect = lambda name, data: f"openfill/{name}"
        self.backend = ComfyBackend(client=self.client)
        self.backend._run = Mock(return_value=[b"rendered"])

    def test_uploads_only_the_attachments_in_order(self):
        g = self.backend.txt2img(request(LIGHTNING)).info["graph"]
        uploads = self.client.upload_image.call_args_list
        self.assertEqual(len(uploads), 2)
        for i, (call, data) in enumerate(zip(uploads, REFS, strict=True), 1):
            self.assertEqual(call.args[1], workflow.probe_safe_png(data))
            self.assertEqual(g[f"reference_{i}"]["inputs"]["image"], f"openfill/{call.args[0]}")
        self.backend._run.assert_called_once()

    def test_all_rejections_happen_before_the_first_upload(self):
        for req in (
            request(MOSS),
            request(IDEOGRAM, REFS * 3),
            request(KLEIN, (REFS[0], b"bad")),
            replace(request(FIBO), prompt=""),
        ):
            with self.assertRaises(WorkflowRejected):
                self.backend.txt2img(req)
        self.client.upload_image.assert_not_called()
        self.backend._run.assert_not_called()
        with self.assertRaises(WorkflowRejected):
            A1111Backend().txt2img(request(SDXL))

    def test_cancellation_or_failed_upload_never_queues_a_partial_job(self):
        with self.assertRaises(GenerationCancelled):
            self.backend.txt2img(request(QWEN), cancel=Mock(side_effect=(False, True)))
        self.assertEqual(self.client.upload_image.call_count, 1)
        with self.assertRaises(GenerationCancelled):
            self.backend.txt2img(request(FIBO), cancel=Mock(side_effect=(False, False, True)))
        self.client.upload_image.side_effect = ComfyApiError("unreachable")
        with self.assertRaisesRegex(BackendUnavailable, "upload failed"):
            self.backend.txt2img(request(KLEIN))
        self.backend._run.assert_not_called()

    def test_selection_still_masks_the_result_and_only_attachments_enter_the_request(self):
        io = FakeIO(selection=Rect(20, 30, 512, 384))
        app = app_with(io)
        app.text_to_image("doc", PROMPT, "", 0, 0, 1, 33, "klein", "generate", reference_images=REFS)
        self.assertEqual(io.order, ["capture_selection", "engine", "insert_results"])
        self.assertTrue(io.inserted.masked)
        self.assertEqual(app.requests[0].reference_images, REFS)

    def test_stale_or_incompatible_model_is_refused_before_capturing_selection(self):
        app = app_with(FakeIO(selection=Rect(20, 30, 512, 384)))
        app.settings.model_modes = {"klein": ["edit"]}
        with self.assertRaisesRegex(BackendError, "hidden"):
            app.text_to_image("doc", PROMPT, "", 0, 0, 1, 33, "klein", "generate", reference_images=REFS)
        app.settings.model_modes = {"klein": ["generate"]}
        with self.assertRaisesRegex(BackendError, "at most"):
            app.text_to_image("doc", PROMPT, "", 0, 0, 1, 33, "klein", "generate", reference_images=REFS * 3)
        self.assertEqual(app.io.order, [])
        self.assertEqual(app.requests, [])


if __name__ == "__main__":
    unittest.main()
