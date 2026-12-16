# OpenFill for PhotoCraft
# SPDX-License-Identifier: Apache-2.0
"""An extra Automatic edit for explicit pigment changes in one selection.

Dark fabric can have almost no hue to rotate. Map its lightness to a
colour ramp instead. For two named paints, identify both in the original
before replacing either, so a direct swap never repaints the first result.

When one pigment dominates a confident object selection, a monotone change
in hue, saturation and brightness can retain its wrinkles, printing and
lighting. Keep the original selection and falloff, even when a fringe
still carries some of the old colour.
"""

from __future__ import annotations

import colorsys
import re

from PIL import Image, ImageChops, ImageFilter

from openfill.geometry import Rect

from .bridge import PCLayer

# Only a supplement. Bound the canvas scan and every full-resolution temporary
# before cropping. Component analysis uses at most 80 x 80 cells.
MAX_CANVAS = 64 * 1024 * 1024
MAX_CROP = 3 * 1024 * 1024
MAX_SIDE = 4096
LABEL = "Local color"

PALETTE = {
    "red": (195, 20, 24),
    "orange": (233, 105, 13),
    "yellow": (227, 194, 13),
    "green": (27, 138, 56),
    "blue": (26, 86, 189),
    "teal": (14, 145, 141),
    "purple": (139, 61, 185),
    "pink": (228, 86, 153),
    "turquoise": (26, 184, 179),
    "cyan": (9, 192, 214),
    "magenta": (193, 29, 148),
    "brown": (131, 73, 39),
    "navy": (24, 36, 64),
    "navy blue": (24, 36, 64),
}
# Deliberately narrow. A finish, material, transparent object or picture-wide
# transformation needs other evidence. A part requires its own selection.
SKIP = {
    "nothing",
    "none",
    "no",
    "nobody",
    "neither",
    "nor",
    "nowhere",
    "nobody's",
    "else",
    "unless",
    "without",
    "colour",
    "color",
    "hue",
    "saturation",
    "shade",
    "lighting",
    "light",
    "shadows",
    "sky",
    "background",
    "foreground",
    "picture",
    "photo",
    "image",
    "canvas",
    "scene",
    "style",
    "tone",
    "texture",
    "pattern",
    "material",
    "finish",
    "mask",
    "selection",
    "subject",
    "object",
    "area",
    "part",
    "border",
    "trim",
    "handle",
    "glass",
    "visor",
    "eyes",
    "eye",
    "skin",
    "face",
    "hair",
    "logo",
    "print",
    "text",
    "lettering",
    "letters",
    "words",
    "design",
    "stripes",
    "line",
    "reflection",
    "shadow",
    "sole",
    "frame",
    "panel",
    "pocket",
    "button",
    "wheel",
    "window",
    "sleeve",
    "roof",
    "stripe",
    "rim",
    "lining",
    "tail",
    "tip",
    "edge",
    "highlights",
    "building",
    "floor",
    "wall",
    "collar",
    "pupil",
    "cuff",
    "buckle",
    "strap",
    "zipper",
    "lace",
    "spoke",
    "handlebar",
    "leg",
    "arm",
    "ear",
    "nose",
    "tooth",
    "teeth",
    "lip",
    "nail",
    "claw",
    "eyelid",
    "wing",
    "paw",
    "highlight",
    "stitch",
    "patch",
    "carpet",
    "left",
    "right",
    "top",
    "bottom",
    "second",
    "one",
    "both",
    "anything",
    "everything",
    "it",
    "them",
    "this",
    "that",
    "not",
    "never",
    "except",
    "replace",
    "retain",
    "add",
    "remove",
    "do",
    "change",
    "make",
    "lighter",
    "darker",
    "white",
    "black",
    "grey",
    "gray",
    "gold",
    "metal",
    "transparent",
    "clear",
    "glossy",
    "matte",
    "metallic",
    "leather",
    "wood",
    "denim",
    "silk",
    "velvet",
    "gradient",
    "bright",
    "dark",
    "shiny",
    "glowing",
    "me",
    "him",
    "her",
    "person",
    "people",
    "man",
    "woman",
    "child",
    "boy",
    "girl",
    "dog",
    "cat",
    "model",
    "animal",
    "head",
    "body",
    "expression",
    "colourize",
    "colorize",
    "letter",
    "water",
    "fire",
    "sea",
    "ocean",
    "sunlight",
    "day",
    "sun",
    "weather",
    "temperature",
    "season",
    "time",
    "contrast",
    "exposure",
    "filter",
    "clouds",
    "glow",
}
ADJECTIVE = {"bright", "dark", "light"}
COMPOUNDS = {
    "vending machine",
    "rain jacket",
    "coffee cup",
    "coffee mug",
    "water bottle",
    "wall tiles",
    "t-shirt",
    "running shoe",
    "baseball cap",
    "tote bag",
    "safety vest",
}


