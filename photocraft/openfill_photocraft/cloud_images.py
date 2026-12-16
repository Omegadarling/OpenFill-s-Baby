# OpenFill for PhotoCraft
# SPDX-License-Identifier: Apache-2.0
"""Image API adapters used only after Automatic has picked a configured cloud route.

A request returns one complete image aligned to the requested canvas. The caller
applies the artist's original selection locally, including any soft edges.
"""

from __future__ import annotations

import base64
import io
import math
import re

from PIL import Image, ImageOps

_FILL = ("edit", "remove", "outpaint")
MODELS = {
    ("openai", "generate"): "GPT Image 2.5 Flare",
    **{("openai", task): "GPT Image 2.5 Sunburst" for task in _FILL},
    ("fal", "generate"): "FLUX.2 Pro",
    **{("fal", task): "FLUX.1 Fill Pro" for task in _FILL},
    ("magnific", "generate"): "Mystic Realism",
    ("magnific", "outpaint"): "FLUX Pro Expand",
}
_MYSTIC = {
    1: "square_1_1",
    4 / 3: "classic_4_3",
    3 / 4: "traditional_3_4",
    16 / 9: "widescreen_16_9",
    9 / 16: "social_story_9_16",
    20 / 9: "smartphone_horizontal_20_9",
    9 / 20: "smartphone_vertical_9_20",
    3 / 2: "standard_3_2",
    2 / 3: "portrait_2_3",
    2: "horizontal_2_1",
    1 / 2: "vertical_1_2",
    5 / 4: "social_5_4",
}
_NO_IMAGE = "No usable cloud image was returned."


def _working_size(size: tuple[int, int]) -> tuple[int, int]:
    """A single common frame for the pixels and selection, near 1 to 1.5 MP."""
    w, h = size
    if max(size) > 3 * min(size):
        raise ValueError("This image is too elongated for the cloud model.")
    pixels = w * h
    scale = math.sqrt(max(1024**2, min(1536 * 1024, pixels)) / pixels)
    a, b = (min(2048, round(n * scale / 16) * 16) for n in size)
    return min(a, 3 * b), min(b, 3 * a)


def _pixels(image, size):
    """Flatten transparencies without sending hidden colors, EXIF or document metadata."""
    result = Image.new("RGB", image.size, (128, 128, 128))
    result.paste(image.convert("RGB"), mask=image.convert("RGBA").getchannel("A"))
    return result.resize(size, Image.Resampling.LANCZOS) if size != image.size else result


def _png(image):
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()


def _base64(image):
    return base64.b64encode(_png(image)).decode("ascii")


