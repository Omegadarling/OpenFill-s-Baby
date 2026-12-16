# OpenFill for PhotoCraft
# SPDX-License-Identifier: Apache-2.0
"""Native Mac menu for raising one of the independent Canvas windows."""

import tkinter as tk

from .tips import TOGGLE_KEYS

TOOLS = {"generate": "Generate", "select": "Select", "fill": "Edit", "remove": "Remove", "expand": "Expand"}
PANELS = {"engine": "Computer", "models": "Models", "settings": "Settings"}


def activate(bar, key):
    """Use the same guards as the strip. Navigating to Remove must never run it."""
    ws = bar.canvas_bars
    if bar.root.tk.call("grab", "current") or ws.syncing:
        return
    if key == "toggle":
        bar.toggle_gui()
        return
    if bar.gui_hidden or not ws.active:
        bar.show()
    if not ws.active:
        return
    if key in TOOLS:
        if ws.mode != key:
            ws.navigate(key)
        if ws.mode != key:
            return
        target = ws.main or ws.strips.get(key)
    elif key in PANELS or key == "server":
        panel = "engine" if key == "server" else key
        ws.panel(panel)
        target = ws.side if ws.side_key == panel else None
    else:
        target = ws.strips.get("operations")
    if target and target.window.winfo_viewable():
        target.window.lift()
        if target in (ws.main, ws.side):
            target.window.focus_set()
    if key == "server" and target:
        target.open_server_form()


def install(bar):
    """Tk's Window menu omits borderless strips. Offer a stable path to every tool."""
    root = bar.root
    menu = tk.Menu(root, tearoff=False)
    edit = tk.Menu(menu, name="edit", tearoff=False)
    for name in ("Cut", "Copy", "Paste", "Select All"):
        def apply(action=name):
            focus = root.focus_get()
            if focus:
                focus.event_generate("<<" + action.replace(" ", "") + ">>")

        edit.add_command(label=name, command=apply)
    menu.add_cascade(label="Edit", menu=edit)
    tools = tk.Menu(menu, tearoff=False)
    menu.add_cascade(label="OpenFill", menu=tools)

    def action(title, key):
        tools.add_command(label=title, command=lambda: root.after_idle(activate, bar, key))

    action("Show or Hide Controls  ·  " + TOGGLE_KEYS, "toggle")
    action("Bring Toolbar Forward", "operations")
    for section in (TOOLS, PANELS):
        tools.add_separator()
        for key, label in section.items():
            action(label, key)
            if key == "engine":
                action("Add Server…", "server")
    windows = tk.Menu(menu, name="window", tearoff=False)
    menu.add_cascade(label="Window", menu=windows)
    root.configure(menu=menu)
    for child in root.winfo_children():
        if isinstance(child, tk.Toplevel):
            child.configure(menu=menu)
    return menu
