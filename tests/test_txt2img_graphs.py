# SPDX-License-Identifier: Apache-2.0
"""Text to image on a server's own models: each family's graph, its size rule and what is refused (no GPU required)."""

import unittest
from dataclasses import replace

from openfill import workflow
from openfill.backend import (
    FLUX3_KLEIN_EDIT_TEMPLATE,
    H3_IMAGE_EDIT_TEMPLATE,
    IDEOGRAM46_TEMPLATE,
    MOSS_ANYPAINT_TEMPLATE,
    MOSS_IMAGE_TEMPLATE,
    QWEN21_EDIT_TEMPLATE,
    QWEN21_FULL_FILE,
    QWEN21_LIGHTNING_FILE,
    ModelSpec,
    Sampling,
    Txt2ImgRequest,
)
from openfill.workflow import build_txt2img, total_steps, txt2img_size

PROMPT = "A red fox on a mossy log"
# Nodes that bring a picture into a graph. Generate sends none.
PICTURE_NODES = {
    "LoadImage",
    "VAEEncode",
    "ImageCompositeMasked",
    "ReferenceMultiLatent",
    "SetLatentNoiseMask",
    "MOSSAnyPaintPrepare",
    "MOSSAnyPaintEncode",
    "InpaintModelConditioning",
}


def spec(template, arch, unet="model.safetensors", **more):
    return ModelSpec(
        arch=arch, template=template, unet=unet, clip1="encoder.safetensors", vae="vae.safetensors", **more
    )


FIBO = spec("fibo2_edit", "fibo2", "FIBO-2.0\\fibo2_dev_nvfp4.safetensors")
QWEN = spec(QWEN21_EDIT_TEMPLATE, "qwen_image", "Qwen\\" + QWEN21_FULL_FILE)
LIGHTNING = spec(QWEN21_EDIT_TEMPLATE, "qwen_image", QWEN21_LIGHTNING_FILE)
H3 = spec(H3_IMAGE_EDIT_TEMPLATE, "h3_image")
KLEIN = spec(FLUX3_KLEIN_EDIT_TEMPLATE, "flux3_klein", "FLUX-3-Image-Klein\\flux3-image-klein-nvfp4.safetensors")
MOSS = spec(MOSS_IMAGE_TEMPLATE, "moss_image", "MOSS-Image\\moss_image_sft_bf16.safetensors")
SDXL = ModelSpec(arch="sdxl", template="sdxl_edit", checkpoint="SDXL V1\\base.safetensors")
IDEOGRAM = spec(IDEOGRAM46_TEMPLATE, "ideogram46", "ideogram_4.6_int8_convrot.safetensors")
MAGIC_LORA = "Ideogram\\qwen3vl_8b_ideogram_4.6_magic_prompt_lora_bf16.safetensors"
IDEOGRAM_MAGIC = replace(IDEOGRAM, lora=MAGIC_LORA)
SERVER_MODELS = {
    "fibo": FIBO,
    "qwen": QWEN,
    "lightning": LIGHTNING,
    "h3": H3,
    "klein": KLEIN,
    "moss": MOSS,
    "sdxl": SDXL,
    "ideogram": IDEOGRAM,
    "ideogram-magic": IDEOGRAM_MAGIC,
}


def graph(model, width=1024, height=1024, prompt=PROMPT, negative="", seed=42, **sampling):
    request = Txt2ImgRequest(width, height, prompt, negative, model, Sampling(**sampling))
    return build_txt2img(request, seed, filename_prefix="openfill/test")


def kinds(g):
    return [node["class_type"] for node in g.values()]


