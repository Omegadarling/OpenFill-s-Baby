# OpenFill for PhotoCraft
# SPDX-License-Identifier: Apache-2.0
"""Prompt toolbars, settings and floating Canvas menus."""

import tkinter as tk
from tkinter import filedialog

from . import canvas_widgets as cw
from . import generate_size, ui
from .edit_plan import AUTO_EDIT
from .removal_advice import AUTO
from .selection import MAX_GROW_PIXELS


def _choice(parent, getter, items, apply):
    def popup():
        menu = tk.Menu(parent, tearoff=False, background=cw.BG, foreground=cw.TEXT,
                       activebackground=cw.ACTIVE, activeforeground=cw.MINT, font=ui.fonts(parent).body)
        for caption, value in items():
            menu.add_command(label=caption, command=lambda v=value: apply(v))
        cw.popup(b, menu)

    b = cw.button(parent, getter() + "   ▾", popup)
    return b


def _text(widget, value):
    if widget.cget("text") != value:
        widget.configure(text=value)


def _wrap_label(text, font, width):
    """Pixel-wrap even on Aqua, where ttk buttons have no wraplength option."""
    lines = []
    for paragraph in text.split("\n"):
        rest = " ".join(paragraph.split())
        while rest and font.measure(rest[:width]) > width:
            # Find the longest prefix that fits, then prefer a word boundary.
            lo, hi = 1, min(width, len(rest))
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if font.measure(rest[:mid]) <= width:
                    lo = mid
                else:
                    hi = mid - 1
            split = rest.rfind(" ", 0, lo + 1)
            cut = split if split > 0 else lo
            lines.append(rest[:cut])
            rest = rest[cut:].lstrip()
        lines.append(rest)
    return "\n".join(lines)


def _method_text(bar, width):
    label = bar.model_choice.get() or "Choose model"
    return _wrap_label(label, bar.fonts.body, width) + "   ▾"


def _variation_buttons(row, bar, compact):
    """Keep the whole choice on the card, including on Aqua with native menus."""
    cw.label(row, "Count" if compact else "Variations", small=True, color=cw.DIM, padx=(6, 3))
    buttons = {}

    def refresh():
        single = bar.single_result_edit(bar.tab.get())
        selected = 1 if single else bar.variations.get()
        for n, b in buttons.items():
            bg, fg = (cw.MINT, cw.DARK) if n == selected else (cw.FACE, cw.TEXT)
            if (str(b["state"]) == "disabled") != single:
                b.configure(state="disabled" if single else "normal")
            if b.cget("bg") != bg:
                b.configure(bg=bg, fg=fg)

    def hint(n):
        if bar.single_result_edit(bar.tab.get()):
            return "This method makes one result. Your count is saved for other methods."
        if bar.tab.get() == "fill" and bar._model() == AUTO_EDIT:
            return f"Request {n}. Automatic may include extra results to compare methods."
        return "Make one picture" if n == 1 else f"Make {n} variations as separate layers"

    def choose(n):
        if bar.single_result_edit(bar.tab.get()):
            return "break"
        bar.pick_variations(n)
        refresh()
        return "break"

    def move(n):
        buttons[n].focus_set()
        return choose(n)

    for n in range(1, 6):
        b = buttons[n] = cw.symbol_button(row, str(n), lambda i=n: choose(i), padx=1)
        # A little mouse drift within a number must not move or pin the panel.
        b.no_drag = True
        b.bind("<Return>", lambda _, i=n: choose(i))
        b.bind("<Left>", lambda _, i=n: move(max(1, i - 1)))
        b.bind("<Right>", lambda _, i=n: move(min(5, i + 1)))
        ui.tip(b, lambda _event, i=n: hint(i))
    refresh()
    return refresh


