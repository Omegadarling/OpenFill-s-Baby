# SPDX-License-Identifier: Apache-2.0
"""Reconstruct a simple backdrop from fully exposed rows and columns on a large removal."""

from __future__ import annotations

import io
import math

from PIL import Image, ImageChops, ImageOps, ImageStat

from openfill.geometry import Rect

from .local_removal import grow_support, removal_mask
from .periodic_background import reconstruct


def _strips(length, first, end):
    """Sample clear strips at both edges. Avoid relying on a single sliver."""
    margin = max(3, length // 100)
    if min(first, length - end) < margin:
        return []
    return [round((i + 0.5) * first / 8 - 0.5) for i in range(8)] + [
        end + round((i + 0.5) * (length - end) / 8 - 0.5) for i in range(8)
    ]


def _predict(rgb, support):
    """B(x,y) = column(x) + row(y) - common light. No selected pixels in either estimate."""
    box = support.getbbox()
    if not box:
        return None
    w, h = rgb.size
    left, top, right, bottom = box
    xs = _strips(w, left, right)
    ys = _strips(h, top, bottom)
    if not xs and not ys:
        return None
    if xs:
        samples = Image.new("RGB", (len(xs), h))
        for i, x in enumerate(xs):
            samples.paste(rgb.crop((x, 0, x + 1, h)), (i, 0))
        rows = samples.resize((1, h), Image.Resampling.BOX)
        if not ys:
            return rows.resize((w, h), Image.Resampling.NEAREST)
    samples = Image.new("RGB", (w, len(ys)))
    for i, y in enumerate(ys):
        samples.paste(rgb.crop((0, y, w, y + 1)), (0, i))
    cols = samples.resize((w, 1), Image.Resampling.BOX)
    if not xs:
        return cols.resize((w, h), Image.Resampling.NEAREST)
    offset = [round(sum(rows.getpixel((0, y))[c] for y in ys) / len(ys)) for c in range(3)]
    return Image.merge(
        "RGB",
        [
            ImageChops.add(
                rows.getchannel(c).resize((w, h), Image.Resampling.NEAREST),
                cols.getchannel(c).resize((w, h), Image.Resampling.NEAREST),
                offset=-offset[c],
            )
            for c in range(3)
        ],
    )


def _verified(rgb, support):
    predicted = _predict(rgb, support)
    if predicted is None:
        return None
    # Check every known pixel including the collar of the hole. The strips alone
    # cannot distinguish a clean sweep from a scene with another object in it.
    known = ImageOps.invert(support)
    errors = ImageChops.difference(predicted, rgb).histogram(known)
    count = sum(errors[:256])
    if count < max(256, rgb.width * rgb.height // 4):
        return None
    for start in (0, 256, 512):
        hist = errors[start : start + 256]
        if sum(hist[8:]) > count / 2000 or sum(i * i * n for i, n in enumerate(hist)) > count * 4:
            return None
    return predicted


def backdrop(visible, selection):
    """Conservative two-scale check for seamless sweeps and straight layered surfaces."""
    if visible.width * visible.height > 16_777_216 or min(visible.size) < 64:
        return None
    hist = selection.histogram()
    area = sum(i * n for i, n in enumerate(hist)) / 255
    if not 0.08 <= area / math.prod(visible.size) <= 0.55 or sum(hist[224:]) < area * 0.95:
        return None
    if "A" in visible.getbands() and visible.getchannel("A").getextrema()[0] != 255:
        return None
    scale = min(1, 192 / max(visible.size))
    size = tuple(max(1, round(n * scale)) for n in visible.size)
    small = visible.resize(size, Image.Resampling.BOX).convert("RGB")
    hole = grow_support(selection.resize(small.size, Image.Resampling.BOX), 1)
    trial = _verified(small, hole)
    if trial is None:
        # A checked or tiled print can repeat without being the sum of
        # independent rows and columns. Sample it at its native spacing.
        return reconstruct(visible, selection)
    # A nearly invisible object or a subtle lighting change is too ambiguous.
    difference = ImageChops.difference(trial, small)
    if max(ImageStat.Stat(difference, hole).mean) < 8:
        return None
    return _verified(visible.convert("RGB"), grow_support(selection, 2))


def stage(bridge, image, visible, selection):
    """Use the same mask and staged Local layer as an interpolated backdrop."""
    predicted = backdrop(visible, selection)
    if predicted is None:
        return []
    alpha = removal_mask(selection)
    box = alpha.getbbox()
    stream = io.BytesIO()
    predicted.crop(box).save(stream, "PNG", compress_level=1)
    x, y, right, bottom = box
    return bridge.insert_results(
        image,
        [stream.getvalue()],
        Rect(x, y, right - x, bottom - y),
        "Object Removal",
        0,
        None,
        mask_pixels=alpha.crop(box).tobytes(),
    )
