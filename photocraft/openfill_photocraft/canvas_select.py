# OpenFill for PhotoCraft
# SPDX-License-Identifier: Apache-2.0
"""Select toolbar and a document-keyed preview for picking and refining a mask."""

from __future__ import annotations

import os
import threading
import tkinter as tk

from PIL import Image, ImageDraw, ImageFilter

from . import canvas_widgets as cw
from . import ui
from .local_removal import _dilate
from .selection import STALE, active, key_for

VIEWS = ("Overlay", "Matte", "Split")
ui.ICONS.setdefault("canvas-point", [("path", "M3 3L21 11L13 13L11 21Z")])


def _document(bar):
    pc = bar.watcher.snapshot()
    if not pc.get("connected") or pc.get("waiting") or not pc.get("documentKey"):
        raise ValueError("Open an image in PhotoCraft first.")
    if bar.service.busy() or bar.service.layers:
        raise ValueError("Finish the current job or review its results first.")
    return pc


def _run(card, work, ready):
    """No editor I/O on Tk's event loop. Closing a card drops pending UI callbacks."""
    def done(result, error):
        if getattr(card, "closed", False) or not card.body.winfo_exists():
            return
        try:
            ready(result, error)
        except (ValueError, RuntimeError) as exc:
            card.ws.notice(str(exc))

    def worker():
        try:
            result = work()
        except Exception as exc:  # noqa: BLE001 - surface bridge or model errors in the card
            card.bar.call_soon(done, None, str(exc))
        else:
            card.bar.call_soon(done, result, "")

    threading.Thread(target=worker, daemon=True, name="OpenFill selection").start()


def _request(bar, action, key, target=None):
    pc = _document(bar)
    view = bar.select_view_panel
    if key != pc["documentKey"]:
        raise ValueError(STALE)
    if view.operation == "subtract" and not pc.get("selection"):
        raise ValueError("Make a selection before subtracting from it.")
    query = view.query.get().strip()
    if len(query) > 500 or (action == "describe" and not query):
        raise ValueError("Describe the object in 1–500 characters or use the point or box tool.")
    params = {"key": key, "action": action, "operation": view.operation, "query": query, "whole": view.whole.get()}
    if action in ("box", "click"):
        params["point" if action == "click" else "box"] = target
    return params


def _submit(card, action, key, target=None):
    bar = card.bar
    ws = card.ws
    if getattr(ws, "_selecting", False):
        return
    try:
        params = _request(bar, action, key, target)
    except ValueError as exc:
        ws.notice(str(exc))
        return

    def ready(_result, error):
        if getattr(ws, "_selecting", None) is not params:
            return
        ws._selecting = None
        if error:
            raise ValueError(error)
        if params != _request(bar, action, key, target):
            raise ValueError("Selection options changed. Check them and try again.")
        # A stroke may have been added while the editor was preparing its preview.
        panel = getattr(ws, "_refiner", None)
        if panel and not panel.can_leave():
            return
        bar.service.start("select", params)
        ws.panel(None)
        ws.sync()

    ws._selecting = params
    card.selection_request = params
    _run(card, lambda: bar.service.selection_preview(key), ready)


def _open(card, tool):
    ws = card.ws
    preview = getattr(ws, "_refiner", None)
    if preview:
        preview.choose(tool)
    else:
        ws._pick_tool = tool
        ws.panel("refine")


def _highlight(btn, selected):
    btn.configure(bg=cw.ACTIVE if selected else cw.FACE, fg=cw.MINT if selected else cw.TEXT)


