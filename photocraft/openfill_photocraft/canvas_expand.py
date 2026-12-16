# OpenFill for PhotoCraft
# SPDX-License-Identifier: Apache-2.0
"""Movable outpainting controls. All handles use preview coordinates."""

from __future__ import annotations

import threading
import tkinter as tk

from PIL import Image, ImageDraw

from openfill import ui_expand as geometry

from . import canvas_widgets as cw
from . import ui
from .expand_view import TK_CURSORS

EDGES = ("Left", "Top", "Right", "Bottom")
ZERO = (0, 0, 0, 0)


def _parse(strings):
    if len(strings) != 4 or any(not s.isascii() or not s.isdecimal() or len(s) > 4 for s in strings):
        return None
    margins = tuple(map(int, strings))
    return margins if max(margins) <= geometry.MAX_MARGIN else None


def _drag(view, current, handle, dx, dy):
    m = geometry.drag_margins(geometry.Margins(*current), handle, dx, dy, view.scale)
    # Only add pixels. A stroke across the original edge must never crop the picture.
    return tuple(max(0, n) for n in (m.left, m.top, m.right, m.bottom))


def _thumbnail(service, key, deliver):
    def job():
        try:
            service.selection_preview(key)
            source = service.selection.source
            if source is None or service.selection.key != key:
                raise ValueError("The document changed.")
            thumb = source.resize(thumb_size(source.size), Image.Resampling.LANCZOS)
        except Exception:  # noqa: BLE001 - geometry and input still work without a preview
            thumb = None
        deliver(thumb)

    threading.Thread(target=job, daemon=True, name="OpenFill expand preview").start()


def thumb_size(size):
    factor = min(1, 720 / size[0], 320 / size[1])
    return tuple(max(1, round(n * factor)) for n in size)


def build(card):
    panel = _Expand(card)
    card.cleanup = panel.close
    return panel.refresh


