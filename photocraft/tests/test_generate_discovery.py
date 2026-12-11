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
from openfill.backend import IDEOGRAM46_TEMPLATE, MOSS_IMAGE_TEMPLATE  # noqa: E402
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
                "ideogram_4.6_int8_convrot.safetensors",
                "Ideogram\\ideogram_4.6_bf16.safetensors",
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
                "qwen3vl_8b_int8_convrot.safetensors",
                "Qwen-Image-2.1\\qwen3vl_8b_bf16.safetensors",
            ],
            type=["fibo2", "qwen_image", "minimax", "moss_image", "flux3", "ideogram4"],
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
                "flux2-vae.safetensors",
            ],
        ),
        "LoraLoaderModelOnly": node(
            "LoraLoaderModelOnly",
            lora_name=["MOSS-Image\\moss_anypaint_rank32.safetensors", "MOSS-Image\\kromoss_8-step_dmd2.safetensors"],
        ),
        "LoraLoader": node(
            "LoraLoader", lora_name=["other.safetensors", "Ideogram\\" + remote_models.IDEOGRAM46_MAGIC_LORA]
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
        *remote_models.IDEOGRAM46_NODES,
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
                remote_models.IDEOGRAM46_INT8_ID,
                remote_models.IDEOGRAM46_BF16_ID,
                remote_models.IDEOGRAM46_INT8_MAGIC_ID,
                remote_models.IDEOGRAM46_BF16_MAGIC_ID,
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


INT8, BF16 = remote_models.IDEOGRAM46_INT8_ID, remote_models.IDEOGRAM46_BF16_ID
INT8_MAGIC, BF16_MAGIC = remote_models.IDEOGRAM46_INT8_MAGIC_ID, remote_models.IDEOGRAM46_BF16_MAGIC_ID


class IdeogramTests(unittest.TestCase):
    def discover(self, **overrides):
        client, _, _ = engine(**overrides)
        return {entry.id: entry for entry in remote_models._discover_ideogram46(client, "Studio")}

    def clips(self, *names):
        _, _, node = engine()
        return node("CLIPLoader", clip_name=list(names), type=["ideogram4"])

    def test_each_model_file_is_an_entry_of_its_own_for_generate_only(self):
        entries = self.discover()
        self.assertEqual(list(entries), [INT8, BF16, INT8_MAGIC, BF16_MAGIC])  # the smaller one first
        self.assertEqual(entries[INT8].name, "Ideogram 4.6 Dev INT8 · Studio")
        self.assertEqual(entries[BF16].name, "Ideogram 4.6 Dev BF16 · Studio")
        for entry in entries.values():
            self.assertEqual(entry.capabilities, ("txt2img",))
            self.assertEqual(
                (entry.arch, entry.template, entry.family), ("ideogram46", IDEOGRAM46_TEMPLATE, "ideogram46")
            )
            self.assertEqual(catalog.model_spec_for(entry).vae, "flux2-vae.safetensors")
        small, full = catalog.model_spec_for(entries[INT8]), catalog.model_spec_for(entries[BF16])
        # Each with the text encoder of its own precision, in the server's own spelling.
        self.assertEqual(
            (small.unet, small.clip1), ("ideogram_4.6_int8_convrot.safetensors", "qwen3vl_8b_int8_convrot.safetensors")
        )
        self.assertEqual(
            (full.unet, full.clip1),
            ("Ideogram\\ideogram_4.6_bf16.safetensors", "Qwen-Image-2.1\\qwen3vl_8b_bf16.safetensors"),
        )
        self.assertEqual((small.lora, full.lora), ("", ""))
        self.assertLess(entries[INT8].min_vram_gb, entries[BF16].min_vram_gb)

    def test_the_magic_prompt_is_the_same_model_with_its_lora(self):
        entries = self.discover()
        self.assertEqual(entries[INT8_MAGIC].name, "Ideogram 4.6 Dev INT8 · Magic prompt · Studio")
        self.assertEqual(entries[BF16_MAGIC].name, "Ideogram 4.6 Dev BF16 · Magic prompt · Studio")
        for plain, magic in ((INT8, INT8_MAGIC), (BF16, BF16_MAGIC)):
            one, other = catalog.model_spec_for(entries[plain]), catalog.model_spec_for(entries[magic])
            self.assertEqual(other.lora, "Ideogram\\" + remote_models.IDEOGRAM46_MAGIC_LORA)
            self.assertEqual((other.unet, other.clip1, other.vae), (one.unet, one.clip1, one.vae))
        _, _, node = engine()
        without = self.discover(LoraLoader=node("LoraLoader", lora_name=["other.safetensors"]))
        self.assertEqual(list(without), [INT8, BF16])
        self.assertEqual(list(self.discover(LoraLoader={})), [INT8, BF16])

    def test_a_host_offers_the_versions_it_has_and_one_encoder_serves_both(self):
        _, _, node = engine()
        only_small = self.discover(UNETLoader=node("UNETLoader", unet_name=["ideogram_4.6_int8_convrot.safetensors"]))
        self.assertEqual(list(only_small), [INT8, INT8_MAGIC])
        only_full = self.discover(UNETLoader=node("UNETLoader", unet_name=["ideogram_4.6_bf16.safetensors"]))
        self.assertEqual(list(only_full), [BF16, BF16_MAGIC])
        # A host with the full-precision encoder alone, which then runs the smaller model too.
        entries = self.discover(
            CLIPLoader=self.clips("qwen3vl_8b_bf16.safetensors", "qwen3vl_8b_fp8_scaled.safetensors")
        )
        self.assertEqual(
            {catalog.model_spec_for(entry).clip1 for entry in entries.values()}, {"qwen3vl_8b_bf16.safetensors"}
        )
        entries = self.discover(CLIPLoader=self.clips("qwen3vl_8b_int8_convrot.safetensors"))
        self.assertEqual(catalog.model_spec_for(entries[BF16]).clip1, "qwen3vl_8b_int8_convrot.safetensors")

    def test_a_comfyui_that_only_knows_ideogram_4_offers_nothing(self):
        # Before 0.48.0 the scheduler and the CLIP type are there, and a 4.6 file would load with the wrong latents.
        self.assertEqual(self.discover(Ideogram46MagicPrompt={}), {})

    def test_it_needs_every_node_its_clip_type_an_encoder_and_the_vae(self):
        _, info, node = engine()
        for name in remote_models.IDEOGRAM46_NODES:
            with self.subTest(node=name):
                self.assertEqual(self.discover(**{name: {}}), {})
        clips = info["CLIPLoader"]["CLIPLoader"]["input"]["required"]["clip_name"][0]
        self.assertEqual(
            self.discover(CLIPLoader=node("CLIPLoader", clip_name=clips, type=["flux3", "qwen_image"])), {}
        )
        # Qwen Image 2.1's encoder is the same model in another packing; only the two published for Ideogram are used.
        self.assertEqual(self.discover(CLIPLoader=self.clips("qwen3vl_8b_fp8_scaled.safetensors")), {})
        self.assertEqual(self.discover(VAELoader=node("VAELoader", vae_name=["flux2-vae_small.safetensors"])), {})
        self.assertEqual(self.discover(UNETLoader=node("UNETLoader", unet_name=["ideogram_4_bf16.safetensors"])), {})

    def test_the_vae_may_sit_in_a_folder(self):
        _, _, node = engine()
        entries = self.discover(VAELoader=node("VAELoader", vae_name=["Flux.2\\flux2-vae.safetensors"]))
        self.assertEqual(catalog.model_spec_for(entries[INT8]).vae, "Flux.2\\flux2-vae.safetensors")

    def test_generate_keeps_its_first_pick_and_prefers_the_plain_smaller_one_among_ideograms(self):
        client, _, _ = engine()
        ids = [
            entry.id for entry in remote_models.discover(client, "Studio") if generate.CAPABILITY in entry.capabilities
        ]
        self.assertEqual(generate.default_model(ids), remote_models.FLUX3_KLEIN_ID)
        self.assertEqual(generate.default_model([BF16_MAGIC, INT8_MAGIC, BF16, INT8]), INT8)
        self.assertEqual(generate.default_model([BF16_MAGIC, BF16]), BF16)
        self.assertEqual(generate.default_model(ids, saved=BF16_MAGIC), BF16_MAGIC)

    def test_the_other_families_are_found_as_before_beside_it(self):
        client, _, _ = engine()
        with_it = [entry.id for entry in remote_models.discover(client, "Studio")]
        client, _, _ = engine(Ideogram46MagicPrompt={})
        without = [entry.id for entry in remote_models.discover(client, "Studio")]
        self.assertEqual([model for model in with_it if "ideogram" not in model], without)
        self.assertEqual([model for model in with_it if "ideogram" in model], [INT8, BF16, INT8_MAGIC, BF16_MAGIC])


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