def build(card):
    bar, ws = card.bar, card.ws
    view = bar.select_view_panel
    small = ws.width < 800
    area = cw.frame(card.body, padx=10, pady=13)
    row = cw.frame(area)
    cw.label(row, "⠿", color=cw.DIM)
    entry = cw.entry(row, view.query, width=23 if small else 30, expand=True, fill="x")
    cw.prompt_tip(entry, "Describe the object to select. Press Enter to run.")
    for mode, icon, tip in (("click", "canvas-point", "Pick an object in the preview"),
                            ("box", "selection", "Draw a box in the preview")):
        btn = cw.button(row, "", lambda mode=mode: _open(card, mode), icon=icon)
        ui.tip(btn, tip)

    if small:
        row = cw.frame(area, pady=(6, 0))
    choices = {}
    for op in ("replace", "add", "subtract"):
        def pick(op=op):
            view._operation(op)
            refresh()

        choices[op] = cw.button(row, op.title(), pick, expand=True, fill="x", padx=1)
    cw.line(area).configure(width=270 if small else 630)
    row = cw.frame(area)
    whole = cw.check(row, "Include attached parts", view.whole.var)
    ui.tip(whole, "Include connected parts of the object. Subtract only trims the selected object.")
    overlay = cw.button(row, "Overlay", lambda: _open(card, "overlay"), icon="canvas-eye", fill="x", expand=True)
    if small:
        row = cw.frame(area, pady=(6, 0))
    cw.button(row, "Refine mask", lambda: _open(card, "mask"), icon="canvas-brush", fill="x", expand=True)

    def select(_event=None):
        panel = getattr(ws, "_refiner", None)
        if panel and panel.tool in ("box", "click") and panel.target:
            panel.submit()
        elif panel and not panel.can_leave():
            return "break"
        elif not view.query.get().strip():
            _open(card, "click")
        else:
            _submit(card, "describe", state["key"])
        return "break"

    go = cw.button(row, "Select", select, tone="go", icon="selection", fill="x", expand=True)
    entry.bind("<Return>", select)
    entry.bind("<KP_Enter>", select)
    state = {"key": "", "op": "", "ready": None}

    def refresh():
        pc = bar.watcher.snapshot()
        state["key"] = pc.get("documentKey")
        if state["op"] != view.operation:
            state["op"] = view.operation
            for op, button in choices.items():
                _highlight(button, view.operation == op)
        ready = bool(state["key"] and not pc.get("waiting") and not getattr(ws, "_selecting", None)
                     and not bar.service.busy() and not bar.service.layers)
        if ready != state["ready"]:
            state["ready"] = ready
            go.configure(state="normal" if ready else "disabled")
            overlay.configure(state="normal" if ready else "disabled")

    def cleanup():
        # A layout change rebuilds the fields in the same card. Its preview
        # request must still be allowed to finish against the original key.
        if getattr(card, "closed", True):
            ws._selecting = None

    card.field = entry
    card.numeric_fields = []
    card.cleanup = cleanup
    refresh()
    return refresh


def _mask(base, strokes, grow, feather, scale=1.0):
    """Strokes are normalized so preview edits map back to document pixels."""
    mask = base.copy()
    if strokes:
        paint = ImageDraw.Draw(mask)
        for color, radius, points in strokes:
            r = max(1, round(radius * scale))
            pts = [(round(x * (mask.width - 1)), round(y * (mask.height - 1))) for x, y in points]
            if len(pts) > 1:
                paint.line(pts, fill=color, width=2 * r + 1, joint="curve")
            for x, y in (pts[0], pts[-1]):
                paint.ellipse((x - r, y - r, x + r, y + r), fill=color)
    if grow:
        mask = _dilate(mask, round(grow * scale))
    if feather:
        mask = mask.filter(ImageFilter.GaussianBlur(feather * scale))
    return mask


def _composite(source, matte, mode):
    if mode == "Matte":
        return matte
    if mode == "Split":
        image = source.copy()
        split = image.width // 2
        image.paste(matte.crop((split, 0, *image.size)), (split, 0))
        ImageDraw.Draw(image).line((split, 0, split, image.height), fill=cw.MINT)
        return image
    image = source.copy()
    image.paste(cw.MINT, (0, 0, *image.size), matte.point(lambda p: round(p * 0.45)))
    return image


def _apply(service, key, mask):
    """Load the complete draft as one undoable selection, never painting a layer."""
    if not mask.getbbox():
        raise ValueError("The draft is empty. Undo a stroke or reset the mask.")
    if not service._operation_lock.acquire(blocking=False):
        raise RuntimeError("PhotoCraft is busy. Try again in a moment.")
    try:
        if service.busy() or service.layers:
            raise ValueError("Finish the current job or review its results first.")
        selection, client = service.selection, service.client
        bridge = selection.bridge
        index, doc = active(client, key)
        if mask.size != (doc["width"], doc["height"]) or not doc.get("hasSelection"):
            raise ValueError(STALE)
        guide = Image.new("RGBA", mask.size, "white")
        guide.putalpha(mask)
        # Keep the normal mask filename. Watcher deliberately ignores these
        # scratch tabs, and a reordered tab must never become a close target.
        prefix = f"OpenFill mask {os.getpid()}-"
        before = {d.get("name") for d in bridge.documents()}
        name = ""

        def our_copy():
            if not name:
                return None
            copies = [d["index"] for d in bridge.documents() if d.get("name") == name]
            return copies[0] if len(copies) == 1 else None

        try:
            scratch, layer = bridge._open(guide, "mask")
            candidates = [d["name"] for d in bridge.documents()
                          if (d.get("name") or "").startswith(prefix) and d["name"] not in before]
            name = candidates[0] if len(candidates) == 1 else ""
            if (scratch == index or scratch != our_copy() or bridge.session().get("active") != scratch
                    or key_for(index, client.run("document.inspect", document=index)) != key):
                raise ValueError(STALE)
            client.run("document.activate", document=index)
            if our_copy() != scratch:
                raise ValueError(STALE)
            active(client, key)
            client.run("select.loadSelection", channel="transparency", document=scratch, layer=layer, operation="new")
            selection.remember_import(index, doc, mask)
        finally:
            copy = our_copy()
            if copy is not None and copy != index:
                bridge._close(copy)
    finally:
        service._operation_lock.release()


