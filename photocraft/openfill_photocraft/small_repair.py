# SPDX-License-Identifier: Apache-2.0
"""Detect dark marks introduced by one repair of a small object on a textured surface."""

from __future__ import annotations

from PIL import Image, ImageChops, ImageFilter, ImageStat


def prefer_flux(share: float, core: Image.Image, flux: Image.Image, ideogram: Image.Image, rorem: Image.Image) -> bool:
    """Check the accepted trio only when Ideogram already leads for a compact, textured subject.

    Use the cached removal previews. On large subjects, legitimate shadow detail often
    differs between plausible repairs, so this check would suppress good choices.
    """
    if not 0.01 <= share < 0.03 or core.histogram()[255] < 64:
        return False

    def residuals(image):
        # A three-pixel radius is less sensitive to preview sampling than a one-pixel radius.
        blurred = image.filter(ImageFilter.BoxBlur(3)).convert("L")
        return blurred, image.convert("L")

    def rms(a, b):
        return ImageStat.Stat(ImageChops.subtract(a, b), core).rms[0]

    smooth, detail = residuals(ideogram)
    dark = rms(smooth, detail)
    if dark <= max(2.0, 1.2 * rms(detail, smooth)):
        return False
    # Require more dark detail than either peer, allowing half a level for rounding.
    if dark <= 0.5 + max(rms(*residuals(flux)), rms(*residuals(rorem))):
        return False
    # A disagreement about the underlying scene is not evidence of extra marks.
    blur = ImageFilter.BoxBlur(2)
    gap = ImageChops.difference(flux.filter(blur), ideogram.filter(blur)).convert("L")
    return ImageStat.Stat(gap, core).mean[0] < 10
