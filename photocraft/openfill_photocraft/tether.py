# OpenFill for PhotoCraft
# SPDX-License-Identifier: Apache-2.0
"""Tie OpenFill's windows to PhotoCraft's main window (Windows).

Windows has "owned" windows for exactly this: a window owned by PhotoCraft's stays above
PhotoCraft (and only above it), hides when PhotoCraft is minimized and comes back with
it. ``Tether`` finds PhotoCraft's main window, attaches Canvas controls and Joey,
and reports PhotoCraft's rectangle so they follow it when it moves.

Elsewhere (Wayland does not tell other programs where a window is) ``Tether`` finds
nothing and the bar stays a floating window.
"""

from __future__ import annotations

import sys

GWLP_HWNDPARENT = -8


class Tether:
    # Only the launcher knows the editor PID. Attach-only sessions discover it by name.
    editor_pid: int | None = None
    shortcut = None
    _ui_thread = None

    def __init__(self) -> None:
        self.hwnd = 0
        self.available = sys.platform == "win32"
        if self.available:
            import ctypes
            from ctypes import wintypes

            self.ctypes, self.wintypes = ctypes, wintypes
            self.user32 = ctypes.windll.user32
            self.kernel32 = ctypes.windll.kernel32
            self.user32.GetForegroundWindow.restype = wintypes.HWND
            self.user32.SetWindowLongPtrW.restype = ctypes.c_void_p
            self.user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
            self.user32.GetWindowLongPtrW.restype = ctypes.c_void_p
            self.user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]

    def start_shortcut(self):
        if self.available and self.shortcut is None:
            from .win_shortcut import WinToggle

            self._ui_thread = self.kernel32.GetCurrentThreadId()
            try:
                shortcut = WinToggle(self)
                shortcut.worker.start()
                self.shortcut = shortcut
            except (AttributeError, OSError, RuntimeError):
                pass  # Keep the left-Alt polling fallback on older systems.

    def close_shortcut(self):
        if self.shortcut is not None:
            self.shortcut.close()
            self.shortcut = None

    def focused_thread(self):
        """The foreground editor or companion thread, or zero outside this workspace."""
        user = self.user32
        front = user.GetForegroundWindow()
        hwnd = self.wintypes.HWND
        if not front or (self.hwnd and user.IsIconic(hwnd(self.hwnd))):
            return 0
        thread = user.GetWindowThreadProcessId(hwnd(front), None)
        if front == self.hwnd and self._matches_pid(front):
            return thread
        return thread if thread == (self._ui_thread or self.kernel32.GetCurrentThreadId()) else 0

    def blocked_modifiers(self):
        return any(self.user32.GetAsyncKeyState(k) & 0x8000 for k in (0xA5, 0x10, 0x5B, 0x5C, 0x01))

    def toggle_pressed(self) -> bool:
        if not self.available:
            return False
        if self.shortcut is not None and self.shortcut.worker.is_alive():
            return self.shortcut.poll()
        return self.sample_toggle()

    def sample_toggle(self) -> bool:
        user = self.user32
        if not self.focused_thread():
            # On refocus wait for a release before accepting a held shortcut.
            self._o_down = True
            return False

        def down(key):
            return bool(user.GetAsyncKeyState(key) & 0x8000)

        held = getattr(self, "_o_down", False)
        self._o_down = down(0x4F)
        # Left Alt only. Right Alt can be AltGr, which also sets Control on Windows.
        return (self._o_down and not held and down(0x11) and down(0xA4)
                and not self.blocked_modifiers())

    # finding PhotoCraft -------------------------------------------------------------

    def _pid_of(self, hwnd: int) -> int:
        pid = self.wintypes.DWORD()
        self.user32.GetWindowThreadProcessId(self.wintypes.HWND(hwnd), self.ctypes.byref(pid))
        return pid.value

    def _matches_pid(self, hwnd: int) -> bool:
        # Windows can reuse a cached HWND after its owner exits.
        return self.editor_pid is None or self._pid_of(hwnd) == self.editor_pid

    def _exe_of(self, hwnd: int) -> str:
        handle = self.kernel32.OpenProcess(0x1000, False, self._pid_of(hwnd))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ""
        try:
            buf = self.ctypes.create_unicode_buffer(1024)
            size = self.wintypes.DWORD(1024)
            if self.kernel32.QueryFullProcessImageNameW(handle, 0, buf, self.ctypes.byref(size)):
                return buf.value
            return ""
        finally:
            self.kernel32.CloseHandle(handle)

    def find(self) -> int:
        """PhotoCraft's main window: its largest visible top-level window without an owner."""
        if not self.available:
            return 0
        if self.hwnd and self.user32.IsWindow(self.hwnd) and self._matches_pid(self.hwnd):
            return self.hwnd
        found: list[tuple[int, int]] = []
        proto = self.ctypes.WINFUNCTYPE(self.wintypes.BOOL, self.wintypes.HWND, self.wintypes.LPARAM)

        def visit(hwnd, _lparam):
            if not self.user32.IsWindowVisible(hwnd) or self.user32.GetWindow(hwnd, 4):  # GW_OWNER
                return True
            if self.editor_pid is not None:
                if not self._matches_pid(hwnd):
                    return True
            elif not self._exe_of(hwnd).lower().endswith("photocraft.exe"):
                return True
            rect = self.wintypes.RECT()
            self.user32.GetWindowRect(hwnd, self.ctypes.byref(rect))
            found.append(((rect.right - rect.left) * (rect.bottom - rect.top), hwnd))
            return True

        self.user32.EnumWindows(proto(visit), 0)
        self.hwnd = max(found)[1] if found else 0
        return self.hwnd

    # tying windows to it ----------------------------------------------------------

    def attach(self, toplevel) -> bool:
        """Make a Tk toplevel owned by PhotoCraft's window. False when there is none."""
        owner = self.find()
        if not owner:
            return False
        toplevel.update_idletasks()
        try:
            frame = int(toplevel.wm_frame(), 16)
        except (ValueError, TypeError):
            return False
        self.user32.SetWindowLongPtrW(frame, GWLP_HWNDPARENT, owner)
        return True

    def rect(self) -> tuple[int, int, int, int] | None:
        """PhotoCraft's window (left, top, right, bottom) in screen pixels; None when it is
        minimized or gone."""
        hwnd = self.find()
        if not hwnd or self.user32.IsIconic(hwnd):
            return None
        rect = self.wintypes.RECT()
        if not self.user32.GetWindowRect(hwnd, self.ctypes.byref(rect)):
            return None
        return rect.left, rect.top, rect.right, rect.bottom
