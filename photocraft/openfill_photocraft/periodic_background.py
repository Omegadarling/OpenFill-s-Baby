# SPDX-License-Identifier: Apache-2.0
"""Conservative continuation of an exposed print, angled seam or tile through a large hole."""

from __future__ import annotations

import math

from PIL import Image, ImageChops, ImageOps, ImageStat

from .local_removal import grow_support

_GUARD = 2
_MAX_ERROR = 6


def _scan_period(scan, limit):
    """Find the shortest strong repeat shared by the sampled rows at native pixel spacing."""
    width, height = scan.size
    # Test a high-contrast line first. Most photographs fail here, before building a repair.
    best, contrast = None, 0
    for y in range(height):
        row = scan.crop((0, y, width, y + 1))
        span = max(hi - lo for lo, hi in row.getextrema())
        if span > contrast:
            best, contrast = row, span
    if contrast < 32:
        return None

    def agrees(image, shift):
        first = image.crop((0, 0, width - shift, image.height))
        second = image.crop((shift, 0, width, image.height))
        return all(hi <= _MAX_ERROR for _, hi in ImageChops.difference(first, second).getextrema())

    # Checking a single pixel first rejects most shifts without a scan or allocation.
    pixels = best.load()
    anchor = (width - 1) // 2
    r, g, b = pixels[anchor, 0]
    for period in range(2, min(limit, width // 2) + 1):
        x, y, z = pixels[anchor + period, 0]
        if max(abs(x - r), abs(y - g), abs(z - b)) > _MAX_ERROR:
            continue
        if agrees(best, period) and agrees(scan, period):
            # A slow gradient also resembles a copy shifted by a pixel or two.
            tile = best.crop((0, 0, period, 1))
            if any(hi - lo >= 24 for lo, hi in tile.getextrema()):
                return period
    return None


def _axis_period(rgb, bounds, vertical):
    """Propose a donor strip clear of the whole mask with a second exposed copy for verification."""
    length, across = rgb.size[::-1] if vertical else rgb.size
    left, top, right, bottom = bounds
    if vertical:
        left, top, right, bottom = top, left, bottom, right
    near, far = max(0, left - _GUARD), max(0, length - right - _GUARD)
    limit = min(512, length // 3, (near + far) // 2)
    if limit < 2:
        return None

    # Prefer scan lines spanning the entire canvas. When the object touches
    # both edges, sample parallel lines in the wider remaining strip.
    start, end = 0, length
    low, high = 0, top - _GUARD
    if across - bottom > top:
        low, high = bottom + _GUARD, across
    if high <= low:
        low, high = 0, across
        start, end = (0, near) if near >= far else (length - far, length)
    size = end - start, min(24, high - low)
    box = start, low, end, high
    if vertical:
        size = size[::-1]
        box = low, start, high, end
    scan = rgb.resize(size, Image.Resampling.NEAREST, box=box)
    if vertical:
        scan = scan.transpose(Image.Transpose.TRANSPOSE)
    period = _scan_period(scan.convert("RGB"), limit)
    if period is None:
        return None
    # Each tile position must be exposed at least twice. When the second
    # copy straddles the margins, subtract the trailing partial tile whose
    # phase overlaps the start instead of completing that second copy.
    if near // period + far // period < 2 and near + far - length % period < 2 * period:
        return None
    return period, 0 if near >= far else length - period


def _periodic_tile(rgb, vertical, period, origin):
    width, height = rgb.size
    box = (0, origin, width, origin + period) if vertical else (origin, 0, origin + period, height)
    strip = rgb.crop(box)
    prediction = Image.new("RGB", rgb.size)
    # A strip taken from the far edge rarely starts at phase zero.
    for pos in range(origin % period - period, height if vertical else width, period):
        prediction.paste(strip, (0, pos) if vertical else (pos, 0))
    return prediction


def _diagonal_step(rgb, bounds):
    """Find a unique small translation shared by all four borders of a graphic."""
    w, h = rgb.size
    # The area cap alone doesn't bound the cost of scanning long panoramas.
    if max(w, h) > 16_384:
        return None
    x, y, right, bottom = bounds
    # Require at least two clear steps on each side of the guarded mask.
    across = min(16, (min(x, w - right) - _GUARD) // 2)
    down = min(16, (min(y, h - bottom) - _GUARD) // 2)
    if min(across, down) < 1:
        return None

    def columns(i):
        return rgb.crop((i, 0, i + 1, h)), rgb.crop((w - i - 1, 0, w - i, h))

    def rows(i):
        return rgb.crop((0, i, w, i + 1)), rgb.crop((0, h - i - 1, w, h - i))

    borders = columns(0) + rows(0)
    if not any(hi - lo >= 32 for line in borders for lo, hi in line.getextrema()):
        return None

    # A reduced preview can alias fine pinstripes into a convincing but
    # incorrect spacing or even a solid colour. Keep the native spacing.
    def samples(lines, n):
        return [(a.tobytes(), b.tobytes()) for a, b in map(lines, range(2 * n))]

    def agrees(lines, stride, offset):
        # Moving inward on one side corresponds to moving outward on the other.
        skip = abs(offset) * len(rgb.getbands())
        for i in range(len(lines) - stride):
            a, b = lines[i]
            c, d = lines[i + stride]
            if offset < 0:
                a, b, c, d = c, d, a, b
            if a[:-skip] != c[skip:] or d[:-skip] != b[skip:]:
                return False
        return True

    vertical = samples(columns, across)
    horizontal = samples(rows, down)
    step = None
    for dx in range(1, across + 1):
        for dy in range(-down, down + 1):
            # Test primitive directions only. A matching multiple alone
            # could be a tile, rather than a continuous sloping feature.
            if not dy or math.gcd(dx, dy) != 1:
                continue
            if agrees(vertical, dx, dy) and agrees(horizontal, abs(dy), dx if dy > 0 else -dx):
                if step is not None:
                    return None
                step = dx, dy
    return step


def _diagonal_plate(rgb, dx, dy):
    """Propagate the exposed left strip and the top or bottom strip along the slope."""
    w, h = rgb.size
    origin = 0 if dy > 0 else h + dy
    side = rgb.crop((0, 0, dx, h))
    edge = rgb.crop((0, origin, w, origin + abs(dy)))
    result = Image.new("RGB", rgb.size)
    for i in range(min((w - 1) // dx, (h - 1) // abs(dy)) + 1):
        result.paste(side, (dx * i, dy * i))
        result.paste(edge, (dx * i, origin + dy * i))
    return result


def _proposals(rgb, bounds):
    for vertical in (False, True):
        donor = _axis_period(rgb, bounds, vertical)
        if donor:
            yield _periodic_tile, (vertical, *donor), _MAX_ERROR
    # A diagonal step can drift across a long gap. Require an exact
    # match at every exposed pixel, including the opposite ends.
    step = _diagonal_step(rgb, bounds)
    if step:
        yield _diagonal_plate, step, 0


def reconstruct(rgb: Image.Image, selection: Image.Image) -> Image.Image | None:
    """Offer only a verified repeat. Reject a single unexplained seam or other visible object."""
    if rgb.mode not in ("RGB", "RGBA") or selection.mode != "L" or rgb.size != selection.size:
        return None
    pixels = math.prod(rgb.size)
    if pixels > 16_777_216 or min(rgb.size) < 64:
        return None
    bounds = selection.getbbox()
    if bounds is None:
        return None
    for predict, args, limit in _proposals(rgb, bounds):
        if rgb.mode == "RGBA" and rgb.getchannel("A").getextrema()[0] != 255:
            return None
        levels = selection.histogram()
        area = sum(level * count for level, count in enumerate(levels)) / 255
        if not 0.08 <= area / pixels <= 0.55 or sum(levels[224:]) < 0.95 * area:
            return None
        source = rgb.convert("RGB") if rgb.mode == "RGBA" else rgb
        prediction = predict(source, *args)
        support = grow_support(selection, _GUARD)
        delta = ImageChops.difference(source, prediction)
        exposed = ImageStat.Stat(delta, ImageOps.invert(support))
        if any(hi > limit for _, hi in exposed.extrema) or max(exposed.rms) > 2:
            continue
        if max(ImageStat.Stat(delta, selection).mean) < 8:
            return None
        # Small errors are tolerated for recognition only. Keep every original pixel outside the guard.
        return Image.composite(prediction, source, support)
    return None
