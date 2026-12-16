# OpenFill for PhotoCraft
# SPDX-License-Identifier: Apache-2.0
"""PhotoCraft-owned controls for the Canvas bar. Each toolbar and inspector moves independently."""

from __future__ import annotations

import sys
import threading
import time
import tkinter as tk
import traceback

from openfill.config import model_visible

from . import canvas_actions, canvas_layout, removal_plan, ui
from . import canvas_widgets as cw
from .canvas_card import Card
from .canvas_strip import SIZES, Display, Strip
from .removal_advice import AUTO
from .selection import saved_grow_pixels
from .selection_advice import area_label
from .service import selection_share


def work_area(rect):
    """Clip a partly off-screen editor to the monitor containing most of its window."""
    if sys.platform != "win32":
        return rect
    import ctypes
    from ctypes import wintypes as wt

    class Monitor(ctypes.Structure):
        _fields_ = [("size", wt.DWORD), ("screen", wt.RECT), ("work", wt.RECT), ("flags", wt.DWORD)]

    user = ctypes.windll.user32
    user.MonitorFromRect.restype = wt.HANDLE
    monitor = user.MonitorFromRect(ctypes.byref(wt.RECT(*rect)), 2)
    data = Monitor()
    data.size = ctypes.sizeof(data)
    if not monitor or not user.GetMonitorInfoW(wt.HANDLE(monitor), ctypes.byref(data)):
        return rect
    w = data.work
    return max(w.left, rect[0]), max(w.top, rect[1]), min(w.right, rect[2]), min(w.bottom, rect[3])


def visible_sizes(pc):
    names = ["operations", "engine"]
    if pc.get("document"):
        names.extend(("document", "tools", "remove"))
        if pc.get("selection"):
            names.append("selection")
    return {key: SIZES[key] for key in names}


def describe(bar, pc, pixels, pending, mode="remove", locked=False):
    service = bar.service
    facts = bar.refresher.get()
    busy = bool(pending or service.busy() or service.layers or pc.get("waiting"))
    editable = bool(pc.get("documentKey") and pc.get("connected") and not busy)
    have_selection = bool(editable and pc.get("selection"))
    method = AUTO if bar.remove_scene == AUTO else bar.model_choice.get()
    share = selection_share(pc)
    bounds = pc.get("selection")
    label = ""
    if bounds and share is not None:
        # The bounds remain a cheap planning estimate, never a measured area.
        area = area_label(service.bridge, pc)
        label = f"{bounds[2]} × {bounds[3]} · {area or 'Measure'}"
    tip = bar._advice.get("tip", "") if method == AUTO else method
    can_remove = bool(have_selection and not bar.go.disabled)
    if not bounds:
        count = "Make a selection"
    elif busy:
        count = "Working…" if not service.layers else "Review results"
    elif not can_remove:
        count = "Checking selection…" if bar._advice.get("status") in ("sampling", "loading") else "Check method"
    elif method == AUTO and bar._advice.get("method") == removal_plan.AUTO_REMOVAL:
        available = {i for i, _ in (facts.get("models") or {}).get("remove", [])
                     if model_visible(service.app.settings, i, "remove")}
        n = removal_plan.repairs(share, available) if share is not None else 0
        count = f"≈ {n} repair" + ("s" if n != 1 else "") if n else "Automatic repairs"
    else:
        n = bar.variation_count(mode)
        count = f"{n} variation" + ("s" if n != 1 else "")
    if bar._note:
        tip = count = bar._note[0]
    app = service.app_for(mode)
    source = app.source_label() if app.settings.remote_fibo else "Local"
    return Display((pc.get("document") or {}).get("name", ""), label, source,
                   bar._engine_status(facts), method or "Choose method", tip or count, count, pixels,
                   bar.remove_cast.get(), editable, can_remove, have_selection, busy, mode, locked)


def builder(name):
    from . import (
        canvas_engine,
        canvas_expand,
        canvas_results,
        canvas_select,
        canvas_tools,
    )

    return {
        "generate": canvas_tools.prompt, "fill": canvas_tools.prompt, "history": canvas_tools.history,
        "expand": canvas_expand.build, "advanced": canvas_tools.advanced, "references": canvas_tools.references,
        "select": canvas_select.build, "refine": canvas_select.refine,
        "engine": canvas_engine.engine, "cloud": canvas_engine.cloud, "models": canvas_engine.models,
        "generation": canvas_engine.generation, "local_engine": canvas_engine.local_engine,
        "reconnect": canvas_engine.reconnect, "settings": canvas_tools.settings, "layout": canvas_tools.layout,
        "method": canvas_tools.method, "pixels": canvas_tools.pixels, "view": canvas_tools.view,
        "results": canvas_results.results, "progress": canvas_results.progress, "compare": canvas_results.compare,
    }[name]


