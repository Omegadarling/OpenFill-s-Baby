# SPDX-License-Identifier: Apache-2.0
"""Recover contact shadows and strongly matching projections missed by the selection model."""

from __future__ import annotations

from PIL import Image, ImageChops, ImageFilter, ImageStat

from .local_removal import grow_support
from .pieces import pieces


def _penumbra(picture, chosen, core, extent):
    """Follow the dimmer surface out from a confirmed contact region into its soft edge."""
    width, height = chosen.size
    left, top, right, bottom = core.getbbox()
    reach = min(36, round(0.30 * extent))
    low, high = max(0, top - reach), min(height, bottom + reach)
    blurred = picture.filter(ImageFilter.BoxBlur(3))
    pixels = blurred.load()
    candidates = Image.new("L", chosen.size)
    dst = candidates.load()
    # Look farther out than the strips used for the initial, darker shadow.
    # These eight columns on either edge are clear of the subject by construction.
    for y in range(low, high):
        rim = [pixels[x, y] for x in range(8)] + [pixels[x, y] for x in range(width - 8, width)]
        channels = list(zip(*rim, strict=True))
        if any(abs(sum(c[:8]) - sum(c[8:])) > 8 * 64 for c in channels):
            continue
        ref = [sum(c) / len(c) for c in channels]
        total = sum(ref)
        if total < 150:
            continue
        for x in range(max(8, left - reach), min(width - 8, right + reach)):
            p = pixels[x, y]
            ratio = sum(p) / total
            if 0.20 < ratio < 0.86 and max(abs(p[i] - ratio * ref[i]) for i in range(3)) < 24:
                dst[x, y] = 255

    candidates = ImageChops.subtract(candidates, chosen)
    candidates = ImageChops.darker(candidates, grow_support(core, reach))
    expanded = core
    for region in pieces(candidates, touching=core):
        expanded = ImageChops.lighter(expanded, region)
    # An entire dark floor can connect to the silhouette. Keep the original
    # support if the new inference would dominate or cover most of the frame.
    area = chosen.histogram()[255]
    if expanded.histogram()[255] > 0.90 * area:
        return core
    # A floorboard or a neighbouring object can connect at the side.
    # Require most of the extension beneath the subject and a fade
    # towards the background, measured on the original, unblurred image.
    extra = ImageChops.subtract(grow_support(expanded, 3), grow_support(core, 3))
    extra = ImageChops.subtract(extra, chosen)
    count = extra.histogram()[255]
    x, _, right, _ = chosen.getbbox()
    if count < 0.02 * area or extra.crop((x, 0, right, height)).histogram()[255] * 2 < count:
        return core
    light = picture.convert("L")
    if ImageStat.Stat(light, extra).mean[0] < ImageStat.Stat(light, core).mean[0] + 8:
        return core
    return expanded


