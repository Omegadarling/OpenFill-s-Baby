# SPDX-License-Identifier: Apache-2.0
"""Reuse identical inputs across candidates, never across jobs or engines."""

from __future__ import annotations

import hashlib
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

from . import png


@dataclass
class _Inputs:
    # One recent crop and matte. No uncompressed image data is retained.
    encoded: dict[int, tuple[tuple, bytes]] = field(default_factory=dict)
    uploaded: dict[tuple, str] = field(default_factory=dict)
    retried: bool = False


_current: ContextVar[_Inputs | None] = ContextVar("openfill_inputs", default=None)


@contextmanager
def reuse_inputs():
    """Cover one synchronous candidate set, even when it creates several backend objects."""
    token = _current.set(_Inputs())
    try:
        yield
    finally:
        _current.reset(token)


def retry_after_disconnect(url: str) -> bool:
    """Allow one more health probe only after this job uploaded to this server.

    A restarted server can lose its uploads. Drop the stale references even when
    we already used our retry. Keep the locally encoded bytes for a fresh upload.
    """
    inputs = _current.get()
    if inputs is None or not any(key[0] == url for key in inputs.uploaded):
        return False
    inputs.uploaded = {key: ref for key, ref in inputs.uploaded.items() if key[0] != url}
    if inputs.retried:
        return False
    inputs.retried = True
    return True


def encode(rect, pixels: bytes, channels: int) -> bytes:
    inputs = _current.get()
    if inputs is None or len(pixels) > 32 * 1024**2:
        return png.encode(rect.width, rect.height, pixels, channels)
    # The same box can contain new pixels after each pass of an outpaint.
    key = (rect.x, rect.y, rect.width, rect.height, hashlib.sha256(pixels).digest())
    prior = inputs.encoded.get(channels)
    if prior is not None and prior[0] == key:
        return prior[1]
    data = png.encode(rect.width, rect.height, pixels, channels)
    inputs.encoded[channels] = (key, data)
    return data


def upload(client, name: str, data: bytes) -> str:
    inputs = _current.get()
    origin = getattr(client, "base_url", None)
    if inputs is None or not isinstance(origin, str) or not origin:
        return client.upload_image(name, data)
    # Include the server's content-addressed name. Do not cache a failed upload.
    key = (origin, name, hashlib.sha256(data).digest())
    if key not in inputs.uploaded:
        ref = client.upload_image(name, data)
        if len(inputs.uploaded) < 128:
            inputs.uploaded[key] = ref
        return ref
    return inputs.uploaded[key]