class EveryServerModelTests(unittest.TestCase):
    def test_no_graph_brings_a_picture_and_each_saves_at_the_output_node(self):
        for name, model in SERVER_MODELS.items():
            with self.subTest(model=name):
                g = graph(model, batch=2)
                self.assertFalse(PICTURE_NODES & set(kinds(g)))
                self.assertEqual(g[workflow.OUTPUT_NODE]["class_type"], "SaveImage")
                self.assertEqual(g[workflow.OUTPUT_NODE]["inputs"]["filename_prefix"], "openfill/test")
                self.assertEqual(g[workflow.OUTPUT_NODE]["inputs"]["images"], ["decode", 0])

    def test_the_server_spelling_of_each_file_reaches_its_loader(self):
        for name, model in SERVER_MODELS.items():
            if model.checkpoint:
                continue
            with self.subTest(model=name):
                g = graph(model)
                self.assertEqual(g["unet"]["inputs"], {"unet_name": model.unet, "weight_dtype": "default"})
                self.assertEqual(g["clip"]["inputs"]["clip_name"], "encoder.safetensors")
                self.assertEqual(g["vae"]["inputs"], {"vae_name": "vae.safetensors"})

    def test_a_blank_prompt_or_a_missing_file_is_refused_before_anything_runs(self):
        for name, model in SERVER_MODELS.items():
            if model.checkpoint:
                continue
            with self.subTest(model=name):
                with self.assertRaisesRegex(ValueError, "Describe the picture"):
                    graph(model, prompt="   ")
                for missing in ("unet", "clip1", "vae"):
                    with self.assertRaises(ValueError):
                        graph(replace(model, **{missing: ""}))
                with self.assertRaisesRegex(ValueError, "safetensors"):
                    graph(replace(model, unet="model.gguf"))

    def test_models_that_only_repaint_are_refused(self):
        for template in (
            "qwen_edit",
            "inpaint_model",
            "lama_rmbg",
            "sdxl_eraser",
            "flux_eraser",
            MOSS_ANYPAINT_TEMPLATE,
            "sdxl_inpaint_edit",
        ):
            with self.subTest(template=template), self.assertRaisesRegex(ValueError, "text to image"):
                graph(ModelSpec(template=template, checkpoint="x.safetensors", unet="u.safetensors"))
        with self.assertRaisesRegex(ValueError, "inpainting model"):
            graph(ModelSpec(arch="flux", unet="flux1-fill.safetensors"))

    def test_every_server_template_with_a_graph_waits_its_turn_in_a_shared_queue(self):
        for model in SERVER_MODELS.values():
            self.assertIn(model.effective_template, workflow.SERVER_TEMPLATES)


class FiboTests(unittest.TestCase):
    def test_the_encoder_gets_no_picture_and_supplies_the_empty_latent(self):
        g = graph(FIBO, 1152, 864, negative="blurry", steps=30, cfg=5.0, batch=3)
        self.assertEqual(g["clip"]["inputs"]["type"], "fibo2")
        self.assertEqual(g["encode"]["class_type"], "TextEncodeFibo2")
        self.assertEqual(
            g["encode"]["inputs"],
            {
                "clip": ["clip", 0],
                "prompt": PROMPT,
                "negative_prompt": "blurry",
                "width": 1152,
                "height": 864,
                "batch_size": 3,
            },
        )
        sampler = g["sampler"]["inputs"]
        self.assertEqual(
            (sampler["positive"], sampler["negative"], sampler["latent_image"]),
            (["encode", 0], ["encode", 1], ["encode", 2]),
        )
        self.assertEqual(
            (
                sampler["steps"],
                sampler["cfg"],
                sampler["sampler_name"],
                sampler["scheduler"],
                sampler["denoise"],
                sampler["seed"],
            ),
            (30, 5.0, "euler", "simple", 1.0, 42),
        )
        self.assertEqual(total_steps(g), 30)