def prompt(card):
    bar, ws = card.bar, card.ws
    generate = ws.mode == "generate"
    compact = ws.width < 800
    var = ws.drafts[ws.mode]
    gap = 4 if compact else 8
    pad = cw.frame(card.body, padx=8 if compact else 10, pady=5 if compact else 10)
    head = cw.frame(pad, pady=(0, 4 if compact else 6))
    cw.label(head, "⠿", color=cw.DIM)
    title = cw.label(head, "Generate" if generate else "Edit selection", bold=True)
    recent = None
    if generate:
        from . import canvas_recents
        recent = canvas_recents.populate(card, cw.frame(pad) if compact else head, var)
    cw.button(head, "History", lambda: ws.panel("history"), tone="flat", side="right")
    if not generate:
        cw.button(head, "Expand canvas", lambda: ws.navigate("expand"), tone="flat", side="right")
    # Leave room for the field border, card padding and workspace margins at 800 px.
    field = cw.entry(cw.frame(pad), var, width=38 if compact else 80, fill="x", expand=True, ipady=3)
    field.bind("<Return>", lambda _: ws.submit())
    cw.prompt_tip(field, "Describe a new image" if generate else "Describe the change you want in the selection")
    if generate:
        sizing = cw.frame(pad, pady=(gap, 0))
        ratio = _choice(sizing, bar.size_name.get, lambda: [(r, r) for r in generate_size.RATIOS], bar.pick_size)
        ui.tip(ratio, "Aspect ratio for a new image")
        mp = cw.entry(sizing, bar.megapixels, width=5)
        mp.bind("<Return>", lambda _: field.focus_set())
        ui.tip(mp, "Target megapixels. The preview shows what the model can draw.")
        unit = cw.label(sizing, "MP", color=cw.DIM)
        dimensions = cw.label(sizing, "", color=cw.MINT, small=True, padx=(7 if compact else 14, 3))
    row = cw.frame(pad, pady=(gap, 0))
    model = cw.button(row, "Choose model", lambda: ws.panel("method"), fill="y")
    model.configure(justify="left", pady=2 if compact else 6)
    ui.tip(model, lambda _: bar.model_choice.get() or "Choose model")
    model_key = None
    if generate:

        def pick(choice):
            ws.target = choice
            ws.sync()

        destination = _choice(row, lambda: "New image",
                              lambda: [("New image", "image"), ("New layer", "auto")], pick)
        refs = cw.button(head, "Reference", lambda: ws.panel("references"), side="right")
    else:
        refs = cw.button(row, "Reference", lambda: ws.panel("references"))
    ui.tip(refs, "Use a reference image with a supported model. Generate and Edit keep separate lists.")
    if compact:
        row = cw.frame(pad, pady=(5, 0))
    refresh_count = _variation_buttons(row, bar, compact)
    settings_button = cw.button(row, "", lambda: ws.panel("advanced"), icon="canvas-sliders")
    ui.tip(settings_button, "Advanced settings")
    run = cw.button(row, "Generate" if generate else "Run edit", ws.submit,
                    icon="canvas-create" if generate else "canvas-wand", tone="go", side="right",
                    fill="x", expand=True)
    status_row = cw.frame(pad)
    status = cw.label(status_row, "", color=cw.DIM, small=True, pady=(5, 0))

    def refresh():
        nonlocal model_key
        pc = bar.watcher.snapshot()
        doc = pc.get("document")
        # Compact cards put the variation controls on their own row.
        width = min(318, ws.width - (208 if compact else 584))
        key = bar.model_choice.get(), width
        if key != model_key:
            _text(model, _method_text(bar, width))
            model_key = key
        refresh_count()
        issue = ""
        if generate:
            layer = bool(doc and ws.target != "image")
            _text(title, ("Selection layer" if pc.get("selection") else "New layer") if layer else "New image")
            _text(destination, ("New layer" if layer else "New image") + "   ▾")
            destination.configure(state="normal" if doc else "disabled")
            _text(ratio, bar.size_name.get() + "   ▾")
            if layer:
                for widget in (ratio, mp, unit):
                    widget.pack_forget()
                w, h = pc["selection"][2:4] if pc.get("selection") else (doc["width"], doc["height"])
                _text(dimensions, f"{w} × {h} px  ·  Matches " + ("selection" if pc.get("selection") else "canvas"))
            else:
                if not ratio.winfo_manager():
                    for widget in (ratio, mp, unit):
                        widget.pack(side="left", padx=3, before=dimensions)
                try:
                    plan = bar.creation_size(var.get().strip())
                    _text(dimensions, generate_size.caption(plan, compact=compact))
                except ValueError as err:
                    _text(dimensions, "")
                    issue = str(err)
        images = len(bar.references.current_rows())
        limit, _ = bar._reference_options(bar.refresher.get())
        _text(refs, f"Reference · {images}" if images else "Reference")
        if not generate and not pc.get("selection"):
            issue = "Select an area in PhotoCraft first. Select All edits the whole image."
        elif images and not limit:
            issue = ("Choose a model that takes references or clear the list to generate." if generate
                     else "This model skips your references. Choose a reference-capable model to use them.")
        elif images > limit:
            noun = "reference" if limit == 1 else "references"
            issue = f"This model takes {limit} {noun}. Remove extras or change models."
        elif bar.references.adding:
            issue = "Loading reference images…"
        if not bar._model_ids:
            issue = ("No models shown. Check visibility in Manage models."
                     if bar.model_box.get() == "No models shown"
                     else "Waiting for models. Check the engine or choose another computer.")
        _text(status, ui.ellipsize(issue, bar.fonts.small, max(280, min(670, ws.width - 74))))
        # Empty packed frames otherwise retain the height of the last message.
        if issue and not status_row.winfo_manager():
            status_row.pack(fill="x")
        elif not issue and status_row.winfo_manager():
            status_row.pack_forget()
        run.configure(state="disabled" if (generate and issue) or bar.go.disabled or bar.service.busy() or (
            not generate and not pc.get("selection")) else "normal")
        if callable(recent):
            recent()

    card.field = field
    card.numeric_fields = [mp] if generate else []
    return refresh


