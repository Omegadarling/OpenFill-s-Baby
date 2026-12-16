# OpenFill for PhotoCraft
# SPDX-License-Identifier: Apache-2.0
"""Shared fields and actions for the movable PhotoCraft toolbars."""

import sys
import tkinter as tk
from tkinter import ttk

from . import ui
from .canvas_strip import BG, DARK, DIM, DISABLED, FACE, HOVER, LINE, MINT, TEXT

FIELD = "#0e171c"
ACTIVE = "#244a44"
PERSISTENT_PANELS = ("engine", "models", "layout", "cloud")


def frame(parent, **pack):
    row = tk.Frame(parent, bg=BG, bd=0)
    row.pack(**{"fill": "x", **pack})
    return row


def _place(widget, pack):
    widget.pack(**{"side": "left", "padx": 3, **pack})
    return widget


def label(parent, text, *, color=TEXT, bold=False, small=False, **pack):
    f = ui.fonts(parent)
    font = (f.small_bold if bold else f.small) if small else (f.bold if bold else f.body)
    return _place(tk.Label(parent, text=text, fg=color, bg=parent["bg"], bd=0, font=font,
                           padx=0, pady=0, anchor="w"), pack)


class _AquaButton(tk.Button):
    """Keep the Canvas button interface and use a themed, colorable face on Aqua.

    A classic Aqua button ignores background but honors foreground. A dark window
    alone still gives a white bezel. Use a local ttk style without changing the
    user's or the rest of the interpreter's theme.
    """

    def __init__(self, parent, *, text, command, bg, fg, font, enabled):
        self.face = {"bg": bg, "fg": fg, "font": font, "padx": 11 if text else 7, "pady": 6, "anchor": "center"}
        self.styles = ttk.Style(parent._root())
        tk.Widget.__init__(self, parent, "ttk::button", {
            "text": text, "command": command, "cursor": "hand2", "takefocus": True,
            "state": "normal" if enabled else "disabled", "style": self._style(),
        })

    def _style(self):
        style = self.styles
        bg, fg, font = self.face["bg"], self.face["fg"], self.face["font"]
        x, y = self.face["padx"], self.face["pady"]
        key = (bg, fg, str(font), x, y, self.face["anchor"])
        cache = getattr(style.master, "_openfill_styles", None)
        if cache is None:
            cache = style.master._openfill_styles = {}
        if key in cache:
            return cache[key][0]
        # The Aqua border element can leave the face unpainted even when the
        # correct colors are in the style. Stretch a tiny solid tile instead.
        name = f"{len(cache)}.OpenFill.TButton"
        element = f"OpenFill.face{len(cache)}"
        hover = "#b2f8e9" if bg == MINT else HOVER

        def tile(color, ring=None):
            face = tk.PhotoImage(master=style.master, width=7, height=7)
            face.put(ring or color, to=(0, 0, 7, 7))
            if ring:
                face.put(color, to=(1, 1, 6, 6))
            return face

        tiles = (tile(bg), tile(FIELD), tile(bg, TEXT if bg == MINT else MINT), tile(hover))
        style.element_create(element, "image", tiles[0], ("disabled", tiles[1]), ("focus", tiles[2]),
                             ("active", tiles[3]), border=1, sticky="nsew")
        style.layout(name, [(element, {"sticky": "nsew", "children": [
            ("Button.padding", {"sticky": "nsew", "children": [("Button.label", {"sticky": "nsew"})]}),
        ]})])
        style.configure(name, background=bg, foreground=fg, font=font, padding=(x, y), anchor=self.face["anchor"],
                        width=0, relief="flat")
        style.map(name, foreground=[("disabled", DISABLED), ("pressed", fg), ("active", fg)])
        cache[key] = name, tiles  # Tk images must stay alive with their style.
        return name

    def configure(self, cnf=None, **options):
        if isinstance(cnf, dict):
            options = {**cnf, **options}
            cnf = None
        if not options:
            return super().configure(cnf)
        options.pop("relief", None)  # Card drag cleanup restores the classic flat relief.
        if "justify" in options and "justify" not in self.keys():
            # Tk 8.6 lacks ttk::button -justify. The style still sets the anchor.
            options.pop("justify")
        changes = {k: options.pop(k) for k in self.face if k in options}
        if changes:
            self.face.update(changes)
            options["style"] = self._style()
        if options:
            return super().configure(cnf, **options)
        return None

    config = configure

    def cget(self, key):
        if key in self.face:
            return self.face[key]
        value = super().cget(key)
        return str(value) if key == "state" else value

    __getitem__ = cget


