# OpenFill for PhotoCraft
# SPDX-License-Identifier: Apache-2.0
"""Movable computer, cloud, model inventory and reconnect cards."""

from __future__ import annotations

import threading
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog

from openfill.config import (
    FIBO_CONTEXT_MODES,
    FIBO_EDIT_MODES,
    validate_generation_settings,
)

from . import canvas_widgets as cw
from . import ui
from .engine_routes import MODES, mode_for
from .modelinfo import download_card_line, model_detail
from .panels import SETTINGS, visibility_key, visibility_row, visibility_scope
from .tips import CONTROLS

WARNING = "#ffbd86"
FILTERS = {"All tools": None, "Generate": "txt2img", "Edit": "fill", "Remove": "remove", "Expand": "expand"}
ROLES = {"openrouter": "Advise or render", "anthropic": "Advise"}


def _hint(body, text, color=cw.DIM):
    label = cw.label(body, text, small=True, color=color, side="top", anchor="w", fill="x")
    label.configure(wraplength=352, justify="left", anchor="w")
    return label


def _body(card, title, page=""):
    cw.header(card, title)
    body = cw.frame(card.body, padx=13, pady=(9, 13))
    # Give short messages and the tab strip consistent width without forcing height.
    tk.Frame(body, width=360, height=1, bg=cw.BG).pack()
    if page:
        tabs = cw.frame(body, pady=(0, 8))
        for key, name in (("engine", "Computer"), ("cloud", "Cloud services"), ("models", "Models")):
            cw.button(tabs, name, lambda k=key: card.ws.panel(k), expand=True, fill="x",
                      tone="active" if key == page else "flat", padx=1)
    return body


def _short_label(text, font, width):
    """Keep distinguishing ports and suffixes visible on long server names."""
    if font.measure(text) <= width:
        return text
    end = text[-7:]
    return ui.ellipsize(text, font, width - font.measure(end)) + end


def _pick(parent, label, choices, select, **pack):
    def show():
        menu = tk.Menu(button, tearoff=False, bg=cw.BG, fg=cw.TEXT, activebackground=cw.FACE,
                       activeforeground=cw.MINT, font=button.cget("font"))
        font = ui.fonts(button).body
        for name, value in choices:
            menu.add_command(label=_short_label(name, font, 340), command=lambda v=value: select(v))
        cw.popup(button, menu)

    button = cw.button(parent, label + "   ▾", show, enabled=bool(choices), **pack)
    return button


def unavailable(bar):
    """Avoid treating an empty startup inventory, Select or a local setup issue as a dropped host."""
    if bar.tab.get() == "select":
        return False
    facts = bar.refresher.get()
    return bool(facts.get("remote") and (facts.get("error") or facts.get("comfy_ok") is False))


def _computers(service, data):
    if "servers" in data:
        return [(row["name"], row["id"]) for row in data["servers"]]
    if service.app.settings.remote_fibo:
        registered = service.routes.sources
        return [(c["name"], c["id"]) for c in data["choices"] if c["id"] in registered]
    return []


def _routes(data, mode):
    return [(c["name"], c["id"]) for c in data["choices"] if mode in c["modes"]]


def _connect(card, status, *, source=None, retry=False):
    """Run health checks off Tk. Checking never resubmits a pending operation."""
    bar = card.bar
    mode = mode_for(card.ws.mode)
    if bar.service.busy():
        status.configure(text="Finish the current operation first.", fg=WARNING)
        return
    status.configure(text="Connecting…", fg=cw.DIM)

    def finish(ok, message):
        if not status.winfo_exists():
            return
        if ok and retry:
            card.close()
        else:
            summary = ui.ellipsize(" ".join(message.split()), bar.fonts.small, 880)
            status.configure(text=summary, fg=cw.MINT if ok else WARNING)

    def run():
        try:
            if source is not None:
                result = bar.service.select_source(source)
                ok, message = result["ok"], result["name"] + " · " + result["detail"]
            else:
                check = bar.service.check_backend(mode)
                ok, message = check.ok, check.detail
        except Exception:  # noqa: BLE001 - do not surface server exceptions containing private URLs
            ok, message = False, "Could not connect. Check the computer and try again."
        bar.refresher.wake.set()
        bar.call_soon(finish, ok, message)

    threading.Thread(target=run, name="OpenFill connection check", daemon=True).start()


