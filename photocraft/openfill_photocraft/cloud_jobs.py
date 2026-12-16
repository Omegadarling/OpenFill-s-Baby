# SPDX-License-Identifier: Apache-2.0
"""Optional Automatic routes. Keep document guards and PhotoCraft's single-commit path in Service."""

from __future__ import annotations

import io

from PIL import Image, ImageChops, ImageOps, ImageStat

from openfill.app import GENERATE_SIZE
from openfill.backend import GenerationCancelled
from openfill.config import model_visible
from openfill.geometry import Rect

from . import cloud_advice, cloud_http, cloud_images, cloud_route, generate, local_text, outpaint, recolor
from .bridge import PCLayer
from .cloud_settings import PROVIDERS

_MAX_PIXELS = 20_000_000
_REMOVE = (
    "Remove the selected object completely. Continue the surrounding background, structure, light and "
    "texture naturally. Do not replace it with another object. Preserve everything outside the mask."
)


def _shape_ok(size):
    return min(size) > 0 and max(size) <= 8192 and size[0] * size[1] <= _MAX_PIXELS


def _ready(service, p, seed, variations, *, images):
    config = getattr(service, "cloud", None)
    if config is None or not cloud_route.eligible(p, seed, variations):
        return None
    revision, keys = config.snapshot(images)
    if not keys or (images and not set(keys).intersection(("openai", "fal", "magnific"))):
        return None
    return _Session(service, revision, keys)


class _Session:
    def __init__(self, service, revision, keys):
        self.service = service
        self.revision = revision
        self.keys = keys
        self.provider = ""

    def check(self):
        if self.service.state.cancel_requested:
            raise GenerationCancelled("Cloud job cancelled.")
        if self.revision != self.service.cloud.revision:
            raise cloud_http.CloudError("Cloud settings changed.")

    def _client(self, provider, advice=False):
        self.check()
        self.provider = provider
        label = PROVIDERS[provider][0]
        with self.service.state.lock:
            self.service.state.model = label
            self.service.state.text = f"Choosing a method with {label}..." if advice else f"Rendering with {label}..."
        return cloud_http.Client(provider, self.check, timeout=20 if advice else 180)

    def attempt(self, task, prompt, size, *, local=None, image=None, mask=None, rectangular=True):
        """At most one advisor and one renderer. A failed paid call never triggers another paid route."""
        svc = self.service
        options, choice = cloud_route.options(self.keys, task, prompt, local=local, shape=size, rectangular=rectangular)
        if len(options) < 2:
            return None
        advisor = next((name for name in cloud_advice.ADVISORS if name in self.keys), None)
        svc._check_document()
        svc._cloud_active = True
        try:
            self.check()
            # Removal has no artist prompt. Do not send a generic description for a paid opinion.
            if advisor and task != "remove" and (task != "outpaint" or outpaint.described(prompt)):
                choice = cloud_advice.advise(
                    advisor, self.keys[advisor], task, prompt, options, choice, self._client(advisor, advice=True)
                )
                self.check()
                if choice not in options:
                    raise ValueError("Unavailable choice.")
                svc._notice(f"{PROVIDERS[advisor][0]} helped choose the method using text only.")
            if choice == cloud_route.LOCAL:
                return None
            if local and choice in local:
                return local[choice]
            svc._check_document()
            client = self._client(choice)
            name = PROVIDERS[choice][0]
            if choice == "openrouter" and task == "generate":
                result = cloud_advice.generate(self.keys[choice], prompt, size, client)
                result = ImageOps.fit(result, size, Image.Resampling.LANCZOS)
                model = cloud_advice.IMAGE_MODEL
            else:
                words = outpaint.instruction(prompt) if task == "outpaint" else prompt
                result = cloud_images.render(choice, self.keys[choice], task, words, size, image, mask, client)
                model = cloud_images.MODELS[choice, task]
            self.check()
            if result.size != size or result.convert("RGBA").getchannel("A").getextrema()[1] == 0:
                raise ValueError("Invalid cloud image.")
            result.info.clear()
            return result, name, model
        except GenerationCancelled:
            raise
        except Exception as exc:  # noqa: BLE001 - remote errors must never expose keys, prompts, bodies or links
            if svc.state.cancel_requested:
                raise GenerationCancelled("Cloud job cancelled.") from None
            svc._check_document()
            label = PROVIDERS[self.provider][0] if self.provider else "Cloud"
            detail = f" {exc}" if type(exc) is cloud_http.CloudError else ""
            svc._notice(f"{label} unavailable.{detail} Using the existing Automatic engine.")
            return None
        finally:
            svc._cloud_active = False
            with svc.state.lock:
                svc.state.model = ""
                svc.state.text = "Choosing a method..."

    def accept(self, name, model):
        self.check()
        self.service._check_document()
        self.service._notice(f"Automatic used {name} ({model}).")
        with self.service.state.lock:
            self.service.state.text = f"Done with {name}."


