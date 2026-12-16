# OpenFill for PhotoCraft
# SPDX-License-Identifier: Apache-2.0
"""Canvas review tests with a withdrawn window and an in-memory bridge."""

import io
import json
import queue
import sys
import tempfile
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
    from openfill_photocraft import canvas_results, ui
    from openfill_photocraft.service import JobState
finally:
    del sys.path[:3]


class ReviewTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            raise unittest.SkipTest("Tk needs a display") from exc
        self.root.withdraw()
        self.addCleanup(self.dispose)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.profile = Path(tmp.name)
        self.callbacks = queue.Queue()
        self.service = Mock()
        self.service.busy.return_value = False
        self.service._choice_kind = "fill"
        self.service._operation_lock = threading.Lock()
        self.service.image = SimpleNamespace(index=1, name="Example")
        self.service.bridge.active_image.side_effect = lambda: SimpleNamespace(index=1, name="Example")
        self.service.bridge._read_snapshot.side_effect = lambda _: (Image.new("RGB", (900, 400)), None)
        self.service.state = JobState(state="done", kind="fill", model="Method 1", variation_set=12)
        self.service.layers = []
        self.append(3)
        self.service.show_variation.side_effect = self.pick
        self.bar = SimpleNamespace(
            service=self.service, profile=self.profile, fonts=ui.fonts(self.root), go=SimpleNamespace(disabled=False),
            generate=Mock(), tab=SimpleNamespace(get=lambda: "fill"),
            call_soon=lambda fn, *args: self.callbacks.put((fn, args)),
        )
        self.ws = SimpleNamespace(width=1440, height=900, mode="fill", panel=Mock(),
                                  sync=Mock(), notice=Mock(), submit=Mock())
        self.card = self.make_card()

    def make_card(self):
        body = tk.Frame(self.root, bg="#152127")
        body.pack()
        return SimpleNamespace(body=body, ws=self.ws, bar=self.bar, close=Mock())

    def append(self, count):
        for _ in range(count):
            i = len(self.service.layers)
            layer = SimpleNamespace(id=i + 1, origin=SimpleNamespace(width=24, height=24),
                                    rgba=bytes(24 * 24 * 4), label=f"Method {i + 1}")
            self.service.layers.append(layer)
            self.service.state.variations.append(f"Result {i + 1}")

    def pick(self, i):
        with self.service.state.lock:
            self.service.state.shown = i

    def run_callback(self):
        fn, args = self.callbacks.get(timeout=3)
        fn(*args)

    def dispose(self):
        self.root.update_idletasks()
        for job in self.root.tk.splitlist(self.root.tk.call("after", "info")):
            self.root.after_cancel(job)
        ui._cache.clear()
        ui.FONTS = None
        self.root.destroy()

    def test_layout_and_paging(self):
        review = canvas_results.results(self.card).__self__
        self.root.update_idletasks()
        self.assertEqual(self.root.state(), "withdrawn")
        self.assertLess(self.card.body.winfo_reqwidth(), 900)
        self.assertLess(self.card.body.winfo_reqheight(), 180)
        self.assertEqual(len(review.strip.winfo_children()), 3)
        self.append(4)
        review.refresh()
        review.turn(2)
        self.assertEqual(review.page, 2)
        self.assertEqual(len(review.strip.winfo_children()), 3)
        self.service.show_variation.assert_not_called()
        self.ws.pins, self.ws.pin, self.ws.reset = {}, Mock(), Mock()
        self.card.point = (832, 502)
        review.pin.invoke()
        self.ws.pin.assert_called_once_with(self.card)
        self.ws.pins["results"] = [0.7, 0.6]
        review.pin.invoke()
        self.ws.reset.assert_called_once_with("results")
        for width in (480, 680):
            card = self.make_card()
            self.ws.width = width
            canvas_results.results(card)
            self.root.update_idletasks()
            self.assertLess(card.body.winfo_reqwidth(), width)
            card.cleanup()

    def test_five_results_keep_the_same_width_while_paging(self):
        def check_symbol(button):
            glyph = button["text"]
            self.assertTrue(glyph)
            self.assertEqual(str(button["takefocus"]), "1")
            if button["image"]:
                self.assertNotEqual(str(button["compound"]), "none")
            width = button.tk.call("font", "measure", button["font"], glyph)
            height = button.tk.call("font", "metrics", button["font"], "-linespace")
            self.assertLessEqual(width, button.winfo_reqwidth() - 2)
            self.assertLessEqual(height, button.winfo_reqheight() - 2)

        self.append(2)
        self.ws.mode = "remove"
        self.service.layers[0].label = "A long model name with several configuration details"
        for width in (420, 559, 560, 899, 900, 962, 963):
            with self.subTest(width=width):
                self.ws.width = width
                card = self.make_card()
                review = canvas_results.results(card).__self__
                self.root.update_idletasks()
                requested = card.body.winfo_reqwidth()
                self.assertLessEqual(requested, width - 14)
                final_page = 2 if review.small else 1
                for page in range(final_page + 1):
                    self.root.update_idletasks()
                    self.assertEqual(card.body.winfo_reqwidth(), requested)
                    self.assertEqual(review.page, page)
                    buttons = {w["text"]: w for w in review.strip.winfo_children() if isinstance(w, tk.Button)}
                    for b in buttons.values():
                        check_symbol(b)
                    self.assertEqual(str(buttons["‹"]["state"]) == "disabled", page == 0)
                    self.assertEqual(str(buttons["›"]["state"]) == "disabled", page == final_page)
                    if page < final_page:
                        buttons["›"].invoke()
                self.service.show_variation.assert_not_called()
                self.service.keep.assert_not_called()
                review.stars[2].invoke()
                self.assertEqual(review.rating, 3)
                self.assertEqual([b["text"] for b in review.stars], list("★★★☆☆"))
                for b in [review.pin, *review.stars]:
                    check_symbol(b)
                review.stars[2].invoke()
                self.assertEqual(review.rating, 0)
                card.cleanup()
                card.body.destroy()

    def test_feedback_follows_each_choice_and_survives_appends(self):
        review = canvas_results.results(self.card).__self__
        review.note.set("Edges look good 🦊")
        review.rate(4)
        self.pick(1)
        review.refresh()
        self.assertEqual((review.note.get(), review.rating), ("", 0))
        review.note.set("Too soft")
        self.append(1)
        review.refresh()
        self.assertEqual(review.note.get(), "Too soft")
        self.pick(0)
        review.refresh()
        self.assertEqual((review.note.get(), review.rating), ("Edges look good 🦊", 4))
        review.cleanup()
        record = json.loads(review.book.path.read_text(encoding="utf-8"))
        self.assertEqual(record["results"]["2"], {"rating": 0, "note": "Too soft", "method": "Method 2"})
        self.assertNotIn("Example", str(record))
        self.service.state.variation_set += 1
        next_review = canvas_results.results(self.make_card()).__self__
        self.assertEqual((next_review.rating, next_review.note.get()), (0, ""))

    def test_clear_rating_and_unsaved_guard(self):
        review = canvas_results.results(self.card).__self__
        review.rate(3)
        review.rate(3)
        self.assertFalse(review.book.path.exists())
        review.note.set("A note without a rating")
        review.book.path = self.profile / "oops" / "review.json"
        review.book.path.parent.write_text("read-only directory")
        review.act("selected")
        self.ws.notice.assert_called_once()
        self.service.keep.assert_not_called()

    def test_keep_waits_until_choice_confirmation(self):
        review = canvas_results.results(self.card).__self__
        review.act(1)
        review.act("selected")
        self.service.keep.assert_not_called()
        self.run_callback()
        review.refresh()
        self.service.show_variation.assert_called_once_with(1)
        for choice in ("selected", "all", "none"):
            review.act(choice)
            self.run_callback()
            self.service.keep.assert_called_with(choice)
        self.service.busy.return_value = True
        review.act("none")
        self.assertEqual(self.service.keep.call_count, 3)

    def test_more_requires_a_matching_fill_job(self):
        review = canvas_results.results(self.card).__self__
        review.act("more")
        self.ws.submit.assert_called_once()
        self.ws.mode = "expand"
        review.act("more")
        self.ws.submit.assert_called_once()
        self.service.keep.assert_not_called()

    def test_hold_and_compare_use_only_copies(self):
        review = canvas_results.results(self.card).__self__
        review.hold(None)
        self.ws.panel.assert_called_once_with("compare")
        self.assertTrue(self.ws._hold_original)
        overlay = self.make_card()
        canvas_results.compare(overlay)
        self.run_callback()
        review.release(None)
        self.ws.panel.assert_called_with(None)
        self.assertFalse(self.ws._hold_original)
        temporary = self.service.bridge._read_snapshot.call_args.args[0]
        self.assertEqual(temporary.excluded_layers, (1, 2, 3))
        self.assertFalse(hasattr(self.service.image, "excluded_layers"))
        overlay.cleanup()
        second = self.make_card()
        refresh = canvas_results.compare(second)
        surface = next(w for w in second.body.winfo_children() if isinstance(w, tk.Canvas))
        self.assertEqual([surface.itemcget(i, "text") for i in surface.find_all()],
                         ["Loading original…", "Loading result…"])
        self.run_callback()
        self.assertEqual([surface.type(i) for i in surface.find_all()], ["image", "text"])
        self.run_callback()
        self.assertEqual([surface.type(i) for i in surface.find_all()], ["image", "image"])
        refresh()
        self.assertEqual(self.service.bridge._read_snapshot.call_count, 3)
        self.service.show_variation.assert_not_called()
        self.service.keep.assert_not_called()
        second.cleanup()

    def test_comparison_checks_current_document_and_batch(self):
        with self.assertRaises(RuntimeError):
            canvas_results._capture(self.service, (11, 0), True, (240, 225))
        self.service.image.name = "Another"
        with self.assertRaises(RuntimeError):
            canvas_results._capture(self.service, (12, 0), False, (240, 225))
        self.service.bridge._read_snapshot.assert_not_called()
        self.assertFalse(self.service._operation_lock.locked())

    def test_cancel_and_preview(self):
        st = self.service.state
        st.state, st.text, st.fraction = "running", "Repair 2 of 3", 0.40
        refresh = canvas_results.progress(self.card)
        actions = self.card.body.winfo_children()[-1]
        preview, cancel = actions.winfo_children()[:2]
        self.assertEqual(preview["state"], "disabled")
        cancel.invoke()
        self.service.cancel.assert_called_once()
        data = io.BytesIO()
        Image.new("RGB", (128, 120)).save(data, format="PNG")
        st.preview, st.preview_seq, st.committing = data.getvalue(), 1, True
        refresh()
        self.assertEqual(preview["state"], "normal")
        self.assertEqual(cancel["state"], "disabled")
        preview.invoke()
        self.ws.panel.assert_called_once_with("compare")
        overlay = self.make_card()
        rerender = canvas_results.compare(overlay)
        st.preview_seq += 1
        st.preview = b"damaged frame"
        rerender()
        self.service.bridge._read_snapshot.assert_not_called()
        st.state = "done"
        rerender()
        overlay.close.assert_called_once()
