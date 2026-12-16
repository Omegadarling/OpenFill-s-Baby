# SPDX-License-Identifier: Apache-2.0
"""Conservative extensions to the model's measurements for Automatic Remove only."""

from PIL import Image, ImageChops, ImageFilter, ImageStat

from .local_removal import grow_support
from .pieces import pieces


def _area(mask):
    return mask.histogram()[255]


def _overlap(first, second):
    return _area(ImageChops.darker(first, second))


def glint(picture, chosen, found):
    """A polished surface can mirror a bright highlight instead of the object's average colour."""
    if len(found.get("shadow", ())) != 1 or len(found.get("reflection", ())) != 1:
        return []
    first, second = found["shadow"][0], found["reflection"][0]
    light = picture.convert("L")
    foot = chosen.getbbox()[3]
    for item in (first, second):
        if not (
            item["under"]
            and item["touch"] >= 1
            and item["darker"] <= -20
            and max(item["left"], item["right"]) < 0.02
            and item["frame"] <= 0.025
            and item["area"] <= 0.20
        ):
            return []
        solid = item["solid"]
        _, top, _, bottom = solid.getbbox()
        if bottom <= foot or top > foot + 2:
            return []
        # Require a pronounced streak of specular light outside the subject.
        outside = ImageChops.subtract(solid, chosen)
        levels = light.histogram(mask=outside)
        if sum(levels[235:]) < 0.01 * sum(levels) or ImageStat.Stat(light, outside).stddev[0] < 20:
            return []
    a, b = first["solid"], second["solid"]
    common = _overlap(a, b)
    if common < 0.75 * min(_area(a), _area(b)) or common < 0.30 * max(_area(a), _area(b)):
        return []
    return [("reflection", first), ("reflection", second)]


def _dark_surface(picture, chosen, seed):
    """Use each row's lit surface so crossing from a wall to a floor changes the reference."""
    width, _ = picture.size
    left, top, right, bottom = chosen.getbbox()
    margin = (right - left) // 2
    avoid = ImageChops.lighter(grow_support(chosen, 1), seed).load()
    pixels = picture.load()
    light = picture.convert("L").load()
    dark = Image.new("L", picture.size)
    dst = dark.load()
    for y in range(top, bottom):
        row = [(light[x, y], pixels[x, y]) for x in range(0, width, 3) if not avoid[x, y]]
        if len(row) < 10:
            continue
        row.sort()
        lum, (red, green, blue) = row[int(0.84 * len(row))]
        if lum < 65:
            continue
        for x in range(max(0, left - margin), min(width, right + margin)):
            if avoid[x, y]:
                continue
            ratio = light[x, y] / lum
            if 0.13 < ratio < 0.62:
                r, g, b = pixels[x, y]
                if max(abs(r - ratio * red), abs(g - ratio * green), abs(b - ratio * blue)) < 23:
                    dst[x, y] = 255
    return dark.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.MaxFilter(3))


def continuation(picture, chosen, item):
    """Follow a verified cast shadow onto a second surface, without another model request."""
    if not (item["touch"] >= 2 and item["darker"] >= 6 and 0.04 <= item["area"] <= 0.4):
        return None
    width, height = picture.size
    count = _area(chosen)
    if not 0.08 * width * height <= count <= 0.45 * width * height:
        return None
    left, top, right, bottom = chosen.getbbox()
    w, h = right - left, bottom - top
    seed = item["solid"]
    sx, sy, ex, ey = seed.getbbox()
    if min(w, h) < 64 or ex - sx < 0.4 * w or ey < top + 0.6 * h:
        return None
    dark = _dark_surface(picture, chosen, seed)
    seam = grow_support(seed, 6)
    edge = grow_support(chosen, 5)
    light = picture.convert("L")
    out = Image.new("L", picture.size)
    for part in pieces(dark, touching=seam, block=3):
        size = _area(part)
        if not 0.015 * count <= size <= 0.4 * count:
            continue
        x, y, x2, y2 = part.getbbox()
        dx, dy = x2 - x, y2 - y
        span = max(dx, dy)
        if min(x, width - x2) < 4 or not 0.2 <= size / (dx * dy) <= 0.9:
            continue
        if _overlap(part, seam) < span or _overlap(part, edge) < 0.75 * span:
            continue
        # A wall shadow runs upward beside the subject. On the ground the
        # continuation stays between the feet or extends to either side of one.
        wall = dy > 1.5 * dx and y < sy - 0.25 * h and max(left - x, x2 - right) > 0.05 * w
        floor = y >= top + 0.65 * h and y2 > ey + 0.08 * h and (dx > w * 0.5 or x < left or x2 > right)
        if not (wall or floor) or ImageStat.Stat(light, part).stddev[0] < 8:
            continue
        out = ImageChops.lighter(out, part)
    if not out.getbbox() or _area(out) > min(0.4 * count, 0.10 * width * height):
        return None
    return grow_support(out, 4)
