# SPDX-License-Identifier: Apache-2.0
"""Resolve explicit positions among comparable instances without taking their neighbours."""

import re
from dataclasses import dataclass
from itertools import pairwise
from typing import Literal


def request_subject(query):
    """Remove a leading selection instruction, leaving every object qualifier intact."""
    # "Mask on the right" describes an object. "Mask the vase" is an instruction.
    return re.sub(
        r"^(?:please\s+)?(?:select|isolate|(?:highlight|mask)(?=\s+(?:the|a|an)\s))\s+",
        "",
        query,
        flags=re.IGNORECASE,
    ).strip()


def position(query):
    """Only simple, explicit requests for one instance. Leave groups, references
    to other objects, ordinals and anatomical left/right to the model."""
    phrase = re.sub(r"^(?:the|a|an)\s+", "", request_subject(query), flags=re.IGNORECASE).rstrip(".!?")
    leading = re.fullmatch(r"(left|right|top|bottom)[ -]?most\s+(.+)", phrase, re.IGNORECASE)
    trailing = re.fullmatch(r"(.+?)\s+(?:on|at)\s+the\s+(left|right|top|bottom)", phrase, re.IGNORECASE)
    if leading:
        direction, noun = leading.groups()
    elif trailing:
        noun, direction = trailing.groups()
    else:
        return None
    if not re.fullmatch(r"[a-z-]+(?:\s+[a-z-]+){0,3}", noun, re.IGNORECASE):
        return None
    words = noun.lower().split()
    # Some plurals (fish, sheep, aircraft) look singular. A count remains
    # significant even when it is beyond the small-group shortcut's range.
    if re.search(
        r"\b(?:two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|"
        r"sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|"
        r"first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|eleventh|twelfth|"
        r"\w+teenth|\w+tieth|hundredth|thousandth|middle|cent(?:er|re)|central|penultimate|"
        r"hundreds?|thousands?|many|some|several|multiple|dozens?|more|most|neither|none)\b",
        noun,
        re.IGNORECASE,
    ):
        return None
    if set(words).intersection(
        {
            "both",
            "all",
            "each",
            "every",
            "two",
            "three",
            "four",
            "first",
            "second",
            "third",
            "last",
            "people",
            "men",
            "women",
            "children",
            "pair",
            "group",
            "and",
            "or",
            "of",
            "in",
            "on",
            "by",
            "with",
            "from",
            "next",
            "except",
            "without",
            "not",
            "left",
            "right",
            "top",
            "bottom",
            "behind",
            "near",
            "beside",
            "above",
            "below",
            "under",
            "beneath",
            "over",
            "between",
            "against",
            "opposite",
            "beyond",
            "inside",
            "outside",
            "around",
            "through",
            "holding",
            "geese",
            "mice",
            "teeth",
            "feet",
            "oxen",
            "few",
            "several",
            "other",
            "remaining",
        }
    ) or (words[-1].endswith("s") and not words[-1].endswith("ss")):
        return None
    return direction.lower(), noun


def bounded_subject(query):
    """An explicit count, quoted wording or a garment by itself limits attached parts.

    Including everything attached to a dress or scarf can pick up the entire
    mannequin or a branch on a snowman. Keep the garment's own segmentation.
    Mixed descriptions, clicks and people retain the normal parts search.
    """
    if not query:
        return False
    if counted_position(query) or ordered_selection(query):
        return True
    noun = request_subject(query).lower().rstrip(".!?")
    # Neither a neighbouring word nor the sign carrying it is part of a literal inscription.
    if re.fullmatch(
        r"(?:the\s+)?(?:words?|text|lettering|number|letters?)\s+"
        r"""(?:"[^"\n]+"|'[^'\n]+'|“[^”\n]+”|‘[^’\n]+’)""",
        noun,
    ):
        return True
    if not re.fullmatch(
        r"(?:[a-z'’-]+\s+){0,5}(?:dress|gown|t-?shirt|shirt|blouse|coat|raincoat|overcoat|"
        r"jacket|hoodie|sweater|pullover|blazer|skirt|scarf|hat|pants|trousers|jeans|shorts)",
        noun,
    ):
        return False
    return not set(noun.split()).intersection(
        {
            "in",
            "and",
            "or",
            "on",
            "with",
            "including",
            "without",
            "except",
            "by",
            "of",
            "holding",
            "wearing",
            "near",
            "beside",
            "behind",
            "under",
            "above",
            "inside",
            "outside",
            "clear",
            "base",
            "primer",
            "paint",
        }
    )