def button(parent, text, command, *, tone="", icon="", enabled=True, **pack):
    f = ui.fonts(parent)
    bg, fg = {"": (FACE, TEXT), "flat": (parent["bg"], DIM), "go": (MINT, DARK),
              "active": (ACTIVE, MINT)}[tone]
    font = f.bold if tone in ("active", "go") else f.body
    if sys.platform == "darwin":
        b = _AquaButton(parent, text=text, command=command, bg=bg, fg=fg, font=font, enabled=enabled)
    else:
        b = tk.Button(parent, text=text, command=command, bg=bg, fg=fg, relief="flat",
                      activebackground="#b2f8e9" if tone == "go" else HOVER,
                      activeforeground=fg, disabledforeground=DISABLED, highlightthickness=1,
                      highlightbackground=parent["bg"], highlightcolor=MINT, bd=0,
                      padx=11 if text else 7, pady=6, cursor="hand2", takefocus=1, font=font,
                      state="normal" if enabled else "disabled")
    if icon:
        b.symbol = ui.icon(icon, fg, 16, bg)
        b.configure(image=b.symbol, compound="left", text=("  " + text) if text else "")
        if not text:
            if isinstance(b, _AquaButton):
                b.configure(padx=7, pady=7)
            else:
                b.configure(width=31, height=31)
    return _place(b, pack)


def symbol_button(parent, text, command, **options):
    """A one-character button with a pixel-sized target and normal Tk key handling."""
    b = button(parent, text, command, **options)
    # Tk sizes text-only buttons in characters and adds substantial padding on Aqua.
    # A transparent image under the glyph switches width and height to pixels.
    if isinstance(b, _AquaButton):
        b.symbol = tk.PhotoImage(master=b, width=24, height=26)
        b.configure(image=b.symbol, compound="center", padx=0, pady=0)
    else:
        b.symbol = tk.PhotoImage(master=b, width=1, height=1)
        b.configure(image=b.symbol, compound="center", width=24, height=26, padx=0, pady=0)
    return b


def popup(button, menu):
    """Keep native menu commands alive through Windows' deferred dispatch."""
    def dispose(_event=None):
        # A choice can replace the entire card. Let the root own the cleanup.
        menu._root().after_idle(lambda: menu.winfo_exists() and menu.destroy())

    try:
        menu.tk_popup(button.winfo_rootx(), button.winfo_rooty() + button.winfo_height())
    finally:
        if menu.winfo_exists():
            menu.grab_release()
            if menu.winfo_ismapped():
                menu.bind("<Unmap>", dispose)
            else:
                dispose()


def entry(parent, variable, *, width=16, **pack):
    e = tk.Entry(parent, textvariable=variable, width=width, fg=TEXT, bg=FIELD,
                 insertbackground=MINT, selectbackground=ACTIVE, selectforeground=TEXT,
                 highlightthickness=1, highlightbackground=LINE, highlightcolor=MINT,
                 relief="flat", bd=5, font=ui.fonts(parent).body)
    return _place(e, pack)


def prompt_tip(field, hint=""):
    """Show the full draft when clipped. The shared tooltip wraps and positions it."""
    def current(_event):
        text = field.get()
        if text and ("\n" in text or field.xview() != (0.0, 1.0)):
            return text
        return hint

    ui.tip(field, current)


def check(parent, text, variable, command=None, **pack):
    b = tk.Checkbutton(parent, text=text, variable=variable, command=command, font=ui.fonts(parent).body,
                       fg=TEXT, bg=parent["bg"], activebackground=parent["bg"], activeforeground=MINT,
                       selectcolor=FIELD, cursor="hand2", highlightthickness=0, bd=0, pady=4)
    if sys.platform == "darwin":
        b.configure(takefocus=1, highlightthickness=1, highlightbackground=parent["bg"], highlightcolor=MINT)
    return _place(b, pack)


def line(parent):
    rule = tk.Frame(parent, height=1, bg=LINE)
    rule.pack(fill="x", padx=12, pady=4)
    return rule


def header(card, title):
    head = frame(card.body, padx=9, pady=(6, 0))
    label(head, "⠿", color=DIM)
    label(head, title, bold=True)
    button(head, "", card.close, icon="close", tone="flat", side="right")
    name = getattr(card, "name", "").removeprefix("panel:")
    if hasattr(card, "pin_toggle") and (name in PERSISTENT_PANELS or name in ("method", "view")):
        pin = button(head, "◆" if card.pinned else "◇", card.pin_toggle, tone="flat", side="right")
        card.pin_button = pin
        ui.tip(pin, "Keep this panel open when switching tools" if name in PERSISTENT_PANELS
               else "Keep this menu open after choosing an option")
    line(card.body)
    return head
