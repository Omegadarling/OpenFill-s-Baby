# SPDX-License-Identifier: Apache-2.0
"""Show a finished candidate in the existing progress preview while its alternatives run."""

from __future__ import annotations

import io
import math
import time

from PIL import Image, ImageChops, ImageFilter

LIMIT = 640  # the progress panel is smaller. Allow for high-density displays.


def _strip_preview(plane, box, target):
    """Resize just the layer footprint with a bounded working set.

    A full RGBA resize also allocates premultiplied source pixels. Use the
    same sampling grid for each strip, including the neighbouring rows
    needed by the bilinear filter. Only the small output persists.
    """
    left, top, right, bottom = box
    width = right - left
    scale = (bottom - top) / target[1]
    rows = max(1, int(1_048_576 / width / scale))
    result = Image.new(plane.mode, target)
    for y in range(0, target[1], rows):
        stop = min(target[1], y + rows)
        y0, y1 = y * scale, stop * scale
        start = max(0, math.floor(y0 - scale))
        end = min(bottom - top, math.ceil(y1 + scale))
        band = plane.crop((left, top + start, right, top + end))
        source = (0, y0 - start, width, min(y1 - start, band.height))
        result.paste(band.resize((target[0], stop - y), Image.Resampling.BILINEAR, box=source), (0, y))
    return result


def _frame(visible, selection, layer):
    origin = layer.origin
    size = origin.width, origin.height
    box = (origin.x, origin.y, origin.right, origin.bottom)
    if origin.x < 0 or origin.y < 0 or origin.right > visible.width or origin.bottom > visible.height:
        return None
    area = origin.width * origin.height
    strips = area > 4 * 1024 * 1024 and max(size) <= 16384
    if min(size) < 1 or area > 64 * 1024 * 1024 or (area > 12_000_000 and not strips):
        return None
    scale = min(1.0, LIMIT / max(size))
    small = tuple(max(1, round(n * scale)) for n in size)

    def reduce(plane, region=None):
        if strips:
            return _strip_preview(plane, region or (0, 0, *size), small)
        if region is not None:
            plane = plane.crop(region)
        return plane if plane.size == small else plane.resize(small, Image.Resampling.BILINEAR)

    def read(mode, pixels, extent=size):
        return Image.frombuffer(mode, extent, pixels, "raw", mode, 0, 1)

    overlay = reduce(read("RGBA", layer.rgba))
    if layer.mask_kind == "pixels":
        matte = reduce(read("L", layer.mask))
    elif layer.mask_kind == "selection":
        # The staged selection can include room given to a replacement or a contact shadow.
        chosen = read("L", layer.selection, visible.size) if layer.selection is not None else selection
        if chosen is None:
            return None
        matte = reduce(chosen, box)
        radius = round(layer.grow * scale)
        if radius > 8:
            return None
        if radius > 0:
            matte = matte.filter(ImageFilter.MaxFilter(2 * radius + 1))
    elif not layer.mask_kind:
        matte = Image.new("L", small, 255)
    else:
        return None

    if layer.feather > 0:
        matte = matte.filter(ImageFilter.GaussianBlur(layer.feather * scale / 2))
    alpha = ImageChops.multiply(matte, overlay.getchannel("A"))
    # A straight RGB conversion would expose hidden colour in transparent pixels.
    source = reduce(visible, box).convert("RGBA")
    background = Image.new("RGB", small, (128, 128, 128))
    background.paste(source, mask=source.getchannel("A"))
    background.paste(overlay.convert("RGB"), mask=alpha)
    stream = io.BytesIO()
    background.save(stream, "PNG", compress_level=1)
    return stream.getvalue()


def offer(state, visible, selection, layer):
    """No document writes or new controls. A bad frame cannot fail a successful render."""
    with state.lock:
        if state.state != "running" or state.cancel_requested or state.candidate_at is not None:
            return
    try:
        data = _frame(visible, selection, layer)
        if not data:
            return
        o = layer.origin
        box = o.x, o.y, o.width, o.height
    except Exception:  # noqa: BLE001 - retain the ordinary live preview
        return
    with state.lock:
        if state.state != "running" or state.cancel_requested or state.candidate_at is not None:
            return
        state.preview, state.preview_mime, state.preview_rect = data, "image/png", box
        state.preview_seq += 1
        state.candidate_at = time.time()
