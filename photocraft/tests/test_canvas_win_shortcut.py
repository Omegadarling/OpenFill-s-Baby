# SPDX-License-Identifier: Apache-2.0
"""Fake a foreground editor and WM_HOTKEY. No desktop input or registrations."""

import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]
from openfill_photocraft import win_shortcut as hotkey  # noqa: E402


class WinShortcutTests(unittest.TestCase):
    def setUp(self):
        self.tether = t = Mock()
        t.focused_thread.return_value = 12
        t.blocked_modifiers.return_value = False
        t.sample_toggle.return_value = False
        self.api = api = Mock()
        api.layout.return_value = 17
        api.safe.return_value = True
        api.register.return_value = True
        api.messages.return_value = []
        self.keys = hotkey.WinToggle(t, api)

    def test_quick_press_stays_queued_even_if_released_before_tk_drain(self):
        self.keys._step()
        self.api.messages.return_value = [True]
        self.keys._step()
        self.api.messages.return_value = []
        self.keys._step()
        self.assertTrue(self.keys.poll())
        self.assertFalse(self.keys.poll())
        self.tether.sample_toggle.assert_not_called()
        self.api.register.assert_called_once()

    def test_two_presses_while_drawing_are_two_toggles(self):
        self.api.messages.return_value = [True, True]
        self.keys._step()
        self.assertEqual([self.keys.poll() for _ in range(3)], [True, True, False])

    def test_foreign_window_releases_registration_and_discards_queued_input(self):
        self.tether.focused_thread.return_value = 0
        self.keys._step()
        self.api.register.assert_not_called()
        self.tether.focused_thread.return_value = 12
        self.api.messages.return_value = [True]
        self.keys._step()
        self.tether.focused_thread.return_value = 0
        self.keys._step()
        self.api.release.assert_called_once()
        self.tether.focused_thread.return_value = 12
        self.api.messages.return_value = []
        self.keys._step()
        self.assertFalse(self.keys.poll())
        self.assertEqual(self.api.register.call_count, 2)

    def test_layout_change_does_not_reserve_an_altgr_character(self):
        self.keys._step()
        self.api.layout.return_value = 25
        self.api.safe.return_value = False
        self.keys._step()
        self.api.release.assert_called_once()
        self.tether.sample_toggle.assert_called_once()
        self.api.register.assert_called_once()
        self.tether.sample_toggle.return_value = True
        self.keys._step()
        self.assertTrue(self.keys.poll())

    def test_conflict_never_takes_over_existing_shortcut(self):
        self.api.register.return_value = False
        with patch.object(hotkey.time, "monotonic", return_value=10) as clock:
            self.keys._step()
            self.keys._step()
            self.api.register.assert_called_once()
            self.tether.sample_toggle.assert_not_called()
            self.api.release.assert_not_called()
            clock.return_value = 13
            self.api.register.return_value = True
            self.keys._step()
            self.assertTrue(self.keys.registered)

    def test_retry_after_brief_conflict_and_reset_on_refocus(self):
        self.api.register.side_effect = [False, False, True, False, True]
        with patch.object(hotkey.time, "monotonic", return_value=0) as clock:
            self.keys._step()
            clock.return_value = 0.05
            self.keys._step()
            self.api.register.assert_called_once()
            clock.return_value = 0.11
            self.keys._step()
            clock.return_value = 0.22
            self.keys._step()
            self.assertEqual(self.api.register.call_count, 2)
            clock.return_value = 0.32
            self.keys._step()
            self.assertTrue(self.keys.registered)
            self.tether.focused_thread.return_value = 0
            self.keys._step()
            self.tether.focused_thread.return_value = 12
            self.keys._step()
            self.assertFalse(self.keys.registered)
            clock.return_value = 0.43
            self.keys._step()
            self.assertTrue(self.keys.registered)
        self.api.release.assert_called_once()
        self.tether.sample_toggle.assert_not_called()

    def test_ineligible_modifier_or_delayed_delivery(self):
        self.tether.blocked_modifiers.return_value = True
        self.api.messages.return_value = [True]
        self.keys._step()
        self.assertFalse(self.keys.poll())
        self.tether.blocked_modifiers.return_value = False
        with patch.object(hotkey.time, "monotonic", return_value=0):
            self.keys._step()
        with patch.object(hotkey.time, "monotonic", return_value=2):
            self.assertFalse(self.keys.poll())

    def test_shutdown_releases_on_the_owning_worker(self):
        self.api.messages.side_effect = lambda: (self.keys.stop.set() or [])
        self.keys.worker.start()
        self.keys.worker.join(2)
        self.api.release.assert_called_once()
        self.assertFalse(self.keys.worker.is_alive())

    def test_no_repeat_chord_and_nonmutating_layout_probe(self):
        native = hotkey._Windows.__new__(hotkey._Windows)
        native.user = Mock()
        native.register()
        native.user.RegisterHotKey.assert_called_once_with(None, hotkey._ID, 0x4003, 0x4F)
        with patch.object(hotkey.sys, "getwindowsversion", create=True, return_value=Mock(build=22631)):
            native.user.ToUnicodeEx.return_value = -1
            self.assertFalse(native.safe(22))
            def translate(_key, _scan, state, out, _n, flags, layout):
                self.assertEqual((state[0xA5], flags, layout), (0x80, 4, 22))
                out.value = "Ã¸"
                return 1
            native.user.ToUnicodeEx.side_effect = translate
            self.assertFalse(native.safe(22))
            native.user.ToUnicodeEx.side_effect = None
            native.user.ToUnicodeEx.return_value = 0
            self.assertTrue(native.safe(22))


class EditorStartupTests(unittest.TestCase):
    def test_native_controls_start_without_waiting_for_first_frame_or_menu(self):
        import threading

        from openfill_photocraft import __main__ as launch
        from openfill_photocraft import menu

        # A slow first frame must not keep the shortcut thread from starting.
        client, watcher = Mock(), Mock()
        entered, finish, running = (threading.Event() for _ in range(3))

        def wait_for_frame():
            entered.set()
            finish.wait(5)

        watcher.poll.side_effect = wait_for_frame
        watcher.start.side_effect = running.set
        with patch.object(menu, "install", return_value=[]) as install:
            try:
                launch._start_editor_watch(client, watcher, background=True)
                self.assertTrue(entered.wait(2))
                install.assert_not_called()
                watcher.start.assert_not_called()
            finally:
                finish.set()
                self.assertTrue(running.wait(2))
            install.assert_called_once_with(client)
        watcher.start.assert_called_once_with()

    def test_first_frame_and_optional_plugin_failures_leave_watcher_running(self):
        from openfill_photocraft import __main__ as launch
        from openfill_photocraft import menu

        client, watcher = Mock(), Mock()
        watcher.poll.side_effect = launch.ControlError("still starting")
        with patch.object(menu, "install", side_effect=launch.ControlError("unavailable")):
            launch._start_editor_watch(client, watcher, background=False)
        watcher.start.assert_called_once_with()
