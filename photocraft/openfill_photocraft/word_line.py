# SPDX-License-Identifier: Apache-2.0
"""Give replacement lettering space between the old glyphs, within one line."""

import re
from itertools import pairwise

from PIL import ImageChops, ImageFilter, ImageStat

from . import local_text

NOTICE = "Automatic included the spaces between the selected letters so the new wording can fit."
_QUOTED = r"""(?:"[\w -]{1,28}"|'[\w -]{1,28}'|“[\w -]{1,28}”|‘[\w -]{1,28}’)"""
_LINE = re.compile(
    rf"(change|replace|switch|swap) (?:the )?(?:text|word|words|lettering) "
    rf"({_QUOTED}) (to|with|for) ({_QUOTED})[.!]?",
    re.IGNORECASE,
)


def _original(prompt):
    if "\n" in prompt or "\r" in prompt:
        return ""
    text = " ".join(prompt.split())
    match = _LINE.fullmatch(text)
    if match:
        verb, old, join, new = match.groups()
        if (verb.lower(), join.lower()) not in {
            ("change", "to"),
            ("replace", "with"),
            ("switch", "to"),
            ("swap", "for"),
            ("swap", "with"),
        }:
            return ""
        if old[1:-1] != new[1:-1] and new[1:-1].strip(" -"):
            return old[1:-1]
        return ""
    # A quoted object name by itself may be an object swap, not a request to edit a line.
    if re.search(r"\b(?:text|word|lettering)\b", text, re.IGNORECASE):
        pair = local_text.request(text)
        if pair and pair[0]:
            return pair[0]
    return ""


def _other_ink(rgb, ink, backdrop):
    """Refuse the line if unselected pixels contain a contrasting graphic or other print."""
    # Ignore the boundary of the letters. A single missed antialias pixel, or a little
    # grain in the paper, is different from a block of ink inside a counter or a gap.
    unusual = None
    for band, center in zip(rgb.split(), backdrop, strict=True):
        outliers = band.point([255 if abs(value - center) >= 64 else 0 for value in range(256)])
        unusual = outliers if unusual is None else ImageChops.lighter(unusual, outliers)
    clear = ImageChops.subtract(unusual, ink.filter(ImageFilter.MaxFilter(5)))
    return bool(clear.getbbox() and clear.filter(ImageFilter.MinFilter(3)).getbbox())


def space_for_letters(visible, selection, prompt):
    """Return an optional working matte. Never change the artist's own selection."""
    count = sum(c.isalnum() for c in _original(prompt))
    if count < 3 or selection.mode != "L" or visible.size != selection.size:
        return None
    core = selection.point([0] * 128 + [255] * 128)
    box = core.getbbox()
    if not box:
        return None
    left, top, right, bottom = box
    w, h = right - left, bottom - top
    if h < 10 or not 1.45 <= w / h <= 20 or not 0.25 <= w / (h * count) <= 1.6:
        return None
    if w * h > min(4_000_000, 0.35 * visible.width * visible.height):
        return None
    ink = core.crop(box)
    occupied = ink.histogram()[255]
    if not 0.14 <= occupied / (w * h) <= 0.76:
        return None
    # A partially painted mask may be an intentional blend or protection.
    if sum(selection.crop(box).histogram()[216:]) < 0.78 * occupied:
        return None

    # Reject several lines, isolated specks, widely spaced unrelated objects
    # and a continuous plaque. Kerned pairs can share columns.
    x, y = map(bytes, ink.getprojection())
    runs = [m.span() for m in re.finditer(b"\x01+", x) if len(m[0]) >= max(2, 0.035 * h)]
    if not max(3, count / 2) <= len(runs) <= count + 2:
        return None
    if (
        runs[0][0] > h * 0.08
        or w - runs[-1][1] > h * 0.08
        or any(b[0] - a[1] > h * 0.75 for a, b in pairwise(runs))
        or y.count(0) > h * 0.05
    ):
        return None
    tall = 0
    for start, end in runs:
        bounds = ink.crop((start, 0, end, h)).getbbox()
        if bounds[3] - bounds[1] >= 0.5 * h:
            tall += 1
    if tall < 0.75 * len(runs):
        return None

    picture = visible.crop(box).convert("RGBA")
    if picture.getchannel("A").getextrema()[0] < 250:
        return None
    rgb = picture.convert("RGB")
    inside = ImageStat.Stat(rgb, ink)
    outside = ImageStat.Stat(rgb, ink.point([255] + [0] * 255))
    differences = [abs(a - b) for a, b in zip(inside.mean, outside.mean, strict=True)]
    if max(differences) < max(72, 1.7 * max(outside.stddev), 1.7 * max(inside.stddev)):
        return None
    if _other_ink(rgb, ink, outside.median):
        return None
    # Only fill the spaces inside the original line, retaining its antialiased rim.
    result = selection.copy()
    result.paste(255, box)
    return result
