# SPDX-License-Identifier: Apache-2.0
"""Conservative light and contrast checks on already-composited removal previews."""

from __future__ import annotations

from PIL import ImageChops, ImageFilter, ImageStat


def _contrast(luma, sample):
    # Mean absolute local contrast. A plain brighter patch cannot win on exposure alone.
    residual = ImageChops.difference(luma, luma.filter(ImageFilter.BoxBlur(1)))
    return ImageStat.Stat(residual, sample).mean[0]


def prefer_alternative(context, core, outside, inside, lead, alternative, *, extensive):
    """Break a close decision between two surviving scene repairs. Never alter pixels."""
    if min(mask.histogram()[255] for mask in (inside, outside, core)) < 128:
        return False
    base, a, b = (im.convert("L") for im in (context, lead, alternative))
    reference = ImageStat.Stat(base, outside)
    x, y = (ImageStat.Stat(im, core) for im in (a, b))
    light, spread = reference.mean[0], reference.stddev[0]
    # A shift toward a different color is not evidence of better exposure.
    shift = [b - a for a, b in zip(ImageStat.Stat(lead, core).mean,
                                    ImageStat.Stat(alternative, core).mean, strict=True)]
    if max(shift) - min(shift) > 10:
        return False

    if not extensive:
        # On an even surface a brighter, washed-out island is most obvious at
        # the seam. Require a large step at the join AND across the repair.
        if not 4 <= spread <= 20 or x.mean[0] - light < 8 or abs(y.mean[0] - light) > x.mean[0] - light - 3:
            return False
        high, low = (ImageStat.Stat(im, inside).mean[0] for im in (a, b))
        if high - light < 9 or abs(low - light) > (high - light) / 2:
            return False
        # A plain smear often matches the average light perfectly.
        nearby = _contrast(base, outside)
        return (0.7 * spread <= y.stddev[0] <= 1.5 * spread
                and 0.7 * nearby <= _contrast(b, core) <= 1.5 * nearby)

    # When most of a scene was covered, the outside may be a different
    # material (wall vs floor). Compare the repairs to one another. Require
    # recovered range and texture both in the fill and at the actual join.
    if not 5 <= y.mean[0] - x.mean[0] <= 18 or not 1.05 * x.stddev[0] <= y.stddev[0] <= 1.5 * x.stddev[0]:
        return False
    detail = _contrast(a, core)
    if spread < 10 or not max(2, 1.08 * detail) <= _contrast(b, core) <= 1.5 * detail:
        return False
    seam = ImageChops.subtract(core.filter(ImageFilter.MaxFilter(3)), core.filter(ImageFilter.MinFilter(3)))
    joined = _contrast(a, seam)
    return max(2, 1.08 * joined) <= _contrast(b, seam) <= 1.5 * joined
