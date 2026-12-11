# SPDX-License-Identifier: Apache-2.0
"""Edit on empty canvas: an outpaint.

Growing the canvas (PhotoCraft's Crop or Canvas Size) leaves new area beside the picture: one flat colour where the
document has a Background layer, nothing at all otherwise. An artist who selects that area and runs Edit wants the
picture carried on into it. Run as any other edit it failed three ways (found 2026-12-11 on a 3376 x 1440 picture
grown by 263 px, the word "outpaint" and two variations asked for):

* Automatic made its three edits. Qwen and FIBO in Preserve mode keep what is selected and change its look, so they
  returned the band as empty as it was; only FIBO in Replace mode drew in it.
* A selection's crop is padded by the selection's longer side. A band 270 px deep along a 1440 px edge got most of the
  canvas as its crop, which the models work on at about one megapixel: the band was drawn at 0.44 to 0.64 of the
  picture's resolution and enlarged.
* The edit fades in over the selection's inner rim, which here is empty canvas: a pale line along the old edge.

Tried on seven pictures (photographs, an interior, a flat illustration, a comic and an abstract illustration; the
results were compared by eye, not rated): FIBO Edit in Replace mode, asked for a continuation
and given the band with the picture beside it at the picture's own resolution, carried on all seven without a seam.
FLUX 3 Klein carried on five, softer. Qwen and H3 left the band empty on most, Ideogram's removal left its grey guide
on all seven and MOSS AnyPaint wrote a caption into one.

So an edit of empty canvas is planned here instead: which bands of empty canvas the selection holds (``find``), the
parts each is painted in, every part with the picture beside it at a size the model works at without enlarging
(``plan``), each part's soft-edged selection reaching a little into the picture (``mask``), the words the model gets
(``instruction``) and the parts put together as one layer (``merged``).

How much of the picture the model is shown decides what it draws, and neither way won on all eleven pictures tried
(the seven, and four harder ones: two sides, a corner, a clear canvas, a long band on a large render):

* A close view (the band and twice its depth of picture) is sharp and keeps to what is beside the band, but on the
  abstract illustration it drew plain town houses in another style and palette.
* A wide view (four times the depth and more) took up that picture's own drawing style, and carried a forest and a
  church front on more truly; but the model then works well below the picture's resolution, it copied a speech
  bubble and a coffee cup it could see into the new area, and it left one comic's band white.

So FIBO's results alternate (``views``). A wide one is drawn twice: a draft with the wide view, then each part of the
close plan redrawn over the draft at the picture's resolution (FIBO's "redraw": the draft gives layout, colours and
style, the detail is drawn anew). A draft that left the band empty (``left_empty``) is dropped for a close result.
On a picture small enough that both views are the same crop the band is drawn once (``two_views``).

What counts as empty canvas is what the pixels show: one flat colour, or nothing, along at least half of a side and
out to the canvas's edge. A picture's own perfectly flat margin is the same to look at and is treated the same.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from PIL import Image, ImageChops

from openfill.geometry import Rect
from openfill.remote_models import (
    DEV_HERETIC_ID,
    DEV_ID,
    FLUX3_KLEIN_ID,
    TURBO_HERETIC_ID,
    TURBO_ID,
)
from openfill.workflow import fibo_trained_size

from .bridge import PCLayer

MEASURED = "2026-12-11"
# The models that carried the pictures on, best first: FIBO Edit on all seven (Turbo is the quick one; Dev rated like it
# as an editor), FLUX 3 Klein on five. An engine with none of them edits empty canvas as it edits anything else.
MODELS = (TURBO_ID, TURBO_HERETIC_ID, DEV_ID, DEV_HERETIC_ID, FLUX3_KLEIN_ID)
SHORT = {
    TURBO_ID: "FIBO Turbo",
    TURBO_HERETIC_ID: "FIBO Turbo",
    DEV_ID: "FIBO Dev",
    DEV_HERETIC_ID: "FIBO Dev",
    FLUX3_KLEIN_ID: "FLUX 3",
}
# What a model draws at: FIBO sizes its references to about one megapixel whatever it is sent; FLUX 3 Klein takes up
# to four and is never enlarged.
MEGAPIXELS = {FLUX3_KLEIN_ID: 4.0}
ONE_MEGAPIXEL = 1024 * 1024 / 1_000_000
# FIBO's own working size for a crop: a trained size of 0.9 to 1.1 megapixels, picked by the crop's shape. A part is
# planned by it, because going by one megapixel put a tall, thin crop at 0.86 of the picture's resolution, not 0.9.
WORKING = {model: fibo_trained_size for model in (TURBO_ID, TURBO_HERETIC_ID, DEV_ID, DEV_HERETIC_ID)}
# What each part runs with, whatever is saved: FIBO draws new content (Replace) on the crop chosen here; the new area
# is matched in tone to the picture across the old edge (a sky showed a step there); the soft edge is this module's
# own (``mask``), not Auto-feather's.
SETTINGS = {
    "fibo_edit_mode": "replace",
    "fibo_context_mode": "local",
    "fibo_boundary_match": False,
    "auto_feather": False,
    "edge_match": True,
}
# The second pass of a wide result: the same, redrawn over the draft (openfill.workflow.FIBO_REDRAW_DENOISE).
REDRAW = {**SETTINGS, "fibo_edit_mode": "redraw"}
# The models that can redraw over a draft, and so give both views. Any other gives the close view alone: FLUX 3 Klein
# draws at four megapixels, so its one crop is already wide at the picture's own pixels.
TWO_VIEWS = (TURBO_ID, TURBO_HERETIC_ID, DEV_ID, DEV_HERETIC_ID)
WIDE, CLOSE = "wide", "close"
# The wide view counts as one when its crop is this much longer across the band than the close one's. On a picture of
# about a megapixel both crops are the whole picture: the band is then drawn once and nothing is said of views.
MORE = 1.25

TOLERANCE = 2  # levels a pixel may differ from the canvas's fill colour and still be empty canvas
CLEAR = 8  # alpha under this is no picture at all
LEAST = 8  # a margin thinner than this (pixels) is not new canvas
SPAN = 0.5  # a band counts when the selection holds it along this much of its side...
SOLID = 0.9  # ...as a block: this much of its own box (a marquee or a wand's pick, not a spot drawn in it)
MOSTLY = 0.6  # and the edit is an outpaint when this much of the selection is such bands
# How far a part's selection reaches into the picture (and into the part painted before it), fading in over that reach:
# an eighth of the band's depth, within these limits. The model repaints that strip and the fade hides the join.
REACH = (16, 48)
# Picture shown beside a band: this many times the band's depth, within these limits (pixels), as far as the canvas goes.
RATIO = 2.0
BESIDE = (384, 1024)
# A part may be worked on at this much of the picture's resolution before the band is painted in more parts.
MIN_SCALE = 0.9
# The same three for a wide result's draft: more of the picture, at a scale the redraw makes up for.
DRAFT_RATIO = 4.0
DRAFT_BESIDE = (512, 1536)
DRAFT_SCALE = 0.5
# Selected empty canvas outside every band (a corner whose side was not selected with it) is said to be left when it
# is this share of the selection or more.
SPARE = 0.01
SPARE_NOTE = (
    "Part of the selected empty canvas was left as it is: a corner is painted with the area along the side "
    "beside it, so select that side too."
)
# A pass left a band empty when this much of it is within BLANK levels of the canvas's fill colour (of white or black
# where there was nothing at all). Blank results measured 0.76 and more; good ones 0.17 at most (a speech bubble).
EMPTY = 0.5
BLANK = 6
LAP = 256  # how much of the part painted before it a later part is shown (pixels along the band)
SHORTEST = 256  # no part is shorter than this along the band; a band too deep for that is painted in one, enlarged
CONTINUE = (
    "a seamless continuation of the picture: the same scene, style, lighting and perspective carried on into this area"
)
# Said with the result when the artist's words only asked for the outpaint. On the abstract illustration the model
# then drew plainer buildings than the picture's own; words for the new area ("patterned hillside, no buildings")
# made it carry the picture's own shapes on.
STEER = "To steer what it draws, type what the new area shows."
# Said where the results carry a view in their labels.
VIEWS = (
    "Results marked Wide were drawn with more of the picture in view: closer to its style, though something in it "
    "may turn up twice. Those marked Close saw only what is beside the new area."
)
# Words that ask for the outpaint itself and say nothing about what the new area shows.
_ASKED = re.compile(
    r"^\W*(?:please\s+)?(?:out[\s-]?paint(?:ing)?|un[\s-]?crop|extend|expand|continue|carry on|grow|fill(?:\s+in)?|complete)?"
    r"(?:\s+(?:the|this|my|in|out|into|with|more|of))*"
    r"(?:\s*(?:image|picture|photo|photograph|canvas|scene|background|drawing|painting|illustration|artwork|"
    r"(?:empty|blank|new|white|transparent|missing|selected)\s+(?:area|space|canvas|part|band|strip|side|edge)|"
    r"area|space|rest|edges?|sides?|borders?|selection))*\W*$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Band:
    """Empty canvas along one side of the picture that the selection holds: the side and its box on the canvas."""

    side: str  # "top", "bottom", "left" or "right"
    box: tuple[int, int, int, int]  # left, top, right, bottom

    @property
    def upright(self) -> bool:
        return self.side in ("left", "right")

    @property
    def depth(self) -> int:
        return self.box[2] - self.box[0] if self.upright else self.box[3] - self.box[1]

    @property
    def length(self) -> int:
        return self.box[3] - self.box[1] if self.upright else self.box[2] - self.box[0]


@dataclass(frozen=True)
class Found:
    """An edit of empty canvas: the canvas's size, the picture's box on it and the selected bands in painting order."""

    size: tuple[int, int]
    kept: tuple[int, int, int, int]
    bands: tuple[Band, ...]
    fill: tuple[int, int, int] | None = None  # the empty canvas's flat colour; None where there is nothing at all
    spare: int = 0  # selected pixels of empty canvas outside every band: they are not painted


@dataclass(frozen=True)
class Part:
    """One part of a band: the box it paints, how far its selection fades in beyond that box on the left, top, right
    and bottom, and the crop the model is shown (x, y, width, height)."""

    box: tuple[int, int, int, int]
    reach: tuple[int, int, int, int]
    context: tuple[int, int, int, int]
    scale: float  # the share of the picture's resolution the model works at (1.0: its own pixels or finer)


def short_label(model: str, name: str = "") -> str:
    return SHORT.get(model) or name or model


def megapixels(model: str) -> float:
    return MEGAPIXELS.get(model, ONE_MEGAPIXEL)


def working(model: str):
    """The model's own working size for a crop, as a function of its width and height; None where it goes by its
    megapixels alone."""
    return WORKING.get(model)


def _empty(visible: Image.Image, chosen: Image.Image) -> tuple[Image.Image, tuple[int, int, int] | None] | None:
    """The canvas's empty area (255): nothing at all, or the one flat colour the selection has at the canvas's rim; and
    that colour (None for nothing at all)."""
    rgba = visible if visible.mode == "RGBA" else visible.convert("RGBA")
    width, height = rgba.size
    rim = [
        (0, 0),
        (width - 1, 0),
        (0, height - 1),
        (width - 1, height - 1),
        (width // 2, 0),
        (width // 2, height - 1),
        (0, height // 2),
        (width - 1, height // 2),
    ]
    seen: dict[tuple[int, int, int] | None, int] = {}
    for point in rim:
        if chosen.getpixel(point):
            red, green, blue, alpha = rgba.getpixel(point)
            key = None if alpha < CLEAR else (red, green, blue)
            seen[key] = seen.get(key, 0) + 1
    if not seen:
        return None  # the selection reaches no edge of the canvas
    colour = max(seen, key=lambda key: seen[key])
    alpha = rgba.getchannel("A")
    clear = alpha.point(lambda value: 255 if value < CLEAR else 0)
    if colour is None:
        return clear, None
    solid = alpha.point(lambda value: 255 if value >= 255 - CLEAR else 0)
    return ImageChops.lighter(ImageChops.multiply(_near(rgba, colour, TOLERANCE), solid), clear), colour


def _near(picture: Image.Image, colour: tuple[int, int, int], levels: int) -> Image.Image:
    """Where ``picture`` is within ``levels`` of ``colour`` in every channel (255)."""
    red, green, blue = ImageChops.difference(picture.convert("RGB"), Image.new("RGB", picture.size, colour)).split()
    return ImageChops.lighter(ImageChops.lighter(red, green), blue).point(lambda value: 255 if value <= levels else 0)


def find(visible: Image.Image, selection: Image.Image | None) -> Found | None:
    """The bands of empty canvas ``selection`` holds on the canvas ``visible``, or None when the edit is not an
    outpaint: nothing is selected, the canvas is not grown (no flat or clear margin along a whole side), the selection
    is mostly picture, or it is a spot drawn inside the empty area rather than the area along a side."""
    if selection is None or selection.getbbox() is None or selection.size != visible.size:
        return None
    width, height = visible.size
    chosen = selection.point(lambda value: 255 if value >= 128 else 0)
    emptied = _empty(visible, chosen)
    if emptied is None:
        return None
    empty, fill = emptied
    kept = ImageChops.invert(empty).getbbox()
    if kept is None:
        return None  # nothing but empty canvas: there is no picture to carry on
    left, top, right, bottom = kept
    held = ImageChops.multiply(chosen, empty)
    # Top and bottom first, along the picture's own columns; then the sides over the whole height, corners included,
    # so a corner is painted with the band above or below it already there to carry on from.
    regions = (
        ("top", (left, 0, right, top), right - left),
        ("bottom", (left, bottom, right, height), right - left),
        ("left", (0, 0, left, height), height),
        ("right", (right, 0, width, height), height),
    )
    bands, area, outside = [], 0, 0
    for side, region, along in regions:
        if min(region[2] - region[0], region[3] - region[1]) < 1:
            continue
        part = held.crop(region)
        inner = part.getbbox()
        if inner is None:
            continue
        outside += part.histogram()[255]  # the regions together are everything outside the picture
        if min(region[2] - region[0], region[3] - region[1]) < LEAST:
            continue
        box = (region[0] + inner[0], region[1] + inner[1], region[0] + inner[2], region[1] + inner[3])
        band = Band(side, box)
        at_edge = {"top": box[1] == 0, "bottom": box[3] == height, "left": box[0] == 0, "right": box[2] == width}[side]
        selected = part.histogram()[255]
        if (
            at_edge
            and band.depth >= LEAST
            and band.length >= SPAN * along
            and selected >= SOLID * band.depth * band.length
        ):
            bands.append(band)
            area += selected
    if not bands or area < MOSTLY * chosen.histogram()[255]:
        return None
    return Found((width, height), kept, tuple(bands), fill, outside - area)


def _reach(depth: int) -> int:
    return max(REACH[0], min(REACH[1], round(depth / 8)))


def _scale(width: int, height: int, megapixel: float, sized) -> float:
    """The share of the picture's resolution a crop of this size is drawn at: by the model's own working size where
    it has one (``sized``: FIBO picks a trained size of 0.9 to 1.1 megapixels by the crop's shape), else by its
    megapixels."""
    if sized is None:
        return min(1.0, math.sqrt(megapixel * 1_000_000 / (width * height)))
    drawn = sized(width, height)
    return min(1.0, drawn[0] / width, drawn[1] / height)


def _band_parts(found: Found, band: Band, megapixel: float, draft: bool, sized) -> list[Part]:
    """The parts one band is painted in (``plan``)."""
    width, height = found.size
    ratio, limits, least = (DRAFT_RATIO, DRAFT_BESIDE, DRAFT_SCALE) if draft else (RATIO, BESIDE, MIN_SCALE)
    left, top, right, bottom = band.box
    reach = _reach(band.depth)
    across = height if not band.upright else width  # the canvas's size across the band
    beside = max(limits[0], min(limits[1], round(ratio * band.depth)))
    deep = min(across, band.depth + reach + beside)  # the crop's size across the band
    start, end = (top, bottom) if band.upright else (left, right)
    length = end - start

    def scale(over: int, along: int) -> float:
        """For a crop ``over`` pixels across the band and ``along`` pixels along it."""
        return _scale(over, along, megapixel, sized) if band.upright else _scale(along, over, megapixel, sized)

    count = 1
    if scale(deep, length) < least:
        count = next(
            (n for n in range(2, length // SHORTEST + 1) if scale(deep, math.ceil(length / n) + LAP) >= least), 1
        )
    if count == 1:
        # One part: with room to spare the model is shown more of the picture, up to its own megapixels and three
        # times as much as a band gets at the least (more only costs time), where that is still sharp enough.
        more = min(across, max(deep, min(int(megapixel * 1_000_000 / length), band.depth + reach + 3 * beside)))
        if more > deep and scale(more, length) >= least:
            deep = more
    step = math.ceil(length / count)
    parts: list[Part] = []
    for index in range(count):
        first, last = start + index * step, min(end, start + (index + 1) * step)
        shown = max(start, first - LAP) if index else first
        back = min(reach, first - shown) if index else 0  # fades in over the part painted before it
        if band.upright:
            box = (left, first, right, last)
            fade = (reach if band.side == "right" else 0, back, reach if band.side == "left" else 0, 0)
            x = 0 if band.side == "left" else width - deep
            context = (x, shown, deep, last - shown)
        else:
            box = (first, top, last, bottom)
            fade = (back, reach if band.side == "bottom" else 0, 0, reach if band.side == "top" else 0)
            y = 0 if band.side == "top" else height - deep
            context = (shown, y, last - shown, deep)
        parts.append(Part(box, fade, context, scale(deep, last - shown)))
    return parts


def plan(found: Found, megapixel: float, draft: bool = False, sized=None) -> list[Part]:
    """The parts to paint, in order, for a model that draws at ``megapixel`` megapixels (``sized``: its working size
    for a crop, where it has its own; see ``working``). A band is one part where its crop (the band and the picture
    beside it) is drawn at ``MIN_SCALE`` of the picture's resolution or better; a longer band is painted in parts
    along its length, each shown the end of the part before it. ``draft``: the parts of a wide result's first pass,
    with more of the picture in each and a coarser scale allowed."""
    return [part for band in found.bands for part in _band_parts(found, band, megapixel, draft, sized)]


def two_views(found: Found, megapixel: float, sized=None) -> bool:
    """Whether the wide view shows the model more of the picture than the close one does. On a small picture it does
    not: the close crop already takes in what the wide one would, and drawing the band twice would only cost time."""
    for band in found.bands:
        close = _band_parts(found, band, megapixel, False, sized)[0].context
        wide = _band_parts(found, band, megapixel, True, sized)[0].context
        across = 2 if band.upright else 3
        if wide[across] >= MORE * close[across]:
            return True
    return False


def _ramp(length: int, rising: bool) -> list[int]:
    """A smooth fade over ``length`` pixels, from next to nothing at the far end to 255 beside the painted box (never
    0: the selection's box is the painted box and the whole reach)."""
    values = []
    for index in range(length):
        t = (index + 0.5) / length
        values.append(max(1, round(255 * t * t * (3 - 2 * t))))
    return values if rising else values[::-1]


def mask(size: tuple[int, int], part: Part) -> Image.Image:
    """``part``'s selection on a canvas of ``size``: its box, and beyond the box a fade over the part's reach."""
    left, top, right, bottom = part.box
    west, north, east, south = part.reach
    chosen = Image.new("L", size, 0)
    chosen.paste(255, (left, top, right, bottom))
    for reach, rising, upright, at in (
        (west, True, True, (left - west, top)),
        (east, False, True, (right, top)),
        (north, True, False, (left, top - north)),
        (south, False, False, (left, bottom)),
    ):
        if reach <= 0:
            continue
        ramp = _ramp(reach, rising)
        if upright:  # a strip beside the box: the fade runs across it
            strip = Image.new("L", (reach, 1))
            strip.putdata(ramp)
            strip = strip.resize((reach, bottom - top), Image.NEAREST)
        else:
            strip = Image.new("L", (1, reach))
            strip.putdata(ramp)
            strip = strip.resize((right - left, reach), Image.NEAREST)
        chosen.paste(strip, at)
    return chosen


def views(model: str, variations: int) -> list[str]:
    """The view each result is drawn with: a model that can redraw over a draft alternates, the wide view first (it
    was the better of the two more often); any other has the close view alone."""
    if model not in TWO_VIEWS:
        return [CLOSE] * variations
    return [WIDE if number % 2 == 0 else CLOSE for number in range(variations)]


def view_label(model: str, view: str, name: str = "") -> str:
    """A result's label: the model, and before it the view where the model gives both. The view comes first because
    the panels cut a long label short under a thumbnail (to 11 characters with four results in a row)."""
    label = short_label(model, name)
    return f"{view.capitalize()} · {label}" if model in TWO_VIEWS else label


def left_empty(canvas: Image.Image, found: Found) -> bool:
    """Whether a pass left one of the bands as empty as it was: mostly the canvas's flat fill colour, or white or
    black where there was nothing at all."""
    colours = [found.fill] if found.fill is not None else [(255, 255, 255), (0, 0, 0)]
    for band in found.bands:
        part = canvas.crop(band.box).convert("RGB")
        for colour in colours:
            if _near(part, colour, BLANK).histogram()[255] >= EMPTY * part.width * part.height:
                return True
    return False


def described(prompt: str) -> str:
    """What the artist's words say the new area shows: "" for words that only ask for the outpaint."""
    words = " ".join(prompt.split())
    return "" if _ASKED.match(words) else words


def instruction(prompt: str) -> str:
    """The words a model gets for an outpaint: a continuation of the picture, and what the artist said it shows."""
    extra = described(prompt)
    return CONTINUE + (f". In it: {extra}" if extra else "")


def _pixels(layer: PCLayer) -> Image.Image:
    return Image.frombytes("RGBA", (layer.origin.width, layer.origin.height), layer.rgba).convert("RGB")


def painted(canvas: Image.Image, layer: PCLayer, chosen: Image.Image) -> Image.Image:
    """``canvas`` with a part's result on it, through the part's selection: what the next part carries on from."""
    box = (layer.origin.x, layer.origin.y, layer.origin.x + layer.origin.width, layer.origin.y + layer.origin.height)
    result = canvas.convert("RGBA")
    region = Image.composite(_pixels(layer), result.crop(box).convert("RGB"), chosen.crop(box))
    result.paste(region.convert("RGBA"), box[:2])
    return result


def merged(parts: list[tuple[Image.Image, PCLayer]], name: str, label: str = "") -> PCLayer:
    """One layer from a result's parts, each given with its selection: the parts laid over one another in the order
    they were painted, masked by all their selections together."""
    size = parts[0][0].size
    together = Image.new("L", size, 0)
    for chosen, _layer in parts:
        together = ImageChops.lighter(together, chosen)
    left, top, right, bottom = together.getbbox()
    origin = Rect(left, top, right - left, bottom - top)
    picture = Image.new("RGB", size)
    for chosen, layer in parts:
        box = (
            layer.origin.x,
            layer.origin.y,
            layer.origin.x + layer.origin.width,
            layer.origin.y + layer.origin.height,
        )
        # A part is laid in whole where nothing is yet, and through its fade where an earlier part is.
        region = Image.composite(
            _pixels(layer), picture.crop(box), chosen.crop(box).point(lambda value: 255 if value else 0)
        )
        earlier = Image.composite(_pixels(layer), picture.crop(box), chosen.crop(box))
        before = Image.new("L", size, 0)
        for other, _other in parts:
            if other is chosen:
                break
            before = ImageChops.lighter(before, other)
        region = Image.composite(earlier, region, before.crop(box).point(lambda value: 255 if value else 0))
        picture.paste(region, box[:2])
    rgba = picture.crop((left, top, right, bottom)).convert("RGBA")
    return PCLayer(
        None,
        name,
        origin,
        rgba.tobytes(),
        None,
        True,
        "pixels",
        0,
        0.0,
        together.crop((left, top, right, bottom)).tobytes(),
        None,
        label,
    )
