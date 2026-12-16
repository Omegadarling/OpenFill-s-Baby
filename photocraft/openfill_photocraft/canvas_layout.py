# OpenFill for PhotoCraft
# SPDX-License-Identifier: Apache-2.0
"""Placement of the floating Canvas bars, in screen pixels like Tether.rect()."""

from __future__ import annotations

from collections.abc import Mapping

Point = tuple[int, int]
Bounds = tuple[int, int, int, int]  # left, top, right, bottom
Sizes = Mapping[str, Point]
# Place the large, hard-to-fit bars first. The compact selection label can move around them.
WORKFLOWS = ("generate", "select", "fill", "expand", "results", "progress")
PANELS = ("method", "pixels", "view", "engine", "models", "cloud", "settings", "reconnect",
          "advanced", "references", "history", "layout", "compare", "refine", "notice", "generation", "local_engine")
NAMES = (*WORKFLOWS, "remove", "operations", "engine", "document", "tools", "selection")
INSETS = (80, 124, 350, 56)  # tool rail, menus, layers dock, status bar
GAP = 10


def clamp(bounds: Bounds, size: Point, point: Point) -> Point:
    """Keep the whole bar reachable, including on monitors left of the primary one."""
    left, top, right, bottom = bounds
    w, h = size
    x, y = point
    return max(left, min(x, right - w)), max(top, min(y, bottom - h))


def pin(bounds: Bounds, size: Point, point: Point, *, snap: int = 10) -> list[float]:
    """Save the top left as fractions of the available travel, snapping near an edge."""
    left, top, right, bottom = bounds
    w, h = size
    x, y = clamp(bounds, size, point)

    def fraction(offset: int, span: int) -> float:
        if span <= 0:
            return 0.0
        if min(offset, span - offset) <= snap:
            return 0.0 if 2 * offset <= span else 1.0
        return offset / span

    return [fraction(x - left, right - left - w), fraction(y - top, bottom - top - h)]


def clean_pins(raw: object) -> dict[str, list[float]]:
    """Drop damaged preferences one bar at a time. Missing keys use defaults."""
    if not isinstance(raw, Mapping):
        return {}
    return {
        name: list(pair)
        for name, pair in raw.items()
        if (name in NAMES or name in {"panel:" + key for key in PANELS})
        and isinstance(pair, (list, tuple))
        and len(pair) == 2
        and all(type(n) in (float, int) and 0 <= n <= 1 for n in pair)
    }


def _box(point: Point, size: Point) -> Bounds:
    x, y = point
    return x, y, x + size[0], y + size[1]


def _clear(box: Bounds, used: list[Bounds], gap: int) -> bool:
    x, y, right, bottom = box
    return all(right + gap <= x1 or x >= x2 + gap or bottom + gap <= y1 or y >= y2 + gap for x1, y1, x2, y2 in used)


def fits(bounds: Bounds, sizes: Sizes, points: Mapping[str, Point]) -> bool:
    """False signals that the host should offer the compact panel instead."""
    used = []
    for name, size in sizes.items():
        if name not in points or clamp(bounds, size, points[name]) != points[name]:
            return False
        box = _box(points[name], size)
        if box[2] > bounds[2] or box[3] > bounds[3] or not _clear(box, used, 0):
            return False
        used.append(box)
    return True


def _slot(bounds: Bounds, size: Point, target: Point, used: list[Bounds], gap: int) -> Point | None:
    """The nearest free point is on a boundary or in line with the requested position."""
    x, y = clamp(bounds, size, target)
    if _clear(_box((x, y), size), used, gap):
        return x, y
    left, top, right, bottom = bounds
    w, h = size
    xs, ys = {x, left, right - w}, {y, top, bottom - h}
    for x1, y1, x2, y2 in used:
        xs.update((x1 - gap - w, x2 + gap))
        ys.update((y1 - gap - h, y2 + gap))
    candidates = (
        ((a - x) ** 2 + (b - y) ** 2, a, b)
        for a in xs if left <= a <= right - w
        for b in ys if top <= b <= bottom - h and _clear(_box((a, b), size), used, gap)
    )
    best = min(candidates, default=None)
    return best[1:] if best else None


