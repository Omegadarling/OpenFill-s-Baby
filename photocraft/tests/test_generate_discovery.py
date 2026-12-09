# SPDX-License-Identifier: Apache-2.0
"""Which of a server's models Generate is offered with (the "txt2img" capability), read from its nodes alone."""

import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "photocraft"), str(ROOT / "gimp-openfill")]

from openfill_photocraft import generate  # noqa: E402

from openfill import catalog, remote_models  # noqa: E402
from openfill.backend import MOSS_IMAGE_TEMPLATE  # noqa: E402
from openfill.remote_sdxl import VerifiedSDXL, discover_sdxl  # noqa: E402

SAMPLERS = ["euler", "er_sde", "dpmpp_2m"]


def engine(**overrides):
    """object_info of a server that has every family OpenFill knows; ``overrides`` replace a node's answer."""

    def node(name, **fields):
        return {name: {"input": {"required": {key: [value] for key, value in fields.items()}}}}

    info = {
        "UNETLoader": node(
            "UNETLoader",
            unet_name=[
                "FIBO-2.0\\fibo2_edit_turbo_nvfp4.safetensors",
                "FIBO-2.0\\fibo2_dev_nvfp4.safetensors",
                "Qwen\\qwen_image_2.1_bf16.safetensors",
                "qwen_image_2.1_lightning_v2_rl_bf16.safetensors",
                "minimax_h3_image_pruned_int8_convrot.safetensors",
                "MOSS-Image\\moss_image_base_bf16.safetensors",
                "MOSS-Image\\moss_image_sft_bf16.safetensors",
                "FLUX-3-Image-Klein\\flux3-image-klein-nvfp4.safetensors",
                "OpenFill-Removal\\RORem-unet.safetensors",
            ],
        ),
        "CLIPLoader": node(
            "CLIPLoader",
            clip_name=[
                "qwen3vl_4b_bf16.safetensors",
                "qwen3_vl_4b_nvfp4_full.safetensors",
                "qwen3vl_8b_fp8_scaled.safetensors",
                "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors",
                "MOSS-Image\\qwen3.5_9b_bf16.safetensors",
                "FLUX-3-Image-Klein\\qwen3vl_4b_bf16.safetensors",
            ],
            type=["fibo2", "qwen_image", "minimax", "moss_image", "flux3"],
        ),
        "VAELoader": node(
            "VAELoader",
            vae_name=[
                "FIBO-2.0\\flux2-vae.safetensors",
                "qwen_image_2.1_vae_bf16.safetensors",
                "minimax_h3_image_vae_fp16.safetensors",
                "MOSS-Image\\flux2-vae_small.safetensors",
                "FLUX-3-Image-Klein\\flux2-vae.safetensors",
                "OpenFill-Removal\\RORem-sdxl-vae.safetensors",
            ],
        ),
        "LoraLoaderModelOnly": node(
            "LoraLoaderModelOnly",
            lora_name=["MOSS-Image\\moss_anypaint_rank32.safetensors", "MOSS-Image\\kromoss_8-step_dmd2.safetensors"],
        ),
        "DualCLIPLoader": node(
            "DualCLIPLoader",
            clip_name1=["clip_l.safetensors"],
            clip_name2=["OpenFill-Removal\\RORem-clip-g.safetensors"],
            type=["sdxl"],
        ),
        "KSampler": node("KSampler", sampler_name=SAMPLERS),
        "AILab_LamaRemover": {
            "AILab_LamaRemover": {
                "input": {
                    "required": {
                        "images": ["IMAGE"],
                        "masks": ["MASK"],
                        "removal_strength": ["INT"],
                        "edge_smoothness": ["INT"],
                    }
                },
                "output": ["IMAGE"],
            }
        },
        "CheckpointLoaderSimple": node("CheckpointLoaderSimple", ckpt_name=[]),
    }
    for name in (
        "TextEncodeFibo2",
        "TextEncodeQwenImage21",
        "QwenImage21Cache",
        "MiniMaxH3ImageConditioning",
        "EmptyFlux2LatentImage",
        "SkipLayerGuidanceDiTSimple",
        "ReferenceMultiLatent",
        "ModelSamplingFlux",
        "InpaintModelConditioning",
        *remote_models.MOSS_ANYPAINT_NODES,
    ):
        info[name] = node(name)
    info.update(overrides)
    client = Mock()
    client.object_info.side_effect = lambda name: info.get(name, {})
    return client, info, node


def found(client):
    return {entry.id: entry for entry in remote_models.discover(client, "Studio")}


