# SPDX-License-Identifier: Apache-2.0
"""Exercise PhotoCraft's actual JSON transport using in-memory sockets."""

import json
import sys
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT.parent / "gimp-openfill")]
try:
    from openfill_photocraft import control
    from openfill_photocraft.layer_steps import LayerSteps
finally:
    del sys.path[:3]


def view(revision=1, active=11):
    return {"session": {"active": 0}, "document": {"name": "Suitcase", "revision": revision, "activeLayer": active}}


class Host:
    def __init__(self, *views, busy=False, failure=None):
        self.views = iter(views)
        self.busy, self.failure = busy, failure
        self.sockets, self.events, self.writes = [], [], []

    def connect(self, address, timeout):
        index = len(self.sockets)
        sock = Mock()
        self.sockets.append(sock)
        stream = sock.makefile.return_value
        pending = []

        def send(line):
            request = json.loads(line)
            method = request["method"]
            self.events.append((index, "send", method))
            if method == "engine.execute":
                self.writes.append(request["params"])
                if self.failure == "send":
                    raise BrokenPipeError()
            pending.append(request)

        def receive():
            request = pending.pop(0)
            method = request["method"]
            self.events.append((index, "receive", method))
            reply = {"id": request["id"], "ok": True}
            if method == "auth" and self.busy and index == 1:
                raise TimeoutError("busy during handshake")
            if method == "ui.inspect":
                reply["result"] = next(self.views)
            if method == "engine.execute":
                if self.failure == "eof":
                    return b""
                if self.failure == "malformed":
                    return b"{"
                if self.failure == "wrong id":
                    reply["id"] += 1
                if self.failure == "refused":
                    reply["ok"] = False
            return (json.dumps(reply) + "\n").encode()

        stream.write.side_effect = send
        stream.readline.side_effect = receive
        return sock


class LayerStepsTests(unittest.TestCase):
    @contextmanager
    def connected(self, host):
        client = control.ControlClient(12345, Path("test-token"), timeout=10)
        with patch.object(Path, "read_text", return_value="dummy"), \
                patch.object(control.socket, "create_connection", side_effect=host.connect):
            try:
                client._connect()
                with client.sequence(), LayerSteps(client) as steps:
                    yield steps
            finally:
                client.close()
        for sock in host.sockets:
            sock.makefile.return_value.close.assert_called_once_with()
            sock.close.assert_called_once_with()

    def test_pair_sends_inspect_before_reading_ack_and_accepts_active_layer_change(self):
        host = Host(view(), view(active=12))
        with self.connected(host) as steps:
            with self.assertRaises(ValueError):
                steps.change("layer.select", layer=12)
            steps.inspect()
            with self.assertRaises(ValueError):
                steps.change("layer.delete", layer=11)
            self.assertEqual(steps.change("layer.select", layer=12), view(active=12))
            host.sockets[1].settimeout.assert_called_with(10)
            self.assertEqual(host.events[-4:], [
                (1, "send", "engine.execute"), (0, "send", "ui.inspect"),
                (0, "receive", "ui.inspect"), (1, "receive", "engine.execute"),
            ])
            self.assertEqual(host.writes, [{"command": "layer.select", "params": {"layer": 12}}])

    def test_stale_inspection_only_repeats_read(self):
        host = Host(view(), view(), view(2))
        with self.connected(host) as steps:
            steps.inspect()
            self.assertEqual(steps.change("layer.setProps", layer=12, visible=True), view(2))
            self.assertEqual(host.events.count((0, "send", "ui.inspect")), 3)
            self.assertEqual(host.writes, [{"command": "layer.setProps", "params": {"layer": 12, "visible": True}}])

    def test_busy_writer_handshake_closes_writer_and_runs_serially(self):
        host = Host(view(), view(2), busy=True)
        with self.connected(host) as steps:
            host.sockets[1].close.assert_called_once_with()
            steps.inspect()
            self.assertEqual(steps.change("layer.setProps", layer=12, visible=True), view(2))
            self.assertEqual(host.events[-4:], [
                (0, "send", "engine.execute"), (0, "receive", "engine.execute"),
                (0, "send", "ui.inspect"), (0, "receive", "ui.inspect"),
            ])
            self.assertEqual(len(host.writes), 1)

    def test_failed_write_never_replays_on_either_path(self):
        for busy in (False, True):
            for failure in ("send", "eof", "malformed", "wrong id", "refused"):
                with self.subTest(busy=busy, failure=failure):
                    host = Host(view(), view(2), busy=busy, failure=failure)
                    with self.connected(host) as steps:
                        steps.inspect()
                        with self.assertRaises(control.ControlError):
                            steps.change("layer.setProps", layer=12, visible=True)
                        host.sockets[0 if busy else 1].close.assert_called_once_with()
                        with self.assertRaises(ValueError):
                            steps.change("layer.select", layer=12)
                        self.assertEqual(len(host.writes), 1)
                        self.assertEqual(len(host.sockets), 2)
