# OpenFill for PhotoCraft
# SPDX-License-Identifier: Apache-2.0
"""Check Mac shortcut ownership and repeat handling without sending desktop input."""

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]
from openfill_photocraft import mac_shortcut as hotkey  # noqa: E402


class MacShortcutTests(unittest.TestCase):
    def setUp(self):
        self.api = Mock()
        self.api.GetApplicationEventTarget.return_value = 4
        self.api.GetEventDispatcherTarget.return_value = 8
        self.api.GetCurrentKeyModifiers.return_value = 0
        self.number = 1
        self.api.GetFrontProcess.return_value = 0
        self.api.GetProcessPID.side_effect = lambda serial, pid: self.write(pid, self.front)
        self.api.InstallEventHandler.side_effect = lambda *args: self.write(args[-1], 5)
        self.api.RegisterEventHotKey.side_effect = lambda *args: self.write(args[-1], 6)
        self.front = -3
        self.api.GetEventParameter.side_effect = self.identify
        self.api.GetEventKind.side_effect = lambda kind: kind
        self.owner = hotkey._SIGNATURE
        with patch.object(hotkey, "_carbon", return_value=self.api):
            self.shortcut = hotkey.MacShortcut(-7)
        self.addCleanup(self.shortcut.close)

    @staticmethod
    def write(ref, value):
        ref._obj.value = value
        return 0

    def identify(self, *args):
        item = args[-1]._obj
        item.tag, item.number = self.owner, self.number
        return 0

    def test_registration_and_release_follow_the_two_owners(self):
        s = self.shortcut
        self.assertFalse(s.poll())
        self.api.RegisterEventHotKey.assert_not_called()
        self.front = -7
        s.poll()
        self.front = os.getpid()
        s.poll()
        self.api.RegisterEventHotKey.assert_called_once()
        args = self.api.RegisterEventHotKey.call_args.args
        self.assertEqual((args[0], args[1], args[4]), (0x1F, 0x1800, 0))
        self.front = -3
        self.assertFalse(s.poll())
        self.api.UnregisterEventHotKey.assert_called_once()
        self.front = -7
        s.poll()
        s.close()
        s.close()
        self.assertEqual(self.api.UnregisterEventHotKey.call_count, 2)
        self.api.RemoveEventHandler.assert_called_once()

    def test_repeat_foreign_and_stale_events(self):
        s = self.shortcut
        self.front = -7
        s.poll()
        self.owner = 55
        self.assertEqual(s.callback(None, 5, None), hotkey._UNHANDLED)
        self.assertFalse(s.poll())
        self.owner = hotkey._SIGNATURE
        self.assertEqual(s.callback(None, 5, None), 0)
        self.assertTrue(s.poll())
        s.callback(None, 5, None)
        self.assertFalse(s.poll())
        s.callback(None, 6, None)
        s.callback(None, 5, None)
        self.assertTrue(s.poll())
        s.callback(None, 6, None)
        s.callback(None, 5, None)
        self.front = -3
        self.assertFalse(s.poll())

    def test_system_conflict_does_not_take_over_shortcut(self):
        self.front = -7
        self.api.RegisterEventHotKey.side_effect = None
        self.api.RegisterEventHotKey.return_value = -1
        self.shortcut.poll()
        self.shortcut.poll()
        self.assertFalse(self.shortcut.key)
        self.api.RegisterEventHotKey.assert_called_once()
        self.shortcut.close()
        self.api.UnregisterEventHotKey.assert_not_called()

    def test_failed_handler_leaves_tk_fallback_available(self):
        self.api.InstallEventHandler.side_effect = None
        self.api.InstallEventHandler.return_value = -1
        with patch.object(hotkey, "_carbon", return_value=self.api), self.assertRaises(OSError):
            hotkey.MacShortcut(None)

    def test_dispatcher_handles_the_registration_and_callback(self):
        self.front = -7
        self.shortcut.poll()
        self.assertEqual(self.api.InstallEventHandler.call_args.args[0], 8)
        self.assertEqual(self.api.RegisterEventHotKey.call_args.args[3], 8)
        self.api.GetApplicationEventTarget.assert_not_called()
        self.api.GetCurrentKeyModifiers.assert_not_called()

    def test_application_target_if_dispatcher_fails(self):
        self.api.InstallEventHandler.side_effect = lambda *a: -1 if a[0] == 8 else self.write(a[-1], 5)
        with patch.object(hotkey, "_carbon", return_value=self.api):
            s = hotkey.MacShortcut(-7)
        self.addCleanup(s.close)
        self.front = -7
        s.poll()
        self.assertEqual(self.api.InstallEventHandler.call_args.args[0], 4)
        self.assertEqual(self.api.RegisterEventHotKey.call_args.args[3], 4)

    def test_byte_count_matches_carbon_size(self):
        with patch.object(hotkey.c, "CDLL", return_value=Mock()):
            self.assertIs(hotkey._carbon().GetEventParameter.argtypes[4], hotkey.c.c_ulong)

    def test_failed_registration_retries_with_a_limit_and_new_focus_resets_it(self):
        self.front = -7
        self.api.RegisterEventHotKey.side_effect = lambda *a: -1
        with patch.object(hotkey.time, "monotonic") as clock:
            for t in (1.0, 1.1, 1.2, 1.3, 2.2, 2.4, 3.5, 8, 30):
                clock.return_value = t
                self.assertFalse(self.shortcut.poll())
            self.assertEqual(self.api.RegisterEventHotKey.call_count, 3)
            self.api.RegisterEventHotKey.side_effect = lambda *a: self.write(a[-1], 6)
            self.front = os.getpid()
            self.assertFalse(self.shortcut.poll())
            self.assertTrue(self.shortcut.key)
            self.assertEqual(self.api.RegisterEventHotKey.call_count, 4)

    def test_transient_failure_recovers_in_same_editor(self):
        self.front = -7
        register = self.api.RegisterEventHotKey
        register.side_effect = lambda *a: -1 if register.call_count == 1 else self.write(a[-1], 6)
        with patch.object(hotkey.time, "monotonic", side_effect=[1.0, 1.5]):
            self.shortcut.poll()
            self.assertFalse(self.shortcut.key)
            self.shortcut.poll()
            self.assertTrue(self.shortcut.key)
        self.shortcut.callback(None, 5, None)
        self.assertTrue(self.shortcut.poll())

    def test_missed_release_recovers_without_repeating_a_held_shortcut(self):
        s = self.shortcut
        self.front = -7
        with patch.object(hotkey.time, "monotonic") as clock:
            clock.return_value = 1
            s.poll()
            s.callback(None, 5, None)
            self.assertTrue(s.poll())
            self.api.GetCurrentKeyModifiers.assert_not_called()
            clock.return_value = 2
            self.api.GetCurrentKeyModifiers.return_value = hotkey._CONTROL_OPTION
            self.assertFalse(s.poll())
            s.callback(None, 5, None)
            self.assertFalse(s.poll())
            self.assertTrue(s.held)
            self.api.GetCurrentKeyModifiers.return_value = 0
            clock.return_value = 3
            self.front = os.getpid()
            self.assertFalse(s.poll())
            self.assertFalse(s.held)
            s.callback(None, 5, None)
            self.assertTrue(s.poll())
            self.front = -3
            clock.return_value = 4
            self.assertFalse(s.poll())
            self.assertFalse(s.held)
            self.assertEqual(self.api.GetCurrentKeyModifiers.call_count, 2)

    def test_prior_registration_does_not_fire_after_refocus_or_close(self):
        s = self.shortcut
        for self.front in (-7, -3, -7):
            s.poll()
        self.assertEqual(s.callback(None, 5, None), hotkey._UNHANDLED)
        self.assertFalse(s.poll())
        self.number = 2
        self.assertEqual(s.callback(None, 5, None), 0)
        self.assertTrue(s.poll())
        s.close()
        self.assertFalse(s.poll())
        self.assertEqual(self.api.RegisterEventHotKey.call_count, 2)
        self.assertEqual(s.callback(None, 5, None), hotkey._UNHANDLED)