class WhatGenerateIsOfferedWithTests(unittest.TestCase):
    def test_every_family_that_starts_from_text_says_so_and_the_repair_models_do_not(self):
        client, _, _ = engine()
        entries = found(client)
        can = {model for model, entry in entries.items() if generate.CAPABILITY in entry.capabilities}
        self.assertEqual(
            can,
            {
                remote_models.TURBO_ID,
                remote_models.DEV_ID,
                remote_models.TURBO_HERETIC_ID,
                remote_models.DEV_HERETIC_ID,
                remote_models.QWEN21_FULL_ID,
                remote_models.QWEN21_LIGHTNING_ID,
                remote_models.H3_IMAGE_ID,
                remote_models.FLUX3_KLEIN_ID,
                remote_models.MOSS_IMAGE_ID,
            },
        )
        for cannot in (remote_models.MOSS_ANYPAINT_ID, remote_models.LAMA_ID, remote_models.ROREM_ID):
            self.assertIn(cannot, entries)
            self.assertNotIn(generate.CAPABILITY, entries[cannot].capabilities)

    def test_what_each_model_was_offered_for_before_is_unchanged(self):
        client, _, _ = engine()
        entries = found(client)
        without = {
            model: tuple(c for c in entry.capabilities if c != generate.CAPABILITY) for model, entry in entries.items()
        }
        self.assertEqual(without[remote_models.TURBO_ID], ("fill", "edit"))
        self.assertEqual(without[remote_models.DEV_ID], ("fill", "edit", "remove"))
        # Removal was verified with FIBO's original encoder only.
        self.assertEqual(without[remote_models.DEV_HERETIC_ID], ("fill", "edit"))
        self.assertEqual(without[remote_models.TURBO_HERETIC_ID], ("fill", "edit"))
        self.assertEqual(without[remote_models.QWEN21_FULL_ID], ("fill", "edit"))
        self.assertEqual(without[remote_models.QWEN21_LIGHTNING_ID], ("fill", "edit", "remove"))
        self.assertEqual(without[remote_models.H3_IMAGE_ID], ("fill", "edit", "remove"))
        self.assertEqual(without[remote_models.FLUX3_KLEIN_ID], ("fill", "edit", "remove"))
        self.assertEqual(without[remote_models.MOSS_ANYPAINT_ID], ("fill", "edit", "remove"))

    def test_the_first_edit_model_is_still_the_first_listed_one(self):
        client, _, _ = engine()
        entries = remote_models.discover(client, "Studio")
        self.assertEqual(next(entry.id for entry in entries if "fill" in entry.capabilities), remote_models.TURBO_ID)

    def test_generates_first_pick_is_the_quick_model_that_draws_well(self):
        client, _, _ = engine()
        ids = [
            entry.id for entry in remote_models.discover(client, "Studio") if generate.CAPABILITY in entry.capabilities
        ]
        self.assertEqual(generate.default_model(ids), remote_models.FLUX3_KLEIN_ID)
        self.assertEqual(generate.default_model(ids, saved=remote_models.DEV_ID), remote_models.DEV_ID)
        self.assertEqual(generate.default_model(ids, saved="gone"), remote_models.FLUX3_KLEIN_ID)
        ids.remove(remote_models.FLUX3_KLEIN_ID)
        self.assertEqual(generate.default_model(ids), remote_models.QWEN21_LIGHTNING_ID)
        self.assertEqual(generate.default_model(["remote-sdxl-a", "remote-sdxl-b"]), "remote-sdxl-a")
        self.assertEqual(generate.default_model([]), "")


