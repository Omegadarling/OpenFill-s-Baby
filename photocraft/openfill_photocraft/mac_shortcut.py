# OpenFill for PhotoCraft
# SPDX-License-Identifier: Apache-2.0
"""Use a single Control+Option+O shortcut while PhotoCraft or its companion has focus.

Tk's key binding alone cannot see a shortcut in the editor. Register the specific
chord with macOS, without monitoring typing or needing Accessibility permission.
Only the running bar installs a handler. Tk's event loop dispatches the events.
"""

from __future__ import annotations

import ctypes as c
import os
import subprocess
import time

_U32, _PTR = c.c_uint32, c.c_void_p
_CALLBACK = c.CFUNCTYPE(c.c_int32, _PTR, _PTR, _PTR)
_KEYBOARD = int.from_bytes(b"keyb", "big")
_SIGNATURE = int.from_bytes(b"OpFl", "big")
_PRESS, _RELEASE = 5, 6
_UNHANDLED = -9874  # eventNotHandledErr
_O, _CONTROL_OPTION = 0x1F, (1 << 12) | (1 << 11)


class _Pair(c.Structure):
    """The two UInt32 fields of an EventTypeSpec or EventHotKeyID."""

    _fields_ = [("tag", _U32), ("number", _U32)]


def attached_editor_pid(port: int, command: list[str] | None) -> int | None:
    """Identify an authenticated, already running editor once. Never guess from its name."""
    if not command or not os.path.isabs(command[0]) or not 0 < port < 65536:
        return None
    try:
        result = subprocess.check_output(
            ["/usr/sbin/lsof", "-nP", "-t", "-a", f"-iTCP:{port}", "-sTCP:LISTEN"],
            stderr=subprocess.DEVNULL, timeout=1,
        )
        # Multiple listeners (including IPv6) or a disappearing process are ambiguous.
        pid, = set(map(int, result.split()))
        if not 0 < pid < 2**31:
            return None
        path = c.create_string_buffer(4096)  # PROC_PIDPATHINFO_MAXSIZE
        lookup = c.CDLL("/usr/lib/libproc.dylib").proc_pidpath
        lookup.argtypes, lookup.restype = [c.c_int, _PTR, _U32], c.c_int
        if lookup(pid, path, c.sizeof(path)) > 0 and os.path.samefile(command[0], os.fsdecode(path.value)):
            return pid
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
        pass  # Local Tk shortcuts remain available without an editor owner.
    return None


def _carbon():
    api = c.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")
    for name, result, args in (
        ("GetFrontProcess", c.c_int32, [_PTR]),
        ("GetProcessPID", c.c_int32, [_PTR, _PTR]),
        ("GetCurrentKeyModifiers", _U32, []),
        ("GetEventDispatcherTarget", _PTR, []),
        ("GetApplicationEventTarget", _PTR, []),
        ("InstallEventHandler", c.c_int32, [_PTR, _CALLBACK, _U32, _PTR, _PTR, _PTR]),
        ("RemoveEventHandler", c.c_int32, [_PTR]),
        ("RegisterEventHotKey", c.c_int32, [_U32, _U32, _Pair, _PTR, _U32, _PTR]),
        ("UnregisterEventHotKey", c.c_int32, [_PTR]),
        ("GetEventKind", _U32, [_PTR]),
        ("GetEventParameter", c.c_int32, [_PTR, _U32, _U32, _PTR, c.c_ulong, _PTR, _PTR]),
    ):
        if name == "GetEventDispatcherTarget" and not hasattr(api, name):
            continue
        fn = getattr(api, name)
        fn.restype, fn.argtypes = result, args
    return api


class AquaToggle:
    """Merge the companion's own Tk shortcut with the editor's Carbon shortcut."""

    def __init__(self, root):
        self.root = root
        self.held = self.pending = False
        self._release_id = None
        self._last_sources = 0
        self._last_press = 0.0
        # Aqua maps Option to Mod2 and may translate the O key to a slashed O.
        # Caps Lock changes the keysym even when Shift isn't down.
        for symbol in ("o", "O", "oslash", "Oslash"):
            root.bind_all(f"<Control-Option-{symbol}>", self._press, add="+")
            root.bind_all(f"<KeyRelease-{symbol}>", self._release, add="+")
        root.bind_all("<FocusOut>", self._release, add="+")

    def _press(self, event):
        # Tk also matches more heavily modified chords. Leave Shift and Command alone.
        if event.state & (0x01 | 0x08):
            return
        if self._release_id is not None:
            self.root.after_cancel(self._release_id)
            self._release_id = None
        if not self.held:
            self.pending = self.held = True
        return "break"

    def _release(self, _event):
        # Aqua sends a release immediately before every auto-repeated press.
        if self.held and self._release_id is None:
            self._release_id = self.root.after_idle(self._released)

    def _released(self):
        self._release_id = None
        self.held = False

    def poll(self, native):
        """Consume one chord, even when the two routes arrive on adjacent ticks."""
        carbon = bool(native and native.poll())
        local, self.pending = self.pending, False
        if not (local or carbon):
            return False
        if local != carbon and (self.held if carbon else native and native.held):
            return False  # The other route already reported this held key.
        sources = (1 if local else 0) | (2 if carbon else 0)
        now = time.monotonic()
        # A short tap can be released before either callback is drained. Only
        # coalesce opposite routes so two distinct taps on one route still work.
        if not (sources & self._last_sources) and now - self._last_press < 0.10:
            self._last_sources |= sources
            return False
        self._last_sources, self._last_press = sources, now
        return True