def method(card):
    bar, ws = card.bar, card.ws
    remove = ws.mode == "remove"
    cw.header(card, "Removal method" if remove else "Model")
    rows = cw.frame(card.body, padx=9, pady=6)
    last = None

    def refresh():
        nonlocal last
        auto = remove and bar.remove_scene == AUTO
        current = AUTO if auto else bar.model_choice.get()
        values = list(bar._model_ids)
        if remove and AUTO not in values:
            values.insert(0, AUTO)
        key = tuple(values), current
        if key == last:
            return
        last = key
        for child in rows.winfo_children():
            child.destroy()
        for value in values:
            def pick(label=value):
                if remove:
                    ws._method(label)
                elif label in bar._model_ids:
                    bar._model_picked(label)
                if not card.pinned:
                    card.close()
                ws.sync()

            tip = "Choose from available methods" if value == AUTO else bar._model_tip(value)
            selected = value == current
            font = bar.fonts.bold if selected else bar.fonts.body
            name = _wrap_label(("✓ " if selected else "") + value, font, 308)
            b = cw.button(rows, name, pick, tone="active" if value == current else "flat",
                          side="top", fill="x", pady=(2, 0))
            b.configure(anchor="w", justify="left")
            if tip:
                b.configure(text=name + "\n" + ui.ellipsize(tip.splitlines()[0], font, 308))
                ui.tip(b, tip)

    cw.button(card.body, "Manage models", lambda: ws.panel("models"), tone="flat", side="bottom", pady=7)
    refresh()
    return refresh


def pixels(card):
    ws = card.ws
    cw.header(card, "Grow amount")
    body = cw.frame(card.body, padx=10, pady=10)
    row = cw.frame(body)
    cw.label(row, "Document pixels")
    var = tk.StringVar(card.body, str(ws.pixels))
    cw.label(row, "px", color=cw.DIM, side="right")
    field = cw.entry(row, var, width=6, side="right")
    row = cw.frame(body, pady=8)
    for n in (1, 2, 4, 6, 8, 12):
        cw.button(row, str(n), lambda v=n: var.set(str(v)), tone="active" if n == ws.pixels else "", padx=2)
    info = cw.label(cw.frame(body), f"Choose 1–{MAX_GROW_PIXELS} px, then click Grow.", color=cw.DIM, small=True)

    def save():
        try:
            value = int(var.get())
            if not 1 <= value <= MAX_GROW_PIXELS:
                raise ValueError
        except ValueError:
            info.configure(text=f"Use a whole number from 1 to {MAX_GROW_PIXELS}.", fg="#ffbd73")
            return
        ws._amount(value)
        card.close()

    field.bind("<Return>", lambda _: save())
    row = cw.frame(body, pady=(10, 0))
    cw.button(row, "Cancel", card.close, fill="x", expand=True)
    cw.button(row, "Set amount", save, tone="go", fill="x", expand=True)