def _assign(card, status, enabled, mode=None, choice=None):
    service = card.bar.service
    if choice == "other":
        choice = simpledialog.askstring("ComfyUI", "Server URL without credentials", parent=card.body.winfo_toplevel())
        if not choice:
            return False
    routes = dict(service.routes.describe()["routes"])
    if mode:
        routes[mode] = choice
    try:
        service.configure_engines(enabled, routes)
    except (RuntimeError, ValueError, OSError) as exc:
        status.configure(text=str(exc), fg=WARNING)
        return False
    card.bar.refresher.wake.set()
    status.configure(text="Computer assignments saved.", fg=cw.MINT)
    return True


def _return_invokes(button):
    """Aqua's default button binding only guarantees Space. Handle Enter once."""
    def activate(_event):
        button.invoke()
        return "break"

    button.bind("<Return>", activate)
    button.bind("<KP_Enter>", activate)


def _focus_after_layout(target, panel):
    """Ask for focus on an explicit transition, never on a periodic card refresh."""
    previous = target.focus_get()
    target.update_idletasks()
    if not target.winfo_exists():
        return
    target.focus_set()

    def settle():
        if not target.winfo_exists() or not target.winfo_viewable() or str(target["state"]) == "disabled":
            return
        # On Aqua a redraw can put focus back on the card header. Respect a
        # subsequent Tab into the other field or a change to another window.
        current = target.focus_get()
        top = target.winfo_toplevel()
        if current is target:
            return
        if current is None or (current.winfo_toplevel() is top and (
            current is previous or not str(current).startswith(str(panel) + ".")
        )):
            target.focus_set()

    # Outlive controls that may be destroyed before the next geometry pass.
    target._root().after_idle(settle)


def _server_form(card, parent, done):
    """Save an offline server without changing the current shared or per-tool destination."""
    bar = card.bar
    service = bar.service
    form = cw.frame(parent)
    cw.label(cw.frame(form, pady=(0, 7)), "Add server", bold=True)
    _hint(form, "ComfyUI address")
    address = tk.StringVar(form)
    host = cw.entry(cw.frame(form, pady=4), address, expand=True, fill="x")
    _hint(form, "Use a host and port like studio:8188 or an HTTP or HTTPS URL without credentials.")
    _hint(cw.frame(form, pady=(12, 0)), "Name (optional)")
    name = tk.StringVar(form)
    label = cw.entry(cw.frame(form, pady=4), name, expand=True, fill="x")
    status = _hint(form, "Save now, then choose the server when you want to use it.")
    saving = False

    def cancel(_event=None):
        if not saving:
            form.destroy()
            done("")
        return "break"

    def finish(row, message):
        nonlocal saving
        if not form.winfo_exists():
            return
        saving = False
        if row:
            form.destroy()
            done(message)
            return
        for item in fields:
            item.configure(state="normal")
        status.configure(text=message, fg=WARNING)
        _focus_after_layout(label if "name" in message.lower() else host, form)

    def submit(_event=None):
        nonlocal saving
        if saving:
            return "break"
        server, title = address.get().strip(), name.get().strip()
        if not server:
            status.configure(text="Enter a ComfyUI address.", fg=WARNING)
            _focus_after_layout(host, form)
            return "break"
        if service.busy():
            status.configure(text="Wait for the current operation to finish, then save.", fg=WARNING)
            return "break"
        existing = set(service.routes.sources)
        saving = True
        for item in fields:
            item.configure(state="disabled")
        status.configure(text="Saving server…", fg=cw.DIM)

        def work():
            row = None
            try:
                row = service.add_server(title, server)
                prefix = "Already saved as" if row["id"] in existing else "Saved"
                message = f"{prefix} {row['name']}. Choose it from a computer menu to use it."
            except ValueError as exc:
                # Parser errors can echo pasted input. Only show the safe name guidance.
                message = (str(exc) if str(exc).startswith(("That name ", "Use a server name "))
                           else "Check the host and port. Leave out credentials, queries and fragments.")
            except RuntimeError:
                message = "The engine is busy. Wait a moment and save again."
            except Exception:  # noqa: BLE001 - keep account details, paths and addresses out of the card
                message = "Could not save the server. Check that OpenFill can write its settings."
            bar.call_soon(finish, row, message)

        threading.Thread(target=work, name="OpenFill save server", daemon=True).start()
        return "break"

    actions = cw.frame(form, pady=(9, 0))
    dismiss = cw.button(actions, "Cancel", cancel, tone="flat")
    save = cw.button(actions, "Save server", submit, tone="go", expand=True, fill="x")
    fields = host, label, dismiss, save
    for item in fields:
        item.bind("<Escape>", cancel)
    for item in (host, label):
        item.bind("<Return>", submit)
        item.bind("<KP_Enter>", submit)
    _return_invokes(dismiss)
    _return_invokes(save)
    _focus_after_layout(host, form)
    return cancel