class QwenTests(unittest.TestCase):
    def test_the_full_model_samples_an_empty_latent_through_the_cache(self):
        g = graph(QWEN, 1536, 1152, steps=25, batch=2)
        self.assertEqual(
            g["clip"]["inputs"], {"clip_name": "encoder.safetensors", "type": "qwen_image", "device": "default"}
        )
        self.assertEqual(
            g["encode"]["inputs"],
            {"clip": ["clip", 0], "prompt": PROMPT, "negative_prompt": "", "resolution": workflow.QWEN21_RESOLUTION},
        )
        self.assertEqual(
            g["latent"], {"class_type": "EmptyLatentImage", "inputs": {"width": 1536, "height": 1152, "batch_size": 2}}
        )
        sampler = g["sampler"]
        self.assertEqual(sampler["class_type"], "KSampler")
        self.assertEqual(sampler["inputs"]["model"], ["cache", 0])
        self.assertEqual(sampler["inputs"]["latent_image"], ["latent", 0])
        self.assertEqual((sampler["inputs"]["steps"], sampler["inputs"]["cfg"]), (25, 1.0))
        self.assertEqual(total_steps(g), 25)

    def test_lightning_keeps_its_publishers_four_sigmas(self):
        g = graph(LIGHTNING, steps=4)
        self.assertEqual(g["sampler"]["class_type"], "SamplerCustomAdvanced")
        self.assertEqual(g["sigmas"]["inputs"]["sigmas"], workflow.QWEN21_LIGHTNING_SIGMAS)
        self.assertEqual(g["guider"]["inputs"], {"model": ["cache", 0], "conditioning": ["encode", 0]})
        self.assertEqual(g["noise"]["inputs"]["noise_seed"], 42)
        self.assertEqual(g["sampler"]["inputs"]["latent_image"], ["latent", 0])
        self.assertEqual(total_steps(g), 4)


class H3Tests(unittest.TestCase):
    def test_one_sampler_per_variation_on_the_nodes_own_latent(self):
        g = graph(H3, 2368, 1760, batch=3)
        self.assertEqual(g["clip"]["inputs"]["type"], "minimax")
        self.assertEqual(
            g["encode"]["inputs"],
            {"clip": ["clip", 0], "vae": ["vae", 0], "prompt": PROMPT, "width": 2368, "height": 1760},
        )
        self.assertEqual(
            g["negative"], {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["encode", 0]}}
        )
        samplers = [node for node in g.values() if node["class_type"] == "KSampler"]
        self.assertEqual([node["inputs"]["seed"] for node in samplers], [42, 43, 44])
        for node in samplers:
            self.assertEqual(node["inputs"]["latent_image"], ["encode", 1])
            self.assertEqual((node["inputs"]["steps"], node["inputs"]["cfg"]), (6, 1.0))
        self.assertEqual(kinds(g).count("LatentBatch"), 2)
        self.assertEqual(g["decode"]["inputs"]["samples"], ["latents_3", 0])
        self.assertEqual(total_steps(g), 18)


class KleinTests(unittest.TestCase):
    def test_plain_text_on_an_empty_flux2_latent_without_the_edit_graphs_nodes(self):
        g = graph(KLEIN, 1248, 832, negative="", steps=16, cfg=1.0, batch=2)
        self.assertEqual(g["clip"]["inputs"]["type"], "flux3")
        self.assertEqual(g["prompt_positive"]["inputs"], {"clip": ["clip", 0], "text": PROMPT})
        self.assertEqual(
            g["latent"],
            {"class_type": "EmptyFlux2LatentImage", "inputs": {"width": 1248, "height": 832, "batch_size": 2}},
        )
        self.assertNotIn("ModelSamplingFlux", kinds(g))
        sampler = g["sampler"]["inputs"]
        self.assertEqual(sampler["model"], ["unet", 0])
        self.assertEqual((sampler["positive"], sampler["negative"]), (["prompt_positive", 0], ["prompt_negative", 0]))
        self.assertEqual(
            (sampler["steps"], sampler["cfg"], sampler["sampler_name"], sampler["scheduler"]),
            (16, 1.0, "euler", "simple"),
        )