class _Expand:
    def __init__(self, card):
        self.card, self.ws, self.bar = card, card.ws, card.bar
        self.key, self.size, self.drag = None, None, None
        self.view = self.thumbnail = self.photo = self.checkers = None
        self.closed = self.resetting = self.loading = False
        self.values = [tk.StringVar(card.body, "0") for _ in EDGES]
        compact = self.ws.width < 800
        area = cw.frame(card.body, padx=11, pady=7)
        row = cw.frame(area)
        cw.label(row, "⠿", color=cw.DIM)
        cw.label(row, "Expand canvas", bold=True)
        cw.button(row, "", lambda: self.ws.panel("advanced"), icon="canvas-sliders", side="right")
        cw.button(row, "Edit", lambda: self.ws.navigate("fill"), icon="back", tone="flat", side="right")
        cw.button(row, "Reset", lambda: self.set_values(ZERO), tone="flat", side="right")
        if compact:
            row = cw.frame(area)
        self.size_label = cw.label(row, "", color=cw.MINT, padx=6)
        self.size_label.configure(width=34)
        self.area = (320, 98) if compact else (680, 145)
        self.canvas = c = tk.Canvas(area, bg=cw.FIELD, width=self.area[0], height=self.area[1],
                                    bd=0, highlightthickness=0)
        c.pack(pady=4)
        c.bind("<ButtonPress-1>", self.press)
        c.bind("<B1-Motion>", self.move)
        c.bind("<ButtonRelease-1>", self.release)
        c.bind("<Motion>", self.hover)
        ui.tip(c, "Drag an edge or corner to add space in 8 px steps. Type a value for exact placement.")
        row = cw.frame(area, pady=(0, 4))
        prompt_row = row
        prompt = card.field = cw.entry(row, self.ws.drafts["expand"], width=22, fill="x", expand=True)
        prompt.bind("<Return>", self.submit)
        cw.prompt_tip(prompt, "Describe what should continue into the new space.")
        card.numeric_fields = []
        for i, name in enumerate(EDGES):
            if not i or (compact and i == 2):
                row = cw.frame(area, pady=1)
            control = cw.frame(row, side="left", expand=True, fill="x")
            cw.label(control, name, color=cw.DIM, small=True)
            for amount in (-8, 8):
                if amount > 0:
                    field = cw.entry(control, self.values[i], width=4, padx=1)
                    card.numeric_fields.append(field)
                    field.configure(justify="center")
                    field.bind("<Return>", self.submit)
                    field.bind("<Up>", lambda _, i=i: self.step(i, 8))
                    field.bind("<Down>", lambda _, i=i: self.step(i, -8))
                btn = cw.symbol_button(control, "+" if amount > 0 else "−",
                                       lambda i=i, a=amount: self.step(i, a), padx=0)
                ui.tip(btn, f"{name} {amount:+d} px")
        if compact:
            row = prompt_row
        self.go = cw.button(row, "Expand", self.submit, icon="canvas-full", tone="go", expand=True, fill="x")
        for variable in self.values:
            variable.trace_add("write", self.changed)
        self.refresh()

    def close(self):
        self.closed = True
        self.thumbnail = self.photo = self.checkers = None

    def margins(self):
        return _parse([v.get() for v in self.values])

    def set_values(self, margins):
        self.resetting = True
        try:
            for field, margin in zip(self.values, margins, strict=True):
                field.set(str(margin))
        finally:
            self.resetting = False
        self.changed()

    def step(self, index, delta):
        field = self.values[index]
        n = (_parse([field.get(), "0", "0", "0"]) or ZERO)[0]
        field.set(str(max(0, min(geometry.MAX_MARGIN, n + delta))))
        return "break"

    def _loaded(self, key, thumbnail):
        if self.closed or self.key != key:
            return
        self.loading = False
        if self.bar.watcher.snapshot().get("documentKey") == key:
            self.thumbnail = thumbnail
            self.draw()

    def refresh(self):
        pc = self.bar.watcher.snapshot()
        key = pc.get("documentKey")
        doc = pc.get("document") or {}
        size = (doc.get("width"), doc.get("height"))
        # The built-in local Expand view already requests a thumbnail. Reuse its
        # first read, then require a fresh request if this document has changed.
        local = hasattr(self.bar, "tab") and self.bar.tab.get() == "expand"
        if key != self.key or (self.size is None and key):
            first = not self.key
            self.key = key
            self.size = size if key and all(size) else None
            self.drag = self.thumbnail = self.photo = self.view = None
            self.loading = False
            remembered = getattr(self.ws, "_expand_draft", None)
            self.set_values(remembered[1] if remembered and remembered[0] == key else ZERO)
            # A layered read may open a temporary copy. Never launch a new
            # one after every brush stroke while the user is in PhotoCraft.
            self.use_local_thumb = bool(first and local and self.size)
            if first and self.size and not local and not pc.get("waiting"):
                self.load()
        elif not self.size:
            self.size_label.configure(text="Open a document in PhotoCraft")
        if local and self.size and getattr(self, "use_local_thumb", False):
            view = self.bar.expand_view
            if view.image_key == (doc["name"], *self.size) and view.thumbnail is not None:
                self.use_local_thumb = False
                self._loaded(key, view.thumbnail)
        self.go.configure(state="normal" if self.size and not pc.get("waiting") else "disabled")

    def load(self):
        if self.loading or not self.size or self.bar.service.busy() or self.bar.service.layers:
            return
        self.loading = True
        self.draw()
        key = self.key
        _thumbnail(self.bar.service, key, lambda image: self.bar.call_soon(self._loaded, key, image))

    def changed(self, *_):
        if self.resetting:
            return
        # A cleared field is an unfinished edit. Never resurrect the last valid
        # margins on a resize or tool change, even if the other sides are valid.
        raw = tuple(v.get() for v in self.values)
        if self.size:
            self.ws._expand_draft = self.key, raw
        margins = _parse(raw)
        if not self.size:
            text = "Open a document in PhotoCraft"
        elif margins is None:
            text = f"Enter 0–{geometry.MAX_MARGIN} px per side"
        else:
            x, y = self.size
            w, h = geometry.Margins(*margins).canvas(x, y)
            text = f"{x} × {y}   →   {w} × {h} px"
        self.size_label.configure(text=text)
        self.draw()

    def draw(self):
        c = self.canvas
        c.delete("all")
        if not self.size:
            return
        margins = geometry.Margins(*(self.margins() or ZERO))
        if self.drag:
            frozen = self.drag[0]
            v = geometry.view_at(frozen.scale, frozen.ix, frozen.iy, *self.size, margins)
        else:
            v = geometry.fit_view(*self.area, *self.size, margins, thumb_px=self.area[0], pad=17)
        self.view = v
        right, bottom = v.fx + v.fw, v.fy + v.fh
        w = max(1, min(self.area[0], round(right)) - max(0, round(v.fx)))
        h = max(1, min(self.area[1], round(bottom)) - max(0, round(v.fy)))
        if self.checkers is None or self.checkers.size != (w, h):
            board = Image.new("RGB", (w, h), "#445f61")
            pen = ImageDraw.Draw(board)
            for y in range(0, h, 7):
                for x in range(y % 14, w, 14):
                    pen.rectangle((x, y, x + 6, y + 6), fill="#5b7878")
            self.checkers = ui.photo(board)
            self.checkers.size = w, h
        c.create_image(max(0, v.fx), max(0, v.fy), image=self.checkers, anchor="nw")
        edges = v.ix, v.iy, v.ix + v.iw, v.iy + v.ih
        if self.thumbnail is not None:
            size = max(1, round(v.iw)), max(1, round(v.ih))
            if self.photo is None or (self.photo.width(), self.photo.height()) != size:
                self.photo = ui.photo(self.thumbnail.resize(size, Image.Resampling.LANCZOS))
            c.create_image(v.ix, v.iy, image=self.photo, anchor="nw")
        else:
            c.create_rectangle(*edges, fill=cw.FACE, outline="")
            c.create_text(self.area[0] // 2, self.area[1] // 2, fill=cw.TEXT, font=self.bar.fonts.small,
                          text="Reading preview…" if self.loading else "Click to load preview")
        c.create_rectangle(*edges, outline=cw.DIM, dash=(4, 4))
        c.create_rectangle(v.fx, v.fy, right, bottom, outline=cw.MINT)
        for name, (x, y) in geometry.handle_points(v).items():
            dx = 7 if name in ("top", "bottom") else 3
            dy = 7 if name in ("left", "right") else 3
            c.create_rectangle(x - dx, y - dy, x + dx, y + dy, fill=cw.MINT, outline=cw.DARK)

    def hover(self, event):
        if self.drag or not self.view:
            return
        handle = geometry.hit_test(self.view, event.x, event.y)
        self.canvas.configure(cursor=TK_CURSORS.get(handle, "hand2" if self.thumbnail is None else ""))

    def press(self, event):
        if not self.view:
            return
        handle = geometry.hit_test(self.view, event.x, event.y)
        if handle:
            self.drag = self.view, self.margins() or ZERO, handle, event.x, event.y
        elif self.thumbnail is None:
            self.load()

    def move(self, event):
        if self.drag:
            view, start, handle, x, y = self.drag
            self.set_values(_drag(view, start, handle, event.x - x, event.y - y))

    def release(self, event):
        if self.drag:
            self.move(event)
            self.drag = None
            self.draw()

    def submit(self, _event=None):
        pc = self.bar.watcher.snapshot()
        margins = self.margins()
        if not self.size or self.key != pc.get("documentKey") or pc.get("waiting") or not pc.get("connected"):
            self.ws.notice("Check the current document before expanding.")
        elif self.bar.service.busy() or self.bar.service.layers:
            self.ws.notice("Finish the current job or review its results first.")
        elif margins is None:
            self.ws.notice(f"Enter whole pixels between 0 and {geometry.MAX_MARGIN}.")
        elif not any(margins):
            self.ws.notice("Drag an edge or enter the number of pixels to add.")
        elif self.bar.service.app_for("fill").settings.remote_fibo and any(0 < n < 8 for n in margins):
            self.ws.notice("Add at least 8 px to each side you want to expand.")
        else:
            self.ws.submit(margins=margins)
        return "break"