class MossImageTests(unittest.TestCase):
    def discover(self, **overrides):
        client, _, _ = engine(**overrides)
        return remote_models._discover_moss_image(client, "Studio")

    def test_the_fine_tuned_model_is_offered_for_generate_only(self):
        (entry,) = self.discover()
        self.assertEqual(entry.id, remote_models.MOSS_IMAGE_ID)
        self.assertEqual(entry.name, "MOSS Image SFT · Studio")
        self.assertEqual(entry.capabilities, ("txt2img",))
        self.assertEqual((entry.arch, entry.template), ("moss_image", MOSS_IMAGE_TEMPLATE))
        spec = catalog.model_spec_for(entry)
        self.assertEqual(
            (spec.unet, spec.clip1, spec.vae),
            (
                "MOSS-Image\\moss_image_sft_bf16.safetensors",
                "MOSS-Image\\qwen3.5_9b_bf16.safetensors",
                "MOSS-Image\\flux2-vae_small.safetensors",
            ),
        )
        self.assertEqual((spec.lora, spec.lora2), ("", ""))  # no AnyPaint adapter, no distillation

    def test_base_stands_in_when_the_fine_tuned_model_is_absent(self):
        _, info, node = engine()
        unets = [
            name for name in info["UNETLoader"]["UNETLoader"]["input"]["required"]["unet_name"][0] if "sft" not in name
        ]
        (entry,) = self.discover(UNETLoader=node("UNETLoader", unet_name=unets))
        self.assertEqual(entry.name, "MOSS Image Base · Studio")
        self.assertEqual(catalog.model_spec_for(entry).unet, "MOSS-Image\\moss_image_base_bf16.safetensors")

    def test_it_needs_its_nodes_its_sampler_and_all_three_files(self):
        _, info, node = engine()
        self.assertEqual(self.discover(EmptyFlux2LatentImage={}), [])
        self.assertEqual(self.discover(SkipLayerGuidanceDiTSimple={}), [])
        self.assertEqual(self.discover(KSampler=node("KSampler", sampler_name=["euler"])), [])
        self.assertEqual(self.discover(UNETLoader=node("UNETLoader", unet_name=["other.safetensors"])), [])
        self.assertEqual(self.discover(VAELoader=node("VAELoader", vae_name=["flux2-vae.safetensors"])), [])
        clips = info["CLIPLoader"]["CLIPLoader"]["input"]["required"]
        self.assertEqual(
            self.discover(CLIPLoader=node("CLIPLoader", clip_name=clips["clip_name"][0], type=["flux3"])), []
        )
        self.assertEqual(
            self.discover(CLIPLoader=node("CLIPLoader", clip_name=["other.safetensors"], type=["moss_image"])), []
        )

    def test_it_does_not_need_the_anypaint_adapter_and_anypaint_does_not_need_it(self):
        _, _, node = engine()
        (entry,) = self.discover(LoraLoaderModelOnly=node("LoraLoaderModelOnly", lora_name=[]), MOSSAnyPaintEncode={})
        self.assertEqual(entry.id, remote_models.MOSS_IMAGE_ID)
        client, _, _ = engine(SkipLayerGuidanceDiTSimple={})
        entries = found(client)
        self.assertIn(remote_models.MOSS_ANYPAINT_ID, entries)
        self.assertNotIn(remote_models.MOSS_IMAGE_ID, entries)


class SdxlCheckpointTests(unittest.TestCase):
    def test_an_ordinary_checkpoint_generates_and_an_inpainting_one_only_repaints(self):
        # The verified list is kept by server: the one every installation knows is the local ComfyUI.
        regular = VerifiedSDXL("local", "SDXL V1/regular.safetensors", "remote-sdxl-regular", "Regular (SDXL)", 4)
        native = VerifiedSDXL("local", "SDXL V1/native.safetensors", "remote-sdxl-native", "Native (SDXL)", 9)
        _, _, node = engine()
        client, _, _ = engine(
            CheckpointLoaderSimple=node("CheckpointLoaderSimple", ckpt_name=[regular.checkpoint, native.checkpoint]),
            VAEEncode=node("VAEEncode"),
            SetLatentNoiseMask=node("SetLatentNoiseMask"),
        )
        with patch("openfill.remote_sdxl.VERIFIED_SDXL", (regular, native)):
            entries = {entry.id: entry for entry in discover_sdxl(client, "Local ComfyUI")}
        self.assertEqual(entries["remote-sdxl-regular"].capabilities, ("fill", "edit", "txt2img"))
        self.assertEqual(entries["remote-sdxl-native"].capabilities, ("fill", "edit"))


class ModelRowTests(unittest.TestCase):
    def test_generate_lists_only_rows_that_are_ready_shown_and_start_from_text(self):
        def row(model, capabilities=("fill", "txt2img"), **more):
            return {
                "id": model,
                "name": model.upper(),
                "capabilities": list(capabilities),
                "installed": True,
                "runnable": True,
                "missing_models": [],
                "missing_nodes": [],
                "visible": True,
                **more,
            }

        rows = [
            row("a"),
            row("edit-only", ("fill", "edit")),
            row("hidden", visible=False),
            row("not-installed", installed=False),
            row("helper", runnable=False),
            row("needs-nodes", missing_nodes=["pack"]),
            row("needs-model", missing_models=["x"]),
            row("b"),
        ]
        self.assertEqual(generate.models(rows), [("a", "A"), ("b", "B")])


if __name__ == "__main__":
    unittest.main()