def view(card):
    cw.header(card, "Canvas view")
    ws, key = card.ws, card.ws.document_key

    def choose(value):
        if not card.pinned:
            card.close()
        ws._editor(value, key)

    for label, value in (("Fit on screen", "fit"), ("Actual pixels       100%", "actual"),
                         ("Zoom in                 +", "zoom_in"), ("Zoom out               −", "zoom_out")):
        cw.button(card.body, label, lambda v=value: choose(v), tone="flat", side="top",
                  fill="x", padx=9, pady=2).configure(anchor="w", width=23)


def history(card):
    cw.header(card, "Prompt history")
    body = cw.frame(card.body, padx=9, pady=8)
    past = card.bar.prefs.get("prompts", [])
    if not past:
        cw.label(body, "Prompts will appear here after your first run.", color=cw.DIM, pady=10)
        return None
    entries = []
    for text in past:
        def recall(value=text):
            card.ws.drafts[card.ws.mode].set(value)
            card.close()

        b = cw.button(body, " ", recall, tone="flat", side="top", fill="x")
        b.configure(anchor="w", justify="left")
        ui.tip(b, text)
        entries.append((b, text))

    last_width = None

    def refresh():
        nonlocal last_width
        # Allow for the frame, padding and a vertical scrollbar on a full history.
        width = min(520, card.ws.width - 90)
        if width != last_width:
            for button, value in entries:
                _text(button, _wrap_label(value, card.bar.fonts.body, width))
            last_width = width

    refresh()
    return refresh


def references(card):
    bar = card.bar
    generate = card.ws.mode == "generate"
    header = cw.header(card, ("Generate" if generate else "Edit") + " references")
    cw.button(header, "Model", lambda: card.ws.panel("method"), tone="flat", side="right")
    area = cw.frame(card.body, padx=11, pady=9)
    description = cw.label(cw.frame(area), "", color=cw.DIM, small=True)
    description.configure(wraplength=340, justify="left")
    rows = cw.frame(area, pady=6)
    controls = cw.frame(area)

    def add():
        paths = filedialog.askopenfilenames(parent=card.window, title="Add reference images",
                                           filetypes=(("Images", "*.jpg *.png *.jpeg *.webp"), ("All files", "*.*")))
        if paths:
            bar.references._add_files(paths)

    add_btn = cw.button(controls, "+ Add image", add)
    clear_btn = cw.button(controls, "Clear list", bar.references._clear, tone="flat")
    cw.button(controls, "Done", card.close, tone="go", side="right")
    last = None

    def refresh():
        nonlocal last
        values = bar.references.current_rows()
        limit, syntax = bar._reference_options(bar.refresher.get())
        text = bar.references.help.cget("text")
        if bar.references.note.winfo_manager():
            text = bar.references.note["text"]
        _text(description, text)
        busy = bar.references.adding or bar.service.busy()
        add_btn.configure(state="disabled" if busy or len(values) >= limit else "normal")
        clear_btn.configure(state="disabled" if busy or not values else "normal")
        key = tuple(v["id"] for v in values), syntax, busy
        if key == last:
            return
        last = key
        for child in rows.winfo_children():
            child.destroy()
        for index, image in enumerate(values):
            row = cw.frame(rows, pady=2)
            label = bar.references.token(index) + "  " + image["name"]
            ui.tip(cw.label(row, ui.ellipsize(label, bar.fonts.body, 204)), label)
            remove = cw.symbol_button(row, "×", lambda k=image["id"]: bar.references._remove(k),
                                      side="right", enabled=not busy)
            ui.tip(remove, "Remove this reference")
            for delta, label in ((1, "↓"), (-1, "↑")):
                move = cw.symbol_button(row, label, lambda i=index, d=delta: bar.references._move(i, d),
                                        side="right", enabled=not busy and 0 <= index + delta < len(values))
                ui.tip(move, "Move reference up" if delta < 0 else "Move reference down")

    return refresh


