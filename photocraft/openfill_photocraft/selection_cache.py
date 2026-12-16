# SPDX-License-Identifier: Apache-2.0
"""Bounded, per-engine answers for repeated questions about exactly the same pixels."""

from __future__ import annotations

import hashlib
import io
import threading
from collections import OrderedDict

from PIL import Image


def png(picture):
    stream = io.BytesIO()
    picture.save(stream, "PNG", compress_level=1)
    return stream.getvalue()


def fingerprint(picture):
    """Hash before PNG compression. The upload still uses the hash of the actual file.

    Palette, colour profile, transparency key or orientation can affect how the server
    opens the picture. In those cases use the actual PNG and keep it for this upload.
    """
    if picture.mode in ("RGB", "RGBA", "L") and not any(
        field in picture.info for field in ("exif", "icc_profile", "transparency")
    ):
        return (picture.mode, picture.size, hashlib.sha256(picture.tobytes()).digest()), None
    data = png(picture)
    return ("png", picture.size, hashlib.sha256(data).digest()), data


class Answers:
    """Keep successful answers only. Limits apply to both count and retained payload.

    A caller may edit the returned mattes. On a hit it gets a fresh, copy-on-write view.
    The cache stores neither source pictures nor filenames on a possibly restarted server.
    """

    def __init__(self, limit, count):
        self.limit, self.count = limit, count
        self._entries = OrderedDict()
        self._size = 0
        self._lock = threading.Lock()

    def get(self, key):
        with self._lock:
            item = self._entries.get(key)
            if item is None:
                return None
            self._entries.move_to_end(key)
            _, text, mattes = item
        return text, [Image.frombuffer("L", size, pixels, "raw", "L", 0, 1) for size, pixels in mattes]

    def put(self, key, text, mattes):
        # Each returned matte is L. Do not pin an empty result or let an unusually
        # long response or large list evict earlier, reusable answers.
        cost = 4 * len(text) + sum(m.width * m.height for m in mattes)
        if not cost or cost > self.limit or not (text.strip() or any(m.getextrema()[1] >= 8 for m in mattes)):
            return
        # Drop preview metadata and make the retained pixels immutable.
        copies = tuple((m.size, m.tobytes()) for m in mattes)
        with self._lock:
            old = self._entries.pop(key, None)
            if old is not None:
                self._size -= old[0]
            self._entries[key] = cost, text, copies
            self._size += cost
            while self._size > self.limit or len(self._entries) > self.count:
                self._size -= self._entries.popitem(last=False)[1][0]
