# SPDX-License-Identifier: Apache-2.0
"""Detect conspicuous replacement objects in already sampled Automatic repairs."""

from __future__ import annotations

from functools import reduce

from PIL import Image, ImageChops, ImageFilter, ImageStat


def _distance(a: Image.Image, b: Image.Image) -> Image.Image:
    return reduce(ImageChops.lighter, ImageChops.difference(a, b).split())


def rejected(context: Image.Image, core: Image.Image, pictures: list[Image.Image]) -> set[int]:
    """Find one clear outlier. Disagreement alone is normal for texture and shadows.

    Two other methods have to paint similar backgrounds in the same place,
    and that background has to differ from the original object. Use the
    checker's existing thumbnails, never another full-size render or export.
    """
    area = core.histogram()[255]
    if len(pictures) < 3 or area < 256 or len({p.tobytes() for p in pictures}) < 3:
        return set()
    blur = ImageFilter.BoxBlur(1)
    repairs = [p.filter(blur) for p in pictures]
    original = context.filter(blur)
    scores = []
    for index, image in enumerate(repairs):
        others = repairs[:index] + repairs[index + 1:]
        high = reduce(ImageChops.lighter, others)
        low = reduce(ImageChops.darker, others)
        # Distance beyond the peers' color range, discounted by their spread.
        nearest = ImageChops.darker(ImageChops.lighter(image, low), high)
        excess = ImageChops.subtract(_distance(image, nearest), _distance(high, low))
        broad = sum(excess.histogram(mask=core)[25:])
        scores.append((broad, index, excess))
    scores.sort(key=lambda item: item[0], reverse=True)
    broad, index, excess = scores[0]
    if broad < max(0.10 * area, 1.6 * scores[1][0]):
        return set()
    strong = ImageChops.multiply(core, excess.point([0] * 44 + [255] * 212))
    count = strong.histogram()[255]
    if count < area * 0.035 or count > area * 0.90:
        return set()
    for i, other in enumerate(repairs):
        if i != index and sum(_distance(original, other).histogram(mask=strong)[24:]) < count * 0.55:
            return set()

    # Don't punish a smoother, better background when two other methods
    # leave the same shadow. Look for new contours or a strong color shift.
    patch = strong.filter(ImageFilter.BoxBlur(3))
    band = ImageChops.multiply(core, patch.point([0] + [255] * 255))

    def detail(pic):
        residual = _distance(pic, pic.filter(ImageFilter.BoxBlur(3)))
        return ImageStat.Stat(residual, band).mean[0]

    suspect = repairs[index]
    peers = repairs[:index] + repairs[index + 1:]
    strength = detail(suspect)
    reference = max(detail(p) for p in peers)
    if broad < 0.16 * area or count < 0.05 * area or sum(patch.histogram()[165:]) < max(20, area * 0.02):
        # Fine lettering or narrow objects need much stronger edge evidence.
        return {index} if strength > max(12, 1.4 * reference) and broad > 3 * scores[1][0] else set()
    if strength >= max(2, 0.90 * reference):
        return {index}

    def color_gap(other):
        delta = ImageChops.difference(color, other.convert("YCbCr"))
        _, cb, cr = delta.split()
        return ImageStat.Stat(ImageChops.lighter(cb, cr), strong).mean[0]

    color = suspect.convert("YCbCr")
    if all(color_gap(p) >= 12 for p in peers):
        return {index}
    return set()
