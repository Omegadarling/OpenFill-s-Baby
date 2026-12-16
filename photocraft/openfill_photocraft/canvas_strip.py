# OpenFill for PhotoCraft
# SPDX-License-Identifier: Apache-2.0
"""The six movable surfaces of the Canvas bar. The image stays in PhotoCraft."""

from __future__ import annotations

import sys
import tkinter as tk
from dataclasses import dataclass
from tkinter import font as tkfont

from . import ui
from .tips import TOGGLE_KEYS

SIZES = {
    "operations": (560, 54), "engine": (210, 48), "remove": (622, 116),
    "selection": (192, 36), "document": (246, 40), "tools": (190, 40),
}
BG, LINE, FACE, HOVER = "#152127", "#49575f", "#2b3942", "#384952"
TEXT, DIM, MINT, DARK = "#f3f7f9", "#c1cdd3", "#8af1dd", "#102b2b"
DISABLED = "#8b9aa1"
# Icons are in the same 24-unit coordinate system as the rest of the companion.
for _name, _path in {
    "create": "M4 6H12 M4 18H20 V12 M4 6V18 M4 16L9 11L13 15L15 13L20 18 M18 2V10 M14 6H22",
    "pencil": "M3 21L5 15L17 3L21 7L9 19Z M14 6L18 10",
    "erase": "M11 20H7L2 15L14 3L22 11L13 20H21 M7 10L15 18",
    "brush": "M9 14L17 4C21 0 24 4 20 8L11 16 M9 14C4 12 6 18 2 19C9 23 14 17 9 14Z",
    "wand": "M3 18L15 6L18 9L6 21Z M12 9L15 12 M6 3V9 M3 6H9 M20 14V20 M17 17H23 M18 1V4",
    "sliders": "M3 7H7 M12 7H21 M3 17H13 M18 17H21 M7 7A2.5 2.5 0 1 0 12 7A2.5 2.5 0 1 0 7 7 "
               "M13 17A2.5 2.5 0 1 0 18 17A2.5 2.5 0 1 0 13 17",
    "undo": "M8 4L3 9L8 14 M3 9H15C23 9 23 20 15 20H10",
    "redo": "M16 4L21 9L16 14 M21 9H9C1 9 1 20 9 20H14",
    "eye": "M2 12C7 2 17 2 22 12C17 22 7 22 2 12Z M9 12A3 3 0 1 0 15 12A3 3 0 1 0 9 12",
    "full": "M3 9V3H9 M15 3H21V9 M21 15V21H15 M9 21H3V15",
}.items():
    ui.ICONS.setdefault("canvas-" + _name, [("path", _path)])


@dataclass(frozen=True)
class Display:
    document: str
    selection: str
    source: str
    status: str
    method: str
    explanation: str
    count: str
    grow: int
    cast: bool
    editable: bool
    can_remove: bool
    can_grow: bool
    busy: bool
    mode: str = "remove"
    locked: bool = False


def moved(start, current):
    return max(abs(a - b) for a, b in zip(start, current, strict=True)) >= 4


