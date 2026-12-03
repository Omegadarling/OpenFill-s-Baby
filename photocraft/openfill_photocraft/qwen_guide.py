# OpenFill for PhotoCraft
# SPDX-License-Identifier: Apache-2.0
"""The guide picture Qwen Image 2.1 gets for a removal: the place to clear, filled from its surroundings and outlined
in red.

Qwen edits the first picture it is given and reads the second as a guide. With the object tinted red in the guide, it
left the object in place on 29 of 30 removals that had been rated "Object still there". With the object's place filled
by a heavy blur of its surroundings and a red outline drawn just outside what the removal may change, it cleared 15 of
those 30 and kept 14 of 15 repairs that had been good. The outline lies outside the area the result is taken from, so
red copied into Qwen's answer never reaches the picture.
"""

from __future__ import annotations

import io
import math

from PIL import Image, ImageChops, ImageFilter, ImageMath

from .local_removal import grow_support

RED = (255, 0, 0)
PROMPT = (
    "Edit the first photograph. The second photograph outlines the place of the unwanted foreground object in red and "
    "shows that place cleared. Remove the object inside the red outline completely from the first photograph, revealing "
    "the scene behind it. Continue the existing background surfaces, shapes, edges and lighting across the gap. "
    "The red outline is only a guide and must not appear in the result. Return the clean photograph."
)


def fill_blur(source: Image.Image, mask: Image.Image, hidden: Image.Image | None = None) -> Image.Image:
    """``source`` with the place ``mask`` clears (the prepared removal mask, soft outer edge) filled by a heavy blur of
    the surroundings, blended in through ``hidden`` (``mask`` itself when None). The masked area and a 2 px margin are
    left out of the estimate (a push-pull pyramid that averages known pixels only), so none of the object's own colours
    are pulled in."""
    source = source.convert("RGB")
    blend = mask if hidden is None else hidden
    hole = grow_support(mask, 2)
    known = ImageChops.invert(hole)
    if not known.getbbox():  # nothing around it to continue: a neutral grey
        return Image.composite(Image.new("RGB", source.size, (128, 128, 128)), source, blend)
    zero = Image.new("L", source.size, 0)
    colour = [Image.composite(band, zero, known).convert("F") for band in source.split()]
    weight = known.point(lambda v: 1 if v else 0).convert("F")
    levels = []
    while max(weight.size) > 1:
        levels.append((colour, weight))
        colour, weight = [band.reduce(2) for band in colour], weight.reduce(2)
    share = max(weight.getpixel((0, 0)), 1e-9)
    estimate = [Image.new("F", (1, 1), band.getpixel((0, 0)) / share) for band in colour]
    for level_colour, level_weight in reversed(levels):
        # Known pixels keep their colour; the missing share comes from the coarser estimate.
        estimate = [ImageMath.lambda_eval(lambda v: v["c"] + (1 - v["w"]) * v["u"], c=band, w=level_weight,
                                          u=coarse.resize(level_weight.size, Image.Resampling.BILINEAR))
                    for band, coarse in zip(level_colour, estimate, strict=True)]
    pulled = Image.merge("RGB", [ImageMath.lambda_eval(lambda v: v["convert"](v["c"] + 0.5, "L"), c=band) for band in estimate])
    radius = max(2.0, min(24.0, 0.03 * math.sqrt(hole.histogram()[255])))
    return Image.composite(pulled.filter(ImageFilter.GaussianBlur(radius)), source, blend)


def hidden_mask(selection: Image.Image, mask: Image.Image) -> Image.Image:
    """Where the fill replaces the picture: the prepared removal mask (its soft outer edge carries the blend), with every
    pixel selected at half strength or more replaced outright, so the object does not show through the fill of a soft
    selection."""
    return ImageChops.lighter(mask, selection.point(lambda v: 255 if v >= 128 else 0))


def outline_width(size) -> int:
    """About 0.4% of the picture's longer side, at least 3 px."""
    return max(3, round(0.004 * max(size)))


def outline_band(mask: Image.Image, width: int) -> Image.Image:
    """The ``width`` px just outside everything ``mask`` (the prepared removal mask) lets the removal change, so red never
    lands where the result is taken from."""
    support = mask.point(lambda v: 255 if v else 0)
    return ImageChops.subtract(grow_support(support, width), support)


def outlined(picture: Image.Image, mask: Image.Image, width: int | None = None) -> Image.Image:
    """``picture`` with a solid red outline round the place ``mask`` clears."""
    band = outline_band(mask, width or outline_width(picture.size))
    return Image.composite(Image.new("RGB", picture.size, RED), picture.convert("RGB"), band)


def guide(size, rgba: bytes, mask: bytes, selection: bytes | None = None) -> bytes:
    """The guide PNG for a crop of ``size``: ``rgba`` the crop, ``mask`` the prepared removal mask, ``selection`` the
    artist's selection before it was prepared (the prepared mask stands in for it when None)."""
    picture = Image.frombytes("RGBA", size, rgba).convert("RGB")
    prepared = Image.frombytes("L", size, mask)
    chosen = Image.frombytes("L", size, selection) if selection is not None else prepared
    marked = outlined(fill_blur(picture, prepared, hidden_mask(chosen, prepared)), prepared)
    buffer = io.BytesIO()
    marked.save(buffer, format="PNG", compress_level=1)
    return buffer.getvalue()