class AttachedEditorTests(unittest.TestCase):
    def setUp(self):
        self.command = [str(Path(__file__).resolve())]
        query = patch.object(hotkey.subprocess, "check_output", return_value=b"91\n")
        lib = patch.object(hotkey.c, "CDLL", return_value=Mock())
        self.query, self.lookup = query.start(), lib.start().return_value.proc_pidpath
        self.addCleanup(query.stop)
        self.addCleanup(lib.stop)

    def test_authenticated_listener_must_match_executable(self):
        def identify(pid, path, size):
            self.assertEqual(pid, 91)
            path.value = os.fsencode(self.command[0])
            return len(path.value)

        self.lookup.side_effect = identify
        self.assertEqual(hotkey.attached_editor_pid(17854, self.command), 91)
        self.assertIn("-iTCP:17854", self.query.call_args.args[0])
        self.assertIn("-sTCP:LISTEN", self.query.call_args.args[0])
        self.assertIsNone(hotkey.attached_editor_pid(17854, [sys.executable]))

    def test_timeout_multiple_listeners_and_unknown_program_are_not_owners(self):
        for command in (None, [], ["photocraft"]):
            self.assertIsNone(hotkey.attached_editor_pid(17854, command))
        self.query.assert_not_called()
        for answer in (b"", b"0", b"12\n15", b"bad"):
            self.query.return_value = answer
            self.assertIsNone(hotkey.attached_editor_pid(17854, self.command))
        self.query.side_effect = hotkey.subprocess.TimeoutExpired("lsof", 1)
        self.assertIsNone(hotkey.attached_editor_pid(17854, self.command))
        self.lookup.assert_not_called()