def advanced(card):
    bar, ws = card.bar, card.ws
    mode = ws.mode
    cw.header(card, {"generate": "Generate", "fill": "Edit", "expand": "Expand"}[mode] + " settings")
    area = cw.frame(card.body, padx=11, pady=10)
    values = ws.settings[mode]
    seed = tk.StringVar(area, str(values.get("seed", "Random")))
    avoid = tk.StringVar(area, values.get("negative", ""))
    strength = tk.DoubleVar(area, values.get("strength", 0.7))
    manual = tk.BooleanVar(area, "strength" in values)
    line = cw.frame(area, pady=(0, 7))
    cw.label(line, "Model")
    if mode == "expand" and bar.service.app_for("fill").settings.remote_fibo:
        cw.label(line, "Automatic outpainting", color=cw.MINT, side="right")
    else:
        model = cw.button(line, _method_text(bar, 246), lambda: ws.panel("method"), side="right")
        model.configure(justify="left")
        ui.tip(model, lambda _: bar.model_choice.get() or "Choose model")
    if mode == "fill":
        line = cw.frame(area, pady=(0, 7))
        cw.check(line, "Change amount", manual)
        tk.Scale(line, from_=0.01, to=1.0, resolution=0.01, orient="horizontal", variable=strength,
                 command=lambda _: manual.set(True), length=165, highlightthickness=0, bd=0,
                 bg=cw.BG, fg=cw.TEXT, activebackground=cw.MINT, troughcolor=cw.FIELD).pack(side="right")
    row = cw.frame(area)
    cw.label(row, "Seed")
    cw.button(row, "Random", lambda: seed.set("Random"), side="right")
    cw.entry(row, seed, width=15, side="right")
    cw.label(cw.frame(area, pady=(10, 4)), "Avoid")
    cw.prompt_tip(cw.entry(cw.frame(area), avoid, width=39, fill="x", expand=True))
    if mode in ("fill", "generate"):
        cw.button(cw.frame(area, pady=(8, 0)), "Reference images   +", lambda: ws.panel("references"),
                  tone="flat")
    cw.line(area)

    def reset():
        seed.set("Random")
        avoid.set("")
        strength.set(0.7)
        manual.set(False)

    def apply_settings():
        try:
            raw = seed.get().strip()
            value = -1 if raw.lower() in ("", "random") else int(raw)
            if not -1 <= value <= 2**32 - 1:
                raise ValueError
        except ValueError:
            ws.notice("Use Random or a seed from 0 to 4294967295.")
            return False
        values.clear()
        if value >= 0:
            values["seed"] = value
        if mode == "fill" and manual.get():
            values["strength"] = strength.get()
        values["negative"] = avoid.get().strip()
        return True

    def done():
        if apply_settings():
            card.close()

    card.apply_settings = apply_settings

    row = cw.frame(area, pady=(6, 0))
    cw.button(row, "Reset", reset)
    cw.button(row, "Done", done, tone="go", fill="x", expand=True)


def settings(card):
    cw.header(card, "Settings")
    for text, target in (("Computer", "engine"), ("Cloud services", "cloud"), ("Manage models", "models"),
                         ("Generation", "generation"), ("Toolbar placement", "layout")):
        cw.button(card.body, text + "   ›", lambda k=target: card.ws.panel(k), tone="flat",
                  side="top", fill="x", padx=9, pady=2).configure(width=25, anchor="w")


def layout(card):
    ws, bar = card.ws, card.bar
    cw.header(card, "Toolbar placement")
    area = cw.frame(card.body, padx=10, pady=10)
    cw.label(cw.frame(area), "Dock the toolbar or drag any group freely.", color=cw.DIM, small=True)
    grid = cw.frame(area, pady=9)
    for j in range(3):
        row = cw.frame(grid)
        for i in range(3):
            def dock(x=i, y=j):
                ws.pins["operations"] = [x / 2, y / 2]
                ws._save()

            b = cw.button(row, ("↖↑↗", "←✥→", "↙↓↘")[j][i], dock, fill="x", expand=True, pady=2)
            b.configure(width=5)
    remember = tk.BooleanVar(area, ws.remember)
    compact = tk.BooleanVar(area, bar.prefs.get("canvasCompact", False))

    def change():
        bar.prefs["canvasRemember"] = ws.remember = remember.get()
        bar.prefs["canvasCompact"] = compact.get()
        ws._save()

    cw.check(cw.frame(area), "Compact toolbar", compact, change)
    cw.check(cw.frame(area), "Remember positions", remember, change)
    cw.button(cw.frame(area, pady=(7, 0)), "Restore default positions", lambda: ws.reset("", all_bars=True),
              tone="active", fill="x", expand=True)