class MossTests(unittest.TestCase):
    def test_moss_image_runs_alone_with_its_own_recipe(self):
        g = graph(
            MOSS,
            steps=workflow.MOSS_IMAGE_STEPS,
            cfg=workflow.MOSS_IMAGE_CFG,
            sampler=workflow.MOSS_IMAGE_SAMPLER,
            scheduler="simple",
        )
        self.assertEqual(g["clip"]["inputs"]["type"], "moss_image")
        self.assertNotIn("LoraLoaderModelOnly", kinds(g))
        self.assertEqual(
            g["skip_layer"]["inputs"],
            {
                "model": ["unet", 0],
                "double_layers": "",
                "single_layers": "22",
                "start_percent": 0.0,
                "end_percent": 0.5,
            },
        )
        self.assertEqual(g["prompt_negative"]["inputs"]["text"], workflow.MOSS_IMAGE_NEGATIVE)
        self.assertEqual(g["latent"]["class_type"], "EmptyFlux2LatentImage")
        sampler = g["sampler"]["inputs"]
        self.assertEqual(sampler["model"], ["skip_layer", 0])
        self.assertEqual(
            (sampler["steps"], sampler["cfg"], sampler["sampler_name"], sampler["scheduler"]),
            (25, 2.5, "er_sde", "simple"),
        )

    def test_the_artists_own_negative_prompt_replaces_the_default(self):
        self.assertEqual(graph(MOSS, negative="text")["prompt_negative"]["inputs"]["text"], "text")


# What the app asks of Ideogram 4.6 (App.sampling).
IDEOGRAM_RECIPE = {"steps": 12, "cfg": 1.0, "sampler": "euler", "scheduler": "simple"}


class IdeogramTests(unittest.TestCase):
    def test_the_prompt_as_written_is_sampled_without_guidance_on_the_models_own_schedule(self):
        g = graph(IDEOGRAM, 1216, 832, batch=2, **IDEOGRAM_RECIPE)
        self.assertEqual(
            g["clip"]["inputs"], {"clip_name": "encoder.safetensors", "type": "ideogram4", "device": "default"}
        )
        self.assertFalse({"LoraLoader", "Ideogram46MagicPrompt", "KSampler", "ConditioningZeroOut"} & set(kinds(g)))
        self.assertEqual(g["prompt_positive"]["inputs"], {"clip": ["clip", 0], "text": PROMPT})
        self.assertEqual(kinds(g).count("CLIPTextEncode"), 1)  # no negative prompt: there is no guidance to use it
        self.assertEqual(
            g["latent"],
            {"class_type": "EmptyFlux2LatentImage", "inputs": {"width": 1216, "height": 832, "batch_size": 2}},
        )
        self.assertEqual(
            g["sigmas"],
            {
                "class_type": "Ideogram4Scheduler",
                "inputs": {"steps": 12, "width": 1216, "height": 832, "mu": 1.25, "std": 2.25, "alpha": 0.25},
            },
        )
        self.assertEqual(g["sampler_select"]["inputs"], {"sampler_name": "euler"})
        self.assertEqual(g["noise"]["inputs"], {"noise_seed": 42})
        self.assertEqual(
            g["guider"],
            {"class_type": "BasicGuider", "inputs": {"model": ["unet", 0], "conditioning": ["prompt_positive", 0]}},
        )
        self.assertEqual(
            g["sampler"],
            {
                "class_type": "SamplerCustomAdvanced",
                "inputs": {
                    "noise": ["noise", 0],
                    "guider": ["guider", 0],
                    "sampler": ["sampler_select", 0],
                    "sigmas": ["sigmas", 0],
                    "latent_image": ["latent", 0],
                },
            },
        )
        self.assertEqual(g["decode"]["inputs"], {"samples": ["sampler", 0], "vae": ["vae", 0]})
        self.assertEqual(total_steps(g), 12)  # what the progress bar counts

    def test_the_magic_prompt_rewrites_with_the_lora_and_the_caption_is_encoded_without_it(self):
        g = graph(IDEOGRAM_MAGIC, 1024, 1024, **IDEOGRAM_RECIPE)
        self.assertEqual(
            g["magic_lora"],
            {
                "class_type": "LoraLoader",
                "inputs": {
                    "model": ["unet", 0],
                    "clip": ["clip", 0],
                    "lora_name": MAGIC_LORA,
                    "strength_model": 0.0,
                    "strength_clip": 1.0,
                },
            },
        )
        self.assertEqual(
            g["magic"],
            {
                "class_type": "Ideogram46MagicPrompt",
                "inputs": {
                    "clip": ["magic_lora", 1],
                    "prompt": PROMPT,
                    "width": 1024,
                    "height": 1024,
                    "seed": 42,
                    "max_length": 8192,
                    "temperature": 0.7,
                    "top_k": 20,
                    "top_p": 0.8,
                },
            },
        )
        self.assertEqual(g["prompt_positive"]["inputs"], {"clip": ["clip", 0], "text": ["magic", 0]})
        self.assertEqual(g["guider"]["inputs"]["model"], ["unet", 0])  # the LoRA never touches the picture model
        plain = graph(IDEOGRAM, 1024, 1024, **IDEOGRAM_RECIPE)
        self.assertEqual(
            {name: node for name, node in g.items() if name not in ("magic_lora", "magic", "prompt_positive")},
            {name: node for name, node in plain.items() if name != "prompt_positive"},
        )
        self.assertEqual(total_steps(g), 12)

    def test_a_negative_prompt_changes_nothing(self):
        self.assertEqual(graph(IDEOGRAM, negative="blurry", **IDEOGRAM_RECIPE), graph(IDEOGRAM, **IDEOGRAM_RECIPE))

    def test_the_app_runs_it_with_the_published_recipe_whatever_the_settings_say(self):
        from types import SimpleNamespace

        from openfill.app import App

        app = SimpleNamespace(
            settings=SimpleNamespace(steps=20, cfg=7.0, sampler="dpmpp_2m", scheduler="karras", denoise=0.6)
        )
        for model in (IDEOGRAM, IDEOGRAM_MAGIC):
            sampling = App.sampling(app, model, 3, 42, 1.0)
            self.assertEqual(
                (sampling.steps, sampling.cfg, sampling.sampler, sampling.denoise, sampling.batch),
                (workflow.IDEOGRAM46_STEPS, 1.0, "euler", 1.0, 3),
            )
        self.assertEqual(workflow.IDEOGRAM46_STEPS, 12)

    def test_a_cold_start_gets_the_long_timeout_of_the_large_models(self):
        from openfill.backends.comfy import SLOW_ARCHS

        self.assertIn(IDEOGRAM.arch, SLOW_ARCHS)


