# OpenFill for PhotoCraft
# SPDX-License-Identifier: Apache-2.0
"""Generate history is bounded and in memory. No editor or generation calls."""

import io
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from PIL import Image

try:
    import tkinter as tk
except ImportError as exc:
    raise unittest.SkipTest("Tk not installed") from exc

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT.parent / "gimp-openfill")]
try:
    from openfill_photocraft import canvas_recents, ui
finally:
    del sys.path[:3]


def sample_png():
    image = io.BytesIO()
    Image.new("RGB", (80, 70), "green").save(image, format="PNG")
    return image.getvalue()


class RecentTests(unittest.TestCase):
    def test_worker_stores_five_tiles_only_for_this_service(self):
        service = SimpleNamespace()
        png = sample_png()
        worker = threading.Thread(target=canvas_recents.record, args=(service, [png] * 9, "train", (512, 512)))
        worker.start()
        worker.join(3)
        other = SimpleNamespace()
        canvas_recents.record(other, [b"invalid", None], "boat")
        self.assertFalse(hasattr(other, "_canvas_recents"))
        items = service._canvas_recents
        self.assertEqual(len(items), 5)
        self.assertEqual(items[0].size, (512, 512))
        self.assertEqual(len(items[0].rgb), 3 * 32 * 32)
        self.assertEqual(items[0].rgb[:3], bytes((0, 128, 0)))
        canvas_recents.record(service, png, "ship")
        self.assertEqual([r.prompt for r in service._canvas_recents], ["ship", "train", "train", "train", "train"])

    def test_layer_and_decoded_image_are_read_only(self):
        service = SimpleNamespace()
        image = Image.new("RGBA", (12, 35), "red")
        layer = SimpleNamespace(origin=SimpleNamespace(width=12, height=35), rgba=image.tobytes())
        canvas_recents.record(service, [layer, image], "Cloud")
        first, second = service._canvas_recents
        self.assertEqual(first, second)
        self.assertEqual(first.size, (12, 35))
        self.assertEqual(image.tobytes(), layer.rgba)
        self.assertEqual(first.rgb[:3], b"\xff\0\0")

    def test_click_recalls_prompt_without_submitting(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            raise unittest.SkipTest("Tk needs a display") from exc
        root.withdraw()
        try:
            service = SimpleNamespace(start=Mock())
            card = SimpleNamespace(bar=SimpleNamespace(service=service))
            prompt = tk.StringVar(master=root)
            row = tk.Frame(root)
            refresh = canvas_recents.populate(card, row, prompt)
            holder = row.winfo_children()[0]
            self.assertEqual(holder.winfo_children(), [])
            canvas_recents.record(service, [sample_png()], "Beach 🌅")
            refresh()
            button = holder.winfo_children()[1]
            self.assertIn("Beach", button.tip_text)
            self.assertEqual(button.symbol.width(), 32)
            refresh()
            self.assertIs(button, holder.winfo_children()[1])
            button.invoke()
            self.assertEqual(prompt.get(), "Beach 🌅")
            self.assertTrue(canvas_recents.record(service, [sample_png()] * 5, "new"))
            refresh()
            self.assertIn("5", holder.winfo_children()[0]["text"])
            self.assertEqual(len(holder.winfo_children()[1:]), 5)
            service.start.assert_not_called()
        finally:
            root.update_idletasks()
            ui.FONTS = None
            ui._cache.clear()
            root.destroy()