def _target(phrase):
    words = phrase.split()
    modifier = words.pop(0) if words and words[0] in ADJECTIVE else ""
    colour = " ".join(words)
    if colour not in PALETTE or (modifier and colour.startswith("navy")):
        return None
    return modifier, colour


def request(instruction):
    """Accept a whole, literal colour instruction. Never extract a colour token
    from a longer instruction and silently ignore the rest of that instruction."""
    if not isinstance(instruction, str) or len(instruction) > 180:
        return None
    text = " ".join(instruction.lower().replace("’", "'").split()).removesuffix(".")
    text = text.removeprefix("please ")
    direct = re.fullmatch(r"(?:change|turn|recolou?r|paint|dye|set) (.+?) to (.+)", text)
    simple = re.fullmatch(
        r"(?:make|paint|turn|recolou?r|dye) (.+?) ((?:(?:bright|dark|light) )?(?:navy blue|[a-z]+))", text
    )
    if not (direct or simple):
        return None
    subject, desired = (direct or simple).groups()
    subject = re.sub(r"^(?:the )?colou?r of ", "", subject)
    subject = re.sub(r"^(?:the|her|his|their|my|this|that|selected) ", "", subject)
    subject = re.sub(r"^(?:man's|woman's|boy's|girl's|person's) ", "", subject)
    subject = re.sub(r"(?:'s)? colou?r$", "", subject)
    source = ""
    if " from " in subject:
        subject, source = subject.split(" from ", 1)
        if source != "black" and source not in PALETTE:
            return None
    else:
        for colour in sorted((*PALETTE, "black"), key=len, reverse=True):
            if subject.startswith(colour + " "):
                subject, source = subject[len(colour) + 1 :], colour
                break
    if (
        subject in SKIP
        or subject.removesuffix("s") in SKIP
        or subject.removesuffix("es") in SKIP
        or subject in PALETTE
        or (subject not in COMPOUNDS and not re.fullmatch(r"[a-z]+", subject))
    ):
        return None
    if desired.endswith(" " + subject):
        desired = re.sub(r"^an? ", "", desired[: -(len(subject) + 1)])
    target = _target(desired)
    if not target or target[1] == source:
        return None
    return source, *target


# Distinct source families, in Pillow's 8-bit hue coordinates. Give green
# room for lime fabrics. Near a boundary we still require separated peaks.
_HUES = {
    "red": (-14, 10),
    "orange": (11, 25),
    "yellow": (26, 47),
    "green": (48, 111),
    "blue": (138, 181),
    "purple": (182, 215),
}
_WHITE = re.compile(
    r"[.,] (?:keep|preserve) (?:the )?white (?:logo|trim|straps?|stitching|buttons?|laces|lettering|collars?|cuffs?|piping|handles?|seams?)"
    r"(?: and (?:trim|straps?|stitching|buttons?|laces|lettering|collars?|cuffs?|piping|handles?|seams?))?(?: unchanged| intact)?$"
)


def _instructions(prompt):
    if not isinstance(prompt, str) or len(prompt) > 180:
        return None
    text = " ".join(prompt.lower().split()).removesuffix(".").removeprefix("please ")
    text = _WHITE.sub("", text)
    match = re.fullmatch(
        r"(?:change|turn|recolou?r) (?:the )?([a-z]+) on (.+?) to ([a-z]+)"
        r",? and (?:the )?([a-z]+) to ([a-z]+)",
        text,
    )
    if not match:
        one = request(text)
        return (one,) if one else None
    first, subject, new, second, other = match.groups()
    if first == second or first not in _HUES or second not in _HUES:
        return None
    # Apply the same checks on the subject and both colour names as for a single edit.
    a = request(f"change {subject} from {first} to {new}")
    b = request(f"change {subject} from {second} to {other}")
    return (a, b) if a and b else None