def _canvas(bounds: Bounds, sizes: Sizes, insets: Bounds) -> Bounds:
    """Yield space from the dock and tool rail on small displays before clipping a bar."""
    left, top, right, bottom = bounds
    rail, menus, dock, status = insets
    spare = max(0, right - left - max(w for w, _ in sizes.values()))
    rail = min(rail, spare // 2)
    dock = min(dock, spare - rail)
    width = right - left - rail - dock
    needed = sum(h + GAP for _, h in sizes.values()) - GAP
    for a, b in (("operations", "engine"), ("document", "tools")):
        if a in sizes and b in sizes and sizes[a][0] + GAP + sizes[b][0] <= width:
            needed -= min(sizes[a][1], sizes[b][1]) + GAP
    spare = max(0, bottom - top - needed)
    status = min(status, spare // 2)
    menus = min(menus, spare - status)
    return left + rail, top + menus, right - dock, bottom - status


def positions(
    bounds: Bounds, sizes: Sizes, pins: object = None, *, insets: Bounds | None = None,
) -> dict[str, Point]:
    """Lay out visible bars. A resize can displace a pinned bar without altering its saved position."""
    if not sizes:
        return {}
    saved = clean_pins(pins)
    canvas = _canvas(bounds, sizes, insets if insets is not None else INSETS)
    left, top, right, bottom = canvas
    width, height = right - left, bottom - top
    footer = max((sizes[k][1] + GAP for k in ("document", "tools") if k in sizes), default=0)
    result: dict[str, Point] = {}
    used = []
    for name in sorted(NAMES, key=lambda k: k not in saved):
        if name not in sizes:
            continue
        w, h = sizes[name]
        area = canvas
        if name in saved:
            area = bounds
            u, v = saved[name]
            x = bounds[0] + round(u * (bounds[2] - bounds[0] - w))
            y = bounds[1] + round(v * (bounds[3] - bounds[1] - h))
        elif name in WORKFLOWS:
            x = left + (width - w) // 2
            y = bottom - h - max(footer, height // 10)
        elif name == "remove":
            x = right - w - min(width // 16, (width - w) // 2)
            # Keep Remove near the footer. A proportional gap used to push
            # it farther over the subject as the editor grew taller.
            y = bottom - h - max(footer, GAP)
        elif name == "selection":
            # Selection bounds are in document pixels. Keep this label near the
            # removal controls until the editor supplies a screen transform.
            anchor = next((n for n in WORKFLOWS if n in sizes), "remove")
            rx, ry = result.get(anchor, (right - w, bottom - footer))
            x = rx + round(0.85 * (sizes.get(anchor, (w, h))[0] - w))
            y = ry - h - (GAP if anchor == "remove" else max(GAP, height // 10))
        else:
            x = left if name in ("operations", "document") else right - w
            y = top if name in ("operations", "engine") else bottom - h
        point = _slot(area, (w, h), (x, y), used, GAP)
        if point is None and area != bounds:
            point = _slot(bounds, (w, h), (x, y), used, GAP)
        if point is None:
            point = _slot(bounds, (w, h), (x, y), used, 0) or clamp(bounds, (w, h), (x, y))
        result[name] = point
        used.append(_box(point, (w, h)))
    if saved and not fits(bounds, sizes, result):
        # A pin in the middle of a shrunken window can block both sides of a wide
        # bar. Reflow with defaults for this size only. The pins remain intact.
        return positions(bounds, sizes, insets=insets)
    return result


def floating(bounds, size, key, pins, sizes, points):
    """Prefer an unoccupied slot near the trigger, leaving the underlying controls still."""
    left, t, r, b = bounds
    w, h = size
    if key in pins:
        u, v = pins[key]
        return clamp(bounds, size, (left + round(u * (r - left - w)), t + round(v * (b - t - h))))
    name = key.removeprefix("panel:")
    target = (r - w - 28, t + max(10, (b - t - h) // 2))
    if name in {"method", "view", "pixels", "history", "references"}:
        anchor = "document" if name == "view" else next((n for n in WORKFLOWS if n in points), "remove")
        x, y = points.get(anchor, (left + 22, b - 80))
        target = (x + (320 if name == "pixels" else 0), y - h - GAP)
    elif name == "layout":
        x, y = points["operations"]
        target = x, y + sizes["operations"][1] + GAP
    elif name == "notice":
        target = left + (r - left - w) // 2, t + 86
    used = [_box(point, sizes[n]) for n, point in points.items()]
    return _slot(bounds, size, target, used, GAP) or clamp(bounds, size, target)
