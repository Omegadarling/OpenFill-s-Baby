# SPDX-License-Identifier: Apache-2.0
"""Selection-only controls for the native companion."""

from __future__ import annotations

import base64
import io
import os
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk

from PIL import Image

from . import ui
from .selection import MAX_GROW_PIXELS, STALE, saved_grow_pixels, valid_grow_pixels
from .whole import OPTION as WHOLE_OPTION

QUICK_GROW_PIXELS = 64
# Shown in place of the preview while nothing is read because the artist is working in PhotoCraft (the page says the same).
AWAY = "Move the pointer here to show the canvas."
# The same where the pointer cannot be followed (see pointer_is_followed): a click gives the panel the keyboard.
AWAY_CLICK = "Click here to show the canvas."


def pointer_is_followed() -> bool:
    """False in a Wayland session. Tk is an X11 program there (XWayland) and learns where the pointer is only
    while it is over an X11 window: once it is over PhotoCraft's own window, the last position, just inside the
    panel, keeps being reported. The panel then goes by the keyboard alone."""
    if sys.platform in ("win32", "darwin"):
        return True
    return not (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland")


def grow_slider(parent, variable, maximum):
    """Use Tk's scale gestures with PhotoCraft's dark-theme track and round handle."""
    from PIL import ImageDraw

    style = ttk.Style(parent)
    name = "OpenFill.Horizontal.TScale"
    if "OpenFill.slider" not in style.element_names():
        knob = Image.new("RGBA", (20 * ui.SS, 20 * ui.SS))
        draw = ImageDraw.Draw(knob)
        draw.ellipse((3 * ui.SS, 4 * ui.SS, 17 * ui.SS, 18 * ui.SS), fill=(0, 0, 0, 90))
        draw.ellipse((4 * ui.SS, 4 * ui.SS, 16 * ui.SS, 16 * ui.SS), fill="#ececec", outline="#282828", width=ui.SS)
        grip = ui.photo(knob.resize((20, 20), Image.Resampling.LANCZOS))
        draw.ellipse((0, 0, 20 * ui.SS - 1, 20 * ui.SS - 1), outline=ui.DIM, width=ui.SS)
        focused = ui.photo(knob.resize((20, 20), Image.Resampling.LANCZOS))
        track = tk.PhotoImage(master=parent, width=21, height=22)
        track.put(ui.BG, to=(0, 0, 21, 22))
        track.put("#4a4a4a", to=(9, 10, 12, 13))
        # ttk retains image names; keep their Python owners for the lifetime of this Tk interpreter.
        parent._root()._openfill_grow_images = (track, grip, focused)
        style.element_create("OpenFill.trough", "image", track, border=(10, 0), sticky="ew")
        style.element_create("OpenFill.slider", "image", grip, ("focus", focused), ("active", focused))
        style.layout(
            name,
            [
                (
                    "OpenFill.trough",
                    {
                        "sticky": "ew",
                        "children": [
                            ("OpenFill.slider", {"side": "left", "sticky": ""}),
                        ],
                    },
                )
            ],
        )
    scale = ttk.Scale(parent, style=name, from_=1, to=maximum, orient="horizontal", takefocus=True)

    def from_slider(value):
        pixels = round(float(value))
        if variable.get() != pixels:
            variable.set(pixels)

    def from_number(*_):
        if round(scale.get()) != variable.get():
            scale.set(variable.get())

    scale.configure(command=from_slider)
    variable.trace_add("write", from_number)
    scale.set(variable.get())
    return scale


class SelectView(tk.Frame):
    def __init__(self, bar, parent):
        super().__init__(parent, bg=ui.BG)
        self.bar = bar
        self.key = self.loading = ""
        self.mask_shown = False
        self.document = None
        self.retry_at = 0.0
        self.photo, self.rect = None, None
        self.drag_start = None
        self.dragged = False
        self.operation = "replace"
        self.query = tk.StringVar()
        self.last_grow = saved_grow_pixels(getattr(bar.service.selection, "grow_pixels", None))
        self.grow_amount = tk.StringVar(self, value=str(self.last_grow))
        self.radius = tk.IntVar(self, value=self.last_grow)
        self.syncing_grow = False
        ui.small(
            self,
            "WeVisOne-VL · Click an object, drag a box around it, or describe it.",
        ).pack(anchor="w")
        self.canvas = tk.Canvas(
            self, bg=ui.WELL, width=ui.CW, height=184, bd=0, highlightthickness=0, cursor="crosshair"
        )
        self.canvas.pack(anchor="w", pady=(6, 8))
        self.canvas.bind("<ButtonPress-1>", self._press)
        self.canvas.bind("<B1-Motion>", self._drag)
        self.canvas.bind("<ButtonRelease-1>", self._release)
        self.canvas.bind("<Escape>", self._cancel_drag)
        self.canvas.bind("<Unmap>", self._cancel_drag)
        self.show_mask = ui.Button(self, "Show selection overlay", lambda: self.update_view(show_mask=True))
        self.ops = ui.Seg(
            self, (("replace", "Replace"), ("add", "Add"), ("subtract", "Subtract")), self._operation, ui.CW, 12
        )
        self.ops.pack(anchor="w")
        self.ops.set(self.operation)
        self.whole = ui.Checkbox(self, WHOLE_OPTION, ui.CW)
        # Both panels share this choice (web.Api.options). The panel's own file is where older builds kept it.
        self.whole.set(bar.api.option("selectWhole", bar.prefs.get("selectWhole", True)))
        self.whole.var.trace_add("write", lambda *_: bar._option_changed("selectWhole", self.whole.get()))
        self.whole.pack(anchor="w", pady=(4, 0))
        ui.caption(self, "Describe an object (optional)").pack(anchor="w", pady=(10, 3))
        self.entry = tk.Entry(
            self,
            textvariable=self.query,
            bg=ui.WELL,
            fg=ui.TEXT,
            insertbackground=ui.TEXT,
            relief="flat",
            font=bar.fonts.body,
        )
        self.entry.pack(fill="x", ipady=5)
        self.entry.bind("<Return>", lambda _: self.submit("describe"))
        self.query.trace_add("write", lambda *_: self.buttons())
        row = ui.frame(self)
        row.pack(fill="x", pady=(8, 0))
        self.grow = ui.Button(row, "Grow", lambda: self.submit("grow"), width=60)
        self.grow.pack(side="right")
        ui.small(row, "px", wrap=0).pack(side="right", padx=(3, 7))
        self.grow_entry = tk.Entry(
            row,
            textvariable=self.grow_amount,
            width=4,
            justify="center",
            bg=ui.WELL,
            fg=ui.TEXT,
            insertbackground=ui.TEXT,
            relief="flat",
            highlightthickness=1,
            highlightbackground=ui.LINE,
            highlightcolor=ui.ACCENT,
            font=bar.fonts.body,
        )
        self.grow_entry.pack(side="right", ipady=4, padx=(5, 0))
        self.grow_entry.bind("<Return>", self._enter_grow)
        self.grow_entry.bind("<KP_Enter>", self._enter_grow)
        ui.small(row, "Grow selection", wrap=0).pack(side="left")
        self.grow_scale = grow_slider(row, self.radius, max(QUICK_GROW_PIXELS, self.last_grow))
        self.grow_scale.pack(side="left", fill="x", expand=True)
        self.grow_amount.trace_add("write", self._grow_number_changed)
        self.radius.trace_add("write", self._grow_slider_changed)
        from .tips import CONTROLS

        ui.tip(self.canvas, CONTROLS["select.canvas"])
        ui.tip(self.show_mask, CONTROLS["select.overlay"])
        self.ops.set_tips(lambda key: CONTROLS.get(f"select.{key}", ""))
        ui.tip(self.whole, CONTROLS["select.whole"])
        ui.tip(self.entry, CONTROLS["select.query"])
        for widget in (self.grow_scale, self.grow_entry):
            ui.tip(widget, CONTROLS["select.grow"])
        ui.tip(self.grow, CONTROLS["select.grow_button"])

    def _pixels(self):
        value = self.grow_amount.get()
        if value.isascii() and value.isdecimal() and len(value) <= 3:
            pixels = int(value)
            if valid_grow_pixels(pixels):
                return pixels
        return None

    def _grow_number_changed(self, *_):
        if self.syncing_grow:
            return
        pixels = self._pixels()
        if pixels is not None:
            self.syncing_grow = True
            try:
                self.grow_scale.configure(to=max(QUICK_GROW_PIXELS, pixels))
                self.radius.set(pixels)
            finally:
                self.syncing_grow = False
        self.grow_entry.configure(
            highlightbackground=ui.LINE if pixels is not None else ui.BAD,
            highlightcolor=ui.ACCENT if pixels is not None else ui.BAD,
        )
        self.buttons()

    def _grow_slider_changed(self, *_):
        if self.syncing_grow:
            return
        self.syncing_grow = True
        try:
            self.grow_amount.set(str(self.radius.get()))
        finally:
            self.syncing_grow = False
        self.grow_entry.configure(highlightbackground=ui.LINE, highlightcolor=ui.ACCENT)
        self.buttons()

    def _enter_grow(self, _event):
        self.submit("grow")
        return "break"

    def _operation(self, value):
        self.operation = value
        self.ops.set(value)
        self.buttons()

    def buttons(self):
        pc = self.bar.watcher.snapshot()
        idle = not self.bar.service.busy() and not self.bar.service.layers
        ready = bool(idle and self.key and self.key == pc.get("documentKey"))
        self.grow.set(disabled=not (idle and pc.get("selection") and self._pixels() is not None))
        self.bar.go.set(
            disabled=not (ready and self.query.get().strip() and (pc.get("selection") or self.operation != "subtract"))
        )

    def update_view(self, *, show_mask=False):
        if self.bar.gui_hidden or self.bar.canvas_waiting or "edit" in self.bar.sections.collapsed:
            return
        saved = saved_grow_pixels(getattr(self.bar.service.selection, "grow_pixels", None))
        if saved != self.last_grow:
            if self._pixels() == self.last_grow:
                self.grow_amount.set(str(saved))
            self.last_grow = saved
        pc = self.bar.watcher.snapshot()
        key = pc.get("documentKey") or ""
        document = pc.get("document")
        blocked = bool(self.bar.service.layers)
        if self.key != key or blocked:
            self._cancel_drag()
            self.key, self.rect = "", None
            self.mask_shown = False
        if not key or blocked or document != self.document:
            self.canvas.delete("all")
            self.photo = None
        self.document = document
        here = show_mask or self._artist_here()
        if self.photo is None:
            self.canvas.delete("hint")
            msg = (
                "Keep or discard the current choices first."
                if blocked
                else "Open an image in PhotoCraft."
                if not key
                else "Reading the canvas…"
                if here or self.loading
                else AWAY
                if pointer_is_followed()
                else AWAY_CLICK
            )
            self.canvas.create_text(ui.CW / 2, 92, text=msg, fill=ui.DIM, tags="hint")
        self.buttons()
        if key and pc.get("selection") and not blocked and not self.mask_shown:
            if not self.show_mask.winfo_manager():
                self.show_mask.pack(anchor="w", before=self.ops, pady=(0, 6))
            self.show_mask.set(disabled=bool(self.loading or self.bar.service.busy() or self.key != key))
        else:
            self.show_mask.pack_forget()
        if (
            not key
            or (self.key == key and not show_mask)
            or self.loading
            or blocked
            or self.bar.service.busy()
            or time.monotonic() < self.retry_at
        ):
            return
        # Reading the canvas briefly puts a copy of a layered document in front in PhotoCraft, where a key press
        # or a click would go to the copy. So it is read only while the artist is at the panel, or asked for the
        # overlay: never while they work in PhotoCraft (deleting or moving layers, or just after choosing another
        # document). A picture already shown stays meanwhile, out of date and not clickable (self.key is empty).
        if not here:
            return
        self.loading = key

        def read():
            try:
                result = self.bar.service.selection_preview(key, show_mask=show_mask)
                with Image.open(io.BytesIO(base64.b64decode(result["image"]))) as im:
                    im.thumbnail((ui.CW, 184), Image.Resampling.LANCZOS)
                    picture = im.copy()
                self.bar.calls.put((self._ready, (key, picture, "", result["maskShown"], show_mask)))
            except Exception as exc:
                self.bar.calls.put((self._ready, (key, None, str(exc), False, show_mask)))

        threading.Thread(target=read, name="openfill-selection-preview", daemon=True).start()

    def _artist_here(self):
        """True while the artist is at the panel: the pointer is over one of its windows or it has the keyboard.
        Where the pointer cannot be followed, only the keyboard counts (a click in the panel gives it)."""
        root = self.bar.root
        try:
            over = pointer_is_followed() and root.winfo_containing(*root.winfo_pointerxy()) is not None
            return over or root.focus_displayof() is not None
        except (tk.TclError, KeyError):  # a window Tk itself made (a menu) or one that just closed
            return False

    def _ready(self, key, picture, error, mask_shown=False, asked=False):
        """A read finished. ``asked`` is True when the artist asked for it (Show selection overlay)."""
        self.loading = ""
        if self.bar.tab.get() != "select" or self.bar.watcher.snapshot().get("documentKey") != key:
            return
        if error:
            self.retry_at = time.monotonic() + 2
            # An automatic read speaks only on the panel's own line, never in a dialog over PhotoCraft.
            # A document that moved on during the read is not an error: the next tick reads again.
            if asked or (error != STALE and "edit" not in self.bar.sections.collapsed):
                self.bar._say(error, ui.BAD)
            return
        self.canvas.delete("all")
        self.photo = ui.photo(picture)
        left, top = (ui.CW - picture.width) // 2, (184 - picture.height) // 2
        self.canvas.create_image(left, top, anchor="nw", image=self.photo)
        self.rect = left, top, picture.width, picture.height
        self.key = key
        self.mask_shown = mask_shown
        if mask_shown:
            self.show_mask.pack_forget()
        self.buttons()

    def _point(self, event):
        if self.rect is None:
            return None
        left, top, width, height = self.rect
        point = [(event.x - left) / width, (event.y - top) / height]
        return point if all(0 <= p < 1 for p in point) else None

    def _click(self, event):
        point = self._point(event)
        if point is not None:
            self.submit("click", point)

    def _press(self, event):
        self._cancel_drag()
        if not pointer_is_followed():
            # The hint asks for a click here: it gives the panel the keyboard, however its window is made.
            self.canvas.focus_force()
        if self.key and not self.bar.service.busy() and self._point(event) is not None:
            self.canvas.focus_set()
            self.drag_start = (event.x, event.y)

    def _drag(self, event):
        if self.drag_start is None or self.rect is None:
            return None
        x, y = self.drag_start
        if not self.dragged and max(abs(event.x - x), abs(event.y - y)) < 4:
            return None
        self.dragged = True
        left, top, width, height = self.rect
        end_x = max(left, min(left + width, event.x))
        end_y = max(top, min(top + height, event.y))
        x1, x2 = sorted((x, end_x))
        y1, y2 = sorted((y, end_y))
        self.canvas.delete("drag-box")
        self.canvas.create_rectangle(x1, y1, x2, y2, tags="drag-box", outline=ui.ACCENT, width=2, dash=(4, 2))
        if x1 == x2 or y1 == y2:
            return None
        return [(x1 - left) / width, (y1 - top) / height, (x2 - left) / width, (y2 - top) / height]

    def _release(self, event):
        if self.drag_start is None:
            return
        box = self._drag(event)
        dragged = self.dragged
        self._cancel_drag()
        if box is not None:
            self.submit("box", box)
        elif not dragged:
            self._click(event)

    def _cancel_drag(self, _event=None):
        if self.drag_start is None:
            return None
        self.drag_start, self.dragged = None, False
        self.canvas.delete("drag-box")
        return "break"

    def submit(self, action, target=None):
        if self.bar.service.busy():
            return
        params = {"action": action, "key": self.key, "operation": self.operation, "query": self.query.get().strip(),
                  "whole": self.whole.get()}
        if action == "grow":
            pixels = self._pixels()
            if pixels is None:
                self.bar._say(f"Enter a whole number from 1 to {MAX_GROW_PIXELS} pixels.", ui.BAD)
                return
            pc = self.bar.watcher.snapshot()
            if self.bar.service.layers or not pc.get("selection") or not pc.get("documentKey"):
                return
            params.update(key=pc["documentKey"], pixels=pixels)
        elif action == "click":
            params["point"] = target
        elif action == "box":
            params["box"] = target
        try:
            self.bar.service.start("select", params)
        except (ValueError, RuntimeError) as exc:
            self.bar._say(str(exc), ui.BAD)