def _slider(parent, name, limit, step, panel):
    row = cw.frame(parent, pady=2)
    cw.label(row, name, color=cw.DIM).configure(width=8, anchor="w")
    var = tk.DoubleVar(row, 0)
    track = tk.Canvas(row, width=134, height=26, bg=cw.BG, bd=0, highlightthickness=1,
                      highlightbackground=cw.BG, highlightcolor=cw.MINT, cursor="hand2", takefocus=1)
    track.pack(side="left", fill="x", expand=True)
    number = cw.label(row, "")
    number.configure(bg=cw.FACE, width=7, pady=4)

    def paint(*_):
        n = var.get()
        number.configure(text=f"{n:g} px")
        x = 10 + (track.winfo_width() - 20) * n / limit
        track.delete("all")
        track.create_line(10, 13, track.winfo_width() - 10, 13, fill=cw.LINE, width=3)
        track.create_line(10, 13, x, 13, fill=cw.MINT, width=3)
        track.create_oval(x - 6, 7, x + 6, 19, outline=cw.MINT, width=2, fill=cw.TEXT)

    def move(n):
        if panel.saving or panel.loading or panel.base is None:
            return
        var.set(min(limit, max(0, round(n / step) * step)))
        panel.draw()

    def drag(e):
        track.focus_set()
        move((e.x - 10) * limit / max(1, track.winfo_width() - 20))

    var.trace_add("write", paint)
    track.bind("<Configure>", paint)
    track.bind("<Button-1>", drag)
    track.bind("<B1-Motion>", drag)
    track.bind("<Left>", lambda _: move(var.get() - step))
    track.bind("<Right>", lambda _: move(var.get() + step))
    paint()
    return var


def refine(card):
    panel = _Refiner(card)
    card.ws._refiner = panel
    card.cleanup = panel.close
    panel.choose(getattr(card.ws, "_pick_tool", "mask"))
    return panel.refresh


