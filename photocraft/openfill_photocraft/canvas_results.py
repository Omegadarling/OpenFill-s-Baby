# OpenFill for PhotoCraft
# SPDX-License-Identifier: Apache-2.0
"""Progress, review and side-by-side previews for the movable Canvas bar."""

from __future__ import annotations

import io
import json
import threading
import time
import tkinter as tk
import uuid

from PIL import Image

from . import canvas_widgets as cw
from . import ui
from .bar import rounded


def _busy(button, disabled):
    target = "disabled" if disabled else "normal"
    if button.cget("state") != target:
        button.configure(state=target)


def _show_preview(card):
    card.ws.panel("compare")


def progress(card):
    """Use the worker's actual elapsed time and draft frames, including partial repairs."""
    service = card.bar.service
    width = max(290, min(562, card.ws.width - 62))
    head = cw.frame(card.body, padx=12, pady=(12, 8))
    cw.label(head, "⠿", color=cw.DIM)
    title = cw.label(head, "", bold=True)
    elapsed = cw.label(head, "", color=cw.DIM, side="right")
    model = cw.label(card.body, "", color=cw.DIM, side="top")
    model.configure(wraplength=width - 4, justify="left")
    model.pack_forget()
    track = tk.Canvas(card.body, width=width, height=4, bd=0, bg=cw.LINE, highlightthickness=0)
    track.pack(padx=16, fill="x")
    bar = track.create_rectangle(0, 0, 0, 4, fill=cw.MINT, width=0)
    actions = cw.frame(card.body, padx=10, pady=(4, 7))
    preview = cw.button(actions, "Preview", lambda: _show_preview(card), tone="flat", enabled=False)
    preview.configure(fg=cw.MINT)
    cancel = cw.button(actions, "■   Cancel", service.cancel, tone="flat", side="right")
    percent = cw.label(actions, "", color=cw.DIM, side="right")

    def refresh():
        st = service.state.snapshot()
        if st["state"] != "running":
            _busy(cancel, True)
            return
        fraction = min(1.0, max(0.0, st["fraction"]))
        minutes, seconds = divmod(int(st["elapsed"]), 60)
        with service.state.lock:
            ready = bool(service.state.preview)
            stopping = bool(getattr(service.state, "cancel_requested", False))
            repair = getattr(service.state, "candidate_at", None) is not None
            # Automatic Edit may run several passes with the same model.
            # This is the planned candidate count, not a count of unique models.
            candidates = service.state.stage[1] if getattr(service.state, "stage_word", "") == "Edit" else 0
        message = st["text"] or st["title"] or "Working…"
        transfer = st.get("transfer")
        if stopping:
            message = "Stopping…"
        if st.get("committing") and not transfer:
            message = "Adding result to PhotoCraft…"
        title.configure(text=ui.ellipsize(message, card.bar.fonts.bold, width - 87))
        ui.tip(title, "\n".join([message, *st.get("notices", [])]))
        detail = st.get("model") or ""
        if candidates > 1 and not (stopping or transfer or st.get("committing")):
            detail = f"Automatic · comparing {candidates} candidates" + (f"  |  {detail}" if detail else "")
        if detail != model["text"]:
            model.configure(text=detail)
            if detail:
                model.pack(before=track, padx=16, pady=(0, 6), fill="x")
                ui.tip(model, detail)
            else:
                model.pack_forget()
        elapsed.configure(text=f"{minutes:02d}:{seconds:02d}")
        length = max(width, track.winfo_width())
        if transfer:
            current, count = transfer
            percent.configure(text=f"{current} / {count}" if count else "")
            # Opening, group import and cleanup have no fractional progress.
            # Show activity without guessing how long they will take.
            if count > 1:
                track.coords(bar, 0, 0, fraction * length, 4)
            else:
                offset = length * 0.75 * abs(st["elapsed"] % 2 - 1)
                track.coords(bar, offset, 0, offset + length * 0.25, 4)
        else:
            percent.configure(text=f"{fraction:.0%}")
            track.coords(bar, 0, 0, fraction * length, 4)
        preview.configure(
            text="Preview first result" if repair else "Preview" if ready or transfer else "Waiting for preview"
        )
        _busy(preview, not ready)
        _busy(cancel, stopping or st.get("committing"))
    refresh()
    return refresh


