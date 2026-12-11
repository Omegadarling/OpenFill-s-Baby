# SPDX-License-Identifier: Apache-2.0
"""Did a removal remove the object? Checked on a staged result before the artist sees it."""

from __future__ import annotations

from PIL import Image, ImageChops, ImageFilter

from openfill import quality
from openfill.geometry import Rect, plan_native_removal

from .local_removal import removal_mask

SIDE = 192  # the longer side of the context the check looks at


def composite(visible: Image.Image, selection: Image.Image | None, layer) -> Image.Image:
    """The canvas as PhotoCraft will show it with the staged ``layer`` on top."""
    origin = layer.origin
    size = (origin.width, origin.height)
    box = (origin.x, origin.y, origin.x + origin.width, origin.y + origin.height)
    pixels = Image.frombytes("RGBA", size, layer.rgba)
    if layer.mask_kind == "pixels" and layer.mask is not None:
        mask = Image.frombytes("L", size, layer.mask)
    elif layer.mask_kind == "selection" and selection is not None:
        mask = selection.crop(box)
    else:
        mask = Image.new("L", size, 255)
    result = visible.convert("RGB")
    region = Image.composite(pixels.convert("RGB"), result.crop(box), ImageChops.multiply(mask, pixels.getchannel("A")))
    result.paste(region, box[:2])
    return result


def persistence(before: Image.Image, after: Image.Image, selection: Image.Image) -> float | None:
    """``quality.edge_persistence`` for whole pictures: the removal's own context, reduced."""
    box = selection.getbbox()
    if box is None:
        return None
    ctx = plan_native_removal(Rect(box[0], box[1], box[2] - box[0], box[3] - box[1]), Rect(0, 0, *before.size)).context
    crop = (ctx.x, ctx.y, ctx.right, ctx.bottom)
    scale = min(1.0, SIDE / max(ctx.width, ctx.height))
    size = (max(8, round(ctx.width * scale)), max(8, round(ctx.height * scale)))
    small = [image.crop(crop).convert("RGB").resize(size, Image.Resampling.BOX) for image in (before, after)]
    mask = removal_mask(selection.crop(crop)).resize(size, Image.Resampling.BOX).tobytes()
    distance = quality.signed_distance(*size, mask)
    return quality.edge_persistence(
        quality.Buffer(*size, small[0].tobytes(), 3), quality.Buffer(*size, small[1].tobytes(), 3), distance
    )


def object_remains(visible: Image.Image, selection: Image.Image | None, layer) -> bool:
    """True when the staged removal ``layer`` leaves the selected object's edges in place."""
    if selection is None:
        return False
    value = persistence(visible.convert("RGB"), composite(visible, selection, layer), selection)
    return value is not None and value > quality.STILL_THERE


# ---- A greyed-selection removal (Ideogram 4.6) that kept the guide ---------------------------------------------------
GUIDE_GREY = (
    128  # the level of the grey the removal's reference shows the selection in (workflow.IDEOGRAM46_GUIDE_GREY)
)
GUIDE_LEFT = 0.15  # this share of the selection still flat mid grey: the model kept the guide instead of painting
# Measured on 129 test removals (2026-12-10): the four the panel gave one star for it had 20%, 70%, 97% and
# 100%; the next highest was 6% and every other under 2%.


def _flat_grey(rgb: Image.Image) -> Image.Image:
    """Where an RGB picture is flat, neutral mid grey (255) and where it is not (0)."""
    bands = rgb.split()
    found = None
    for band in bands:
        close = band.point(lambda v: 255 if abs(v - GUIDE_GREY) <= 12 else 0)
        found = close if found is None else ImageChops.multiply(found, close)
    high = ImageChops.lighter(ImageChops.lighter(bands[0], bands[1]), bands[2])
    low = ImageChops.darker(ImageChops.darker(bands[0], bands[1]), bands[2])
    neutral = ImageChops.subtract(high, low).point(lambda v: 255 if v <= 8 else 0)
    # Flat: the level changes by at most 3 to the pixel on the left and the one above together, read on a copy
    # softened over 3 pixels, so the guide stays flat under grain matched onto it and painted background does not.
    level = rgb.convert("L", matrix=(1 / 3, 1 / 3, 1 / 3, 0)).filter(ImageFilter.BoxBlur(1))
    steps = ImageChops.add(
        ImageChops.difference(level, ImageChops.offset(level, 1, 0)),
        ImageChops.difference(level, ImageChops.offset(level, 0, 1)),
    )
    even = steps.point(lambda v: 255 if v <= 3 else 0)
    return ImageChops.multiply(ImageChops.multiply(found, neutral), even)


def guide_share(before: Image.Image, after: Image.Image, selection: Image.Image) -> float:
    """The share of the selection that is flat, neutral mid grey in ``after`` and was not in ``before``. 0 where the
    surroundings are themselves flat mid grey (a studio backdrop): there a flat grey repair is the right one."""
    box = selection.getbbox()
    if box is None:
        return 0.0
    inside = selection.crop(box).point(lambda v: 255 if v >= 128 else 0)
    count = inside.histogram()[255]
    if not count:
        return 0.0
    pad = max(8, round(max(box[2] - box[0], box[3] - box[1]) * 0.08))
    wide = (
        max(0, box[0] - pad),
        max(0, box[1] - pad),
        min(before.width, box[2] + pad),
        min(before.height, box[3] + pad),
    )
    scale = min(1.0, 384 / max(wide[2] - wide[0], wide[3] - wide[1]))
    size = (max(8, round((wide[2] - wide[0]) * scale)), max(8, round((wide[3] - wide[1]) * scale)))
    solid = selection.crop(wide).resize(size, Image.Resampling.BOX).point(lambda v: 255 if v >= 128 else 0)
    ring = ImageChops.subtract(
        solid.filter(ImageFilter.MaxFilter(2 * min(7, max(1, round(pad * scale / 2))) + 1)), solid
    )
    around = ring.histogram()[255]
    backdrop = _flat_grey(before.crop(wide).convert("RGB").resize(size, Image.Resampling.BOX))
    if around and ImageChops.multiply(backdrop, ring).histogram()[255] > 0.5 * around:
        return 0.0
    now, was = _flat_grey(after.crop(box).convert("RGB")), _flat_grey(before.crop(box).convert("RGB"))
    kept = ImageChops.multiply(ImageChops.multiply(now, ImageChops.invert(was)), inside)
    return kept.histogram()[255] / count


def guide_left(visible: Image.Image, selection: Image.Image | None, layer) -> bool:
    """True when the staged removal ``layer`` still shows the grey its model was given the selection in."""
    if selection is None:
        return False
    return guide_share(visible.convert("RGB"), composite(visible, selection, layer), selection) > GUIDE_LEFT