def engine(card):
    body = _body(card, "Engine", "engine")
    service = card.bar.service
    selector = cw.frame(body)
    area = cw.frame(selector)

    cancel_form = None

    def escape(event):
        if cancel_form:
            return cancel_form(event)
        card.close()
        return "break"

    # Escape also works after focus moves to a tab or back to the window itself.
    if getattr(card, "window", None) is not None:
        card.window.bind("<Escape>", escape)

    def add():
        nonlocal cancel_form
        if cancel_form:
            return

        def done(message):
            nonlocal last, cancel_form
            cancel_form = last = None
            selector.pack(fill="x")
            refresh()
            if message:
                status.configure(text=message, fg=cw.MINT)
            _focus_after_layout(add_button, selector)

        selector.pack_forget()
        cancel_form = _server_form(card, body, done)

    card.open_server_form = add
    add_button = cw.button(cw.frame(selector, pady=(0, 6)), "Add server", add, expand=True, fill="x")
    status = _hint(selector, "Changes to computer assignments save immediately.")
    actions = cw.frame(selector, pady=(9, 0))
    cw.button(actions, "View logs", service.app.open_log_folder, tone="flat")
    check = cw.button(actions, "Check", lambda: _connect(card, status), tone="go", side="right", fill="x", expand=True)
    _return_invokes(add_button)
    _return_invokes(check)
    last = None

    def refresh():
        nonlocal last
        if not selector.winfo_manager():
            return
        data = service.routes.describe()
        target = mode_for(card.ws.mode).title() if data["enabled"] else ""
        key = data, _managed(card), target
        if last == key:
            return
        last = key
        check.configure(text=f"Check {target}" if target else "Check")
        for child in area.winfo_children():
            child.destroy()
        multi = tk.BooleanVar(area, value=data["enabled"])
        def switch_mode():
            if _assign(card, status, multi.get()):
                refresh()
            else:
                multi.set(data["enabled"])

        cw.check(cw.frame(area, pady=4), "Choose a computer for each tool", multi, switch_mode)
        if data["enabled"]:
            for mode in MODES:
                row = cw.frame(area, pady=3)
                cw.label(row, mode.title()).configure(width=10, anchor="w")
                choices = _routes(data, mode)
                label = next((n for n, key in choices if key == data["routes"][mode]), "Choose")
                _pick(row, _short_label(label, card.bar.fonts.body, 207), [*choices, ("Other ComfyUI URL…", "other")],
                      lambda k, m=mode: _assign(card, status, True, m, k) and refresh(), expand=True, fill="x")
        else:
            choices = _computers(service, data)
            _hint(area, "Shared computer")
            if choices:
                _pick(cw.frame(area, pady=5), _short_label(data["shared"], card.bar.fonts.body, 280), choices,
                      lambda key: _connect(card, status, source=key), expand=True, fill="x")
            else:
                cw.label(cw.frame(area, pady=6), _short_label(data["shared"], card.bar.fonts.bold, 320), bold=True)
        if _managed(card):
            cw.button(cw.frame(area, pady=4), "Local setup", lambda: card.ws.panel("local_engine"),
                      fill="x", expand=True)
        cw.line(area)

    refresh()
    return refresh


def _managed(card):
    service = card.bar.service
    return not service.app.settings.remote_fibo and service.app_for(card.ws.mode) is service.app


