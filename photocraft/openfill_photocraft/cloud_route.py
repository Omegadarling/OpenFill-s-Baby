# SPDX-License-Identifier: Apache-2.0
"""Cloud Automatic policy. Rank only capable, individually enabled providers alongside the rated engine."""

from __future__ import annotations

import re

from openfill.remote_models import FLUX3_KLEIN_ID, IDEOGRAM46_BF16_ID, IDEOGRAM46_INT8_ID

from . import cloud_advice, cloud_images, generate

LOCAL = "local"
_PHOTO = re.compile(r"\b(photo(graph|realistic)?|photography|portrait|realistic|catalog|product shot|interior)\b", re.I)
_ART = re.compile(r"\b(illustration|cartoon|anime|watercolou?r|comic|painting|sketch|stylized|collage)\b", re.I)
_REPLACE = re.compile(r"\b(replace|swap|remove|reconstruct|erase|insert|fill|exchange)\b", re.I)
_PROFILES = {
    "openai": "Detailed instructions, lettering, transformations and keeping several constraints together",
    "fal": "Prompt rendering and localized inpainting of objects or backgrounds",
    "magnific": "Realistic photographs and rectangular canvas expansion",
    "openrouter": "Illustration, composition and image generation from a description",
}


def eligible(p, seed, variations):
    # A provider might not implement these controls. Respect them through the existing engine.
    return (
        variations == 1
        and seed < 0
        and not p.get("_reference_images")
        and not p.get("useReferences")
        and not str(p.get("negative", "")).strip()
        and p.get("strength") in (None, 1.0)
    )


def local_models(shown):
    """An advisor can choose between installed specialities even with no cloud renderer."""
    models = {}
    if FLUX3_KLEIN_ID in shown:
        models["local_scene"] = FLUX3_KLEIN_ID
    for model in (IDEOGRAM46_INT8_ID, IDEOGRAM46_BF16_ID):
        if model in shown:
            models["local_type"] = model
            break
    return models


def options(keys, task, prompt, *, local=None, shape=(1024, 1024), rectangular=True):
    candidates = {LOCAL: "OpenFill's existing Automatic choice, no paid image call"}
    for provider in keys:
        model = cloud_images.MODELS.get((provider, task))
        if provider == "openrouter" and task == "generate":
            model = cloud_advice.IMAGE_MODEL
        if model is None or (provider == "magnific" and not rectangular):
            continue
        if max(shape) > 3 * min(shape) and provider != "openrouter":
            continue
        candidates[provider] = f"{model}. {_PROFILES[provider]}"
    if task == "generate":
        if generate.lettering(prompt) or len(prompt.split()) >= 42:
            # Protect the existing specialist when the available alternatives are photo models only.
            order = ("openai", "openrouter", LOCAL)
        elif _PHOTO.search(prompt):
            order = ("magnific", "fal", "openai", "openrouter")
        elif _ART.search(prompt):
            order = ("openrouter", "openai", "fal", LOCAL)
        else:
            order = ("fal", "openai", "openrouter", "magnific")
        if local and len(local) >= 2:
            candidates.update(
                local_scene="Local FLUX for scenes and short phrases",
                local_type="Local plain Ideogram for lettering and layouts",
            )
    elif task == "outpaint":
        order = ("magnific", "openai", "fal")
    elif task == "remove":
        order = ("fal", "openai")
    elif task == "edit":
        order = ("fal", "openai") if _REPLACE.search(prompt) and len(prompt.split()) < 20 else ("openai", "fal")
    else:
        return {LOCAL: candidates[LOCAL]}, LOCAL
    return candidates, next((p for p in order if p in candidates), LOCAL)