class MacShortcut:
    _RETRIES = (0.25, 1.0)

    def __init__(self, editor_pid):
        self.owners = {os.getpid()}
        if editor_pid:
            self.owners.add(editor_pid)
        self.api = _carbon()
        self.handler = _PTR()
        self.key = _PTR()
        self.held = self.pending = self.focused = False
        self._owner = None
        self._attempts = self._generation = 0
        self._retry_at = self._check_release = 0.0
        events = (_Pair * 2)(_Pair(_KEYBOARD, _PRESS), _Pair(_KEYBOARD, _RELEASE))
        self.callback = _CALLBACK(self._event)
        # Tk runs its own event loop. Receive the chord at the dispatcher before
        # AppKit handles it, with the application target as a compatibility fallback.
        for name in ("GetEventDispatcherTarget", "GetApplicationEventTarget"):
            target = getattr(self.api, name, lambda: None)()
            if target and not self.api.InstallEventHandler(
                target, self.callback, len(events), events, None, c.byref(self.handler)
            ):
                self.target = target
                return
        raise OSError("macOS shortcut handler is unavailable")

    def _front_owner(self):
        serial, pid = _Pair(), c.c_int32()
        if (
            self.api.GetFrontProcess(c.byref(serial)) == 0
            and self.api.GetProcessPID(c.byref(serial), c.byref(pid)) == 0
            and pid.value in self.owners
        ):
            return pid.value
        return None

    def _event(self, _next, event, _context):
        which = _Pair()
        if not self.key or self.api.GetEventParameter(
            event, int.from_bytes(b"----", "big"), int.from_bytes(b"hkid", "big"),
            None, c.sizeof(which), None, c.byref(which)
        ) or (which.tag, which.number) != (_SIGNATURE, self._generation):
            return _UNHANDLED
        if self.api.GetEventKind(event) == _RELEASE:
            self.held = False
        elif not self.held and self._front_owner() is not None:
            self.pending = self.held = True
            self._check_release = time.monotonic() + 0.2
        return 0

    def _release(self):
        if self.key:
            self.api.UnregisterEventHotKey(self.key)
            self.key = _PTR()
        self.pending = self.held = False

    def _register(self, now):
        # Retry transient failures a limited number of times per focus change.
        # A new ID prevents delayed events from a prior registration firing here.
        key = _PTR()
        which = _Pair(_SIGNATURE, self._generation + 1)
        if not self.api.RegisterEventHotKey(_O, _CONTROL_OPTION, which, self.target, 0, c.byref(key)) and key:
            self._generation = which.number
            self.key = key
        elif self._attempts < len(self._RETRIES):
            self._retry_at = now + self._RETRIES[self._attempts]
            self._attempts += 1
        else:
            self._retry_at = float("inf")

    def poll(self):
        """Handle focus changes and consume at most one press on the Tk thread."""
        if not self.handler:
            return False
        owner = self._front_owner()
        if owner != self._owner:
            self._owner = owner
            self.focused = owner is not None
            self._attempts = 0
            self._retry_at = 0.0
            if not self.focused:
                self._release()
        if not self.focused:
            return False
        now = time.monotonic()
        if not self.key and now >= self._retry_at:
            self._register(now)
        if self.held and now >= self._check_release:
            # A focus transition can drop the release. Only while this hotkey is
            # held, check whether its modifiers are still down. Never read text.
            self._check_release = now + 0.2
            if self.api.GetCurrentKeyModifiers() & _CONTROL_OPTION != _CONTROL_OPTION:
                self.held = False
        pressed, self.pending = self.pending, False
        return pressed

    def close(self):
        self._release()
        if self.handler:
            self.api.RemoveEventHandler(self.handler)
            self.handler = _PTR()