class SdxlTests(unittest.TestCase):
    def test_an_ordinary_server_checkpoint_uses_the_checkpoint_graph(self):
        g = graph(SDXL, 1280, 832, steps=25, cfg=6.0, sampler="dpmpp_2m", scheduler="karras", batch=2)
        self.assertEqual(g["ckpt"]["inputs"], {"ckpt_name": "SDXL V1\\base.safetensors"})
        self.assertEqual(g["latent"]["inputs"], {"width": 1280, "height": 832, "batch_size": 2})
        self.assertEqual(g["sampler"]["inputs"]["denoise"], 1.0)


class SizeTests(unittest.TestCase):
    def test_each_family_keeps_the_boxs_shape_at_its_own_area_and_step(self):
        steps = {
            "fibo": 16,
            "qwen": 32,
            "lightning": 32,
            "h3": 32,
            "klein": 16,
            "moss": 16,
            "sdxl": 64,
            "ideogram": 32,
            "ideogram-magic": 32,
        }
        for name, model in SERVER_MODELS.items():
            for box in ((1024, 1024), (4000, 3000), (300, 200), (900, 1600), (64, 64)):
                with self.subTest(model=name, box=box):
                    width, height = txt2img_size(model, *box)
                    self.assertEqual((width % steps[name], height % steps[name]), (0, 0))
                    self.assertAlmostEqual(width / height, box[0] / box[1], delta=0.12 * box[0] / box[1])

    def test_the_area_each_family_is_run_at(self):
        def megapixels(size):
            return size[0] * size[1] / 1e6

        self.assertEqual(txt2img_size(FIBO, 1024, 1024), (1024, 1024))
        self.assertAlmostEqual(megapixels(txt2img_size(FIBO, 6000, 4000)), 1.05, delta=0.1)
        self.assertEqual(txt2img_size(QWEN, 640, 640), (1024, 1024))  # never below the template's size
        self.assertEqual(txt2img_size(QWEN, 5000, 5000), (1344, 1344))  # nor above the native square (to 32 px)
        self.assertEqual(txt2img_size(H3, 500, 500), (2048, 2048))  # tuned for 2048 x 2048 of area
        self.assertEqual(txt2img_size(KLEIN, 500, 500), (1024, 1024))
        self.assertEqual(txt2img_size(KLEIN, 1536, 1536), (1536, 1536))  # the box itself between 1 and 4 MP
        self.assertEqual(txt2img_size(KLEIN, 6000, 6000), (2048, 2048))
        self.assertEqual(txt2img_size(MOSS, 3000, 3000), (1024, 1024))
        self.assertEqual(txt2img_size(IDEOGRAM, 500, 500), (1024, 1024))
        self.assertEqual(txt2img_size(IDEOGRAM, 1536, 1536), (1536, 1536))  # the box itself between 1 and 4 MP
        self.assertEqual(txt2img_size(IDEOGRAM, 6000, 6000), (2048, 2048))
        self.assertEqual(txt2img_size(IDEOGRAM_MAGIC, 4000, 3000), (2368, 1760))  # a 4:3 canvas, at 4 megapixels
        off_step = txt2img_size(IDEOGRAM, 1040, 1008)  # multiples of 16: its step is 32
        self.assertEqual((off_step[0] % 32, off_step[1] % 32), (0, 0))
        self.assertEqual(txt2img_size(SDXL, 3000, 2000), (1280, 832))

    def test_a_box_the_model_can_draw_is_drawn_as_it_is(self):
        # The panels' sizes for a new image: nothing is resampled afterwards, except for H3, which draws larger.
        for box in ((1024, 1024), (1216, 832), (832, 1216)):
            for name, model in SERVER_MODELS.items():
                with self.subTest(model=name, box=box):
                    size = txt2img_size(model, *box)
                    if name == "h3":
                        self.assertGreater(size[0] * size[1], 3.9e6)
                        self.assertAlmostEqual(size[0] / size[1], box[0] / box[1], delta=0.02)
                    else:
                        self.assertEqual(size, box)
        self.assertEqual(txt2img_size(KLEIN, 1536, 1024), (1536, 1024))  # between 1 and 4 megapixels
        self.assertEqual(txt2img_size(KLEIN, 2048, 2048), (2048, 2048))
        self.assertEqual(txt2img_size(H3, 2048, 2048), (2048, 2048))

    def test_a_box_that_is_off_the_models_step_area_or_shape_is_fitted(self):
        self.assertEqual(txt2img_size(KLEIN, 1217, 832), (1232, 848))  # not a multiple of 16
        self.assertEqual(txt2img_size(MOSS, 1536, 1024), (1248, 832))  # more than a tenth over MOSS's megapixel
        self.assertEqual(txt2img_size(QWEN, 960, 928), (1056, 992))  # more than a tenth under Qwen's megapixel
        self.assertEqual(txt2img_size(SDXL, 1216, 848), (1216, 832))  # 848 is off SDXL's step of 64: the nearest size
        wide = txt2img_size(KLEIN, 2048, 256)  # 8:1, though both sides are multiples of 16
        self.assertAlmostEqual(wide[0] / wide[1], 4.0, delta=0.1)

    def test_a_very_thin_box_is_generated_at_four_to_one(self):
        for name, model in SERVER_MODELS.items():
            with self.subTest(model=name):
                wide = txt2img_size(model, 4000, 100)
                tall = txt2img_size(model, 100, 4000)
                self.assertAlmostEqual(wide[0] / wide[1], 4.0, delta=0.5)
                self.assertAlmostEqual(tall[1] / tall[0], 4.0, delta=0.5)

    def test_the_catalogs_checkpoints_have_no_rule_here_and_bad_sizes_are_refused(self):
        self.assertIsNone(txt2img_size(ModelSpec(arch="sd15", checkpoint="v1-5.safetensors"), 512, 512))
        self.assertIsNone(txt2img_size(ModelSpec(arch="sdxl", checkpoint="xl.safetensors"), 1024, 1024))
        with self.assertRaises(ValueError):
            txt2img_size(KLEIN, 0, 512)


if __name__ == "__main__":
    unittest.main()
