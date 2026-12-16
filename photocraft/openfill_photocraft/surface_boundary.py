# SPDX-License-Identifier: Apache-2.0
"""Identify a lost strong boundary between two surfaces behind a broad selection."""

from __future__ import annotations

import math

from PIL import Image, ImageChops, ImageStat


def _band(source, core, y, height):
    """Find a consistent exposed color alongside a wide run of missing pixels."""
    box = (0, y, source.width, y + height)
    inside = core.crop(box)
    outside = ImageChops.invert(inside)
    exposed = outside.histogram()[255]
    if not max(12, source.width * height // 50) <= exposed <= source.width * height * 0.45:
        return None
    stats = ImageStat.Stat(source.crop(box), outside)
    if max(stats.stddev) > 27:
        return None
    return box, inside, stats.median


def _matches(bands, picture):
    colors = [ImageStat.Stat(picture.crop(box), mask).median for box, mask, _ in bands]
    return max(math.dist(b[2], c) for b, c in zip(bands, colors, strict=True)), math.dist(*colors)


def restores_boundary(source: Image.Image, core: Image.Image, repairs: list[Image.Image]) -> bool:
    """Move the third repair up only if the others carry one surface across the next.

    Work on the existing small previews. Require two bands on each side of a
    material transition, with low variation in the visible part of each band.
    """
    if core.width < 96 or core.height < 80 or len(repairs) != 3:
        return False
    depth = max(5, core.height // 20)
    bands = [_band(source, core, y, depth) for y in range(0, source.height - depth + 1, depth)]
    for i in range(len(bands) - 4):
        # Leave a gap for a sloping or slightly blurred joint.
        upper, a, _, b, lower = bands[i:i + 5]
        if not (upper and a and b and lower):
            continue
        apart = math.dist(a[2], b[2])
        if apart < 90 or max(math.dist(a[2], upper[2]), math.dist(b[2], lower[2])) > 35:
            continue
        error, span = _matches((a, b), repairs[2])
        if error > 0.35 * apart or span < 0.60 * apart:
            continue
        for picture in repairs[:2]:
            error, span = _matches((a, b), picture)
            if error < 0.65 * apart or span > 0.35 * apart:
                break
        else:
            return True
    return False
