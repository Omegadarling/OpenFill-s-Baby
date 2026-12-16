# SPDX-License-Identifier: Apache-2.0
"""Automatic removal as a short cascade: two repairs from the methods that rated best.

No single method wins on every picture, and no cheap measurement picks the better of two repairs
reliably, so Automatic shows two and the artist chooses. Which two depends on how much of the picture
is selected (``removal_table``). A repair that leaves the object in place is replaced by the next method.
An engine with only some of the rated methods gets as many repairs as it can make for the selection that
was made; where it has none for a selection that size, the older advice applies (``first_method``).
"""

from __future__ import annotations

import math

from openfill.remote_models import (
    DEV_ID,
    FLUX3_KLEIN_ID,
    H3_IMAGE_ID,
    IDEOGRAM46_BF16_ID,
    IDEOGRAM46_INT8_ID,
    LAMA_ID,
    MOSS_ANYPAINT_ID,
    QWEN21_LIGHTNING_ID,
    ROREM_ID,
)

from . import removal_table
from .removal_advice import TEXTURE_REMOVAL

AUTO_REMOVAL = "openfill-auto"  # the Remove value a panel sends for Automatic when a plan exists
RESULTS = 2
FAMILIES = {
    "rorem": (ROREM_ID, "rorem-sdxl"),
    "lama": (LAMA_ID, "lama-big"),
    "qwen": (QWEN21_LIGHTNING_ID,),
    "flux3": (FLUX3_KLEIN_ID,),
    "ideogram": (IDEOGRAM46_INT8_ID, IDEOGRAM46_BF16_ID),  # the smaller one first: it makes the same picture
    "local": (TEXTURE_REMOVAL,),
}
# Names short enough to sit under a thumbnail.
SHORT = {
    TEXTURE_REMOVAL: "Local",
    ROREM_ID: "RORem",
    "rorem-sdxl": "RORem",
    LAMA_ID: "LaMa",
    "lama-big": "LaMa",
    "mat-places512": "MAT",
    QWEN21_LIGHTNING_ID: "Qwen",
    DEV_ID: "FIBO",
    H3_IMAGE_ID: "H3",
    MOSS_ANYPAINT_ID: "AnyPaint",
    FLUX3_KLEIN_ID: "FLUX 3",
    IDEOGRAM46_INT8_ID: "Ideogram",
    IDEOGRAM46_BF16_ID: "Ideogram",
}
# Families whose repair is shown beside the table's, from this share of the picture up, tried after the table's
# first. They are not in ``removal_table``, which is written from the artist's ratings of every method on the same
# pictures. Ideogram 4.6 Dev was rated later (2026-12-10: a blind panel on 129 removals, and the artist's first
# stars): with FLUX 3 and RORem it had a good repair on 36 of the 46 rated corpus pictures from 1% and on 15 of 27
# held-out ones, FLUX 3 with RORem on 32 and 8, so it is added and replaces neither. Under 1% it was no better
# than RORem's two.
EXTRAS = (("ideogram", 0.01),)
TIP = (
    "Automatic makes two repairs with the methods that rated best for a selection this size, and a third with "
    "Local where the surroundings are plain. Keep the best one."
)
NUMBERS = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five"}


# What every engine removal runs with, whatever is saved. The ratings behind the table were made with the seam
# and edge correction and the grain match on, and the panels have no switch for either; an installer of 2026-10 had
# saved both off, so the installed app was removing without them (found 2026-11-25).
SETTINGS = {"seam_correction": True, "grain_match": True}


def short_label(method: str, name: str = "") -> str:
    return SHORT.get(method) or name or method


def _resolve(family: str, available) -> str | None:
    return next((method for method in FAMILIES.get(family, ()) if method in available), None)


def extras(share: float, available) -> list[str]:
    """The installed methods whose repair is shown beside the table's for a selection covering ``share``."""
    return [
        method
        for family, least in EXTRAS
        if share >= least
        for method in (_resolve(family, available),)
        if method is not None
    ]


def extra_note(available) -> str:
    """What the advice adds where an extra method is installed: from which size of selection its repair is shown."""
    return "".join(
        f" From {percent(least)} of the picture Automatic adds a repair with {short_label(method)}."
        for family, least in EXTRAS
        for method in (_resolve(family, available),)
        if method is not None
    )


