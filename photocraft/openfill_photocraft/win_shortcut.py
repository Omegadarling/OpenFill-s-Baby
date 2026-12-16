# OpenFill for PhotoCraft
# SPDX-License-Identifier: Apache-2.0
"""Queue Ctrl+Alt+O only while our editor or its floating controls are active."""

from __future__ import annotations

import ctypes as c
import queue
import sys
import threading
import time
from ctypes import wintypes as w

_HOTKEY = 0x0312  # WM_HOTKEY
_ID = 0x4F46
_O = 0x4F
_MODIFIERS = 0x4000 | 0x0002 | 0x0001  # MOD_NOREPEAT | CONTROL | ALT


class _Windows:
    def __init__(self):
        u = self.user = c.WinDLL("user32", use_last_error=True)
        u.GetKeyboardLayout.argtypes = [w.DWORD]
        u.GetKeyboardLayout.restype = w.HANDLE
        u.ToUnicodeEx.argtypes = [w.UINT, w.UINT, c.POINTER(c.c_ubyte), w.LPWSTR, c.c_int, w.UINT, w.HANDLE]
        u.PeekMessageW.argtypes = [c.POINTER(w.MSG), w.HWND, w.UINT, w.UINT, w.UINT]

    def layout(self, thread):
        return self.user.GetKeyboardLayout(thread)

    def safe(self, layout):
        # Never reserve AltGr+O on a layout which uses it for text or dead keys.
        # Bit 2 prevents ToUnicodeEx from changing the user's keyboard state.
        if not layout or sys.getwindowsversion().build < 14393:
            return False
        keys = (c.c_ubyte * 256)()
        for k in (0x11, 0xA2, 0x12, 0xA5):
            keys[k] = 0x80
        out = c.create_unicode_buffer(8)
        for caps in (0, 1):
            keys[0x14] = caps
            n = self.user.ToUnicodeEx(_O, 0, keys, out, len(out), 4, layout)
            if n < 0 or (n > 0 and any(ord(ch) >= 32 for ch in out[:n])):
                return False
        return True

    def register(self):
        return bool(self.user.RegisterHotKey(None, _ID, _MODIFIERS, _O))

    def release(self):
        self.user.UnregisterHotKey(None, _ID)

    def messages(self):
        message = w.MSG()
        while self.user.PeekMessageW(c.byref(message), None, _HOTKEY, _HOTKEY, 1):
            if message.wParam == _ID and (message.lParam >> 16) & 0xFFFF == _O:
                yield True


class WinToggle:
    """Own the message queue on a small worker, independent of Tk redraws.

    No keyboard hooks. Registration belongs to this thread and is dropped on
    focus loss even if Tk is waiting on a dialog. Never call Tk from here.
    """

    def __init__(self, tether, native=None):
        self.tether = tether
        self.api = native or _Windows()
        self.events = queue.SimpleQueue()
        self.stop = threading.Event()
        self.worker = threading.Thread(target=self._run, name="OpenFill shortcut", daemon=True)
        self.layout = None
        self.registered = self.safe = False
        self.retry = 0.0
        self.retry_delay = 0.1
        self.epoch = 0

    def _release(self):
        if self.registered:
            self.api.release()
            self.registered = False
            # A press may already be queued for the previous foreground window.
            list(self.api.messages())
        self.epoch += 1
        self.layout = None
        self.safe = False
        self.retry = 0.0
        self.retry_delay = 0.1
        self.tether._o_down = True

    def _step(self):
        thread = self.tether.focused_thread()
        layout = self.api.layout(thread) if thread else None
        if not thread or layout != self.layout:
            if self.layout is not None or self.registered:
                self._release()
            if not thread:
                return
            self.layout = layout
            self.safe = self.api.safe(layout)

        if not self.safe:
            # On an AltGr layout, keep the narrow left-Alt-only fallback.
            if self.tether.sample_toggle():
                self.events.put((self.epoch, time.monotonic()))
            return
        if not self.registered and time.monotonic() >= self.retry:
            # Leave a conflicting registration alone, retry after it may have gone.
            self.registered = self.api.register()
            if not self.registered:
                # The previous foreground owner may still be releasing its key.
                # Recover quickly on focus changes, back off for a real conflict.
                self.retry = time.monotonic() + self.retry_delay
                self.retry_delay = min(2.0, self.retry_delay * 2)
        if self.registered:
            for _ in self.api.messages():
                if self.tether.focused_thread() and not self.tether.blocked_modifiers():
                    self.events.put((self.epoch, time.monotonic()))

    def poll(self):
        while True:
            try:
                epoch, when = self.events.get_nowait()
            except queue.Empty:
                return False
            if epoch == self.epoch and time.monotonic() - when < 1 and self.tether.focused_thread():
                return True

    def _run(self):
        try:
            while not self.stop.is_set():
                self._step()
                self.stop.wait(0.012 if self.layout else 0.03)
        finally:
            self._release()

    def close(self):
        self.stop.set()
        self.worker.join(timeout=1)