class _Refiner:
    def __init__(self, card):
        self.card, self.bar, self.ws = card, card.bar, card.ws
        self.key, self.tool, self.mode = "", "", "Overlay"
        self.base = self.photo = self.source = self.target = self.origin = None
        self.loading = self.saving = False
        self.strokes = []
        cw.header(card, "Refine mask")
        area = cw.frame(card.body, padx=10, pady=(2, 10))
        row = cw.frame(area, pady=(0, 7))
        self.views = {name: cw.button(row, name, lambda m=name: self.view(m), fill="x", expand=True, padx=1)
                      for name in VIEWS}
        self.preview = tk.Canvas(area, width=282, height=172, bg="#0c151a", bd=0,
                                 highlightthickness=0, cursor="crosshair")
        self.preview.pack()
        self.preview.bind("<ButtonPress-1>", self.press)
        self.preview.bind("<B1-Motion>", self.drag)
        self.preview.bind("<ButtonRelease-1>", self.release)
        # Include focus on sliders or toolbar buttons. Card.close would drop every stroke.
        getattr(card, "window", self.preview).bind("<Escape>", self._escape_panel)
        self.hint = cw.label(area, "", small=True, color=cw.DIM, side="top", pady=3)
        self.hint.configure(wraplength=282, justify="center")
        self.adjust = cw.frame(area)
        row = cw.frame(self.adjust, pady=(0, 4))
        self.tools = {}
        for tool, icon, tip in (("paint", "canvas-brush", "Brush into the selection"),
                                ("erase", "canvas-erase", "Erase from the selection")):
            btn = cw.button(row, "", lambda t=tool: self.choose(t), icon=icon, padx=1)
            self.tools[tool] = btn
            ui.tip(btn, tip)
        for name, tool in (("+ Point", "add"), ("− Point", "subtract")):
            self.tools[tool] = cw.button(row, name, lambda t=tool: self.choose(t), fill="x", expand=True, padx=1)
        ui.tip(cw.button(row, "", self.undo, icon="canvas-undo", padx=1), "Undo the last correction")
        self.grow = _slider(self.adjust, "Grow", 32, 1, self)
        self.feather = _slider(self.adjust, "Feather", 16, 0.5, self)
        self.footer = cw.frame(area, pady=(6, 0))
        cw.button(self.footer, "Reset", self.reset, expand=True, fill="x")
        self.apply = cw.button(self.footer, "Apply mask", self.submit, tone="go", fill="x", expand=True)

    @property
    def dirty(self):
        return bool(self.strokes or self.grow.get() or self.feather.get())

    def can_leave(self, *, discard=False):
        """Keep this draft until Apply, Reset or explicit dismissal."""
        if self.saving:
            self.ws.notice("Wait for the mask to finish applying.")
            return False
        self.refresh()  # A changed document invalidates the old draft.
        if self.dirty and not discard:
            self.ws.notice("Apply or reset your mask adjustments first.")
            return False
        return True

    def close(self):
        if getattr(self.ws, "_selecting", None) is getattr(self.card, "selection_request", None):
            self.ws._selecting = None
        self.ws._refiner = None
        self.ws._pick_tool = "mask"
        self.base = self.photo = self.source = None
        self.strokes.clear()

    def view(self, mode):
        self.mode = mode
        for name, btn in self.views.items():
            _highlight(btn, mode == name)
        self.draw()

    def choose(self, tool):
        if self.loading or self.saving:
            return
        self.refresh()
        if self.dirty and tool in ("click", "box"):
            self.ws.notice("Apply or reset the draft before picking another object.")
            return
        pc = self.bar.watcher.snapshot()
        key = pc.get("documentKey")
        if tool in ("mask", "overlay"):
            if not pc.get("selection"):
                self.ws.notice("Make a selection first. Click an object in the preview to select it.")
                tool = "click"
            else:
                self.mode = "Overlay" if tool == "overlay" else "Matte"
                tool = "paint"
        picking = tool in ("click", "box")
        self.tool, self.target, self.origin = tool, None, None
        if picking:
            self.mode = "Overlay"
            self.adjust.pack_forget()
        elif not self.adjust.winfo_manager():
            self.adjust.pack(before=self.footer, fill="x")
        for name, btn in self.tools.items():
            _highlight(btn, tool == name)
        self.view(self.mode)
        if self.key != key or self.source is None or (not picking and self.base is None):
            self.read(key)

    def read(self, key):
        try:
            if _document(self.bar)["documentKey"] != key:
                raise ValueError(STALE)
        except ValueError as exc:
            self.message(str(exc))
            return
        self.loading = True
        self.key = key
        self.base = self.source = None
        self.message("Reading the canvas…")
        service = self.bar.service
        show_mask = self.tool not in ("click", "box")

        def capture():
            service.selection_preview(key, show_mask=show_mask)
            sel = service.selection
            source, matte = sel.source, sel.matte if sel.matte_key == key else None
            if (sel.key != key or source is None or (show_mask and matte is None)
                    or (matte is not None and matte.size != source.size)):
                raise ValueError(STALE)
            scale = min(282 / source.width, 172 / source.height)
            size = tuple(max(1, round(n * scale)) for n in source.size)
            pic = source.resize(size, Image.Resampling.LANCZOS)
            alpha = None if matte is None else matte.resize(size, Image.Resampling.LANCZOS)
            return pic, matte, alpha, scale

        def ready(result, error):
            self.loading = False
            if error or key != self.bar.watcher.snapshot().get("documentKey"):
                self.reset()
                self.message(error or STALE)
                return
            self.source, self.base, self.alpha, self.scale = result
            self.draw()

        _run(self.card, capture, ready)

    def message(self, text):
        self.preview.delete("all")
        self.preview.create_text(141, 86, text=text, width=254, fill=cw.DIM,
                                 font=self.bar.fonts.body, justify="center")
        self.apply.configure(text="Refresh", state="disabled" if self.loading else "normal")
        self.hint.configure(text="")

    def refresh(self):
        if self.loading or self.saving:
            return
        if self.source and self.key != self.bar.watcher.snapshot().get("documentKey"):
            self.source = self.base = self.photo = None
            self.reset()
            self.message(STALE)

    def draw(self):
        if self.source is None:
            return
        thumb = self.source
        if self.alpha is not None:
            draft = _mask(self.alpha, self.strokes, self.grow.get(), self.feather.get(), self.scale)
            thumb = _composite(thumb, draft, self.mode)
        self.photo = ui.photo(thumb)
        self.preview.delete("all")
        x, y = (282 - thumb.width) // 2, (172 - thumb.height) // 2
        self.preview.create_image(x, y, image=self.photo, anchor="nw")
        if self.target:
            coords = [round((x if i % 2 == 0 else y) + p * thumb.size[i % 2]) for i, p in enumerate(self.target)]
            if len(coords) == 2:
                a, b = coords
                self.preview.create_oval(a - 5, b - 5, a + 5, b + 5, fill=cw.MINT, outline=cw.DARK)
            else:
                self.preview.create_rectangle(*coords, outline=cw.MINT, width=2)
        hint = {"box": "Drag a box around the object.", "click": "Click the object in this preview.",
                "paint": "Brush into the mask in this preview.", "erase": "Erase from the mask in this preview."}
        picking = self.tool in ("click", "box")
        self.hint.configure(text="Applying mask…" if self.saving else hint.get(self.tool, "Click to correct the mask."))
        enabled = not self.saving and (self.target if picking else self.dirty)
        self.apply.configure(text="Select object" if picking else "Apply mask", state="normal" if enabled else "disabled")

    def point(self, event, clamp=False):
        if self.source is None or self.loading or self.saving:
            return None
        w, h = self.source.size
        x, y = (event.x - (282 - w) // 2) / w, (event.y - (172 - h) // 2) / h
        if clamp:
            return max(0, min(1, x)), max(0, min(1, y))
        return (x, y) if 0 <= x < 1 and 0 <= y < 1 else None

    def press(self, event):
        self.preview.focus_set()
        self.origin = point = self.point(event)
        if point is None:
            return
        if self.tool in ("click", "box"):
            self.target = point if self.tool == "click" else None
        else:
            color = 255 if self.tool in ("paint", "add") else 0
            self.strokes.append((color, 5 / self.scale, [point]))
        self.draw()

    def drag(self, event):
        point = self.point(event, clamp=True)
        if point is None or self.origin is None:
            return
        if self.tool == "box":
            a, b = self.origin
            x, y = point
            self.target = (min(a, x), min(b, y), max(a, x), max(b, y)) if x != a and y != b else None
        elif self.tool in ("paint", "erase") and self.strokes:
            self.strokes[-1][2].append(point)
        self.draw()

    def release(self, event):
        self.drag(event)
        self.origin = None

    def _escape_panel(self, event):
        if self.escape(event) is None:
            self.card.close()
        return "break"

    def escape(self, _event):
        if self.saving:
            return "break"
        if self.origin or self.target or self.strokes:
            self.undo()
        elif self.dirty:
            self.reset()
        else:
            return None
        # The toplevel also binds Escape, and closing it drops every stroke.
        return "break"

    def undo(self):
        if self.saving:
            return
        self.origin = self.target = None
        if self.strokes:
            self.strokes.pop()
        self.draw()

    def reset(self):
        if self.saving:
            return
        self.origin = self.target = None
        self.strokes.clear()
        self.grow.set(0)
        self.feather.set(0)
        self.draw()

    def submit(self):
        if self.saving or self.loading:
            return
        if self.source is None:
            self.choose(self.tool)
        elif self.tool in ("click", "box"):
            if self.target:
                _submit(self.card, self.tool, self.key, self.target)
        elif self.base is not None and self.dirty:
            self.commit()

    def commit(self):
        try:
            if _document(self.bar)["documentKey"] != self.key:
                raise ValueError(STALE)
        except ValueError as exc:
            self.ws.notice(str(exc))
            self.refresh()
            return
        self.saving = True
        self.draw()
        key, base, service = self.key, self.base, self.bar.service
        strokes = [(color, r, tuple(pts)) for color, r, pts in self.strokes]
        grow, feather = self.grow.get(), self.feather.get()

        def ready(_, error):
            self.saving = False
            if error:
                self.draw()
                self.ws.notice(error)
            else:
                self.ws.panel(None)
                self.ws.notice("Selection updated. Undo in PhotoCraft to restore it.")

        _run(self.card, lambda: _apply(service, key, _mask(base, strokes, grow, feather)), ready)
