# SPDX-License-Identifier: Apache-2.0
"""Job cleanup must release canceled staging without losing committed layers or their owners."""

import gc
import io
import sys
import tempfile
import unittest
import weakref
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "photocraft"), str(ROOT / "gimp-openfill")]

from openfill_photocraft.bridge import PCImage, PCLayer, PhotoCraftBridge  # noqa: E402
from openfill_photocraft.edit_plan import AUTO_EDIT  # noqa: E402
from openfill_photocraft.service import JobState, Service  # noqa: E402

from openfill.backend import GenerationCancelled  # noqa: E402
from openfill.geometry import Rect  # noqa: E402
from openfill.remote_models import QWEN21_LIGHTNING_ID, TURBO_ID  # noqa: E402

SIZE = 48, 32


def result(name, layer_id=None):
    return PCLayer(
        layer_id,
        name,
        Rect(0, 0, *SIZE),
        Image.new("RGBA", SIZE, "red").tobytes(),
        mask_kind="selection",
        selection=Image.new("L", SIZE, 196).tobytes(),
    )


class BridgeLifetimeTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.bridge = PhotoCraftBridge(Mock(), Path(folder.name), Path(folder.name))

    def test_new_document_honors_cancel_until_the_first_open_and_protects_the_import(self):
        from openfill_photocraft import generate

        module = "openfill_photocraft.service."
        with patch(module + "App"), patch(module + "EngineRoutes"), patch(module + "process_name"):
            svc = Service(self.bridge.client, self.bridge)
        self.bridge.active_image = lambda: None
        self.bridge.session = lambda: {"active": 0}
        self.bridge.client.run.return_value = {}
        self.bridge._build = Mock(return_value=(12, [11], 11))
        self.bridge._copy_in = Mock(return_value=13)
        self.bridge._close = Mock()
        self.bridge.activate = Mock()
        data = io.BytesIO()
        Image.new("RGB", SIZE, "red").save(data, "PNG")
        saved = [data.getvalue()] * 2
        svc.app.settings.hidden_models = []
        svc.app.installed_models.return_value = [SimpleNamespace(id=QWEN21_LIGHTNING_ID)]
        svc.app.text_to_image.side_effect = lambda *_: self.bridge.new_image_from_pngs(saved, "Test", None, SIZE)
        job = {"prompt": "A red square", "model": generate.AUTO, "variations": 2}
        svc.state = JobState(kind=generate.KIND, state="running")

        def last_moment_cancel(pixels, size):
            svc.cancel()
            return pixels

        with patch.object(self.bridge, "_sized_png", side_effect=last_moment_cancel):
            svc._job(generate.KIND, job)
        self.assertEqual(svc.state.state, "cancelled")
        self.bridge.client.call.assert_not_called()
        self.assertFalse(list(self.bridge.exchange.glob("*.png")))
        self.assertFalse(svc.state.committing)
        svc.state = JobState(kind=generate.KIND, state="running")

        def opening(method, **kwargs):
            self.assertEqual(method, "app.open")
            self.assertTrue(svc.state.committing)
            svc.cancel()
            return {"name": "Test"}

        self.bridge.client.call.side_effect = opening
        svc._job(generate.KIND, job)
        self.assertEqual(svc.state.state, "done")
        self.assertFalse(svc.state.cancel_requested)
        self.assertFalse(svc.state.committing)
        self.bridge._copy_in.assert_called_once()

    def test_automatic_cancellation_releases_held_layers_even_after_pending_was_emptied(self):
        service = Service.__new__(Service)
        service.state = JobState(state="running", kind="fill")
        service._warm, service.layers, service.bridge = None, [], self.bridge
        image = PCImage(self.bridge, "Canvas", 0)
        self.bridge.active_image = lambda: image
        self.bridge.history = lambda image: ["Open"]
        self.bridge.finish = Mock()
        self.bridge._snapshot = lambda image: (Image.new("RGBA", SIZE, "blue"), Image.new("L", SIZE, 128))
        service._outpaint = lambda *args: None
        service._revision_now = lambda image: 1
        service._check_document = lambda: None
        seen = []

        def render(target, *args, **kwargs):
            if seen:
                self.assertEqual(target.pending, [])
                raise GenerationCancelled("after one finished edit")
            layer = result("First")
            seen.append(weakref.ref(layer))
            target.layers.append(layer)
            target.pending = [layer]
            return target.pending

        service.app = SimpleNamespace(
            settings=SimpleNamespace(hidden_models=[], remote_fibo=True),
            installed_models=lambda kind: [SimpleNamespace(id=m, name=m) for m in (TURBO_ID, QWEN21_LIGHTNING_ID)],
            generative_fill=render,
            log=SimpleNamespace(info=lambda *args: None, warning=lambda *args: None),
        )
        service._job("fill", {"model": AUTO_EDIT, "prompt": "Make it brighter", "seed": 3})
        self.assertEqual(service.state.state, "cancelled", service.state.message)
        self.bridge.finish.assert_not_called()
        self.assertEqual(len(seen), 1)
        gc.collect()
        self.assertTrue(seen[0]() is None, "the bridge still owns a full canceled edit")

    def test_discard_distinguishes_a_completed_round_from_an_unfinished_round(self):
        image = self.bridge.track(PCImage(self.bridge, "Canvas", 0))
        previous, held, pending = result("First", 0), result("Second"), result("Third")
        image.layers = [previous, held, pending]
        image.pending, image.pending_group = [pending], "Fill"
        image.selection = pending.selection
        image.widened = Image.new("L", SIZE, 255)
        image.painted = Image.new("RGBA", SIZE)
        image._snapshot = (1, image.painted, image.widened)
        retained = [held, pending]
        self.bridge.discard(image)
        self.bridge.discard(image)
        self.assertEqual([layer.id for layer in image.layers], [0])
        self.assertEqual((image.pending, image.pending_group), ([], ""))
        self.assertIs(self.bridge._image_of(previous), image)
        self.assertIsNone(image.selection)
        self.assertIsNone(image._snapshot)
        self.assertIsNone(image.widened)
        self.assertIsNone(image.painted)
        # A batch caller that explicitly retained the results can still use them.
        for layer in retained:
            self.assertEqual(self.bridge.layer_rgba(layer), previous.rgba)
            self.assertEqual(layer.selection, previous.selection)
        self.assertEqual(self.bridge.client.mock_calls, [])

    def test_releasing_a_round_releases_all_siblings_of_a_retained_layer(self):
        service = Service.__new__(Service)
        service.state = JobState()
        image = self.bridge.track(PCImage(self.bridge, "Canvas", 0))
        image.layers = [result("A", 1), result("B", 2), result("C", 3)]
        service.image, service.layers = image, list(image.layers)
        refs = [weakref.ref(layer) for layer in image.layers]
        owner = weakref.ref(image)
        first = image.layers[0]
        self.bridge.discard(image)
        service._clear_choices()
        del image
        # Pixel buffers should not depend on cyclic GC to be released.
        self.assertIsNone(owner())
        self.assertEqual([ref() for ref in refs], [first, None, None])
        self.assertEqual(self.bridge._image_of(first).index, 0)
        del first
        self.assertIsNone(refs[0]())

    def test_commit_keeps_a_callback_target_without_keeping_group_pixels(self):
        image = self.bridge.track(PCImage(self.bridge, "Batch", 2))
        first, second = result("A"), result("B")
        image.layers = [first, second]
        self.bridge._flat_layers = lambda _: [{"parent": 30, "id": 31}, {"parent": 30, "id": 32}]
        self.bridge._take_ids(image, image.layers, "Fill", 30)
        self.assertIs(self.bridge._image_of(first), image)
        other = weakref.ref(second)
        del image, second
        self.assertIsNone(other())
        self.assertEqual(self.bridge._image_of(first).name, "Batch")
        self.assertEqual(self.bridge._image_of(first).layers, [])

    def test_layer_callback_still_finds_its_committed_document_after_final_cleanup(self):
        other = self.bridge.track(PCImage(self.bridge, "Canvas", 0))
        other.layers = [result("Fill", 37)]
        owner = self.bridge.track(PCImage(self.bridge, "Canvas", 1))
        owner.rgb_profile = b"stored profile"
        layer = result("Fill", 37)
        owner.layers = [layer]
        self.bridge.finish(owner)
        self.bridge.discard(owner)
        del owner
        gc.collect()
        self.bridge._build = Mock(return_value=(12, [11], 11))
        self.bridge._copy_in = Mock(return_value=38)
        self.bridge._close = Mock()
        self.bridge.activate = Mock()
        self.bridge.set_layer_rgba(layer, bytes(len(layer.rgba)))
        target = self.bridge._build.call_args.args[0]
        self.assertEqual((target.index, target.rgb_profile), (1, b"stored profile"))
        self.assertEqual((layer.id, other.layers[0].id), (38, 37))
        self.assertNotEqual(layer.rgba, other.layers[0].rgba)