class Strip:
    """One owned window. Any point, even a button, can start a drag."""

    def __init__(self, owner, name):
        self.owner, self.name = owner, name
        self.width, self.height = SIZES[name]
        self.window = w = tk.Toplevel(owner.bar.root, bg=BG)
        w.withdraw()
        w.title("OpenFill · " + name.title())
        if isinstance(getattr(owner.bar, "mac_menu", None), tk.Menu):
            w.configure(menu=owner.bar.mac_menu)
        w.resizable(False, False)
        ui.make_borderless(w, keyboard=False)
        w.protocol("WM_DELETE_WINDOW", owner.fold)
        self.outside = BG
        if sys.platform == "win32":
            # A color key only at the four rounded corners. No canvas-sized overlay.
            try:
                w.attributes("-transparentcolor", "#010101")
                self.outside = "#010101"
            except tk.TclError:
                pass
        self.cv = c = tk.Canvas(w, bg=self.outside, bd=0, highlightthickness=0, takefocus=1,
                                width=self.width, height=self.height)
        c.pack()
        self.hits = []
        self.hover = self.press = self.state = None
        self.dragged = False
        self.images = []
        f = owner.bar.fonts
        self.normal, self.bold = f.body, f.bold
        self.brand = tkfont.Font(root=w, family=f.family, size=-16, weight="bold")
        self._attached = 0
        self.point = None
        c.bind("<Motion>", self._move)
        c.bind("<Leave>", lambda _: self._hover(None))
        c.bind("<ButtonPress-1>", self._down)
        c.bind("<B1-Motion>", self._drag)
        c.bind("<ButtonRelease-1>", self._up)
        c.bind("<<ContextMenu>>", lambda e: owner.reset(name, all_bars=bool(e.state & 1)))
        c.bind("<Escape>", lambda _: owner.fold())
        ui.tip(c, self._tip)

    def attach(self):
        tether = self.owner.bar.tether
        if self.owner.bar.tied and self._attached != tether.hwnd:
            if not tether.attach(self.window):
                raise RuntimeError("PhotoCraft window is unavailable")
            self._attached = tether.hwnd
            self.window.attributes("-topmost", False)
        elif not self.owner.bar.tied:
            self.window.attributes("-topmost", True)

    def place(self, xy):
        if self.point != xy:
            self.point = xy
            self.window.geometry(f"{self.width}x{self.height}+{xy[0]}+{xy[1]}")

    def resize(self, size):
        if size != (self.width, self.height):
            self.width, self.height = size
            self.cv.configure(width=self.width, height=self.height)
            self.state = self.point = None

    def hide(self):
        self.press = self.hover = self.point = None
        self.state = None
        self.window.withdraw()

    def _hit(self, event):
        for x, y, w, h, action, tip in self.hits:
            if x <= event.x < x + w and y <= event.y < y + h:
                return action, tip
        return None, ""

    def _tip(self, event):
        return self._hit(event)[1] or "Drag to position. Right-click to reset this bar. Shift + right-click resets all."

    def _hover(self, action):
        if self.hover != action:
            self.hover = action
            if self.state:
                self.draw(self.state, force=True)
        self.cv.configure(cursor="hand2" if action else "fleur")

    def _move(self, event):
        if self.press is None:
            self._hover(self._hit(event)[0])

    def _down(self, event):
        self.press = ((event.x_root, event.y_root), self.point, self._hit(event)[0])
        self.dragged = False
        self.window.lift()

    def _drag(self, event):
        if not self.press:
            return
        (x, y), start, _ = self.press
        now = event.x_root, event.y_root
        if self.dragged or moved((x, y), now):
            self.dragged = True
            self.cv.configure(cursor="fleur")
            self.owner.drag(self, (start[0] + now[0] - x, start[1] + now[1] - y))

    def _up(self, event):
        if not self.press:
            return
        self._drag(event)
        _, _, action = self.press
        self.press = None
        self._hover(None)
        if self.dragged:
            self.owner.pin(self)
        elif action and self._hit(event)[0] == action:
            self.owner.invoke(action, self, event)

    def _image(self, x, y, image):
        self.images.append(image)
        self.cv.create_image(x, y, image=image, anchor="nw")

    def _label(self, x, y, value, color=TEXT, font=None):
        self.cv.create_text(x, y, anchor="w", text=value, fill=color, font=font or self.normal)

    def _button(self, bounds, action, tip, *, icon="", text="", tone="", arrow=False, enabled=True):
        x, y, w, h = bounds
        self.hits.append((*bounds, action if enabled else None, tip))
        fill, ink = {
            "": (BG, DIM), "field": (FACE, TEXT), "active": ("#244a44", MINT), "go": (MINT, DARK),
        }[tone]
        if not enabled:
            fill, ink = (FACE if tone else BG), DISABLED
        elif self.hover == action:
            fill = "#b2f8e9" if tone == "go" else HOVER
        if fill != BG:
            self._image(x, y, ui.rrect(w, h, 8, fill, BG))
        font = self.bold if tone in ("active", "go") else self.normal
        iw = 18 if icon else 0
        gap = 7 if icon and text else 0
        text = ui.ellipsize(text, font, w - 12 - iw - gap - (22 if arrow else 0)) if text else ""
        start = x + 10 if arrow else x + (w - iw - gap - font.measure(text)) // 2
        if icon:
            self._image(start, y + (h - iw) // 2, ui.icon(icon, ink, iw, fill))
        if text:
            self._label(start + iw + gap, y + h // 2, text, ink, font)
        if arrow:
            self._image(x + w - 23, y + h // 2 - 7, ui.icon("chevron", ink, 14, fill))

    def draw(self, state, *, force=False):
        if self.state == state and not force:
            return
        self.state = state
        self.cv.delete("all")
        self.images.clear()
        self.hits.clear()
        radius = 18 if self.name == "selection" else 12
        self._image(0, 0, ui.rrect(self.width, self.height, radius, BG, self.outside, LINE))
        getattr(self, "_paint_" + self.name)(state)

    def _paint_operations(self, state):
        compact = self.width < 560
        self.hits.append((6, 6, 42, 42, "visibility", f"Hide OpenFill controls ({TOGGLE_KEYS})"))
        self._image(14, 13, ui.app_icon(28, BG))
        if not compact:
            self.hits.append((48, 6, 74, 42, "visibility", f"Hide OpenFill controls ({TOGGLE_KEYS})"))
            self._label(48, 27, "OpenFill", TEXT, self.brand)
            self.cv.create_line(123, 13, 123, 41, fill=LINE)
        active = "fill" if state.mode == "expand" else state.mode
        for i, (action, text, icon, x, width) in enumerate((
            ("generate", "Generate", "canvas-create", 131, 119), ("select", "Select", "selection", 251, 99),
            ("fill", "Edit", "canvas-pencil", 351, 86), ("remove", "Remove", "canvas-erase", 439, 112),
        )):
            if compact:
                x, width = 49 + i * 41, 39
            self._button((x, 8, width, 38), action, text, icon=icon, text="" if compact else text,
                         tone="active" if action == active else "", enabled=not state.locked)
        if compact:
            self._button((219, 8, 37, 38), "layout", "Toolbar placement and size", icon="canvas-full")

    def _paint_engine(self, state):
        # Select skips periodic model discovery. Its mode label is neither
        # a connection warning nor evidence that the encoder is installed.
        color = {"Ready": MINT, "Select": DIM}.get(state.status, "#ffbd73")
        detail = "Select · Open to check the connection" if state.status == "Select" else state.status
        self._image(13, 20, ui.dot(color, BG, 8))
        self._button((23, 6, 106, 36), "engine", state.source + " · " + detail,
                     text=state.source, arrow=True)
        self.cv.create_line(132, 10, 132, 38, fill=LINE)
        self._button((136, 6, 34, 36), "settings", "Engine, toolbar layout and models", icon="canvas-sliders")
        self._button((170, 6, 34, 36), "fold", f"Hide OpenFill controls ({TOGGLE_KEYS})", icon="close")

    def _paint_document(self, state):
        self._image(14, 11, ui.icon("image", DIM, 18, BG))
        self._label(40, 20, ui.ellipsize(state.document, self.normal, 126), TEXT)
        self.cv.create_line(171, 9, 171, 31, fill=LINE)
        self._button((176, 4, 64, 32), "view", "Fit, actual pixels and zoom", text="Fit", arrow=True,
                     enabled=bool(state.document) and not state.busy)

    def _paint_tools(self, state):
        for i, (name, tip, icon) in enumerate((
            ("undo", "Undo in PhotoCraft", "undo"), ("redo", "Redo in PhotoCraft", "redo"),
            ("edges", "Toggle selection edges", "eye"), ("screen", "Cycle PhotoCraft screen mode", "full"),
        )):
            self._button((7 + 45 * i, 4, 41, 32), name, tip, icon="canvas-" + icon, enabled=state.editable)

    def _paint_selection(self, state):
        self._image(14, 10, ui.icon("selection", TEXT, 16, BG))
        bounds, _, area = state.selection.partition(" · ")
        suffix = " · " + area if area else ""
        # Keep the area visible even for five-digit canvas dimensions.
        label = ui.ellipsize(bounds, self.normal, 140 - self.normal.measure(suffix)) + suffix
        self._label(38, 18, label)
        tip = (f"Selection bounds {bounds} px. " +
               ("The percentage counts soft edges by opacity. Click to refine the mask."
                if area.endswith("%") else "Click to measure selected pixels and refine the mask."))
        self.hits.append((0, 0, 192, 36, "refine" if state.can_grow else None, tip))

    def _paint_remove(self, state):
        if self.width < 622:
            self._small_remove(state)
            return
        for dx in (13, 18):
            for dy in (27, 32, 37):
                self._image(dx, dy, ui.dot("#8498a2", BG, 3))
        button = self._button
        button((33, 13, 190, 40), "method", state.explanation, text=state.method, arrow=True, tone="field",
               icon="canvas-wand" if state.method == "Automatic" else "", enabled=not state.busy)
        button((231, 13, 39, 40), "add", "Selection Brush · add", icon="canvas-brush", tone="field",
               enabled=state.editable)
        button((278, 13, 39, 40), "subtract", "Selection Brush · subtract", icon="canvas-erase",
               tone="field", enabled=state.can_grow)
        self.cv.create_line(329, 18, 329, 48, fill=LINE)
        button((335, 13, 49, 40), "grow", f"Grow the selection by {state.grow} px now", text="Grow",
               enabled=state.can_grow)
        button((385, 13, 80, 40), "pixels", "Set the amount, then click Grow", text=f"{state.grow} px",
               tone="field", arrow=True, enabled=not state.busy)
        button((478, 13, 130, 40), "go", state.explanation, icon="canvas-wand", text="Remove", tone="go",
               enabled=state.can_remove)
        self.cv.create_line(17, 65, 605, 65, fill=LINE)
        self.hits.append((15, 72, 276, 36, "cast" if not state.busy else None, "Include shadows and reflections"))
        self._image(19, 81, ui.rrect(18, 18, 5, MINT if state.cast else FACE, BG, MINT if state.cast else LINE))
        if state.cast:
            self._image(21, 83, ui.icon("check", DARK, 14, MINT))
        self._label(46, 90, "Include shadows and reflections", TEXT if self.hover != "cast" else MINT)
        text = ui.ellipsize(state.count, self.normal, 289)
        self._label(601 - self.normal.measure(text), 90, text, DIM)
        self.hits.append((306, 71, 299, 36, "method" if not state.busy else None, state.explanation))

    def _small_remove(self, state):
        self._button((10, 10, 151, 37), "method", state.explanation, text=state.method,
                     arrow=True, tone="field", enabled=not state.busy)
        for x, action, icon in ((166, "add", "canvas-brush"), (207, "subtract", "canvas-erase")):
            self._button((x, 10, 36, 37), action, "Selection Brush · " + action, icon=icon, tone="field",
                         enabled=state.editable if action == "add" else state.can_grow)
        self._button((249, 10, 54, 37), "grow", "Grow selection now", text="Grow", enabled=state.can_grow)
        self._button((308, 10, 83, 37), "pixels", "Set grow amount", text=f"{state.grow} px", arrow=True,
                     tone="field", enabled=not state.busy)
        self._button((10, 55, 226, 37), "cast", "Include shadows and reflections",
                     text=("✓  " if state.cast else "□  ") + "Shadows and reflections",
                     tone="active" if state.cast else "", enabled=not state.busy)
        self._button((245, 55, 146, 37), "go", state.explanation, icon="canvas-wand",
                     text="Remove", tone="go", enabled=state.can_remove)
