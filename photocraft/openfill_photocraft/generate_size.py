# OpenFill for PhotoCraft
# SPDX-License-Identifier: Apache-2.0
"""Resolve new-image proportions against the same working sizes used by text_to_image."""

from __future__ import annotations

import math
from functools import lru_cache

from openfill import geometry, workflow
from openfill.backend import ModelSpec
from openfill.config import model_visible

from . import generate

_LANDSCAPE = ("5:4", "4:3", "3:2", "16:10", "16:9", "2:1", "21:9", "2.39:1", "3:1", "4:1")
RATIOS = ("1:1", *_LANDSCAPE, *(":".join(reversed(r.split(":"))) for r in _LANDSCAPE))
MP = 1_000_000


def parse(ratio, megapixels):
    if ratio not in RATIOS:
        raise ValueError("Choose a listed aspect ratio.")
    try:
        value = float(str(megapixels).strip().replace(",", "."))
    except ValueError:
        value = 0
    if not math.isfinite(value) or value <= 0:
        raise ValueError("Enter a positive megapixel value, such as 1.5.")
    return value


@lru_cache(maxsize=512)
def _grid(ratio, area, multiple, low, high):
    """Choose both sides together. Keep portrait rotations symmetric, even at 4:1."""
    a, b = map(float, ratio.split(":"))
    aspect = max(a, b) / min(a, b)
    x = math.sqrt(area * aspect) / multiple
    y = math.sqrt(area / aspect) / multiple
    candidates = []
    for w in range(max(1, round(x) - 2), round(x) + 3):
        for h in range(max(1, round(y) - 2), round(y) + 3):
            pixels = w * h * multiple**2
            if not (h <= w <= h * workflow.TXT2IMG_MAX_RATIO and low <= pixels <= high):
                continue
            # Keep the requested shape close while fitting the pixel budget.
            score = 2 * math.log((w / h) / aspect)**2 + math.log(pixels / area)**2
            candidates.append((score, w * multiple, h * multiple))
    if not candidates:
        raise ValueError("No supported dimensions for this model. Try another ratio.")
    _, width, height = min(candidates)
    return (width, height) if a >= b else (height, width)


def dimensions(app, spec, ratio, megapixels, name=""):
    value = parse(ratio, megapixels)
    rule = workflow.TXT2IMG_SIZES.get(spec.effective_template)
    if rule:
        low, high, step = rule.low, rule.high, rule.multiple
        area = min(high, max(low, value * MP))
        slack = workflow.TXT2IMG_AREA_SLACK
        w, h = _grid(ratio, area, step, low * (1 - slack), high * (1 + slack))
    else:
        # Managed checkpoints use side limits rather than an area range.
        profile = app.profile_for(spec)
        step = profile.multiple
        a, b = map(float, ratio.split(":"))
        aspect = max(a, b) / min(a, b)
        high = profile.max_side**2 / aspect
        low = min(high, profile.min_side**2 * aspect)
        area = min(high, max(low, value * MP))
        w, h = _grid(ratio, area, step, 1, math.inf)
        size = geometry.working_size(w, h, profile)
        w, h = size.width, size.height
    return {"width": w, "height": h, "megapixels": w * h / MP, "step": step,
            "minMP": low / MP, "maxMP": high / MP, "model": name}


def resolve(app, model, ratio, megapixels, *, prompt="", references=0, rows=None):
    """Use the current engine's inventory. Never rescan a server on a keystroke."""
    catalog = getattr(app, "catalog", ())
    if not isinstance(catalog, (list, tuple)):
        catalog = ()
    if rows is None and not app.settings.remote_fibo and model in ("active", "", generate.AUTO):
        catalog = app.installed_models(generate.CAPABILITY)
    entries = {e.id: e for e in catalog if generate.CAPABILITY in e.capabilities}
    if rows is None:
        rows = {key: {"name": e.name, "template": e.template,
                      "generateReferenceLimit": workflow.generate_reference_limit(e)}
                for key, e in entries.items() if model_visible(app.settings, key, generate.KIND)}
    if model in ("active", "", generate.AUTO):
        available = [key for key, row in rows.items()
                     if not references or row.get("generateReferenceLimit", 0) >= references]
        model = (generate.choose(available, prompt) if model == generate.AUTO else generate.default_model(available))
    if model not in rows:
        raise ValueError("Choose an available Generate model for these references.")
    row = rows[model]
    entry = entries.get(model)
    if entry:
        spec = ModelSpec(arch=entry.arch, template=entry.template or "")
    else:
        # The native panel can briefly show the previous engine inventory during refresh.
        # Use its template for a provisional preview. The job resolves again before rendering.
        if row.get("template") not in workflow.TXT2IMG_SIZES:
            raise ValueError("Waiting for the selected model’s size limits.")
        spec = ModelSpec(template=row["template"])
    return dimensions(app, spec, ratio, megapixels, row.get("name", model))


def caption(plan, *, compact=False):
    size = f"{plan['width']} × {plan['height']}  ·  {plan['megapixels']:.2f} MP"
    return size if compact else f"{size}  ·  {plan['step']} px steps"


def preview(service, body):
    from .engine_routes import mode_for

    kind = body.get("kind", generate.KIND)
    if kind not in (generate.KIND, "txt2img"):
        raise ValueError("Choose Generate to set image size.")
    app = service.app_for(mode_for(kind))
    source = app.settings.fibo_source if app.settings.remote_fibo else ""
    if body.get("engineSource", source) != source:
        raise ValueError("The engine changed. Check the current model.")
    count = body.get("referenceCount", 0)
    if type(count) is not int or count < 0:
        raise ValueError("Invalid reference count.")
    return resolve(app, str(body.get("model") or "active"), body.get("ratio"), body.get("megapixels"),
                   prompt=str(body.get("prompt", "")), references=count)
