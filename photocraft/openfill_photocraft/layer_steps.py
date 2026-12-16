# SPDX-License-Identifier: Apache-2.0
"""Pair one layer command with its inspection in the same PhotoCraft frame."""

from __future__ import annotations

import time

from .control import ControlClient, ControlError


def _stamp(view):
    doc = view.get("document") or {}
    return (view.get("session") or {}).get("active"), doc.get("name"), doc.get("revision"), doc.get("activeLayer")


class LayerSteps:
    """Caller holds the main sequence lock and validates each view before the next write.

    PhotoCraft drains multiple connections per frame. Use an independent
    authenticated stream for writes, with at most ONE in flight. Even a lost
    reply must not cause an automatic replay in a potentially different tab.
    """

    def __init__(self, client):
        self.client = client
        self.writer = None
        self.stamp = None

    def __enter__(self):
        if type(self.client) is ControlClient and self.client.host == "127.0.0.1":
            writer = ControlClient(self.client.port, self.client.token_file, timeout=min(self.client.timeout, 1.5))
            try:
                writer._connect()
                writer.timeout = self.client.timeout
                if writer._sock is not None:
                    writer._sock.settimeout(writer.timeout)
            except (ControlError, OSError, ValueError):
                writer.close()  # Busy or single-connection host. Keep serial inspection.
            else:
                self.writer = writer
        return self

    def __exit__(self, *_):
        if self.writer is not None:
            self.writer.close()

    def inspect(self):
        view = self.client.call("ui.inspect")
        self.stamp = _stamp(view)
        return view

    def change(self, command, **params):
        if self.stamp is None or command not in ("layer.setProps", "layer.select"):
            raise ValueError("A layer switch requires a live document.")
        if type(self.client) is not ControlClient:
            self.client.run(command, **params)
            return self.inspect()
        # On a single stream consume the acknowledgement first. Do not
        # use call() for either write path, since it reconnects and retries.
        writer = self.writer or self.client
        writer._next_id += 1
        request = {"id": writer._next_id, "method": "engine.execute",
                   "params": {"command": command, "params": params}}
        before = self.stamp
        self.stamp = None
        try:
            writer._send(request)
            if self.writer is not None:
                # Give the write a head start. Correctness never depends on queue order.
                time.sleep(0.003)
                view = self.client.call("ui.inspect")
            reply = writer._receive()
        except (OSError, ValueError) as err:
            writer.close()
            raise ControlError("PhotoCraft lost the layer switch. Check the Layers panel.") from err
        if not isinstance(reply, dict) or reply.get("id") != request["id"] or not reply.get("ok"):
            writer.close()
            raise ControlError("PhotoCraft could not confirm the layer switch. Check the Layers panel.")
        if self.writer is None:
            return self.inspect()
        self.stamp = _stamp(view)
        # The inspection can win the race. Only repeat a read, never a write.
        if before == self.stamp:
            return self.inspect()
        return view