def _reflow_prompt(card):
    """Keep the native window active and preserve the edit position across a resize."""
    focus = card.window.focus_get()
    states = []
    for field in (card.field, *card.numeric_fields):
        cursor, anchor, left = (field.index(i) for i in ("insert", "anchor", "@0"))
        selection = (field.index("sel.first"), field.index("sel.last")) if field.selection_present() else None
        states.append((field.get(), cursor, anchor, left, selection, focus is field))

    if card.cleanup:
        card.cleanup()
        card.cleanup = None
    for child in card.body.winfo_children():
        child.destroy()
    card.refresh = builder(card.name)(card)
    for field, state in zip((card.field, *card.numeric_fields), states, strict=True):
        value, cursor, anchor, left, selection, focused = state
        if value != field.get():  # A document switch can reset Expand during reflow.
            continue
        field.icursor(cursor)
        field.selection_from(anchor)
        if selection:
            field.selection_range(*selection)
        field.xview(left)
        if focused:
            field.focus_set()


class Workspace:
    def __init__(self, bar):
        self.bar = bar
        self.active = self.pending = False
        self.strips = {}
        self.mode = bar.prefs.get("canvasTool", "remove")
        if self.mode not in ("remove", "generate", "fill", "expand", "select"):
            self.mode = "remove"
        self.drafts = {name: tk.StringVar(bar.root) for name in ("generate", "fill", "expand")}
        self.settings = {name: {} for name in self.drafts}
        self.target = "auto"
        self.main = self.side = self.toast = self.side_key = self.last_error = None
        self._refiner = None
        self.syncing = self.failed = False
        self.remember = bar.prefs.get("canvasRemember", True)
        self.width = self.height = 0
        self.last_layout = None
        self.bounds = None
        self.pins = canvas_layout.clean_pins(bar.prefs.get("canvasPins"))
        if not self.remember:
            self.pins.clear()
        self.pixels = saved_grow_pixels(bar.prefs.get("canvasGrow", bar.service.selection.grow_pixels))
        self.document_key = ""
        self.selection_key = None
        self.growing = False

    def open(self):
        """Resume this workspace, including any job or review already in progress."""
        bar = self.bar
        if bar.tether.available and not bar.tied:
            bar._show_joey(waiting=True)
            return False
        if not self.active:
            try:
                bar.model_box.close()
                bar._quick_remove = ""
                bar.select_tab(self._tab())
                self.active = True
            except Exception:  # noqa: BLE001 - Joey remains available to retry setup
                traceback.print_exc()
                bar._show_joey()
                return False
        self.sync()
        return self.active and not bar.gui_hidden and not bar.canvas_waiting

    def close(self):
        if self.active:
            self.active = False
            self.last_layout = None
            for slot in ("side", "toast", "main"):
                self._drop(slot)
            for strip in self.strips.values():
                strip.hide()

    def fold(self):
        self.bar.hide()

    def _drop(self, attr):
        card = getattr(self, attr)
        if card:
            setattr(self, attr, None)
            card.destroy()
            self.last_layout = None

    def _tab(self):
        # A shared server outpaints using its edit models. Local installations have Expand.
        if self.mode == "expand" and self.bar.service.app_for("fill").settings.remote_fibo:
            return "fill"
        return self.mode

    def _apply_advanced(self):
        # The visible draft belongs to the current mode. Commit before replacing
        # the card or running a job, but leave X/Escape as explicit cancellation.
        return not self.side or self.side_key != "advanced" or self.side.apply_settings()

    def _mask_ready(self, *, discard=False):
        return self._refiner is None or self._refiner.can_leave(discard=discard)

    def navigate(self, mode):
        if self.pending or self.bar.service.busy() or self.bar.service.layers:
            self.notice("Finish the current operation before switching tools.")
            return False
        if not self._mask_ready() or not self._apply_advanced():
            return False
        if self.side and (not self.side.pinned or self.side_key not in cw.PERSISTENT_PANELS):
            self._drop("side")
        self._drop("main")
        self.mode = mode
        self.bar.select_tab(self._tab())
        self.bar.prefs["canvasTool"] = mode
        self.bar._save_prefs()
        self.last_layout = None
        self.sync()
        return True

    def _job_view(self, state):
        if state["state"] == "running" and not self.growing:
            return "progress"
        if self.bar.service.layers and state.get("variations"):
            return "results"
        return None

    def panel(self, name):
        if not self.active:
            return
        if self.side and self.side_key == name:
            self.side.window.lift()
            return
        if name and name != "compare":
            job = self._job_view(self.bar.service.state.snapshot())
            if job:
                self.notice("Keep or discard the current results before opening this panel." if job == "results"
                            else "Wait for the current operation to finish before opening this panel.")
                return
        if not self._mask_ready(discard=name is None) or (name and not self._apply_advanced()):
            return
        self._drop("side")
        self.side_key = name
        if name:
            try:
                if name == "refine":
                    # Opening the mask editor cancels a queued automatic removal.
                    self.bar._quick_remove = ""
                self.side = Card(self, "panel:" + name, builder(name))
            except Exception:  # noqa: BLE001 - retain a route to the tools on older editor versions
                traceback.print_exc()
                self.notice("This panel could not open. Close it and try again.")
                return
        self.last_layout = None
        self.sync()

    def notice(self, text):
        self._drop("toast")
        if text and self.active:
            def message(card):
                row = cw.frame(card.body, padx=9, pady=6)
                cw.label(row, str(text), color=cw.MINT).configure(wraplength=max(160, min(460, self.width - 105)))
                cw.button(row, "", card.close, icon="close", tone="flat")
            self.toast = Card(self, "panel:notice", message)
            self.toast_until = time.monotonic() + 7
        self.sync()

    def _surfaces(self, pc):
        from . import canvas_engine

        service = self.bar.service
        st = service.state.snapshot()
        if self.growing and not service.busy():
            self.growing = False
        if st["state"] == "error" and self.last_error != (st.get("finished"), st.get("message")):
            self.last_error = st.get("finished"), st.get("message")
            self.notice(st.get("message") or "The operation failed.")
        elif st["state"] != "error":
            self.last_error = None
        if (st["state"] == "done" and st.get("kind") == "generate" and st.get("message")
                and st["message"] in st.get("notices", ()) and st.get("variationSet") != getattr(self, "_batch", None)):
            self._batch = st["variationSet"]
            self.notice(st["message"])
        task = self._job_view(st)
        job = task is not None
        if not job and self.mode != "remove":
            task = self.mode
        keep_mask = self._refiner and (self._refiner.dirty or self._refiner.saving)
        if self.side and not keep_mask and job != (self.side_key == "compare"):
            self._drop("side")
        failed = canvas_engine.unavailable(self.bar)
        if failed and not self.failed and not job and not self.side:
            self.panel("reconnect")
        elif self.failed and not failed and self.side and self.side_key == "reconnect":
            self._drop("side")
        self.failed = failed
        if self.toast and time.monotonic() >= self.toast_until:
            self._drop("toast")
        # Results and the editing tools switch layouts at different widths.
        thresholds = (560, 900) if task == "results" else (800,)
        version = task, tuple(self.width < w for w in thresholds)
        if self.main and self.main_version != version:
            if self.main.name == task and hasattr(self.main, "field"):
                _reflow_prompt(self.main)
            else:
                self._drop("main")
        if task and not self.main:
            self.main = Card(self, task, builder(task))
        self.main_version = version
        sizes = visible_sizes(pc)
        if self.compact:
            sizes["operations"] = (264, 54)
            if "remove" in sizes:
                sizes["remove"] = (401, 102)
        if self.main:
            sizes.pop("remove", None)
        for card in (self.main, self.side):
            if card and not card.closed and card.refresh:
                card.refresh()
        if self.main:
            sizes[self.main.name] = self.main.measure()
        return sizes, job

    def _layout(self, pc):
        bar = self.bar
        if bar.tied:
            rect = bar.tether.rect()
            if rect is None:
                return bool(self.last_layout)
            bounds = work_area(rect)
        else:
            bounds = 0, 0, bar.root.winfo_screenwidth(), bar.root.winfo_screenheight()
        if any(s.press for s in self.strips.values()) or any(
                s and s.press for s in (self.main, self.side, self.toast)):
            return True
        self.bounds = bounds
        self.width, self.height = bounds[2] - bounds[0], bounds[3] - bounds[1]
        if self.width < 420 or self.height < 320:
            return False
        self.compact = bool(bar.prefs.get("canvasCompact")) or self.width < 1160 or self.height < 675
        sizes, job = self._surfaces(pc)
        extras = [card for card in (self.side, self.toast) if card]
        popups = {card.name: card.measure() for card in extras}
        key = bounds, tuple(sizes.items()), tuple(popups.items()), bar.tether.hwnd
        state = describe(bar, pc, self.pixels, self.pending, self.mode, job)
        self.document_key = pc.get("documentKey") or ""
        self.selection_key = pc.get("selectionKey")
        if key != self.last_layout:
            points = canvas_layout.positions(bounds, sizes, self.pins,
                                             insets=None if bar.tied else (20, 32, 20, 64))
            if not canvas_layout.fits(bounds, sizes, points):
                return False
            for name, strip in self.strips.items():
                if name not in sizes:
                    strip.hide()
            for name, point in points.items():
                if self.main and name == self.main.name:
                    self.main.show(point)
                    continue
                if name not in self.strips:
                    self.strips[name] = Strip(self, name)
                strip = self.strips[name]
                strip.resize(sizes[name])
                new = strip.point is None
                strip.place(point)
                strip.draw(state)
                strip.attach()
                if new:
                    strip.window.deiconify()
            for card in extras:
                point = canvas_layout.floating(bounds, card.size, card.name, self.pins, sizes, points)
                card.show(point)
                card.window.lift()
                points[card.name], sizes[card.name] = point, card.size
            self.last_layout = key
        else:
            for name in sizes:
                if name in self.strips:
                    self.strips[name].draw(state)
        return True

    def conceal(self):
        """Unmap existing controls without destroying fields, pins or work in progress."""
        self.last_layout = None
        for strip in self.strips.values():
            strip.hide()
        for card in (self.main, self.side, self.toast):
            if card:
                card.cancel_drag()
                card.point = None
                card.window.withdraw()

    def sync(self):
        if not self.active or self.syncing or self.bar.gui_hidden:
            return
        self.syncing = True
        try:
            if not self._layout(self.bar.watcher.snapshot()):
                if not self.bar.canvas_waiting:
                    self.bar._show_joey(waiting=True)
            elif self.bar.canvas_waiting:
                self.bar._dismiss_joey()
        except Exception:  # noqa: BLE001 - retain a retry target if a native window is lost
            traceback.print_exc()
            self.close()
            self.bar._show_joey()
        finally:
            self.syncing = False

    def drag(self, strip, point):
        size = strip.size if isinstance(strip, Card) else (strip.width, strip.height)
        strip.place(canvas_layout.clamp(self.bounds, size, point))

    def pin(self, strip):
        size = strip.size if isinstance(strip, Card) else (strip.width, strip.height)
        self.pins[strip.name] = canvas_layout.pin(self.bounds, size, strip.point)
        self._save()

    def reset(self, name, *, all_bars=False):
        if all_bars:
            self.pins.clear()
        else:
            self.pins.pop(name, None)
        self._save()

    def _save(self):
        self.last_layout = None
        self.bar.prefs["canvasPins"] = dict(self.pins) if self.remember else {}
        self.bar._save_prefs()
        self.sync()

    def _method(self, value):
        if value == AUTO:
            self.bar._scene_picked(AUTO)
        elif value in self.bar._model_ids:
            self.bar._model_picked(value)
        self.bar._save_prefs()
        self.sync()

    def _amount(self, pixels):
        self.bar.prefs["canvasGrow"] = self.pixels = pixels
        self._save()

    def _editor(self, action, key):
        if self.pending or not self.active or not key:
            return
        self.pending = True

        def done(error):
            self.pending = False
            if error:
                self.notice(error)
            self.sync()

        def run():
            try:
                canvas_actions.run_editor(self.bar.service, action, key)
            except Exception as exc:  # noqa: BLE001 - report unsupported editor commands on the bar
                self.bar.call_soon(done, str(exc))
            else:
                self.bar.call_soon(done, "")

        threading.Thread(target=run, daemon=True, name="OpenFill canvas control").start()
        self.sync()

    def invoke(self, action, strip, event):
        bar = self.bar
        key = self.document_key
        if action in ("undo", "redo", "add", "subtract", "grow", "go") and not self._mask_ready():
            return
        if action == "visibility":
            bar.toggle_gui()
        elif action == "fold":
            self.fold()
        elif action in ("generate", "select", "fill", "remove", "expand"):
            self.navigate(action)
        elif action == "refine":
            self._pick_tool = "mask"
            self.panel("refine")
        elif action in ("method", "pixels", "view", "engine", "settings", "layout"):
            self.panel(action)
        elif action == "cast":
            bar.remove_cast.set(not bar.remove_cast.get())
            self._save()
        elif action in ("grow", "go"):
            if self.pending or bar.service.busy() or bar.service.layers:
                return
            pc = bar.watcher.snapshot()
            if (not key or key != pc.get("documentKey") or not pc.get("selection")
                    or self.selection_key != pc.get("selectionKey") or not pc.get("connected")
                    or pc.get("waiting") or bar.tab.get() != "remove"):
                self.notice("Selection changed. Check the current selection.")
                self.sync()
                return
            if action == "grow":
                try:
                    canvas_actions.grow_selection(bar.service, key, self.pixels)
                    self.growing = True
                except (ValueError, RuntimeError) as exc:
                    bar._say(str(exc), ui.BAD)
                self.sync()
            else:
                bar.generate(canvas=True)
                self.sync()
        else:
            self._editor(action, key)

    def submit(self, margins=None):
        from .canvas_submit import submit

        if self._mask_ready() and self._apply_advanced():
            submit(self, margins)