def generation(card):
    """Edit a private draft. Closing the card leaves both the app and pending jobs alone."""
    body = _body(card, "Generation settings")
    bar = card.bar
    service = bar.service
    remote = service.app_for(card.ws.mode).settings.remote_fibo
    settings = service.app.settings
    fields = {}
    original = {}
    managed = ("steps", "cfg", "grow_percent", "feather_percent")
    controls = [(key, label, kind) for key, label, kind in SETTINGS if key in managed]

    def field(key, kind):
        value = getattr(settings, key)
        original[key] = value
        fields[key] = kind(body, value)
        return fields[key]

    def toggle(key, label):
        box = cw.check(cw.frame(body, pady=3), label, field(key, tk.BooleanVar))
        ui.tip(box, CONTROLS["gen." + key])

    def slider(key, label, low, high):
        row = cw.frame(body)
        cw.label(row, label, color=cw.DIM)
        control = tk.Scale(row, from_=low, to=high, resolution=1, orient="horizontal", variable=field(key, tk.DoubleVar),
                           length=164, highlightthickness=0, bd=0, bg=cw.BG, fg=cw.TEXT, activebackground=cw.MINT,
                           troughcolor=cw.FIELD)
        control.pack(side="right", padx=4)
        # A whole-percent scale can round an existing fractional value on creation.
        # Treat that initial display as unchanged until the user actually edits it.
        original[key] = fields[key].get()
        ui.tip(control, CONTROLS["gen." + key])
        return control

    def picker(key, label, options):
        row = cw.frame(body, pady=4)
        cw.label(row, label)
        selected = field(key, tk.StringVar)

        def choose(value):
            selected.set(value)
            button.configure(text=options[value] + "   ▾")
            refresh()

        button = _pick(row, options[selected.get()], [(name, k) for k, name in options.items()], choose, side="right")
        ui.tip(button, CONTROLS["gen." + key])

    if not remote:
        for key, label, _ in controls:
            row = cw.frame(body, pady=3)
            cw.label(row, label)
            entry = cw.entry(row, field(key, tk.StringVar), side="right", width=9)
            ui.tip(entry, CONTROLS["gen." + key])
        cw.line(body)

    toggle("auto_feather", "Auto-feather selection")
    feather = slider("auto_feather_percent", "Feather area (%)", 0, 100)
    if remote:
        cw.line(body)
        picker("fibo_edit_mode", "FIBO edit", FIBO_EDIT_MODES)
        picker("fibo_context_mode", "Image context", FIBO_CONTEXT_MODES)
        context = slider("fibo_context_percent", "Context margin (%)", 25, 200)
        toggle("fibo_boundary_match", "Match boundary colors")
        strength = slider("fibo_boundary_strength", "Match strength (%)", 0, 100)
    cw.line(body)
    status = _hint(body, "Changes apply to future jobs when saved.")

    def refresh():
        feather.configure(state="normal" if fields["auto_feather"].get() else "disabled")
        if remote:
            context.configure(state="disabled" if fields["fibo_context_mode"].get() == "full" else "normal")
            strength.configure(state="normal" if fields["fibo_boundary_match"].get() else "disabled")

    def save():
        if service.busy():
            status.configure(text="Wait for the current job to finish.", fg=WARNING)
            return
        if remote != service.app_for(card.ws.mode).settings.remote_fibo:
            status.configure(text="The computer changed. Reopen Generation settings.", fg=WARNING)
            return
        values = {k: v.get() for k, v in fields.items()}
        if not remote:
            for key, label, kind in controls:
                try:
                    values[key] = kind(values[key])
                except ValueError:
                    status.configure(text=f"Check the value for {label}.", fg=WARNING)
                    return
        try:
            changes = validate_generation_settings({k: v for k, v in values.items() if v != original[k]})
            if changes:
                bar.api.post("/api/settings", changes)
        except ValueError as exc:
            status.configure(text=str(exc), fg=WARNING)
            return
        except (OSError, RuntimeError):
            status.configure(text="Could not save generation settings.", fg=WARNING)
            return
        bar.settings_view.generation_submitted()
        card.close()

    actions = cw.frame(body, pady=(8, 0))
    cw.button(actions, "Cancel", card.close, tone="flat")
    cw.button(actions, "Save settings", save, tone="go", fill="x", expand=True)
    refresh()
    return refresh