def _required(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(_NO_IMAGE)
    return value


def _first(result, name, field):
    entries = result.get(name)
    if not isinstance(entries, list) or not entries or not isinstance(entries[0], dict):
        raise ValueError(_NO_IMAGE)
    return _required(entries[0].get(field))


def _openai(client, key, prompt, size, pixels, mask):
    url = "https://api.openai.com/v1/images/"
    headers = {"Authorization": "Bearer " + key}
    body = {"prompt": prompt, "size": f"{size[0]}x{size[1]}", "quality": "medium", "output_format": "png"}
    if pixels is None:
        body["model"] = "gpt-image-2.5-flare"
        result = client.json(url + "generations", headers=headers, data=body)
    else:
        body["model"] = "gpt-image-2.5-sunburst"
        # OpenAI edits transparent mask pixels. OpenFill marks editable pixels white.
        protect = Image.new("RGBA", size, "white")
        protect.putalpha(ImageOps.invert(mask))
        files = {
            "image[]": ("canvas.png", _png(pixels), "image/png"),
            "mask": ("mask.png", _png(protect), "image/png"),
        }
        result = client.multipart(url + "edits", headers=headers, fields=body, files=files)
    return client.image(_first(result, "data", "b64_json"))


def _fal(client, key, prompt, size, pixels, mask):
    headers = {"Authorization": "Key " + key, "X-Fal-Store-IO": "0"}
    body = {"prompt": prompt, "output_format": "png", "sync_mode": True}
    if pixels is None:
        path = "flux-2-pro"
        body["image_size"] = {"width": size[0], "height": size[1]}
    else:
        path = "flux-pro/v1/fill"
        body["image_url"] = "data:image/png;base64," + _base64(pixels)
        body["mask_url"] = "data:image/png;base64," + _base64(mask)
    result = client.json("https://fal.run/fal-ai/" + path, headers=headers, data=body)
    if any(result.get("has_nsfw_concepts") or []):
        raise ValueError(_NO_IMAGE)
    return client.image(_first(result, "images", "url"), hosts=("fal.media",))


def _expand(image, mask):
    # The expand API expects only the retained rectangle. Omitted sides are
    # expanded by default, so always include explicit zeros for unchanged sides.
    protected = ImageOps.invert(mask)
    bounds = protected.getbbox()
    if not bounds or protected.crop(bounds).getextrema() != (255, 255):
        raise ValueError("Magnific requires a rectangular image surrounded by empty canvas.")
    left, top, right, bottom = bounds
    sides = {"left": left, "top": top, "right": image.width - right, "bottom": image.height - bottom}
    w, h = right - left, bottom - top
    if min(w, h) < 256 or w * h > 20_000_000 or max(sides.values()) > 2048:
        raise ValueError("The image or requested margins are outside Magnific's expansion limits.")
    source = image.crop(bounds)
    return {"image": _base64(_pixels(source, source.size)), **sides}


def _magnific(client, key, prompt, size, image, mask):
    url = "https://api.magnific.com/v1/ai/"
    headers = {"x-magnific-api-key": key}
    if image is None:
        url += "mystic"
        ratio = size[0] / size[1]
        closest = min(_MYSTIC, key=lambda r: abs(math.log(ratio / r)))
        body = {"model": "realism", "aspect_ratio": _MYSTIC[closest], "resolution": "1k"}
    else:
        url += "image-expand/flux-pro"
        body = _expand(image, mask)
    body["prompt"] = prompt
    state = client.json(url, headers=headers, data=body).get("data")
    if not isinstance(state, dict):
        raise ValueError(_NO_IMAGE)
    # Poll the known API host only. Never attach a key to a URL from a response.
    task_id = _required(state.get("task_id"))
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", task_id):
        raise ValueError(_NO_IMAGE)
    for attempt in range(61):
        if not isinstance(state, dict) or state.get("task_id") != task_id:
            break
        if state.get("status") == "COMPLETED":
            items = state.get("generated")
            if not isinstance(items, list) or not items or any(state.get("has_nsfw") or []):
                break
            return client.image(_required(items[0]), hosts=("ai-statics.freepik.com", "ai-statics.magnific.com"))
        if attempt == 60 or state.get("status") not in ("CREATED", "IN_PROGRESS", "PENDING", "QUEUED"):
            break
        client.pause(2)
        state = client.json(f"{url}/{task_id}", headers=headers).get("data")
    raise ValueError(_NO_IMAGE)


def render(
    provider: str,
    key: str,
    task: str,
    prompt: str,
    size: tuple[int, int],
    image: Image.Image | None,
    mask: Image.Image | None,
    client,
) -> Image.Image:
    """Render one image. Fail before upload for invalid requests, without retrying a paid call."""
    if not isinstance(key, str) or not re.fullmatch(r"[!-~]{1,4096}", key):
        raise ValueError("Invalid cloud credential.")
    if (provider, task) not in MODELS or min(size) < 1:
        raise ValueError("Invalid cloud image request.")
    if task == "generate":
        if image is not None or mask is not None:
            raise ValueError("Text generation accepts a prompt only.")
    else:
        if image is None or mask is None or image.size != size or mask.size != size or mask.mode != "L":
            raise ValueError("The image and selection need to share the same canvas.")
        # A soft selection still needs a transparent center to guide OpenAI.
        # Preserve the original grayscale ramp for the local compositing step.
        mask = mask.point([0] + [255] * 255)
        mask.info.clear()
        if mask.getbbox() is None:
            raise ValueError("The selection is empty.")
    if provider == "magnific":
        result = _magnific(client, key, prompt, size, image, mask)
        if image is None:
            return ImageOps.fit(result, size, Image.Resampling.LANCZOS)
    else:
        work = _working_size(size)
        pixels = None
        if image is not None:
            mask = mask.resize(work, Image.Resampling.BOX).point([0] + [255] * 255)
            if mask.getbbox() is None:
                raise ValueError("The selection is too small for this resolution.")
            pixels = _pixels(image, work)
        adapter = _openai if provider == "openai" else _fal
        result = adapter(client, key, prompt, work, pixels, mask)
    # FLUX Expand rounds both edges to 16 pixels, and may proportionally
    # scale down the entire canvas. A substantial aspect change is unsafe.
    if abs(math.log(result.width * size[1] / (result.height * size[0]))) > 0.06:
        raise ValueError("The cloud result changed the image proportions.")
    return result if result.size == size else result.resize(size, Image.Resampling.LANCZOS)