def results(share: float, available) -> int:
    """How many repairs Automatic shows for a selection covering ``share``: ``RESULTS`` from the table's methods, and
    one from each extra method installed here for a selection that size (Local's on plain surroundings on top)."""
    return RESULTS + len(extras(share, available))


def greyed(method: str) -> bool:
    """Whether ``method`` is shown its selection as flat grey, which it may leave in the picture
    (``removal_check.guide_left``)."""
    return method in FAMILIES["ideogram"]


def _paired(share, found):
    """A second tiny RORem pass often repeats the first blemish. Try a different
    repair first and keep the other seed in reserve if LaMa cannot fill it."""
    if share < 0.01 and found and found[0][0] in FAMILIES["rorem"] and found[0][1] == 2:
        lama = next((method for method, _ in found if method in FAMILIES["lama"]), None)
        if lama:
            first = (found[0][0], 1)
            return [first, (lama, 1), *(step for step in found[1:] if step[0] != lama)]
    return found


def steps(share: float, available, variations: int = 1) -> list[tuple[str, int]]:
    """Installed methods to try in order for a selection covering ``share`` (0..1) of the picture, each with the
    number of its variations that count as results: the table's, with the extra methods after the table's first."""
    found = _table_steps(share, available)
    if variations <= RESULTS:
        found = _paired(share, found)
    added = [(method, 1) for method in extras(share, available) if all(method != seen for seen, _count in found)]
    return [*found[:1], *added, *found[1:]]


def _table_steps(share: float, available) -> list[tuple[str, int]]:
    """The methods ``removal_table`` rates for a selection covering ``share`` that are installed here, in its order,
    each with the number of its variations that count as results."""
    order = next((order for below, order in removal_table.SIZES if share < below), removal_table.SIZES[-1][1])
    found = []
    for family, variations in order:
        method = _resolve(family, available)
        if method is not None and all(method != seen for seen, _count in found):
            found.append((method, max(1, int(variations))))
    return found