def counted_position(query):
    """Only an explicit count and superlative. Keep the entire qualified noun intact."""
    phrase = request_subject(query).rstrip(".!?")
    match = re.fullmatch(
        r"(?:the\s+)?(two|three|four|[234])\s+(left|right|top|bottom)[ -]?most\s+"
        r"([a-z-]+(?:\s+[a-z-]+){0,3})",
        phrase,
        re.IGNORECASE,
    )
    if not match:
        return None
    number, direction, noun = match.groups()
    *modifiers, thing = noun.lower().split()
    irregular = {"people", "men", "women", "children", "geese", "mice", "oxen", "sheep", "deer"}
    if thing not in irregular and (not thing.endswith("s") or thing.endswith("ss")):
        return None
    if set(modifiers).intersection(
        {
            "of",
            "and",
            "or",
            "but",
            "except",
            "without",
            "with",
            "in",
            "on",
            "under",
            "above",
            "not",
            "by",
            "from",
            "next",
            "beside",
            "behind",
            "near",
            "before",
            "after",
            "between",
            "holding",
            "wearing",
            "around",
            "outside",
            "inside",
            "left",
            "right",
            "top",
            "bottom",
            "other",
        }
    ):
        return None
    count = int(number) if number.isdigit() else {"two": 2, "three": 3, "four": 4}[number.lower()]
    return count, direction.lower(), noun


_ORDINALS = {
    word: index
    for index, forms in enumerate(
        ("first 1st", "second 2nd", "third 3rd", "fourth 4th", "fifth 5th", "sixth 6th", "seventh 7th", "eighth 8th"),
        1,
    )
    for word in forms.split()
}
_COUNTS = {"two": 2, "three": 3, "four": 4, "2": 2, "3": 3, "4": 4}
_IRREGULAR = {
    "person": "people",
    "man": "men",
    "woman": "women",
    "child": "children",
    "goose": "geese",
    "mouse": "mice",
    "tooth": "teeth",
    "foot": "feet",
    "ox": "oxen",
    "fish": "fish",
    "sheep": "sheep",
    "deer": "deer",
    "aircraft": "aircraft",
    "bus": "buses",
    "knife": "knives",
    "leaf": "leaves",
}
_ORDINAL = "|".join(_ORDINALS)
_COUNT = "|".join(_COUNTS)
_SIDE = r"left|right|top|bottom"
_MIDDLE = r"middle|cent(?:er|re)|central"


def _group_noun(noun, plural):
    """Keep qualifying words, and decline phrases with a second instruction or reference."""
    if not re.fullmatch(r"[a-z]+(?:-[a-z]+)*(?: [a-z]+(?:-[a-z]+)*){0,3}", noun):
        return None
    if re.search(
        rf"\b(?:{_ORDINAL}|{_COUNT}|{_MIDDLE}|(?:{_SIDE})(?:most)?|all|any|each|either|both|one|ones|"
        r"another|other|last|next|most|many|several|five|six|seven|eight|nine|ten|pair|group|remaining|"
        r"and|or|but|except|not|without|with|at|on|in|of|to|from|for|above|below|by|between|before|after|"
        r"under|over|inside|outside|beside|behind|near|against|around|holding|wearing|the|a|an)\b",
        noun,
    ):
        return None
    prefix, space, thing = noun.rpartition(" ")
    # There is no stable set of "all objects" or "all things" to count.
    if thing in ("object", "objects", "thing", "things"):
        return None
    looks_plural = thing in _IRREGULAR.values() or (thing.endswith("s") and not thing.endswith("ss"))
    if plural:
        return noun if looks_plural and _IRREGULAR.get(thing, thing) == thing else None
    if thing in _IRREGULAR:
        return prefix + space + _IRREGULAR[thing]
    if looks_plural:
        return None
    if re.search(r"[^aeiou]y$", thing):
        return noun[:-1] + "ies"
    return noun + ("es" if thing.endswith(("ss", "sh", "ch", "x", "z")) else "s")