def _capture(service, key, original, size):
    """Read through the bridge's scratch copy. Do not toggle a live layer for a preview."""
    with service._operation_lock:
        state = service.state.snapshot()
        if service.busy() or (state["variationSet"], state["shown"]) != key:
            raise RuntimeError("The result changed. Reopen Compare.")
        target = service.image
        active = service.bridge.active_image()
        if not active or not target or (active.index, active.name) != (target.index, target.name):
            raise RuntimeError("Return to the document with your results.")
        if original:
            ids = tuple(layer.id for layer in service.layers)
            if not ids or None in ids:
                raise RuntimeError("The original is unavailable.")
            active.excluded_layers = ids
        frame, _ = service.bridge._read_snapshot(active)
    frame.thumbnail(size, Image.Resampling.LANCZOS)
    return frame


def compare(card):
    """Live progress preview, a held original, or the current result beside its source."""
    ws, service = card.ws, card.bar.service
    running = service.state.snapshot()["state"] == "running"
    held = not running and getattr(ws, "_hold_original", False)
    split = not running and not held
    cw.header(card, "Live preview" if running else "Original" if held else "Compare")
    width = max(240, min(564 if split else 428, ws.width - 74))
    height = max(120, min(285, ws.height - 230))
    size = (width // 2 - 6 if split else width, height)
    surface = tk.Canvas(card.body, width=width, height=height, bg=cw.FIELD, bd=0, highlightthickness=0)
    surface.pack(padx=12, pady=8)
    status = cw.label(cw.frame(card.body, padx=10, pady=(0, 10)), "", color=cw.DIM, small=True)
    frames = []
    previous = None
    working = False
    closed = False

    def cleanup():
        nonlocal closed
        closed = True

    def paint(images, caption):
        surface.delete("all")
        frames.clear()
        columns = 2 if split else 1
        for i in range(columns):
            x = width * (2 * i + 1) / (2 * columns)
            if i < len(images):
                frames.append(ui.photo(images[i]))
                surface.create_image(x, height / 2, image=frames[-1])
            elif working or i == 0:
                message = ("Loading result…" if i else "Loading original…") if working else caption
                surface.create_text(x if working else width / 2, height / 2,
                                    width=(size[0] if working else width) - 12, justify="center",
                                    text=message, fill=cw.DIM, font=card.bar.fonts.small)
        status.configure(text=ui.ellipsize(caption, card.bar.fonts.small, width - 8))
        ui.tip(status, caption)

    def rendered(key, images, caption, complete=True):
        nonlocal working
        if complete:
            working = False
        if not closed and previous == key and surface.winfo_exists():
            paint(images, caption)

    def fetch(key):
        try:
            images = [_capture(service, key, True, size)]
            if split and not closed:
                card.bar.call_soon(rendered, key, tuple(images), f"Loading result {key[1] + 1}…", False)
                images.append(_capture(service, key, False, size))
            caption = f"Original  /  Result {key[1] + 1}" if split else "Release to return to your result"
        except Exception as exc:  # noqa: BLE001 - surface a failed editor export, never modify the source
            images, caption = [], str(exc)
        if not closed:
            card.bar.call_soon(rendered, key, images, caption)

    def refresh():
        nonlocal previous, working
        st = service.state.snapshot()
        if running != (st["state"] == "running") or (not running and not st["variations"]):
            if getattr(ws, "side", card) is card:
                card.close()
            return
        if running:
            if previous == st["previewSeq"]:
                return
            previous = st["previewSeq"]
            with service.state.lock:
                data = service.state.preview
            try:
                with Image.open(io.BytesIO(data)) as frame:
                    frame.thumbnail(size)
                    paint([frame.convert("RGB")], st["text"])
            except (OSError, ValueError):
                paint([], "Waiting for a preview…")
        else:
            key = st["variationSet"], st["shown"]
            if previous != key and not working and not service.busy():
                previous, working = key, True
                paint([], "Reading a temporary copy…")
                threading.Thread(target=fetch, args=(key,), daemon=True, name="OpenFill comparison").start()

    card.cleanup = cleanup
    refresh()
    return refresh


class _Review:
    """One small local file per batch with feedback. No prompts, paths or pixels."""
    def __init__(self, profile, batch, mode):
        self.path = profile / "canvas-reviews" / f"{uuid.uuid4().hex}.json"
        self.batch = batch
        self.mode = mode
        self.items = {}
        self.dirty = False

    def set(self, number, method, rating, note):
        if not rating and not note.strip():
            self.items.pop(number, None)
        else:
            self.items[number] = {"method": method, "rating": rating, "note": note}
        self.dirty = True

    def save(self):
        if not self.dirty:
            return
        if self.items:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            record = {"time": round(time.time()), "operation": self.mode, "results": self.items}
            temp = self.path.with_suffix(".tmp")
            temp.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
            temp.replace(self.path)
        else:
            self.path.unlink(missing_ok=True)
        self.dirty = False


def _review(card, st):
    group = getattr(card.ws, "_review_group", None)
    if group is None or group.batch != st["variationSet"]:
        group = card.ws._review_group = _Review(card.bar.profile, st["variationSet"], card.ws.mode)
    return group


def _thumb(parent, layer, index, width, chosen, command):
    from PIL import ImageOps

    cv = tk.Canvas(parent, width=width, height=83, bg=cw.BG, bd=0, highlightthickness=0,
                   takefocus=1, cursor="hand2")
    cv.pack(side="left", padx=1)
    try:
        size = layer.origin.width, layer.origin.height
        src = Image.frombuffer("RGBA", size, layer.rgba, "raw", "RGBA", 0, 1)
        im = ImageOps.fit(src, (width - 10, 73), method=Image.Resampling.LANCZOS)
        cv.thumbnail = ui.photo(rounded(im.convert("RGB"), 5, cw.BG))
        cv.create_image(5, 5, anchor="nw", image=cv.thumbnail)
    except (AttributeError, ValueError, OSError, TypeError):
        cv.create_text(width / 2, 45, text="Preview\nunavailable", font=ui.fonts(cv).small, fill=cw.DIM)
    cv.create_rectangle(7, 7, 28, 27, fill=cw.MINT if chosen else cw.BG, width=0)
    cv.create_text(18, 17, text=str(index + 1), font=ui.fonts(cv).bold, fill=cw.DARK if chosen else cw.TEXT)
    cv.create_rectangle(1, 1, width - 1, 82, width=2, outline=cw.MINT if chosen else cw.BG, tags="ring")
    cv.bind("<Button-1>", lambda _: command(index))
    cv.bind("<Return>", lambda _: command(index))
    cv.bind("<space>", lambda _: command(index))
    if not chosen:
        cv.bind("<FocusIn>", lambda _: cv.itemconfigure("ring", outline=cw.TEXT))
        cv.bind("<FocusOut>", lambda _: cv.itemconfigure("ring", outline=cw.BG))
    ui.tip(cv, getattr(layer, "label", "") or f"Show result {index + 1}")


class _Results:
    def __init__(self, card):
        self.card, self.service = card, card.bar.service
        self.pending = self.closed = self.loading = False
        self.current = self.thumbs_key = self.timer = None
        self.page = self.rating = 0
        self.method = ""
        self.narrow = card.ws.width < 900
        self.small = card.ws.width < 560
        self.note = tk.StringVar(master=card.body)
        self.stars = []
        self._build()
        self.note.trace_add("write", self.changed)
        card.cleanup = self.cleanup
        self.refresh()

    def _build(self):
        body = self.card.body
        top = cw.frame(body, padx=10, pady=(6, 3))
        cw.label(top, "⠿", color=cw.DIM)
        self.position = cw.label(top, "", color=cw.MINT, bold=True)
        self.title = cw.label(top, "", bold=True, padx=8)
        self.pin = cw.symbol_button(top, "◇", self.toggle_pin, tone="flat", side="right")
        ui.tip(self.pin, "Pin these controls here or return them to their default position.")
        if self.small:
            top = cw.frame(body, padx=10)
        hold = cw.button(top, "Hold for original", lambda: None, tone="flat")
        hold.bind("<ButtonPress-1>", self.hold)
        hold.bind("<ButtonRelease-1>", self.release)
        hold.bind("<KeyPress-space>", self.hold)
        hold.bind("<KeyRelease-space>", self.release)
        hold.bind("<Unmap>", self.release)
        ui.tip(hold, "Hold to see the document without this batch of results in a temporary preview.")
        compare_button = cw.button(top, "Compare", lambda: _show_preview(self.card), tone="flat")
        ui.tip(compare_button, "View the original and current result side by side.")
        line = cw.frame(body, padx=11, pady=(0, 9))
        side = "top" if self.narrow else "left"
        self.strip = cw.frame(line, side=side, fill=None, padx=2)
        if not self.narrow:
            tk.Frame(line, bg=cw.LINE, width=1).pack(side="left", fill="y", padx=9, pady=3)
        controls = cw.frame(line, side=side, expand=True)
        feedback = cw.frame(controls, pady=4)
        cw.label(feedback, "Rate", color=cw.DIM)
        for i in range(1, 6):
            star = cw.symbol_button(feedback, "☆", lambda n=i: self.rate(n), tone="flat", padx=0)
            star.configure(font=(self.card.bar.fonts.family, -19))
            ui.tip(star, f"{i} of 5. Click again to clear.")
            self.stars.append(star)
        if self.small:
            feedback = cw.frame(controls, pady=3)
        self.saved = cw.label(feedback, "Note", color=cw.DIM, small=True, padx=(8, 2))
        entry = cw.entry(feedback, self.note, width=17, fill="x", expand=True)
        ui.tip(entry, "Optional notes for this result. Saved on this computer alongside its rating.")
        entry.bind("<Return>", lambda _: self.save() and "break")
        entry.bind("<FocusOut>", lambda _: self.save())
        buttons = cw.frame(controls, pady=3)
        self.actions = [hold, compare_button]

        def add(text, fn, tip, tone=""):
            b = cw.button(buttons, text, fn, tone=tone, fill="x", expand=True)
            if self.small:
                b.configure(padx=5)
            ui.tip(b, tip)
            self.actions.append(b)
            return b

        add("Discard", lambda: self.act("none"), "Discard all results from this batch.")
        self.more = add("+ More", lambda: self.act("more"), "Add variations using your current controls.")
        add("Keep all", lambda: self.act("all"), "Keep every result. Only the selected one stays visible.")
        caption = {"fill": "Keep edit", "remove": "Keep repair"}.get(self.card.ws.mode, "Keep")
        add("Keep" if self.small else caption, lambda: self.act("selected"), "Keep only this result.", "go")

    def toggle_pin(self):
        ws = self.card.ws
        if "results" in ws.pins:
            ws.reset("results")
        elif self.card.point:
            ws.pin(self.card)

    def hold(self, _event):
        ws = self.card.ws
        if self._ready() and not getattr(ws, "_hold_original", False):
            self.restore_compare = bool(getattr(ws, "side", None) and ws.side_key == "compare")
            if self.restore_compare:
                ws.panel(None)
            ws._hold_original = True
            _show_preview(self.card)
        return "break"

    def release(self, _event):
        if getattr(self.card.ws, "_hold_original", False):
            self.card.ws._hold_original = False
            if not self.closed:
                self.card.ws.panel(None)
                if self.restore_compare:
                    _show_preview(self.card)
        return "break"

    def cleanup(self):
        self.closed = True
        self.card.ws._hold_original = False
        self.save()

    def save(self):
        if self.timer is not None:
            self.card.body.after_cancel(self.timer)
            self.timer = None
        if self.current is None or not self.book.dirty:
            return True
        try:
            self.book.save()
        except OSError:
            self.saved.configure(text="Unsaved", fg=ui.WARN)
            self.card.ws.notice("Could not save this result's local feedback. Copy the note before closing.")
            return False
        self.saved.configure(text="Note", fg=cw.DIM)
        return True

    def changed(self, *_args):
        if self.loading or self.current is None:
            return
        self.book.set(self.current[1] + 1, self.method, self.rating, self.note.get())
        if self.timer is not None:
            self.card.body.after_cancel(self.timer)
        self.timer = self.card.body.after(450, self.save)

    def rate(self, number):
        if self.current is not None:
            self.rating = 0 if self.rating == number else number
            self._stars()
            self.changed()
            self.save()

    def _stars(self):
        for i, star in enumerate(self.stars):
            star.configure(text="★" if i < self.rating else "☆", fg=cw.MINT if i < self.rating else cw.DIM)

    def _ready(self):
        st = self.service.state.snapshot()
        return (not self.closed and not self.pending and not self.service.busy() and st["state"] != "running"
                and bool(st["variations"]) and self.current == (st["variationSet"], st["shown"]))

    def act(self, action):
        # Wait for the editor to confirm a thumbnail switch before allowing Keep.
        if not self._ready() or not self.save():
            return
        if action == "more":
            if self.can_append() and not self.card.bar.go.disabled:
                self.card.ws.submit()
                self.card.ws.sync()
            else:
                self.card.ws.notice("Review the method and selection before adding more results.")
            return
        if action == self.current[1]:
            return
        self.pending = True
        self.refresh()
        batch = self.current

        def done(error):
            self.pending = False
            if not self.closed:
                if error:
                    self.card.ws.notice(error)
                self.card.ws.sync()

        def run():
            try:
                st = self.service.state.snapshot()
                if (st["variationSet"], st["shown"]) != batch:
                    raise RuntimeError("Your result changed. Check it before trying again.")
                if isinstance(action, int):
                    self.service.show_variation(action)
                else:
                    self.service.keep(action)
            except Exception as exc:  # noqa: BLE001 - communicate a failed editor operation to the artist
                self.card.bar.call_soon(done, str(exc))
            else:
                self.card.bar.call_soon(done, "")

        threading.Thread(target=run, name="OpenFill review", daemon=True).start()

    def can_append(self):
        mode = self.card.ws.mode
        return (mode in ("fill", "remove") and self.card.bar.tab.get() == mode
                and getattr(self.service, "_choice_kind", "") == "fill")

    def turn(self, direction):
        self.page += direction
        self.refresh()

    def refresh(self):
        if self.closed:
            return
        marker = "◆" if "results" in getattr(self.card.ws, "pins", {}) else "◇"
        if self.pin.cget("text") != marker:
            self.pin.configure(text=marker)
        st = self.service.state.snapshot()
        layers = tuple(self.service.layers)
        n = len(layers)
        i = st.get("shown", 0)
        if not 0 <= i < n or n != len(st["variations"]):
            return
        key = (st["variationSet"], i)
        limit = 2 if self.small else 3
        if self.current != key:
            self.save()
            self.current, self.page = key, i // limit
            self.method = getattr(layers[i], "label", "") or st.get("model", "")
            self.book = _review(self.card, st)
            item = self.book.items.get(i + 1, {})
            self.rating = item.get("rating", 0)
            self.loading = True
            self.note.set(item.get("note", ""))
            self.loading = False
            self._stars()
        self.page = max(0, min((n - 1) // limit, self.page))
        thumb_key = (key, n, self.page)
        if self.thumbs_key != thumb_key:
            self.thumbs_key = thumb_key
            for child in self.strip.winfo_children():
                child.destroy()
            start = self.page * limit
            end = min(start + limit, n)
            width = 100 if n > limit else 115
            if n > limit:
                prev = cw.symbol_button(self.strip, "‹", lambda: self.turn(-1), enabled=self.page > 0, padx=0)
                ui.tip(prev, "Previous results")
            for j in range(start, end):
                _thumb(self.strip, layers[j], j, width, j == i, self.act)
            if n > limit:
                # Reserve empty thumbnail slots so paging never moves Keep or the arrows.
                gap = (start + limit - end) * (width + 2)
                nxt = cw.symbol_button(self.strip, "›", lambda: self.turn(1), enabled=end < n, padx=(gap, 0))
                ui.tip(nxt, "Next results")
            self.position.configure(text=f"{i + 1} of {n}")
            # Hold and Compare move to their own line on the smallest cards.
            width = 220 if self.small else min(254, self.card.ws.width - 420)
            self.title.configure(text=self.method or f"Result {i + 1}", wraplength=width, justify="left")
            ui.tip(self.title, "\n".join([self.method, *st.get("notices", [])]))
        disabled = not self._ready()
        for b in self.actions:
            _busy(b, disabled or (b is self.more and (not self.can_append() or self.card.bar.go.disabled)))


def results(card):
    return _Results(card).refresh