def _hsv(name):
    return tuple(round(255 * v) for v in colorsys.rgb_to_hsv(*(c / 255 for c in PALETTE[name])))


def _median(histogram):
    half = sum(histogram) / 2
    total = 0
    for value, pixels in enumerate(histogram):
        total += pixels
        if total >= half:
            return value


def _distance(hue, center):
    return (hue - center + 128) % 256 - 128


def _ramp(n, start, end):
    fraction = min(1, max(0, (n - start) / (end - start)))
    return round(255 * fraction * fraction * (3 - 2 * fraction))


def _step(channel, threshold):
    return channel.point([0] * threshold + [255] * (256 - threshold))


def _count(binary):
    return binary.histogram()[255]


def _one_piece(core):
    """Decline separate objects. Close small gaps on a coarse silhouette first."""
    reduced = core.reduce(max(1, (max(core.size) + 79) // 80))
    joined = _step(reduced, 90).filter(ImageFilter.MaxFilter(3))
    padded = Image.new("L", (joined.width + 2, joined.height + 2))
    padded.paste(joined, (1, 1))
    pixels = bytearray(padded.tobytes())
    count = pixels.count(255)
    while (start := pixels.find(255)) != -1:
        todo = [start]
        pixels[start] = 0
        size = 0
        while todo:
            index = todo.pop()
            size += 1
            for adjacent in (index - 1, index + 1, index - padded.width, index + padded.width):
                if pixels[adjacent]:
                    pixels[adjacent] = 0
                    todo.append(adjacent)
        if size >= count * 0.9:
            return True
    return False


def _curve(n, base, goal, dark):
    """Monotone exposure curve through black, the fabric midtone and white."""
    if base >= 248:  # near-clipped flat artwork has no highlight headroom
        return min(255, round(n * goal / base))
    gain = goal * (255 - base) / (base * (255 - goal))
    value = 255 * gain * n / (255 + (gain - 1) * n)
    if dark:
        value = 0.55 * value + 0.45 * n * goal / base
    return min(255, round(value))


def _relative_luma(hue, sat):
    rgb = colorsys.hsv_to_rgb(hue / 255, sat / 255, 1)
    return sum(v * k for v, k in zip(rgb, (0.299, 0.587, 0.114), strict=True))


def _outside(alpha, hue, center, sat, base_sat, chroma):
    """If the selected pigment runs well beyond the object, a strict edit
    would leave a conspicuous band or cut through the middle of the surface."""
    near = hue.point(lambda h: 255 if abs(_distance(h, center)) <= 9 else 0)
    vivid = ImageChops.darker(_step(sat, round(0.72 * base_sat)), _step(chroma, 26))
    return _spill(alpha, ImageChops.darker(near, vivid))


def _spill(alpha, pigment):
    scale = max(1, round(max(alpha.size) / 180))
    color = _step(pigment.reduce(scale), 128)
    region = _step(_step(alpha, 24).reduce(scale), 128)
    ring = ImageChops.subtract(region.filter(ImageFilter.MaxFilter(7)), region.filter(ImageFilter.MaxFilter(3)))
    return _count(ImageChops.darker(color, ring)) / max(1, _count(ring))


def _region(visible, selection):
    if (
        not isinstance(visible, Image.Image)
        or not isinstance(selection, Image.Image)
        or visible.mode not in ("RGB", "RGBA")
        or "transparency" in visible.info
        or selection.mode != "L"
        or visible.size != selection.size
        or visible.width * visible.height > MAX_CANVAS
    ):
        return None
    bounds = selection.getbbox()
    if not bounds:
        return None
    x1, y1, x2, y2 = bounds
    side = max(x2 - x1, y2 - y1)
    if side > MAX_SIDE:
        return None
    pad = max(5, round(side * 0.025))
    box = max(0, x1 - pad), max(0, y1 - pad), min(visible.width, x2 + pad), min(visible.height, y2 + pad)
    if (box[2] - box[0]) * (box[3] - box[1]) > MAX_CROP:
        return None
    if visible.mode == "RGBA":
        # Decline a substantially transparent canvas without allocating a canvas
        # alpha plane. Check every selected pixel on the actual crop below.
        sample = visible.resize((32, 32), Image.Resampling.NEAREST).getchannel("A")
        if sum(sample.histogram()[:250]) > 0.05 * 32 * 32:
            return None
    return box


def _from_black(rgb, alpha, chroma, core, count, modifier, new):
    """Use a monotone lightness curve through true black, the fabric and the white trim."""
    luma = rgb.convert("L")
    dark = ImageChops.invert(ImageChops.lighter(_step(chroma, 25), _step(luma, 103)))
    cloth = ImageChops.darker(core, dark)
    if _count(cloth) < 0.62 * count or not _one_piece(core) or _spill(alpha, dark) > 0.40:
        return None
    hist = luma.histogram(cloth)
    base = _median(hist)
    if not (10 <= base <= 71) or _median(chroma.histogram(cloth)) > 14:
        return None
    target = PALETTE[new]
    light = sum(v * k for v, k in zip(target, (0.299, 0.587, 0.114), strict=True))
    gain = {"bright": 1.12, "light": 1.35, "dark": 0.52}.get(modifier, 0.85)
    goal = min(108, base * 4, max(base + 9, gain * light))
    if modifier == "light":
        goal = min(136, base * 5, max(110, goal))

    def channel(level, colour):
        if level >= 180:
            return level
        # Pin the black point and taper the pigment smoothly towards white.
        scale = goal * (180 - base) / (base * (180 - goal))
        y = 180 * scale * level / (180 + (scale - 1) * level)
        weight = min(y / light, (255 - y) / (255 - light), (180 - level) / (180 - base))
        if modifier == "light":
            weight *= 0.60
        return round(y + (colour - light) * weight)

    # Keep white marks, bright specular reflections and saturated details in the source.
    gate = ImageChops.multiply(chroma.point(lambda n: _ramp(n, 32, 13)), luma.point(lambda n: _ramp(n, 180, 134)))
    support = ImageChops.multiply(alpha, gate)
    shifted = Image.merge("RGB", tuple(luma.point([channel(i, c) for i in range(256)]) for c in target))
    return shifted, support


def _two_paints(changes, alpha, core, count, eligible, histogram, hue, sat, val, chroma):
    """Both paints need a clear source. The disjoint gates apply the mask just once."""
    if sum(histogram) < count * 0.38 or not _one_piece(core):
        return None
    peaks = []
    for old, _, _ in changes:
        lo, hi = _HUES[old]
        peak = max(range(lo, hi + 1), key=lambda h: sum(histogram[(h + d) % 256] * (9 - abs(d)) for d in range(-8, 9)))
        peaks.append(peak)
    gap = abs(_distance(*peaks))
    if gap < 28:
        return None
    total = 0
    parts = []
    # A direct swap provides a reference under the very same lighting.
    # Measure both original colours before painting either one.
    samples = {}
    if changes[0][2] == changes[1][0] and changes[1][2] == changes[0][0]:
        for (old, _, _), peak in zip(changes, peaks, strict=True):
            family = hue.point(lambda n, p=peak: 255 if abs(_distance(n, p)) <= 13 else 0)
            samples[old] = _median(val.histogram(ImageChops.darker(eligible, family)))
    for (_, modifier, new), peak in zip(changes, peaks, strict=True):
        family = hue.point(lambda n, p=peak: 255 if abs(_distance(n, p)) <= 13 else 0)
        primary = ImageChops.darker(eligible, family)
        pixels = _count(primary)
        if pixels < max(96, 0.012 * count):
            return None
        total += pixels
        paint = _paint(
            alpha,
            primary,
            peak,
            hue,
            sat,
            val,
            chroma,
            modifier,
            new,
            minimum=pixels * 0.65,
            radius=min(23, gap // 2),
            explicit=True, sample=samples.get(new),
        )
        if paint is None:
            return None
        parts.append(paint)
    if total < 0.38 * count or total < 0.72 * sum(histogram):
        return None
    (left, first), (right, second) = parts
    left.paste(right, mask=_step(second, 1))
    return left, ImageChops.lighter(first, second)


def _transfer(rgb, alpha, changes):
    old, modifier, new = changes[0]
    core = _step(alpha, 210)
    count = _count(core)
    if count < 192:
        return None
    left, top, right, bottom = core.getbbox()
    # A marquee describes a place. Insufficient or too soft a selection
    # gives little evidence that the named object fills that place.
    if count >= (right - left) * (bottom - top) * 0.985 or count < 0.7 * _count(_step(alpha, 24)):
        return None
    hue, sat, val = rgb.convert("HSV").split()
    chroma = ImageChops.multiply(sat, val)
    if old == "black":
        return _from_black(rgb, alpha, chroma, core, count, modifier, new)
    colours = ImageChops.darker(_step(sat, 70), _step(chroma, 26))
    eligible = ImageChops.darker(colours, core)
    histogram = hue.histogram(eligible)
    if len(changes) == 2:
        return _two_paints(changes, alpha, core, count, eligible, histogram, hue, sat, val, chroma)
    if sum(histogram) < count * 0.6:
        return None
    # Circular, tapered mode. Saturated red often straddles the two ends of the histogram.
    center = max(range(256), key=lambda t: sum(histogram[(t + d) % 256] * (9 - abs(d)) for d in range(-8, 9)))
    family = hue.point(lambda v: 255 if abs(_distance(v, center)) <= 13 else 0)
    primary = ImageChops.darker(eligible, family)
    primary_count = _count(primary)
    coverage, purity = primary_count / count, primary_count / sum(histogram)
    if coverage < 0.6 or purity < 0.8:
        return None
    if not _one_piece(core):
        return None
    # Yellow-green and leaf green both count as green, including in deep shade.
    lime = old == "green" and _HUES[old][0] <= center <= _HUES[old][1]
    if old and not lime and abs(_distance(center, _hsv(old)[0])) > 15:
        return None
    return _paint(alpha, primary, center, hue, sat, val, chroma, modifier, new, minimum=0.5 * count, explicit=lime)


def _paint(alpha, primary, center, hue, sat, val, chroma, modifier, new, *, minimum, radius=23, explicit=False, sample=None):
    dest, goal_sat, reference = _hsv(new)
    if abs(_distance(dest, center)) <= 8:
        return None
    base_sat = _median(sat.histogram(primary))
    base_val = _median(val.histogram(primary))
    if base_sat < 92 or base_val < 42:
        return None
    outside = _outside(alpha, hue, center, sat, base_sat, chroma)
    if outside > 0.30:
        return None
    if modifier == "bright":
        reference, goal_sat = min(245, reference * 1.24), min(248, goal_sat * 1.06)
    elif modifier == "dark":
        reference = reference * 0.53
    elif modifier == "light":
        reference, goal_sat = 225, goal_sat * 0.49
    # Backlighting stays backlighting. Limit a requested bright pigment's lift.
    dark = new.startswith("navy") or modifier == "dark"
    weight = 0.77 if dark or modifier == "light" else 0.34
    goal = max(base_val * 0.46, min(base_val * 1.45, base_val + weight * (reference - base_val)))
    if modifier not in ("light", "bright"):
        # A constant peak when turning red to green can double luma.
        ratio = _relative_luma(center, base_sat) / _relative_luma(dest, goal_sat)
        goal *= max(0.65, min(1, ratio**0.52))
    # A hue-only match can turn bright yellow into ochre. Lift a severe
    # undershoot conservatively and keep the same smooth exposure curve.
    if sample is not None and sample >= 192 and reference >= 192 and goal < 0.75 * sample:
        goal = max(goal, min(0.90 * sample, base_val * 1.35))
    # Zero weight for neutral details and unrelated hues. Leave hard black and
    # white points fixed. Use the original matte exactly once, without growth.
    # The hue of a named dark paint still carries information in the shade.
    # Avoid a sharp transition to the original colour as the light falls off.
    dim = explicit and base_val < 100
    chroma_gate = (4, 14) if dim else (9, 24)
    sat_gate = (32, 77) if dim else (max(38, base_sat * 0.26), max(75, base_sat * 0.58))
    gate = ImageChops.multiply(
        hue.point(lambda n: _ramp(abs(_distance(n, center)), radius, 10)),
        ImageChops.multiply(
            sat.point(lambda n: _ramp(n, *sat_gate)),
            chroma.point(lambda n: _ramp(n, *chroma_gate)),
        ),
    )
    support = ImageChops.multiply(alpha, gate)
    if _count(_step(support, 128)) < minimum:
        return None
    shifted = Image.merge(
        "HSV",
        (
            hue.point(lambda n: round(dest + 0.23 * _distance(n, center)) % 256),
            sat.point(lambda n: min(255, round(goal_sat * (n / base_sat) ** 0.72))),
            val.point(lambda n: _curve(n, base_val, goal, dark)),
        ),
    ).convert("RGB")
    return shifted, support


def prefer_first(prompt: str, layer: PCLayer | None, selection: Image.Image | None) -> bool:
    """Offer a complete local repaint early. Keep small details and ordinary tints as alternatives."""
    if (
        layer is None
        or layer.label != LABEL
        or layer.mask_kind != "pixels"
        or not layer.mask
        or selection is None
        or selection.mode != "L"
    ):
        return False
    changes = _instructions(prompt)
    if not changes or (len(changes) == 1 and changes[0][0] != "black"):
        return False
    mask = Image.frombytes("L", layer.origin.size, layer.mask)
    area = sum(i * n for i, n in enumerate(selection.histogram()))
    painted = sum(i * n for i, n in enumerate(mask.histogram()))
    if not area or painted < area * (0.8 if len(changes) == 1 else 0.5):
        return False
    if len(changes) == 1:
        return True
    # Both destinations should be visible, not a tiny flag on a large object.
    targets = [_hsv(new)[0] for _, _, new in changes]
    if abs(_distance(*targets)) <= 16:
        return False
    painted_rgb = Image.frombytes("RGBA", mask.size, layer.rgba)
    mask.thumbnail((128, 128), Image.Resampling.NEAREST)
    sample = painted_rgb.resize(mask.size, Image.Resampling.NEAREST).convert("HSV")
    strong = ImageChops.darker(_step(mask, 160), _step(sample.getchannel("S"), 80))
    hist = sample.getchannel("H").histogram(strong)
    minimum = max(8, 0.10 * sum(mask.histogram()[160:]))
    return all(sum(hist[(t + d) % 256] for d in range(-8, 9)) >= minimum for t in targets)


def _missed_patch(source, support, goal, displayed):
    """Find concentrated remnants of the original pigment, including small handles."""
    alpha = support
    alpha.thumbnail((256, 256), Image.Resampling.NEAREST)

    def rgb(im):
        return im.resize(alpha.size, Image.Resampling.NEAREST).convert("RGB")

    before = rgb(source)
    local = Image.composite(rgb(goal), before, alpha).convert("HSV")
    before = before.convert("HSV")
    actual = rgb(displayed).convert("HSV")
    vivid = _step(alpha, 140)
    for image in (before, actual, local):
        vivid = ImageChops.darker(vivid, _step(image.getchannel("S"), 65))
    vivid = ImageChops.darker(vivid, _step(actual.getchannel("V"), 40))

    def same(other, radius):
        difference = ImageChops.difference(before.getchannel("H"), other.getchannel("H"))
        return difference.point([255 if min(i, 256 - i) <= radius else 0 for i in range(256)])

    missed = ImageChops.darker(vivid, ImageChops.subtract(same(actual, 14), same(local, 36)))
    # Isolated speckles, a mild shift, or one anti-aliased pixel are insufficient.
    # Require at least five matching pixels in a local 5x5 window.
    return _count(missed) >= 20 and missed.filter(ImageFilter.BoxBlur(2)).getextrema()[1] >= 51


def corrects_mapping(prompt: str, visible: Image.Image, local: PCLayer, rendered: PCLayer, *, selection=None) -> bool:
    """Compare requested pigments and check for visible patches of the old colour.

    A fast, confident preview can still tint metal or flatten a shoe's trim. Keep the
    rendered edit first unless a substantial part of a panel has the wrong hue.
    """
    from .removal_check import _composite_crop

    changes = _instructions(prompt)
    if not changes or not local.mask or local.label != LABEL or changes[0][0] in ("", "black"):
        return False
    if rendered.mask_kind != "pixels" or not rendered.mask or rendered.feather:
        return False
    box = local.origin
    if box.width * box.height > 4_000_000:
        return False
    bounds = (box.x, box.y, box.right, box.bottom)
    support = Image.frombytes("L", box.size, local.mask)
    if len(changes) == 1:
        # Ordinary tints stay alternatives unless a named, dominant pigment
        # was left behind. Keep black material and generic tints out of this test.
        if selection is None or selection.mode != "L" or selection.size != visible.size:
            return False
        area = sum(i * n for i, n in enumerate(selection.histogram()))
        if not area or sum(i * n for i, n in enumerate(support.histogram())) < 0.80 * area:
            return False
    coverage = support
    support = support.copy()
    support.thumbnail((160, 160), Image.Resampling.NEAREST)
    goal = Image.frombuffer("RGBA", box.size, local.rgba, "raw", "RGBA", 0, 1)
    wanted = goal.resize(support.size, Image.Resampling.NEAREST).convert("HSV")
    displayed = _composite_crop(visible, None, rendered, bounds)
    actual = displayed.resize(support.size, Image.Resampling.NEAREST).convert("HSV")
    h, s, v = wanted.split()
    good = ImageChops.darker(_step(support, 180), ImageChops.darker(_step(s, 80), _step(v, 45)))
    wrong = False
    for _, _, destination in changes:
        hue = _hsv(destination)[0]
        panel = ImageChops.darker(good, h.point([255 if abs(_distance(i, hue)) <= 10 else 0 for i in range(256)]))
        count = panel.histogram()[255]
        if count < 64:
            return False
        strong = ImageChops.darker(panel, _step(actual.getchannel("S"), 50))
        hues = actual.getchannel("H").histogram(strong)
        matched = sum(hues[(hue + i) % 256] for i in range(-24, 25))
        if matched < count * 0.90:
            wrong = True
    if len(changes) == 2 and wrong:
        return True
    return _missed_patch(visible.crop(bounds), coverage, goal, displayed)


def make_layer(visible: Image.Image, selection: Image.Image | None, prompt: str) -> PCLayer | None:
    """Return a hidden, uncommitted alternative for the original, unwidened selection.

    The caller keeps normal Automatic results and handles negative prompts and
    references. Only the pixel mask applies the selection. Never feather it again.
    """
    parsed = _instructions(prompt)
    if not parsed:
        return None
    box = _region(visible, selection)
    if box is None:
        return None
    alpha = selection.crop(box)
    # A two-color instruction also has to match two distinct source pigments.
    # Allow a close-up while keeping the original cap on uniform recolors.
    coverage_limit = 0.70 if len(parsed) == 2 else 0.45
    if sum(alpha.histogram()[210:]) > visible.width * visible.height * coverage_limit:
        return None
    source = visible.crop(box)
    if source.mode == "RGBA":
        # Some generated photos have scattered alpha dips. Do not paint over
        # holes, translucent material, or any pixel with appreciable opacity loss.
        opacity = source.getchannel("A")
        hist = opacity.histogram(alpha)
        if sum(hist[:255]):
            size = sum(hist)
            if (
                any(hist[:160])
                or 1000 * sum(hist[:240]) > size
                or 2 * sum((255 - i) * n for i, n in enumerate(hist)) > size
            ):
                return None
            alpha = ImageChops.darker(alpha, _step(opacity, 240))
    result = _transfer(source.convert("RGB"), alpha, parsed)
    if result is None:
        return None
    shifted, support = result
    region = support.getbbox()
    origin = Rect(box[0] + region[0], box[1] + region[1], region[2] - region[0], region[3] - region[1])
    # Straight RGB, opaque on edited pixels. Keep the original values even in
    # the transparent holes in the layer, including any source transparency.
    mask = support.crop(region)
    rgba = source.crop(region).convert("RGBA")
    changed = shifted.crop(region).convert("RGBA")
    changed.putalpha(rgba.getchannel("A"))
    rgba.paste(changed, (0, 0), _step(mask, 1))
    name = "Generative Fill: " + " ".join(prompt.split())[:48].strip()
    return PCLayer(
        None, name, origin, rgba.tobytes(), visible=False, mask_kind="pixels", mask=mask.tobytes(), label=LABEL
    )