def local_engine(card):
    """Setup for OpenFill's managed ComfyUI only. Remote computers manage their own installation."""
    body = _body(card, "Local ComfyUI")
    bar = card.bar
    service = bar.service
    if not _managed(card):
        _hint(body, "Manage this engine on its own computer.")
        return
    app = service.app
    settings = app.settings
    folder = tk.StringVar(body, settings.comfy_dir or "")
    autostart = tk.BooleanVar(body, settings.autostart)
    idle = tk.StringVar(body, settings.idle_timeout_minutes)
    extra = tk.StringVar(body, settings.extra_server_args or "")

    def browse():
        chosen = filedialog.askdirectory(title="Choose your ComfyUI folder", mustexist=True,
                                         parent=body.winfo_toplevel())
        if chosen:
            folder.set(chosen)

    cw.label(cw.frame(body), "ComfyUI folder")
    row = cw.frame(body, pady=4)
    cw.button(row, "Browse", browse, side="right")
    cw.entry(row, folder, expand=True, fill="x")
    setup = cw.frame(body)
    cw.check(cw.frame(body, pady=4), "Start the AI engine with PhotoCraft", autostart)
    row = cw.frame(body, pady=4)
    cw.label(row, "Stop after idle (minutes, 0 keeps running)")
    cw.entry(row, idle, width=5, side="right")
    cw.label(cw.frame(body, pady=(6, 0)), "Extra ComfyUI options")
    cw.entry(cw.frame(body, pady=4), extra, fill="x", expand=True)
    cw.line(body)
    status = _hint(body, "Only applies to the managed local engine.")
    current = None

    def ready():
        progress = bar.refresher.get().get("setup") or {}
        if progress and "error" not in progress:
            status.configure(text="Wait for ComfyUI setup to finish.", fg=WARNING)
            return False
        if not _managed(card) or service.busy():
            status.configure(text="Check the selected computer and wait for any running job.", fg=WARNING)
            return False
        return True

    def install():
        if ready():
            def finish(ok):
                if status.winfo_exists():
                    status.configure(text="Downloading ComfyUI…" if ok else "Setup stopped. Check the logs and try again.",
                                     fg=cw.DIM if ok else WARNING)
                    if not ok and download is not None and download.winfo_exists():
                        download.configure(state="normal")

            def work():
                try:
                    service.setup_comfy()
                except Exception:  # noqa: BLE001 - do not echo server details
                    bar.call_soon(finish, False)
                else:
                    bar.call_soon(finish, True)
                bar.refresher.wake.set()

            download.configure(state="disabled")
            status.configure(text="Starting the ComfyUI download…", fg=cw.DIM)
            threading.Thread(target=work, name="OpenFill setup", daemon=True).start()

    def refresh():
        nonlocal current, download
        facts = bar.refresher.get()
        pre, progress = facts.get("preflight") or {}, facts.get("setup") or {}
        key = facts.get("comfy_ok"), pre, progress, settings.comfy_dir
        if current == key:
            return
        if current and settings.comfy_dir != current[-1] and folder.get() == (current[-1] or ""):
            folder.set(settings.comfy_dir or "")
        current = key
        for child in setup.winfo_children():
            child.destroy()
        if facts.get("comfy_ok") is not False:
            if progress == {} and download is not None:
                status.configure(text="ComfyUI ready.", fg=cw.MINT)
                download = None
            return
        if progress and "error" not in progress:
            _hint(setup, progress.get("text") or "Setting up ComfyUI…")
            return
        if progress.get("error"):
            _hint(setup, "Setup stopped. Check the logs and try again.", WARNING)
        if pre and not pre.get("blocked"):
            _hint(setup, download_card_line(pre))
            download = cw.button(cw.frame(setup, pady=4), "Download ComfyUI", install)
        else:
            _hint(setup, pre.get("text") or "Choose an existing installation or follow the setup guide.")
            cw.button(cw.frame(setup, pady=4), "How to install", bar._comfy_help, tone="flat")

    def save():
        if not ready():
            return
        try:
            minutes = int(idle.get())
            if minutes < 0:
                raise ValueError
        except ValueError:
            status.configure(text="Enter a whole number of minutes, zero or more.", fg=WARNING)
            return
        values = {"autostart": autostart.get(), "idle_timeout_minutes": minutes, "extra_server_args": extra.get()}
        changes = {k: v for k, v in values.items() if v != getattr(settings, k)}
        path = folder.get().strip()
        try:
            if path != (settings.comfy_dir or ""):
                app.use_comfy_dir(path)
                service.rescan_models()
                service.warm_up()
            if changes:
                bar.api.post("/api/settings", changes)
        except Exception:  # noqa: BLE001 - server errors can include options or credentials
            status.configure(text="Could not save. Check the ComfyUI folder and options.", fg=WARNING)
            return
        bar.refresher.wake.set()
        card.close()

    def stop():
        if ready():
            try:
                status.configure(text=app.stop_backend(), fg=cw.DIM)
                service.engine = ""
            except (OSError, RuntimeError):
                status.configure(text="Could not stop the local engine. Check the logs.", fg=WARNING)

    actions = cw.frame(body, pady=(8, 0))
    cw.button(actions, "Stop engine", stop, tone="flat")
    cw.button(actions, "Save settings", save, tone="go", fill="x", expand=True)
    download = None
    refresh()
    return refresh


def reconnect(card):
    body = _body(card, "Engine unavailable")
    bar, mode = card.bar, mode_for(card.ws.mode)
    service = bar.service
    app = service.app_for(mode)
    name = app.source_label() if app.settings.remote_fibo else "The local engine"
    cw.label(cw.frame(body, pady=4), ui.ellipsize(name, bar.fonts.bold, 198) + " stopped responding.", bold=True)
    status = _hint(body, "Your prompt and selection are still here.")
    data = service.routes.describe()

    def switch(key):
        if data["enabled"]:
            if _assign(card, status, True, mode, key):
                _connect(card, status, retry=True)
        else:
            _connect(card, status, source=key, retry=True)

    computers = _routes(data, mode) if data["enabled"] else _computers(service, data)
    if computers:
        _pick(cw.frame(body, pady=(12, 0)), "Choose another computer", computers, switch, fill="x", expand=True)
    cw.button(cw.frame(body, pady=(6, 12)), "Computer settings", lambda: card.ws.panel("engine"),
              fill="x", expand=True)
    actions = cw.frame(body)
    cw.button(actions, "View logs", service.app.open_log_folder, tone="flat")
    cw.button(actions, "Try again", lambda: _connect(card, status, retry=True), side="right", tone="go",
              expand=True, fill="x")


