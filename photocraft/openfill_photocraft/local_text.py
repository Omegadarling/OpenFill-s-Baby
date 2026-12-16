# OpenFill for PhotoCraft
# SPDX-License-Identifier: Apache-2.0
"""An optional text layer for one isolated word in block capitals.

Work on the original selection. It may trace individual strokes, or cover
a whole sign. Fill gaps only where the new lettering needs them, within
the old line. The caller handles negative prompts, references and repeats.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from statistics import median

from PIL import (
    Image,
    ImageChops,
    ImageColor,
    ImageDraw,
    ImageFilter,
    ImageFont,
    ImageStat,
)

from openfill.geometry import Rect

from .bridge import PCLayer

LABEL = "Local text"

# Block capitals only. Require balanced quotes and consume the whole instruction.
_LITERAL = r"""(?:[A-Z]{2,14}|'[A-Z]{2,14}'|"[A-Z]{2,14}"|‘[A-Z]{2,14}’|“[A-Z]{2,14}”)"""
_NAMED = re.compile(
    rf"(?i:(change|replace|swap|switch) (?:(?:the )?(word|text|lettering) )?)({_LITERAL})"
    rf"(?i: (to|with|for) (?:(?:the )?word )?)({_LITERAL})\.?",
    re.ASCII,
)
_SIGN_TEXT = r"(?:the )?(?:text|lettering|wording|word) (?:of|on) (?:the )?sign"
_SIGN = re.compile(
    rf"(?i:(?:(?:change|edit|update) {_SIGN_TEXT} to |replace {_SIGN_TEXT} with )(?:(?:the )?word )?"
    rf"|(?:change|edit|update) (?:the )?sign to (?:read|say) |make (?:the )?sign (?:read|say) )({_LITERAL})\.?",
    re.ASCII,
)


def request(prompt: str) -> tuple[str | None, str] | None:
    """Accept one literal word substitution, never partial instructions or styling."""
    text = prompt.strip()
    if len(text) > 160 or not text.isprintable():
        return None
    text = re.sub(r"(?i)^please +", "", text)
    quotes = "\"'‘’“”"
    if match := _NAMED.fullmatch(text):
        action, subject, source, join, target = match.groups()
        if not subject and (source[0] not in quotes or target[0] not in quotes):
            return None
        if (action.lower(), join.lower()) not in {
            ("change", "to"),
            ("replace", "with"),
            ("swap", "for"),
            ("swap", "with"),
            ("switch", "to"),
        }:
            return None
        old, new = source.strip(quotes), target.strip(quotes)
        if old != new and len(old) >= 3 and (target[0] in quotes or new not in _STYLES):
            return old, new
    if match := _SIGN.fullmatch(text):
        target = match[1]
        if target[0] in quotes or text[: match.start(1)].lower().endswith(("word ", "say ", "read ")):
            return None, target.strip(quotes)
        # An unnamed line plus a colour or a type style can mean restyling.
        if target.lower() not in ImageColor.colormap and target not in _STYLES:
            return None, target
    return None


_STYLES = frozenset(
    [
        "BOLD",
        "BOLDER",
        "BOLDEST",
        "BOLDFACE",
        "HEAVIER",
        "OUTLINED",
        "UNDERLINE",
        "UNDERLINED",
        "ITALICIZED",
        "ITALICISED",
        "STRIKETHROUGH",
        "TRANSPARENT",
        "ITALIC",
        "ITALICS",
        "ROMAN",
        "BIGGER",
        "LARGER",
        "SMALLER",
        "TALLER",
        "LIGHTER",
        "DARKER",
        "BRIGHTER",
        "THINNER",
        "THICKER",
        "OUTLINE",
        "SERIF",
        "SANS",
        "UPPERCASE",
        "LOWERCASE",
    ]
)


def _fonts():
    # Check a few common installed faces without scanning font folders.
    roots = {
        Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts": ("arialbd", "arial", "ariblk", "timesbd", "times"),
        Path("/System/Library/Fonts/Supplemental"): (
            "Arial Bold",
            "Arial",
            "Arial Black",
            "Times New Roman Bold",
            "Times New Roman",
        ),
        Path("/usr/share/fonts/truetype/dejavu"): (
            "DejaVuSans-Bold",
            "DejaVuSans",
            "DejaVuSerif-Bold",
            "DejaVuSerif",
        ),
    }
    for root, names in roots.items():
        for name in names:
            path = root / (name + ".ttf")
            try:
                if path.is_file():
                    yield path
            except OSError:
                continue


def _render(text, font):
    x, y, r, b = font.getbbox(text)
    image = Image.new("L", (r - x, b - y))
    ImageDraw.Draw(image).text((-x, -y), text, fill=255, font=font)
    return image.crop(image.getbbox())


def _fraction(mask):
    return ImageStat.Stat(mask).mean[0] / 255


def _letters(ink, old):
    # Every column run must look like a capital on the same baseline.
    box = ink.getbbox()
    if not box:
        return None
    line = ink.crop(box)
    x, y = line.getprojection()
    h = line.height
    if h < 22 or not all(y) or line.width < h * 1.8:
        return None
    runs = list(re.finditer(b"\x01+", bytes(x)))
    if not 3 <= len(runs) <= 14 or (old and len(old) != len(runs)):
        return None
    glyphs = []
    last = 0
    for index, run in enumerate(runs):
        x0, r = run.span()
        glyph = line.crop((x0, 0, r, h))
        if (
            x0 - last > 0.45 * h
            or not 0.085 * h <= r - x0 <= 1.35 * h
            or glyph.getbbox()[3] - glyph.getbbox()[1] < 0.88 * h
            or not 0.14 <= _fraction(glyph) <= (1 if old and old[index] == "I" else 0.83)
        ):
            return None
        last = r
        glyphs.append(glyph)
    return glyphs


def _fit(old, new, line, glyphs):
    # Match the specified original one glyph at a time so tracking can vary.
    # With an unnamed source, estimate the weight by comparing ink coverage.
    def norm(g):
        g = g.point(lambda n: 255 if n >= 128 else 0)
        return g.crop(g.getbbox()).resize((32, 40), Image.Resampling.BOX)

    originals = [norm(g) for g in glyphs]
    # Each capital should be connected. Protect small marks between strokes.
    for glyph in originals:
        silhouette = glyph.point(lambda x: 255 if x > 127 else 0)
        edge = silhouette.tobytes().find(b"\xff")
        if edge < 0:
            return None
        ImageDraw.floodfill(silhouette, (edge % 32, edge // 32), 0)
        if silhouette.getbbox():
            return None
    count = len(glyphs)
    if not old and max(_fraction(ImageChops.difference(originals[0], g)) for g in originals) < 0.2:
        return None
    best = None
    compare = old or new
    for path in _fonts():
        try:
            font = ImageFont.truetype(path, 96)
            errors = []
            if count == len(compare):
                errors = [
                    _fraction(ImageChops.difference(g, norm(_render(c, font))))
                    for g, c in zip(originals, compare, strict=True)
                ]
                # Allow raster differences, while rejecting one unusually poor match.
                fits = max(errors) <= min(0.17, median(errors) + 0.08)
                if not old and fits:
                    return None
                if old and not fits:
                    continue
            if old:
                score = sum(errors) / count
                exemplar = _render(old, font)
            else:
                exemplar = _render("HANES", font)
                score = abs(_fraction(exemplar) - _fraction(line))
            if score < 0.13 and (not best or score < best[0]):
                best = score, path, exemplar.width / exemplar.height * (count / len(old or "HANES"))
        except (ImportError, OSError, ValueError):
            continue
    if not best:
        return None
    _, path, reference = best
    h = line.height
    if not 0.55 <= line.width / h / reference <= 1.4:
        return None
    font = ImageFont.truetype(path, min(768, h * 2))
    letters = _render(new, font)
    needed = round(line.width * letters.width / letters.height / reference)
    if needed > 1.35 * line.width:
        return None
    width = min(needed, line.width)
    return letters.resize((width, h), Image.Resampling.LANCZOS)


def _distance(image, color):
    r, g, b = ImageChops.difference(image, Image.new("RGB", image.size, color)).split()
    return ImageChops.lighter(r, ImageChops.lighter(g, b))


def _replace(image, selected, old, new):
    # Estimate paper from the clear rim and ink from contrasting pixels.
    rim = Image.new("L", image.size, 255)
    rim.paste(0, (3, 3, image.width - 3, image.height - 3))
    bg = tuple(ImageStat.Stat(image, rim).median)
    delta = _distance(image, bg)
    strong = delta.point(lambda n: 255 if n >= 85 else 0)
    if not 0.05 <= _fraction(strong) <= 0.7:
        return None
    fg = tuple(ImageStat.Stat(image, strong).median)
    contrast = max(abs(a - b) for a, b in zip(fg, bg, strict=True))
    if contrast < 100:
        return None
    ink = delta.point(lambda n: 255 if n > contrast * 0.5 else 0)
    core = ink.filter(ImageFilter.MinFilter(3))
    if not core.getbbox() or ImageChops.darker(core, rim).getbbox():
        return None
    x0, t, r, b = core.getbbox()
    if r - x0 < 0.5 * image.width or b - t < 0.3 * image.height:
        return None
    chosen = ImageStat.Stat(selected, core)
    if chosen.mean[0] < 247 or chosen.extrema[0][0] < 128:
        return None
    # Reject other colours, busy texture and mixed objects. Exempt antialias pixels.
    ground = ImageChops.invert(ink).filter(ImageFilter.MinFilter(5))
    for distance, area, limit in ((delta, ground, 14), (_distance(image, fg), core, 17)):
        if not area.getbbox() or ImageStat.Stat(distance, area).mean[0] > limit:
            return None
        # Check local patches too. A tiny unrelated mark can disappear in the mean.
        if ImageChops.darker(distance, area).filter(ImageFilter.MinFilter(5)).getextrema()[1] > 36:
            return None
    line = ink
    glyphs = _letters(line, old)
    if not glyphs:
        # Ignore isolated specks on weathered signs only if the edit can leave them intact.
        line = core.filter(ImageFilter.MaxFilter(3))
        if _fraction(ImageChops.difference(line, ink)) > 0.002:
            return None
        glyphs = _letters(line, old)
    if not glyphs:
        return None
    box = line.getbbox()
    replacement = _fit(old, new, line.crop(box), glyphs)
    if not replacement:
        return None

    def field(support, color):
        # Interpolate bare paper (or solid ink) across the line at two scales.
        material = image.copy()
        material.putalpha(support)
        result = Image.new("RGB", (1, 1), color)
        for div in (4, 16):
            step = max(5, replacement.height // div)
            size = (max(1, image.width // step), max(1, image.height // step))
            samples = material.resize(size, Image.Resampling.BOX)
            result = result.resize(size, Image.Resampling.BILINEAR)
            result.paste(samples, (0, 0), samples.getchannel("A").point(lambda v: min(255, v * 2)))
        return result.resize(image.size, Image.Resampling.BILINEAR)

    # Three pixels cover antialiasing and ringing. Keep all other paper intact.
    erase = line.filter(ImageFilter.MaxFilter(7))
    result = image.copy()
    result.paste(field(ImageChops.invert(erase), bg), (0, 0), erase)
    new_ink = Image.new("L", image.size)
    new_ink.paste(replacement, ((box[0] + box[2] - replacement.width) // 2, box[1]))
    if ImageChops.darker(ImageChops.subtract(ink, erase), new_ink).getbbox():
        return None
    result.paste(field(core.filter(ImageFilter.MinFilter(5)), fg), (0, 0), new_ink)
    dr, dg, db = ImageChops.difference(image, result).split()
    changed = ImageChops.lighter(dr, ImageChops.lighter(dg, db)).point(lambda x: 255 if x else 0)
    return result, changed


def make_layer(visible: Image.Image, selection: Image.Image | None, prompt: str) -> PCLayer | None:
    """Return a hidden, uncommitted alternative with its own exact pixel mask."""
    parsed = request(prompt)
    if (
        not parsed
        or visible.mode not in ("RGB", "RGBA")
        or selection is None
        or selection.mode != "L"
        or selection.size != visible.size
        or visible.width * visible.height > 64 * 1024 * 1024
    ):
        return None
    region = selection.getbbox()
    if not region:
        return None
    x, y, r, b = region
    if (r - x) * (b - y) > min(2 * 1024 * 1024, 0.45 * visible.width * visible.height) or max(r - x, b - y) > 3072:
        return None
    cropped = selection.crop(region)
    bounds = cropped.point(lambda n: 255 if n >= 128 else 0).getbbox()
    if not bounds:
        return None
    x0, t, r, b = bounds
    h = b - t
    if h < 22 or r - x0 < 1.4 * h:
        return None
    # First require a clear rim outside the selection. A filled marquee may
    # contain a border. Try a second, inset rim confined to the sign itself.
    pads = [-max(5, min(16, h // 10))]
    if _fraction(cropped.crop(bounds)) > 0.85:
        pads.append(round(0.145 * h))
    for pad in pads:
        box = (x + x0 + pad, y + t + pad, x + r - pad, y + b - pad)
        if min(box[:2]) < 0 or box[2] > visible.width or box[3] > visible.height:
            continue
        source = visible.crop(box)
        if source.mode == "RGBA" and source.getchannel("A").getextrema()[0] < 255:
            continue
        try:
            found = _replace(source.convert("RGB"), selection.crop(box), *parsed)
        except (ImportError, OSError, ValueError):
            continue
        if found:
            after, mask = found
            patch = mask.getbbox()
            if patch:
                x0, t, r, b = patch
                origin = Rect(box[0] + x0, box[1] + t, r - x0, b - t)
                return PCLayer(
                    None,
                    "Generative Fill: " + prompt.strip()[:48],
                    origin,
                    after.crop(patch).convert("RGBA").tobytes(),
                    visible=False,
                    mask_kind="pixels",
                    mask=mask.crop(patch).tobytes(),
                    label=LABEL,
                )
    return None
