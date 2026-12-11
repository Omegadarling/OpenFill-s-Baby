# SPDX-License-Identifier: Apache-2.0
"""Generate: a picture from a description alone, made with one of the engine's own models.

The picture takes nothing from the document. With an image open it becomes a new layer: the whole
canvas, or the selection when there is one (the selection is the layer's mask). With no image open
it becomes a new image. Both panels start it as the job kind ``KIND`` and list the models whose
row carries ``CAPABILITY``.
"""

from __future__ import annotations

from collections.abc import Iterable

from openfill.remote_models import (
    DEV_ID,
    FLUX3_KLEIN_ID,
    H3_IMAGE_ID,
    IDEOGRAM46_BF16_ID,
    IDEOGRAM46_BF16_MAGIC_ID,
    IDEOGRAM46_INT8_ID,
    IDEOGRAM46_INT8_MAGIC_ID,
    MOSS_IMAGE_ID,
    QWEN21_FULL_ID,
    QWEN21_LIGHTNING_ID,
)

KIND = "generate"
CAPABILITY = "txt2img"
TITLE = "Generate"
PROMPT_NEEDED = "Describe the picture first."
# The setup card when the engine has models but none that can start from a description.
NO_MODELS_TITLE = "No model for Generate"
_NO_MODELS = "No model on this engine makes a picture from a description alone."
NO_MODELS = _NO_MODELS + " Install one in Manage Models, such as DreamShaper 8."
# On an existing ComfyUI server OpenFill installs nothing: the model has to be added there.
NO_MODELS_SERVER = _NO_MODELS + " Add one to that server's ComfyUI, for example FLUX 3 Klein or Qwen Image 2.1."
# The first model Generate offers: the quicker ones that draw well come before the slower ones.
# A model the artist picked stays picked while the engine still offers it.
# Ideogram 4.6 comes last: it is a model to pick for lettering and layout, and its licence is the narrowest.
PREFERRED = (
    FLUX3_KLEIN_ID,
    QWEN21_LIGHTNING_ID,
    H3_IMAGE_ID,
    QWEN21_FULL_ID,
    DEV_ID,
    MOSS_IMAGE_ID,
    IDEOGRAM46_INT8_ID,
    IDEOGRAM46_BF16_ID,
    IDEOGRAM46_INT8_MAGIC_ID,
    IDEOGRAM46_BF16_MAGIC_ID,
)


def no_models(remote: bool) -> list[str]:
    """The setup card's [title, text] when no model can start from a description."""
    return [NO_MODELS_TITLE, NO_MODELS_SERVER if remote else NO_MODELS]


def models(rows: Iterable[dict]) -> list[tuple[str, str]]:
    """(id, name) of the model rows Generate can run: ready on the engine, shown, and able to start from text."""
    return [
        (row["id"], row["name"])
        for row in rows
        if CAPABILITY in row.get("capabilities", ())
        and row.get("installed")
        and row.get("runnable")
        and not row.get("missing_models")
        and not row.get("missing_nodes")
        and row.get("visible", True)
    ]


def default_model(ids: Iterable[str], saved: str = "") -> str:
    """The model Generate starts with: the saved pick while it is offered, else the first preferred
    one, else the first offered ("" when there is none)."""
    ids = list(ids)
    if saved in ids:
        return saved
    return next((model for model in PREFERRED if model in ids), ids[0] if ids else "")