class AquaToggleTests(unittest.TestCase):
    def setUp(self):
        self.root = Mock()
        self.toggle = hotkey.AquaToggle(self.root)
        self.bindings = {call.args[0]: call.args[1] for call in self.root.bind_all.call_args_list}
        self.native = Mock(key=6, held=False)
        self.native.poll.return_value = False
        self.event = SimpleNamespace(state=0x14)  # Control + Option on Aqua
        self.press = self.bindings["<Control-Option-oslash>"]
        self.release = self.bindings["<KeyRelease-o>"]

    def test_only_targeted_chords_and_no_extra_shift_or_command(self):
        self.assertEqual(
            set(self.bindings),
            {f"<{action}-{symbol}>" for action in ("Control-Option", "KeyRelease")
             for symbol in ("o", "O", "oslash", "Oslash")} | {"<FocusOut>"},
        )
        for extra in (1, 8):
            self.assertIsNone(self.press(SimpleNamespace(state=0x14 | extra)))
            self.assertFalse(self.toggle.poll(None))

    def test_registered_native_key_does_not_swallow_local_press(self):
        self.assertEqual(self.press(self.event), "break")
        self.assertTrue(self.toggle.poll(self.native))
        self.assertFalse(self.toggle.poll(self.native))
        self.release(self.event)
        self.root.after_idle.call_args.args[0]()
        self.bindings["<Control-Option-o>"](self.event)
        self.assertTrue(self.toggle.poll(self.native))

    def test_local_repeat_and_focus_loss_with_no_native_api(self):
        self.press(self.event)
        self.assertTrue(self.toggle.poll(None))
        self.release(self.event)
        self.press(self.event)
        self.root.after_cancel.assert_called_once_with(self.root.after_idle.return_value)
        self.assertFalse(self.toggle.poll(None))
        self.bindings["<FocusOut>"](self.event)
        self.root.after_idle.call_args.args[0]()
        self.press(self.event)
        self.assertTrue(self.toggle.poll(None))

    def test_both_sources_with_press_and_release_between_ticks(self):
        self.native.poll.return_value = True
        self.press(self.event)
        self.release(self.event)
        self.root.after_idle.call_args.args[0]()
        self.assertTrue(self.toggle.poll(self.native))
        self.native.poll.return_value = False
        self.assertFalse(self.toggle.poll(self.native))

    def test_held_press_cannot_repeat_via_other_route(self):
        self.native.poll.return_value = self.native.held = True
        self.assertTrue(self.toggle.poll(self.native))
        self.native.poll.return_value = False
        self.press(self.event)
        self.assertFalse(self.toggle.poll(self.native))
        self.native.held = False
        self.native.poll.return_value = True
        self.assertFalse(self.toggle.poll(self.native))

    def test_quick_tap_straddles_ticks_in_either_order(self):
        for carbon_first in (False, True):
            with self.subTest(carbon_first=carbon_first), patch.object(hotkey.time, "monotonic") as now:
                toggle = hotkey.AquaToggle(self.root)
                for tick, carbon in enumerate((carbon_first, not carbon_first, not carbon_first)):
                    now.return_value = 10.0 + tick * 0.03
                    self.native.poll.return_value = carbon
                    if not carbon:
                        toggle._press(self.event)
                        toggle._release(self.event)
                        self.root.after_idle.call_args.args[0]()
                    self.assertEqual(toggle.poll(self.native), tick != 1)
