# SPDX-License-Identifier: Apache-2.0
"""Opt-in cloud switches for the native Engine panel. Only a modal key prompt handles secrets."""

from __future__ import annotations

import time
import tkinter as tk
from tkinter import messagebox, simpledialog

from . import ui

NOTICE = "Automatic may send prompts to enabled providers. API fees may apply."
HOW = (
    "Automatic considers cloud services for one result with default settings. "
    "Select, manual choices, custom seeds and references stay local. "
    "Anthropic helps choose a method using text only. OpenRouter can advise or render. "
    "Other providers render images."
)
IMAGES = "Allow sending the image and mask"
IMAGE_NOTE = "For eligible edits, removals and outpainting, the provider may see the entire picture."
ERROR = "Could not update cloud settings. Check the key and wait for any active job."


def _switch(parent, label, action, width=ui.CW):
    button = ui.Checkbox(parent, label, width=width)
    help_text = {
        "Cloud services": "Let Automatic consider configured online services. API fees may apply.",
        IMAGES: IMAGE_NOTE,
    }
    ui.tip(button, help_text.get(label, f"Include {label} when cloud services are on and a key is configured."))
    button.configure(takefocus=True)

    def change(_event):
        action(not button.get())
        return "break"

    button.bind("<Button-1>", change)
    button.bind("<space>", change)
    return button


def _button(parent, label, command):
    button = ui.Button(parent, label, command)
    ui.tip(
        button,
        {
            "Set up…": "Choose providers, manage keys and allow or block image uploads.",
            "Forget": "Remove the key saved in this profile. An environment key may still be available.",
            "Add key": "Save an API key protected by this Windows user account.",
            "Replace": "Update the protected key saved in this profile.",
        }[label],
    )
    button.configure(takefocus=True)
    button.bind("<Return>", lambda _event: command())
    button.bind("<space>", lambda _event: command())
    return button


def summary(data):
    count = sum(p["configured"] and p["enabled"] for p in data["providers"].values())
    if not data["enabled"]:
        return "Off. Automatic uses your existing engines."
    if not count:
        return "On. Set up a provider with an API key to use it."
    images = "Image uploads allowed." if data["allow_images"] else "Image uploads off."
    return f"{count} provider{'s' if count != 1 else ''} configured. {images}"


class CloudView(tk.Frame):
    def __init__(self, parent, service):
        super().__init__(parent, bg=ui.BG, bd=0, highlightthickness=0)
        self.service = service
        self.data = None
        self.next_check = 0.0
        row = ui.frame(self)
        row.pack(fill="x")
        self.enabled = _switch(row, "Cloud services", lambda v: self.save({"enabled": v}), width=202)
        self.enabled.pack(side="left")
        _button(row, "Set up…", self.toggle).pack(side="right")
        self.status = ui.small(self)
        self.status.pack(anchor="w", pady=(2, 0))
        ui.small(self, NOTICE).pack(anchor="w", pady=(4, 0))
        self.options = ui.frame(self)
        ui.small(self.options, HOW).pack(anchor="w")
        self.allow_images = _switch(self.options, IMAGES, lambda v: self.save({"allow_images": v}))
        self.allow_images.pack(anchor="w")
        ui.small(self.options, IMAGE_NOTE).pack(anchor="w")
        self.providers = ui.frame(self.options)
        self.providers.pack(fill="x", pady=(8, 0))
        self.storage = ui.small(self.options)
        self.storage.pack(anchor="w", pady=(8, 0))
        ui.divider(self).pack(fill="x", pady=(10, 0))
        self.refresh(force=True)

    def toggle(self):
        if self.options.winfo_manager():
            self.options.pack_forget()
            return
        self.refresh(force=True)
        if self.data is not None:
            self.options.pack(fill="x", pady=(8, 0), before=self.pack_slaves()[-1])

    def refresh(self, force=False):
        if not force and (not self.winfo_ismapped() or time.monotonic() < self.next_check):
            return
        self.next_check = time.monotonic() + 3
        try:
            data = self.service.cloud_status()
        except (AttributeError, OSError, RuntimeError, ValueError):
            data = None
        if not isinstance(data, dict):
            self.status.configure(text="Cloud settings unavailable.", fg=ui.BAD)
        elif data != self.data:
            self.show(data)

    def save(self, changes):
        try:
            data = self.service.configure_cloud(changes)
        except Exception:  # noqa: BLE001 - service errors may contain sensitive material
            self.refresh(force=True)
            self.status.configure(text=ERROR, fg=ui.BAD)
            return
        self.show(data)

    def show(self, data):
        self.data = data
        self.enabled.set(data["enabled"])
        self.status.configure(text=summary(data), fg=ui.OK if data["enabled"] else ui.DIM)
        self.allow_images.set(data["allow_images"])
        for child in self.providers.winfo_children():
            child.destroy()
        for provider, entry in data["providers"].items():
            self.provider_row(provider, entry, data["can_save"])
        storage = (
            "Saved keys are protected by Windows. Changes save immediately."
            if data["can_save"]
            else "Set API keys using the environment variables above and restart OpenFill."
        )
        self.storage.configure(text=storage + " Check each provider you want to use.")

    def provider_row(self, provider, entry, can_save):
        name, source = entry["name"], entry["source"]
        row = ui.frame(self.providers)
        row.pack(fill="x", pady=(4, 0))
        switch = _switch(row, name, lambda v: self.change(provider, enabled=v), width=145)
        switch.set(entry["enabled"])
        switch.pack(side="left")
        if can_save and source != "environment":
            if source == "saved":
                _button(row, "Forget", lambda: self.forget(provider, name)).pack(side="right", padx=(6, 0))
            action = "Replace" if source == "saved" else "Add key"
            _button(row, action, lambda: self.enter(provider, name)).pack(side="right")
        detail = {"environment": "Environment", "saved": "Saved key"}.get(source, "No key")
        if source == "saved" and not entry["configured"]:
            detail = "Key unavailable"
        ui.small(self.providers, f"{detail}  ·  {entry['env']}").pack(anchor="w", padx=(26, 0))

    def change(self, provider, **changes):
        self.save({"providers": {provider: changes}})

    def enter(self, provider, name):
        value = simpledialog.askstring(
            "Cloud services",
            f"Enter the {name} API key. Windows protects saved keys.",
            parent=self.winfo_toplevel(),
            show="*",
        )
        if value and value.strip():
            self.change(provider, key=value.strip())

    def forget(self, provider, name):
        if messagebox.askyesno(
            "Cloud services", f"Forget the saved {name} API key?", parent=self.winfo_toplevel(), default="no"
        ):
            self.change(provider, clear=True)