@dataclass(frozen=True)
class OrderedSelection:
    noun: str
    direction: str | None
    ranks: tuple[int, ...] | Literal["ends", "neighbor"]
    exclude: bool

    def choose(self, masks):
        """Use the same distinctness and separation checks as counted superlatives."""
        total = len(masks)
        ranks = self.ranks
        if ranks == "ends":
            ranks = (1, total)
        elif ranks == "neighbor":
            # The row starts at the named edge, so the neighbor comes just
            # before the center. Even sets have no unique center.
            if total < 3 or total % 2 == 0:
                return None
            ranks = (total // 2,)
        if total < max(2, max(ranks)):
            return None
        if self.direction:
            row = counted_masks(masks, total, self.direction)
        else:
            # "Middle" requires equal numbers of objects on either side. If both
            # axes are plausible, they have to agree about the middle set.
            margin, extra = divmod(total - len(ranks), 2)
            if extra or margin < 1:
                return None
            horizontal = counted_masks(masks, total, "left")
            vertical = counted_masks(masks, total, "top")
            if (
                horizontal
                and vertical
                and {id(m) for m in horizontal[margin:-margin]} != {id(m) for m in vertical[margin:-margin]}
            ):
                return None
            row = horizontal or vertical
            ranks = range(margin + 1, total - margin + 1)
        if row:
            return [mask for i, mask in enumerate(row, 1) if (i in ranks) != self.exclude] or None
        return None


def _same_subject(repeated, noun, plural):
    # "All red chairs except the blue one" changes the qualifier. Only
    # accept an omitted or identical noun or an unqualified pronoun.
    if not repeated or repeated == ("ones" if plural else "one"):
        return True
    return _group_noun(repeated, plural) in (noun, noun.split()[-1])


def ordered_selection(query):
    """Recognize explicit ranks, central sets and exclusions referring to one noun."""
    if len(query) > 160:
        return None
    phrase = " ".join(request_subject(query).lower().rstrip(".!?").split()).removeprefix("the ")
    exclusion = re.fullmatch(r"all (?:the )?(.+?) (?:except|but) (?:the )?(.+)", phrase)
    noun = None
    if exclusion:
        noun, phrase = exclusion.groups()
        noun = _group_noun(noun, True)
        if not noun:
            return None

    ends = re.fullmatch(rf"({_SIDE})[ -]?most and (?:the )?({_SIDE})[ -]?most(?: (.+))?", phrase)
    if ends:
        side, other, subject = ends.groups()
        if {side, other} not in ({"left", "right"}, {"top", "bottom"}):
            return None
        if exclusion and not _same_subject(subject, noun, True):
            return None
        noun = noun or _group_noun(subject or "", True)
        return OrderedSelection(noun, side, "ends", bool(exclusion)) if noun else None

    neighbor = re.fullmatch(
        r"(.+) (?:immediately|directly|just) (?:(?:to (?:the )?)?(left|right) of|(above|below)) "
        r"(?:the )?(?:middle|cent(?:er|re))",
        phrase,
    )
    if neighbor:
        subject, side, vertical = neighbor.groups()
        if exclusion and not _same_subject(subject, noun, False):
            return None
        noun = noun or _group_noun(subject, False)
        direction = side or ("top" if vertical == "above" else "bottom")
        return OrderedSelection(noun, direction, "neighbor", bool(exclusion)) if noun else None

    if exclusion and (match := re.fullmatch(rf"(?:({_COUNT}) )?(?:({_SIDE})[ -]?most|{_MIDDLE})(?: (.+))?", phrase)):
        count, direction, repeated = match.groups()
        if not _same_subject(repeated, noun, bool(count)):
            return None
        ranks = tuple(range(1, _COUNTS.get(count, 1) + 1))
        return OrderedSelection(noun, direction, ranks, True)

    match = re.fullmatch(
        rf"({_ORDINAL})(?: (and|through|to) (?:the )?({_ORDINAL}))?(?: (.+))? from (?:the )?({_SIDE})", phrase
    )
    if match:
        first, join, second, subject, direction = match.groups()
        if second and _ORDINALS[first] == _ORDINALS[second]:
            return None
        ranks = (_ORDINALS[first], _ORDINALS[second]) if second else (_ORDINALS[first],)
        if join in ("through", "to"):
            if ranks[0] > ranks[1]:
                return None
            ranks = tuple(range(ranks[0], ranks[1] + 1))
        if exclusion:
            if not _same_subject(subject, noun, bool(second)):
                return None
            return OrderedSelection(noun, direction, ranks, True)
        noun = _group_noun(subject or "", bool(second))
        return OrderedSelection(noun, direction, ranks, False) if noun else None

    if exclusion:
        return None
    # Restrict leading "middle" to a single noun. "Middle school student"
    # describes a student, not their position in a group.
    middle = re.fullmatch(r"(.+) in the (?:middle|cent(?:er|re))|middle ([a-z]+)", phrase)
    if middle:
        if middle[2] in ("school", "finger", "ear", "east", "class", "age", "name", "ground"):
            return None
        noun = _group_noun(middle[1] or middle[2], False)
        return OrderedSelection(noun, None, (1,), False) if noun else None
    if match := re.fullmatch(rf"({_COUNT}) (.+) (?:on|at) (?:the )?({_SIDE})", phrase):
        count, subject, direction = match.groups()
    elif match := re.fullmatch(rf"(?:{_MIDDLE}) ({_COUNT}) (.+)|({_COUNT}) (?:{_MIDDLE}) (.+)", phrase):
        count, subject = match.groups()[:2] if match[1] else match.groups()[2:]
        direction = None
    else:
        return None
    noun = _group_noun(subject, True)
    return OrderedSelection(noun, direction, tuple(range(1, _COUNTS[count] + 1)), False) if noun else None


def _separate_shapes(core, box, area):
    """A result can bundle several objects. A substantial clear gap makes its count uncertain."""
    x, y, right, bottom = box
    shortest = min(right - x, bottom - y)
    for axis, occupied in enumerate(core.getprojection()):
        line = bytes(occupied[box[axis] : box[axis + 2]])
        # A distant speck can create a larger gap than the one between
        # two objects. Count each strip just once, stopping at 85%.
        start = box[axis]
        seen = 0
        for gap in re.finditer(b"\x00+", line):
            if len(gap[0]) < max(2, 0.06 * shortest):
                continue
            strip = list(box)
            strip[axis] = start
            strip[axis + 2] = box[axis] + gap.start()
            seen += core.crop(tuple(strip)).histogram()[255]
            if seen > 0.85 * area:
                break
            if seen >= 0.15 * area:
                return True
            start = box[axis] + gap.end()
    return False


def _instance_geometry(mask, peak):
    """Check area and gaps on the nonempty part only. Keep the original canvas bounds."""
    level = round(peak / 2)
    core = mask.point([0] * level + [255] * (256 - level))
    bounds = core.getbbox()
    # The foreground of a single member of a group is usually small. Avoid
    # two more full-frame scans per member without copying large silhouettes.
    x, y, right, bottom = bounds
    box = bounds
    if 2 * (right - x) * (bottom - y) <= core.width * core.height:
        core = core.crop(bounds)
        box = (0, 0, *core.size)
    area = core.histogram()[255]
    return None if _separate_shapes(core, box, area) else (bounds, area)


def counted_masks(masks, count, direction):
    """Ambiguous ordering, fragments and repeated estimates fall back to the artist's prompt."""
    if not count <= len(masks) <= 24:
        return None
    axis = 0 if direction in ("left", "right") else 1
    ranked = []
    for mask in masks:
        peak = mask.getextrema()[1]
        if peak < 64:
            return None
        geometry = _instance_geometry(mask, peak)
        if geometry is None:
            return None
        box, area = geometry
        ranked.append((box[axis], box[axis + 2], area, mask))
    areas = [row[2] for row in ranked]
    if min(areas) < 16 or max(areas) > 6 * min(areas):
        return None
    ranked.sort(key=lambda row: row[0])
    for a, b in pairwise(ranked):
        # Only a small overlap between their silhouettes is tolerable along this axis.
        if b[0] < a[1] - 0.15 * min(a[1] - a[0], b[1] - b[0]):
            return None
    if direction in ("bottom", "right"):
        ranked.reverse()
    return [row[3] for row in ranked[:count]]


def at_position(masks, direction):
    """Pick an unambiguous extreme among comparable instances. A stray fleck
    or a second estimate of the same object must not win on its bounds."""
    if len(masks) < 2:
        return None
    axis = 0 if direction in ("left", "right") else 1
    candidates = []
    for mask in masks:
        peak = mask.getextrema()[1]
        if peak < 64:
            continue
        geometry = _instance_geometry(mask, peak)
        if geometry is None:
            return None
        bounds, area = geometry
        lo, hi = bounds[axis], bounds[axis + 2]
        candidates.append(((lo + hi) / 2, hi - lo, area, mask))
    if len(candidates) < 2:
        return None
    candidates.sort(key=lambda item: item[0], reverse=direction in ("right", "bottom"))
    center, width, area, best = candidates[0]
    other, span, other_area, _ = candidates[1]
    if min(area, other_area) < 16 or max(area, other_area) > 4 * min(area, other_area):
        return None
    if abs(center - other) < max(0.05 * best.size[axis], 0.4 * (width + span)):
        return None
    return best