def cloud(card):
    body = _body(card, "Engine", "cloud")
    service = card.bar.service
    try:
        data = service.cloud_status()
    except (AttributeError, RuntimeError, ValueError, OSError):
        data = None
    if not isinstance(data, dict):
        _hint(body, "Cloud settings are unavailable in this build. Your existing computers are still available.")
        cw.button(cw.frame(body, pady=(10, 0)), "Computer settings", lambda: card.ws.panel("engine"), tone="go")
        return
    enabled = tk.BooleanVar(body, data["enabled"])
    uploads = tk.BooleanVar(body, data["allow_images"])
    cw.check(cw.frame(body, pady=3), "Use cloud services", enabled)
    _hint(body, "Automatic can send prompts to enabled providers.")
    _hint(body, "API charges may apply.", WARNING)
    cw.line(body)
    cw.check(cw.frame(body, pady=3), "Allow sending the image and mask", uploads)
    _hint(body, "Providers may receive the entire visible image.")
    section = cw.frame(body, pady=(9, 3))
    cw.label(section, "PROVIDERS", small=True, color=cw.DIM)
    count = sum(p["configured"] for p in data["providers"].values())
    summary = f"{count} key{'s' if count != 1 else ''} configured" if count else "No keys configured"
    cw.label(section, summary, small=True,
             color=cw.DIM, side="right")
    states = {}
    pending = {}
    card.cleanup = pending.clear

    def key_prompt(provider, name, info, remove=False):
        if remove:
            if not messagebox.askyesno("Cloud services", f"Forget the saved {name} key when you save settings?",
                                       parent=body.winfo_toplevel(), default="no"):
                return
            pending[provider] = {"clear": True}
            info.configure(text="Forget on save")
        else:
            value = simpledialog.askstring("Cloud services", f"Enter the {name} key. Windows protects saved keys.",
                                           parent=body.winfo_toplevel(), show="*")
            if value and value.strip():
                pending[provider] = {"key": value.strip()}
                info.configure(text="Key pending")

    def provider_row(provider, item):
        cw.line(body)
        row = cw.frame(body, pady=2)
        states[provider] = tk.BooleanVar(row, item["enabled"])
        name, source = item["name"], item["source"]
        switch = cw.check(row, name, states[provider])
        ui.tip(switch, item["env"])
        info = cw.label(row, ROLES.get(provider, "Render"), color=cw.DIM, small=True)
        if data["can_save"] and source != "environment":
            if source == "saved":
                cw.button(row, "Forget", lambda: key_prompt(provider, name, info, True), tone="flat", side="right")
            cw.button(row, "Replace" if source == "saved" else "Add key",
                      lambda: key_prompt(provider, name, info), side="right")
        else:
            info.configure(text="Environment key" if source == "environment" else item["env"])

    for provider, item in data["providers"].items():
        provider_row(provider, item)
    cw.line(body)
    status = _hint(body, "Settings and key changes apply when you save.")

    def save():
        changes = {}
        for key, var in states.items():
            change = dict(pending.get(key, {}))
            if var.get() != data["providers"][key]["enabled"]:
                change["enabled"] = var.get()
            if change:
                changes[key] = change
        patch = {k: v for k, v in (("enabled", enabled.get()), ("allow_images", uploads.get())) if data[k] != v}
        if changes:
            patch["providers"] = changes
        try:
            if patch:
                service.configure_cloud(patch)
        except Exception:  # noqa: BLE001 - never include private key data or provider errors in the UI
            status.configure(text="Could not save. Check the key and wait for active jobs to finish.", fg=WARNING)
            return
        pending.clear()
        card.close()
        card.ws.notice("Cloud settings saved.")

    def local_only():
        enabled.set(False)
        uploads.set(False)
        status.configure(text="Save to keep Automatic on your existing computers.")

    footer = cw.frame(body, pady=(7, 0))
    cw.button(footer, "Local engines only", local_only, tone="flat")
    cw.button(footer, "Save settings", save, tone="go", icon="check", fill="x", expand=True, side="right")


