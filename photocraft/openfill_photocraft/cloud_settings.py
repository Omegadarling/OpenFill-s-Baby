# SPDX-License-Identifier: Apache-2.0
"""Per-profile consent. Credentials never go in status, logs, exports or the engine routing file."""

from __future__ import annotations

import base64
import ctypes
import json
import os
import threading
from pathlib import Path

from .engine_routes import write_json

PROVIDERS = {
    "fal": ("fal.ai", "FAL_KEY"),
    "openrouter": ("OpenRouter", "OPENROUTER_API_KEY"),
    "openai": ("OpenAI", "OPENAI_API_KEY"),
    "anthropic": ("Anthropic", "ANTHROPIC_API_KEY"),
    "magnific": ("Magnific", "MAGNIFIC_API_KEY"),
}


class _Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("address", ctypes.c_void_p)]


def _protect(data: bytes, *, decrypt=False) -> bytes:
    """Use the signed-in Windows user's DPAPI key, without prompts or machine-wide access."""
    if os.name != "nt":
        raise ValueError("Use an environment variable for this key.")
    source = ctypes.create_string_buffer(data)
    raw = _Blob(len(data), ctypes.addressof(source))
    result = _Blob()
    library = ctypes.windll.crypt32
    operation = library.CryptUnprotectData if decrypt else library.CryptProtectData
    if not operation(ctypes.byref(raw), None, None, None, None, 1, ctypes.byref(result)):
        raise ValueError("Could not access this Windows user's protected key.")
    try:
        return ctypes.string_at(result.address, result.size)
    finally:
        ctypes.memset(result.address, 0, result.size)
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(result.address))


def _valid(key):
    return isinstance(key, str) and 0 < len(key) <= 4096 and all(33 <= ord(c) <= 126 for c in key)


def _check_fields(data, valid):
    if not isinstance(data, dict) or set(data) - set(valid):
        raise ValueError("Unknown cloud option.")
    for key in ("enabled", "allow_images", "clear"):
        if key in data and not isinstance(data[key], bool):
            raise ValueError("A cloud switch must be on or off.")


def _read(path):
    try:
        data = json.loads(path.read_text("utf-8"))
        _check_fields(data, {"enabled", "allow_images", "providers"})
        items = data.get("providers", {})
        _check_fields(items, PROVIDERS)
        for row in items.values():
            _check_fields(row, {"enabled", "protected"})
            if "protected" in row and not isinstance(row["protected"], str):
                return {}
        return data
    except (OSError, ValueError, RecursionError):
        return {}


def _key(provider, row):
    if row.get("protected"):
        try:
            key = _protect(base64.b64decode(row["protected"], validate=True), decrypt=True).decode("ascii")
        except (ValueError, OSError):
            return "", "saved"
        return (key if _valid(key) else ""), "saved"
    value = os.environ.get(PROVIDERS[provider][1], "").strip()
    return (value, "environment") if _valid(value) else ("", "")


class CloudSettings:
    def __init__(self, profile):
        self.path = Path(profile) / "cloud-services.json"
        self.lock = threading.RLock()
        self._data = _read(self.path)
        self.revision = 0

    def status(self):
        with self.lock:
            rows = {}
            for provider, (name, env) in PROVIDERS.items():
                row = self._data.get("providers", {}).get(provider, {})
                key, source = _key(provider, row)
                rows[provider] = dict(
                    name=name, env=env, configured=bool(key), source=source, enabled=row.get("enabled", False)
                )
            return dict(
                enabled=self._data.get("enabled", False),
                allow_images=self._data.get("allow_images", False),
                can_save=os.name == "nt",
                providers=rows,
            )

    def configure(self, patch):
        _check_fields(patch, {"enabled", "allow_images", "providers"})
        changes = patch.get("providers", {})
        _check_fields(changes, PROVIDERS)
        with self.lock:
            data = {**self._data, **patch}
            rows = dict(self._data.get("providers", {}))
            for provider, change in changes.items():
                _check_fields(change, {"enabled", "key", "clear"})
                row = dict(rows.get(provider, {}))
                if "enabled" in change:
                    row["enabled"] = change["enabled"]
                key = change.get("key", "")
                if not isinstance(key, str):
                    raise ValueError("Enter a valid API key.")
                key = key.strip()
                if key:
                    if change.get("clear") or not _valid(key):
                        raise ValueError("Enter a valid API key or forget the saved key.")
                    row["protected"] = base64.b64encode(_protect(key.encode("ascii"))).decode("ascii")
                elif change.get("clear"):
                    row.pop("protected", None)
                rows[provider] = row
            data["providers"] = rows
            write_json(self.path, data)
            self._data = data
            self.revision += 1
            return self.status()

    def snapshot(self, images=False):
        """Never fetch credentials when the master switch or required image permission is off."""
        with self.lock:
            if not self._data.get("enabled") or (images and not self._data.get("allow_images")):
                return self.revision, {}
            keys = {}
            for pid, row in self._data.get("providers", {}).items():
                if row.get("enabled"):
                    key, _ = _key(pid, row)
                    if key:
                        keys[pid] = key
            return self.revision, keys