def footprint(visible, selection):
    """Compare the surface on both sides, row by row, to avoid crossing a horizon."""
    if min(selection.size) < 96:
        return None
    if "A" in visible.getbands() and visible.getchannel("A").getextrema()[0] < 255:
        return None
    scale = min(1, 288 / max(selection.size))
    size = tuple(max(1, round(n * scale)) for n in selection.size)
    reduced = selection.resize(size, Image.Resampling.BOX)
    chosen = reduced.point([0] * 128 + [255] * 128)
    area = chosen.histogram()[255]
    sure = reduced.histogram()
    if sum(sure[224:]) < 0.9 * area:
        return None
    if not 0.08 <= area / (size[0] * size[1]) <= 0.45:
        return None
    left, top, right, bottom = chosen.getbbox()
    width, height = right - left, bottom - top
    if bottom + 6 > size[1] or width < 48 or height < 32 or area < width * height * 0.34:
        return None
    extent = min(width, height)
    margin = min(left, size[0] - right)
    if margin < 10:
        return None
    clearance = min(margin - 6, max(4, width // 10))
    band = min(margin - clearance, 12)
    start, end = left - clearance, right + clearance
    picture = visible.resize(size, Image.Resampling.BOX).convert("RGB")
    smooth = picture.filter(ImageFilter.BoxBlur(2))
    pixels = smooth.load()
    shadow = Image.new("L", size)
    dst = shadow.load()
    close = grow_support(chosen, 2)
    exclude = close.load()
    # Only extend over a darker version of the same material. Both strips
    # must agree. Compare colour after factoring out the change in light.
    for y in range(bottom - height // 3, min(size[1], bottom + round(0.30 * extent))):
        flank = [pixels[x, y] for x in range(start - band, start)] + [pixels[x, y] for x in range(end, end + band)]
        channels = list(zip(*flank, strict=True))
        if any(max(c) - min(c) > 50 for c in channels):
            continue
        red, green, blue = [sum(c) / len(c) for c in channels]
        total = red + green + blue
        if total < 150:
            continue
        for x in range(start, end):
            if exclude[x, y]:
                continue
            a, b, c = pixels[x, y]
            ratio = (a + b + c) / total
            if not 0.10 < ratio < 0.84:
                continue
            if max(abs(a - ratio * red), abs(b - ratio * green), abs(c - ratio * blue)) <= 20:
                dst[x, y] = 255
    # Keep a substantial contact with the foot of the subject. A detached
    # shadow, a line crossing the scene or one isolated speck is ambiguous.
    touching = grow_support(chosen, 5)
    contact = ImageChops.subtract(close, chosen)
    light = picture.convert("L")
    shadow = shadow.filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.MinFilter(5))
    out = Image.new("L", size)
    for piece in pieces(shadow, touching=touching):
        count = piece.histogram()[255]
        if count < 0.015 * area:
            continue
        x, _, x2, y2 = piece.getbbox()
        if y2 < bottom or x2 - x < width * 0.12:
            continue
        if ImageChops.darker(piece, touching).histogram()[255] < 0.35 * (x2 - x):
            continue
        # A separate dark object can touch the blurred footprint across a
        # gap. A contact shadow should be at least as dark at the edge.
        seam = ImageChops.darker(grow_support(piece, 3), contact)
        if seam.histogram()[255] < 0.35 * (x2 - x):
            continue
        if ImageStat.Stat(light, seam).mean[0] > ImageStat.Stat(light, piece).mean[0] + 8:
            continue
        out = ImageChops.lighter(out, piece)
    if not 0.035 * area <= out.histogram()[255] <= 0.42 * area:
        return None
    expanded = grow_support(out, 3)
    if ImageChops.lighter(chosen, expanded).histogram()[255] > size[0] * size[1] * 0.50:
        return None
    softer = _penumbra(picture, chosen, out, extent)
    if softer is not out:
        wider = grow_support(softer, 3)
        # Soften the illumination estimate, never the ownership of a neighbouring
        # object. Keep the new fringe away from abrupt colour or detail changes
        # that entered it only through smoothing or dilation.
        detail = ImageChops.difference(picture, picture.filter(ImageFilter.BoxBlur(3)))
        r, g, b = detail.split()
        edges = ImageChops.lighter(ImageChops.lighter(r, g), b).point([0] * 41 + [255] * 215)
        wider = ImageChops.lighter(expanded, ImageChops.subtract(wider, grow_support(edges, 2)))
        if ImageChops.lighter(chosen, wider).histogram()[255] <= size[0] * size[1] * 0.50:
            expanded = wider
    return ImageChops.lighter(selection, expanded.resize(selection.size, Image.Resampling.BILINEAR))


def _same_surface(rgb, chosen, dark, expanded):
    """The proposed shadow and its fringe must keep the wall's hue and some of its texture."""
    clear = grow_support(chosen, 1)
    change = ImageChops.subtract(expanded, clear)
    flank = ImageChops.subtract(grow_support(dark, 7), ImageChops.lighter(expanded, clear))
    if flank.histogram()[255] < 80:
        return False
    colours = rgb.convert("YCbCr")
    lit = ImageStat.Stat(colours, flank)
    dim = ImageStat.Stat(colours, dark)
    if min(lit.median[0], dim.median[0]) < 10 or not 0.18 <= dim.median[0] / lit.median[0] <= 0.65:
        return False
    # Reject a mixture of materials or a differently coloured detail anywhere
    # the extra mask would cover. A dark patch of solid paint is suspect too.
    bounds = ImageStat.Stat(colours, change).extrema
    for band in (1, 2):
        if max(lit.stddev[band], dim.stddev[band]) > 7:
            return False
        if any(abs(value - lit.median[band]) > 18 for value in bounds[band]):
            return False
    luma = colours.getchannel(0)
    detail = ImageChops.difference(luma, luma.filter(ImageFilter.BoxBlur(1)))
    texture = ImageStat.Stat(detail, flank).mean[0]
    inside = ImageStat.Stat(detail, dark).mean[0]
    return texture >= 2 and 0.15 * texture <= inside <= 0.85 * texture


def _matches_projection(chosen, outside, dark):
    """A cast on a vertical surface should follow the silhouette, even where it bends."""
    left, top, right, _ = chosen.getbbox()
    x, _, end, _ = dark.getbbox()
    direction = 1 if x + end > left + right else -1
    observed = dark.histogram()[255]
    # Bounded search at 160 pixels. Only compare the part visible outside the subject.
    for offset in range(2, round(0.6 * (right - left)), 3):
        for slope in (0, 0.08, 0.16, 0.24):
            for stretch in (1, 1.1, 1.2):
                for down in (0, 3, 6, 9):
                    transform = (1, -direction * slope, direction * (slope * top - offset),
                                 0, 1 / stretch, top - (top + down) / stretch)
                    projected = chosen.transform(chosen.size, Image.Transform.AFFINE, transform)
                    exposed = ImageChops.darker(projected, outside)
                    expected = exposed.histogram()[255]
                    common = ImageChops.darker(dark, exposed).histogram()[255]
                    if common >= 0.8 * max(observed, expected) and 2 * common >= 0.84 * (observed + expected):
                        return True
    return False


def projected(visible, selection, notes):
    """One missed, closely attached projection of an upright object on a textured wall."""
    if min(selection.size) < 160:
        return None
    # A matte shared by multiple subjects cannot establish shadow ownership.
    for note in notes:
        rows = note.get("each", ())
        if len(rows) > 1 or any(row.get("counted") != "whole" for row in rows):
            return None
    scale = 160 / max(selection.size)
    width, height = size = tuple(max(1, round(v * scale)) for v in selection.size)
    small = selection.resize(size, Image.Resampling.BOX)
    chosen = small.point([0] * 128 + [255] * 128)
    area = chosen.histogram()[255]
    if not 0.04 <= area / (width * height) <= 0.25 or sum(small.histogram()[224:]) < 0.9 * area:
        return None
    left, top, right, bottom = chosen.getbbox()
    w, h = right - left, bottom - top
    if h < height / 2 or w >= h or area > 0.8 * w * h or min(left, top, width - right, height - bottom) < 2:
        return None
    if len(pieces(chosen, block=1, most=2)) != 1:
        return None
    if "A" in visible.getbands() and visible.getchannel("A").getextrema()[0] < 255:
        return None
    rgb = visible.resize(size, Image.Resampling.BOX).convert("RGB")
    light = rgb.convert("L").filter(ImageFilter.BoxBlur(1))
    outside = ImageChops.invert(grow_support(chosen, 1))
    threshold = 0.47 * ImageStat.Stat(light, outside).median[0]
    dim = ImageChops.darker(light.point(lambda v: 255 if v < threshold else 0), outside)
    adjacent = pieces(dim, touching=grow_support(chosen, 3), block=2)
    candidates = [piece for piece in adjacent if piece.histogram()[255] >= 0.25 * area]
    if len(candidates) != 1:
        return None
    dark = candidates[0]
    x, y, end, foot = dark.getbbox()
    if min(x, y, width - end, height - foot) <= 3 or foot - y < h * 0.55:
        return None
    if abs(foot - bottom) > 0.3 * h or abs(top - y) > 0.3 * h:
        return None
    expanded = grow_support(dark, 3)
    if ImageChops.lighter(chosen, expanded).histogram()[255] > min(2.3 * area, 0.45 * width * height):
        return None
    if not _same_surface(rgb, chosen, dark, expanded) or not _matches_projection(chosen, outside, dark):
        return None
    return expanded.resize(selection.size, Image.Resampling.BILINEAR)