def _visible_rows(rows, installed, tool, query):
    wanted = FILTERS[tool]
    query = query.strip().casefold()
    result = []
    for row in rows:
        if bool(row.get("installed")) != installed or not (installed or row.get("runnable")):
            continue
        caps = row.get("capabilities") or ()
        if wanted:
            if tool != "Expand" and "supportedModes" in row:
                if tool.lower() not in row["supportedModes"]:
                    continue
            elif wanted not in caps and not (wanted == "remove" and "fill" in caps):
                continue
        if query and query not in f"{row['name']} {row['id']}".casefold():
            continue
        result.append(row)
    return sorted(result, key=lambda r: (not r.get("active"), r["name"].casefold()))


def models(card):
    body = _body(card, "Manage models")
    bar = card.bar
    query = tk.StringVar(body)
    installed, tool, page = True, "All tools", 0
    last = None
    capacity = max(1, min(4, (card.ws.height - 260) // 82))

    def change(view, filter_label):
        nonlocal installed, tool, page
        installed, tool, page = view, filter_label, 0
        for flag, tab in tabs.items():
            tab.configure(bg=cw.ACTIVE if flag == installed else cw.BG, fg=cw.MINT if flag == installed else cw.DIM)
        picker.configure(text=tool + "   ▾")
        refresh()

    def toggle(row, update):
        nonlocal last
        try:
            bar.api.post("/api/models/visibility", {"id": row["id"], **update})
        except (OSError, ValueError, RuntimeError):
            last = None
            refresh()
            status.configure(text="Could not save the model preference.", fg=WARNING)
            return
        bar.refresh_model_visibility()
        refresh()

    def token():
        if not _managed(card) or bar.service.busy():
            status.configure(text="Select the local computer and wait for any running job.", fg=WARNING)
            return
        value = simpledialog.askstring("Hugging Face", "Enter a token for gated model downloads.",
                                       parent=body.winfo_toplevel(), show="*")
        if not value or not value.strip() or not _managed(card):
            return
        try:
            bar.api.post("/api/models/token", {"token": value.strip()})
        except Exception:  # noqa: BLE001 - never display credential or storage errors
            status.configure(text="Could not save the Hugging Face key.", fg=WARNING)
            return
        status.configure(text="Hugging Face key saved.", fg=cw.MINT)
        bar.refresher.wake.set()

    def remove(row):
        if not _managed(card) or bar.service.busy():
            status.configure(text="Select the local computer and wait for any running job.", fg=WARNING)
            return
        if messagebox.askyesno("Uninstall model", f"Uninstall {row['name']}?\n\nOnly files unique to this model "
                               "will be deleted. You can download it again later.", default="no",
                               parent=body.winfo_toplevel()):
            request(row["id"], "Uninstall")

    def request(model_id, action):
        service = bar.service
        target = service.app_for(card.ws.mode)
        if target is not service.app or target.settings.remote_fibo:
            status.configure(text="Manage remote models on their computer.", fg=WARNING)
            return

        def work():
            try:
                if action == "Stop":
                    service.stop_download(model_id)
                elif action == "Install":
                    target.queue_node_install(model_id)
                elif action == "Uninstall":
                    service.uninstall(model_id)
                else:
                    target.queue_download(model_id)
            except Exception:  # noqa: BLE001 - present a brief local message on the UI thread
                bar.call_soon(card.ws.notice, "Could not update the model. Check the model settings.")
            bar.refresher.wake.set()

        threading.Thread(target=work, name="OpenFill model request", daemon=True).start()
        status.configure(text="Request sent. Check model progress below.", fg=cw.MINT)

    def controls(row):
        modes = row["visibleModes"]
        supported = row.get("supportedModes", ())
        scope = "Global" if modes is None else "Per mode"
        line = cw.frame(listing)
        if supported or modes is not None:
            def change_scope(value):
                if value != scope:
                    toggle(row, visibility_scope(row, value))

            picker = _pick(line, scope, [("Global", "Global"), ("Per mode", "Per mode")], change_scope)
            picker.configure(padx=7, pady=3)
            ui.tip(picker, CONTROLS["models.visible"])
        if modes is None:
            var = tk.BooleanVar(line, row["visible"])
            box = cw.check(line, "Show in dropdown", var, lambda: toggle(row, {"visible": var.get()}))
            ui.tip(box, CONTROLS["models.visible"])
        else:
            boxes = {mode: tk.BooleanVar(line, mode in modes) for mode in supported}

            def changed():
                toggle(row, {"modes": [mode for mode, var in boxes.items() if var.get()]})

            for mode, var in boxes.items():
                box = cw.check(line, mode.title(), var, changed, padx=1)
                ui.tip(box, CONTROLS["models.visible"])

    def model_row(row):
        row = visibility_row(bar.service.app.settings, row)
        line = cw.frame(listing, pady=3)
        name = row["name"]
        progress = row.get("statusText") or ""
        detail = model_detail(row, row.get("neededBy", ""))
        visible = row["visible"] if row["visibleModes"] is None else bool(row["visibleModes"])
        action = ""
        if progress.startswith(("Downloading", "Waiting")):
            action, detail = "Stop", progress
        elif progress.startswith(("Installing", "Working", "Removing")):
            detail = progress
        elif row.get("missing_nodes") and not row.get("missing_models"):
            action = "Install"
        elif not installed or row.get("missing_models"):
            action = "Resume" if row.get("partial") else "Download"
        removable = (_managed(card) and not row.get("remote") and installed and row.get("runnable")
                     and not action and not progress.startswith(("Installing", "Working", "Removing")))
        if removable:
            button = cw.button(line, "", lambda: remove(row), icon="trash", tone="flat", side="right")
            ui.tip(button, CONTROLS["models.uninstall"])
        if action and not row.get("remote"):
            cw.button(line, action, lambda: request(row["id"], action), side="right")
        else:
            button = cw.button(line, "ⓘ", lambda: messagebox.showinfo(
                name, detail, parent=body.winfo_toplevel()), tone="flat", side="right")
            ui.tip(button, name + "\n" + detail)
        column = cw.frame(line, side="left", expand=True)
        width = 198 if action or removable else 263
        cw.label(column, ui.ellipsize(name, bar.fonts.bold, width), bold=True, side="top", anchor="w",
                 color=cw.TEXT if visible else cw.DIM)
        cw.label(column, ui.ellipsize(detail, bar.fonts.small, width), small=True, side="top", anchor="w",
                 color=cw.DIM)
        if installed and row.get("runnable"):
            controls(row)
        cw.line(listing)

    def move(delta):
        nonlocal page
        page += delta
        refresh()

    def refresh():
        nonlocal last, page
        facts = bar.refresher.get()
        rows = facts.get("rows") or []
        hidden = visibility_key(bar.service.app.settings)
        key = rows, hidden, query.get(), installed, tool, page, facts.get("error"), _managed(card)
        if last == key:
            return
        if last and last[2] != query.get():
            page = 0
        last = key
        matches = _visible_rows(rows, installed, tool, query.get())
        page = min(max(page, 0), max(0, (len(matches) - 1) // capacity))
        start = page * capacity
        for child in listing.winfo_children():
            child.destroy()
        if _managed(card) and not installed:
            cw.button(cw.frame(listing), "Hugging Face key…", token, tone="flat")
        for row in matches[start:start + capacity]:
            model_row(row)
        hint = "Global shows or hides a model across supported tools." if installed else "Choose a model to download."
        if not matches:
            hint = "No matching models." if query.get() else "No models available for this filter."
            if not rows:
                if card.ws.mode == "select":
                    hint = "Switch to Generate, Edit or Remove to manage its models."
                else:
                    hint = "The engine is unavailable." if facts.get("error") else "No inventory for this tool."
            elif not installed and tool == "All tools":
                hint = "No additional models available on this computer."
        status.configure(text=hint, fg=cw.DIM)
        back.configure(state="normal" if start else "disabled")
        more.configure(state="normal" if len(matches) > start + capacity else "disabled")
        counter.configure(text=f"{start + 1}–{min(start + capacity, len(matches))} / {len(matches)}" if matches else "0")

    strip = cw.frame(body, pady=(0, 9))
    tabs = {True: cw.button(strip, "Installed", lambda: change(True, tool), fill="x", expand=True),
            False: cw.button(strip, "Available", lambda: change(False, tool), fill="x", expand=True)}
    search = cw.frame(body, pady=(0, 8))
    cw.label(search, "Find", color=cw.DIM)
    cw.entry(search, query, expand=True, fill="x")
    picker = _pick(search, tool, [(k, k) for k in FILTERS], lambda key: change(installed, key), side="right")
    status = _hint(body, "")
    cw.line(body)
    listing = cw.frame(body)
    nav = cw.frame(body, pady=(8, 0))
    cw.button(nav, "Refresh", bar.refresher.wake.set, tone="flat")
    back = cw.button(nav, "‹", lambda: move(-1), tone="flat")
    counter = cw.label(nav, "", small=True, color=cw.DIM)
    more = cw.button(nav, "›", lambda: move(1), tone="flat")
    cw.button(nav, "Done", card.close, tone="go", icon="check", side="right", fill="x", expand=True)
    change(True, tool)
    return refresh