def generation(svc, app, image, p, seed, variations):
    """Return (completed, local model). A text-only request never exports visible document pixels."""
    session = _ready(svc, p, seed, variations, images=False)
    if session is None:
        return False, generate.AUTO
    bridge = svc.bridge
    selection = None
    if image is None:
        size = int(p.get("width", 0)), int(p.get("height", 0))
        if min(size) <= 0:
            size = GENERATE_SIZE
    else:
        app._check_image(image)
        selection = bridge.selection_rect(image)
        origin = selection or bridge.image_rect(image)
        size = origin.width, origin.height
        if selection is not None and not bridge.capture_selection(image):
            raise RuntimeError("Selection changed before generation.")
    if not _shape_ok(size):
        return False, generate.AUTO
    local = {}
    if any(provider in session.keys for provider in cloud_advice.ADVISORS):
        try:
            shown = [e.id for e in app.installed_models(generate.CAPABILITY)
                     if model_visible(app.settings, e.id, generate.KIND)]
            local = cloud_route.local_models(shown)
        except Exception:  # noqa: BLE001 - inventory may be temporarily unavailable
            local = {}
    decision = session.attempt("generate", str(p["prompt"]), size, local=local)
    if decision is None or isinstance(decision, str):
        return False, decision or generate.AUTO
    result, name, model = decision
    session.accept(name, model)
    buffer = io.BytesIO()
    result.save(buffer, "PNG")
    files = [buffer.getvalue()]
    title = f"Generate ({name})"
    # After this boundary never retry a failed document operation through another engine.
    if image is None:
        bridge.new_image_from_pngs(files, title, app.paths.temp, size=size)
    else:
        bridge.insert_results(
            image,
            files,
            origin,
            title,
            0.0,
            app.paths.temp,
            use_selection_mask=selection is not None,
            scale_to_origin=True,
        )
    return True, generate.AUTO


def _bad_expansion(result, source, found):
    if outpaint.left_empty(result, found):
        return True
    # A model may substitute flat gray even if the input band was white. Compare to the retained edge.
    left, top, right, bottom = found.kept
    for band in found.bands:
        x, y, end_x, end_y = band.box
        neighbor = {
            "left": (left, top, min(right, left + band.depth), bottom),
            "right": (max(left, right - band.depth), top, right, bottom),
            "top": (left, top, right, min(bottom, top + band.depth)),
            "bottom": (left, max(top, bottom - band.depth), right, bottom),
        }[band.side]
        pad = min(8, (min(end_x - x, end_y - y) - 1) // 4)
        interior = result.crop((x + pad, y + pad, end_x - pad, end_y - pad))
        if (
            max(ImageStat.Stat(interior.convert("RGB")).stddev) < 3
            and max(ImageStat.Stat(source.crop(neighbor).convert("RGB")).stddev) > 14
        ):
            return True
    return False


def fill(svc, app, image, p, seed, variations, *, removing=False):
    """Only the existing Automatic branches call this. Preserve the exact edit or widened removal mask."""
    session = _ready(svc, p, seed, variations, images=True)
    if session is None:
        return None
    source, mask = svc.bridge._snapshot(image)
    if mask is None or not mask.getbbox() or not _shape_ok(source.size) or mask.size != source.size:
        return None
    area = sum(level * n for level, n in enumerate(mask.histogram())) / (255 * source.width * source.height)
    prompt = _REMOVE if removing else str(p.get("prompt", "")).strip()
    if not prompt:
        return None
    found = None if removing else outpaint.find(source, mask)
    rectangular = False
    if removing:
        if area < 0.12 or area >= 0.98:
            return None
        task = "remove"
    elif found:
        if found.spare or not found.bands:
            return None
        requested = Image.new("L", source.size)
        for band in found.bands:
            requested.paste(255, band.box)
        full = Image.new("L", source.size, 255)
        full.paste(0, found.kept)
        rectangular = ImageChops.difference(full, requested).getbbox() is None
        mask = requested
        task = "outpaint"
    else:
        # The measured local recolor and exact text paths must retain their edge quality and quick preview.
        if area < 0.005 or recolor._instructions(prompt) or local_text.request(prompt):
            return None
        task = "edit"
    app._check_image(image)
    choice = session.attempt(task, prompt, source.size, image=source, mask=mask, rectangular=rectangular)
    if choice is None:
        return None
    result, name, model = choice
    left, top, right, bottom = box = mask.getbbox()
    pixels = result.crop(box).convert("RGBA")
    change = ImageChops.difference(pixels.convert("RGB"), source.crop(box).convert("RGB")).convert("L")
    if not ImageChops.multiply(change, mask.crop(box)).getbbox() or (found and _bad_expansion(result, source, found)):
        svc._notice("Cloud result left the selection unfilled. Using the existing Automatic engine.")
        return None
    label = f"{name} cloud"
    layer = PCLayer(
        None,
        f"{task.capitalize()} ({name})",
        Rect(left, top, right - left, bottom - top),
        pixels.tobytes(),
        mask_kind="pixels",
        mask=mask.crop(box).tobytes(),
        label=label,
    )
    if removing:
        from .removal_check import RemovalChecks

        checks = RemovalChecks(source, mask)
        if checks.object_remains(layer) or checks.guide_left(layer):
            svc._notice("Cloud repair left part of the object. Using the existing Automatic engine.")
            return None
        svc._removal_share = round(area, 5)
    else:
        svc._edit_share = round(area, 5)
    session.accept(name, model)
    image.layers.append(layer)
    image.pending, image.pending_group = [layer], ""
    return [layer]