def first_method(available, share: float | None = None) -> str | None:
    """The method Automatic starts with on this engine, or None when the older advice applies. Without ``share``
    that is when the rated methods installed here cannot make ``RESULTS`` repairs for every selection size. With
    the share (0..1) of the picture a selection covers, one rated method installed for a selection that size is
    enough: Automatic then makes as many repairs as this engine can for it (``repairs``)."""
    if share is not None:
        # An extra method installed for the size is enough too: its repair goes beside the older advice's method.
        return next(iter([*rated(share, available), *extras(share, available)]), None)
    sizes = _sizes()
    if any(sum(count for _method, count in _table_steps(size, available)) < RESULTS for size in sizes):
        return None
    middle = sizes[len(sizes) // 2]
    return _table_steps(middle, available)[0][0]


def _sizes() -> list[float]:
    """One share in each size of selection the table rates, smallest first."""
    return [0.0, *(below for below, _order in removal_table.SIZES[:-1])]


def rated(share: float, available) -> list[str]:
    """The table's rated engine methods installed here for a selection covering ``share``, in the order Automatic tries
    them. An extra method (``extras``) is not one of them: where this is empty the older advice gives the method, and
    an extra's repair is shown beside that method's."""
    return [method for method, _count in _table_steps(share, available) if method != TEXTURE_REMOVAL]


def made(share: float, available) -> tuple[list[str], int]:
    """The rated methods that make Automatic's repairs for a selection covering ``share`` on this engine, in order, and
    how many repairs they make: at most ``RESULTS``, with Local's on plain surroundings on top. The later methods in
    ``rated`` stand in only for one that fails or leaves the object."""
    methods, count = [], 0
    for method, variations in _paired(share, _table_steps(share, available)):
        if count >= RESULTS:
            break
        if method != TEXTURE_REMOVAL:
            methods.append(method)
            count += min(variations, RESULTS - count)
    return methods, count


def repairs(share: float, available) -> int:
    """How many repairs from rated methods Automatic makes on this engine for a selection covering ``share``, at most
    ``RESULTS``; Local's on plain surroundings comes on top. 0: none is installed, and the older advice applies."""
    return made(share, available)[1]


def by_size(available) -> list[tuple[float, float | None, list[str], int]]:
    """``made`` for each size of selection the table rates, smallest first, neighbouring sizes with the same repairs
    joined: (the share a size starts at, the share it ends below or None for the largest, the methods, the repairs)."""
    groups: list[tuple[float, float | None, list[str], int]] = []
    for index, low in enumerate(_sizes()):
        high = removal_table.SIZES[index][0] if index < len(removal_table.SIZES) - 1 else None
        methods, count = made(low, available)
        if groups and (groups[-1][2], groups[-1][3]) == (methods, count):
            groups[-1] = (groups[-1][0], high, methods, count)
        else:
            groups.append((low, high, methods, count))
    return groups


def percent(share: float) -> str:
    """A share of the picture as the artist reads it: two figures, cut rather than rounded, so a selection just under a
    size of the table never reads as that size (0.99%, not 1%)."""
    value = share * 100
    if value < 0.01:
        return "under 0.01%"
    places = max(0, 1 - math.floor(math.log10(value)))
    return f"{math.floor(value * 10**places + 1e-9) / 10**places:g}%"


def tip(available, older: str = "") -> str:
    """Automatic's advice on this engine (``_table_tip``), and from which size an extra method's repair is shown."""
    return _table_tip(available, older) + extra_note(available)


def _table_tip(available, older: str = "") -> str:
    """Automatic's advice on this engine: ``TIP`` where it makes ``RESULTS`` repairs for a selection of any size, else
    what it makes for each size. The panel knows only a selection's bounds, and the removal plans for the selection
    itself, which a thin or round object covers less of and the shadow taken along more, so the advice names every
    size. ``older`` is the method the older advice gives where no rated method is installed for a size ("" when the
    colours and edges around the selection decide it)."""
    groups = by_size(available)
    if all(count >= RESULTS for _low, _high, _methods, count in groups):
        return TIP
    rated_sizes = [group for group in groups if group[3]]
    if not rated_sizes:
        return (
            "None of the methods that rated best is installed here, so Automatic uses "
            f"{older or 'the method the colours and edges around the selection suggest'}."
        )
    if len(groups) == 1:
        methods, count = groups[0][2], groups[0][3]
        one = len(methods) == 1
        return (
            f"Of the methods that rated best, only {_listed(methods)} {'is' if one else 'are'} installed here. Automatic makes "
            f"{_repairs(count)} with {'it' if one else 'them'}, and Local one more where the surroundings are plain. Keep the "
            "best one."
        )
    clauses = [
        f"{_repairs(count) if not index else NUMBERS.get(count, str(count))}, with {_listed(methods)}, for a selection "
        f"covering {_span(low, high)}{'' if index else ' of the picture'}"
        for index, (low, high, methods, count) in enumerate(rated_sizes)
    ]
    joined = " and ".join(clauses) if len(clauses) < 3 else "; ".join(clauses[:-1]) + "; and " + clauses[-1]
    text = f"Automatic makes {joined}. Local makes one more where the surroundings are plain. Keep the best one."
    missing = " or ".join(_span(low, high) for low, high, _methods, count in groups if not count)
    if missing:
        text += (
            f" For a selection covering {missing}, none of the methods that rated best is installed here, so Automatic uses "
            f"{older or 'the method the colours and edges around it suggest'}."
        )
    return text


def size_notice(share: float, available) -> str:
    """What the artist is told after Automatic planned for a selection covering ``share`` on an engine where a selection
    of another size gets more repairs (the advice names both, but the panel knows only the selection's bounds), or ""."""
    methods, count = made(share, available)
    if not methods or count >= max(group[3] for group in by_size(available)):
        return ""
    return (
        f"This selection covers {percent(share)} of the picture, and for one that size only {_listed(methods)} of the "
        f"methods that rated best {'is' if len(methods) == 1 else 'are'} installed here."
    )


def _repairs(count: int) -> str:
    return f"{NUMBERS.get(count, str(count))} repair{'' if count == 1 else 's'}"


def _listed(methods) -> str:
    names = [short_label(method) for method in methods]
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _span(low: float, high: float | None) -> str:
    """The sizes of selection from ``low`` to below ``high`` (None: no end), as the advice words them."""
    if high is None:
        return f"{percent(low)} or more" if low > 0 else "any size"
    return f"under {percent(high)}" if low <= 0 else f"{percent(low)} to {percent(high)}"
