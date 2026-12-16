# SPDX-License-Identifier: Apache-2.0
"""Exercise Automatic through the job and history path without a running editor or network."""

import io
import os
import sys
import tempfile
import threading
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT.parent / "gimp-openfill")]

from openfill_photocraft import cloud_advice, cloud_images, generate  # noqa: E402
from openfill_photocraft.bridge import PCImage, PCLayer, PhotoCraftBridge  # noqa: E402
from openfill_photocraft.cloud_settings import PROVIDERS, CloudSettings  # noqa: E402
from openfill_photocraft.service import AUTO_EDIT, AUTO_REMOVAL, JobState, Service  # noqa: E402

from openfill.geometry import Rect  # noqa: E402
from openfill.remote_models import FLUX3_KLEIN_ID, IDEOGRAM46_INT8_ID  # noqa: E402

SIZE = (320, 256)
EDIT = {"model": AUTO_EDIT, "prompt": "Replace the apple with a glass sculpture."}
REMOVE = {"remove": True, "removal": AUTO_REMOVAL, "cast": False}
GENERATE = {"model": generate.AUTO, "width": 320, "height": 256, "prompt": "A still life by a window."}


class CloudServiceTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        profile = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ, {env: "test-only" for _, env in PROVIDERS.values()}))
        self.svc = svc = Service.__new__(Service)
        svc._warm = svc._thread = None
        svc._operation_lock = threading.Lock()
        svc.cloud = CloudSettings(profile)
        svc.configure_cloud({"enabled": True, "allow_images": True, "providers": {"openai": {"enabled": True}}})
        svc.state = JobState(state="running")
        svc.layers = []
        svc.app = self.app = Mock()
        self.app.paths.temp = profile
        self.app.settings = SimpleNamespace(remote_fibo=True, hidden_models=[])
        self.app.installed_models.return_value = [SimpleNamespace(id=FLUX3_KLEIN_ID)]
        svc.bridge = self.bridge = Mock()
        self.image = PCImage(self.bridge, "test", 0)
        self.source = Image.new("RGBA", SIZE, "#b4b49c")
        self.mask = Image.new("L", SIZE)
        self.mask.paste(255, (80, 48, 240, 208))
        # A plain background with one object. The fake renderer will genuinely remove it.
        ImageDraw.Draw(self.source).ellipse((84, 52, 236, 204), fill="#c41825")
        self.clean = Image.new("RGB", SIZE, "#b4b49c")
        self.bridge.active_image.return_value = self.image
        self.bridge._revision.return_value = 42
        self.bridge.history.return_value = ["Open"]
        self.bridge._read_snapshot.side_effect = lambda image: (self.source, self.mask)
        self.bridge._snapshot.side_effect = lambda image: PhotoCraftBridge._snapshot(self.bridge, image)
        self.bridge.finish.side_effect = self.finish
        self.render = stack.enter_context(patch.object(cloud_images, "render", return_value=self.clean))
        self.advise = stack.enter_context(patch.object(cloud_advice, "advise", return_value="local"))
        self.router = stack.enter_context(patch.object(cloud_advice, "generate"))
        self.local = PCLayer(None, "Local", Rect(0, 0, *SIZE), self.clean.convert("RGBA").tobytes(), label="Local")
        svc._remove_auto = Mock(return_value=[self.local])
        svc._edit_auto = Mock(return_value=[self.local])
        svc._remove_with = Mock(return_value=[self.local])
        self.app.generative_fill.return_value = [self.local]

    def finish(self, image):
        self.assertTrue(self.svc.state.committing)
        self.assertIs(image, self.image)
        self.bridge.history.return_value = ["Open", "OpenFill"]
        self.bridge._revision.return_value = 43

    def job(self, kind, request):
        self.svc._job(kind, request.copy())
        self.assertEqual(self.svc.state.state, "done", self.svc.state.message)
        self.assertFalse(self.svc.state.committing)
        self.assertIsNone(self.svc._guard)

    def committed(self):
        self.bridge.finish.assert_called_once_with(self.image)
        self.bridge.discard.assert_called_once_with(self.image)
        self.assertEqual(self.svc._expected_revision, 43)
        self.assertEqual(self.svc._expected_history, ["Open", "OpenFill"])
        self.bridge.collapse.assert_not_called()

    def assert_cloud_layer(self, expected_task, expected_mask):
        self.committed()
        self.render.assert_called_once()
        self.assertEqual(self.render.call_args.args[2], expected_task)
        self.assertEqual(self.svc.layers, self.image.pending)
        self.assertEqual(self.svc.layers, self.image.layers)
        (layer,) = self.svc.layers
        self.assertEqual(self.svc.state.variation_labels, [layer.label])
        self.assertIn("OpenAI", layer.label)
        self.assertEqual(layer.mask_kind, "pixels")
        left, top, right, bottom = expected_mask.getbbox()
        self.assertEqual(layer.origin, Rect(left, top, right - left, bottom - top))
        self.assertEqual(layer.mask, expected_mask.crop(expected_mask.getbbox()).tobytes())
        self.svc._edit_auto.assert_not_called()
        self.svc._remove_auto.assert_not_called()
        self.app.generative_fill.assert_not_called()

    def test_generate_new_document_uses_png_and_sends_no_canvas(self):
        self.bridge.active_image.return_value = None
        self.svc.configure_cloud({"allow_images": False})
        self.job(generate.KIND, GENERATE)
        self.render.assert_called_once()
        self.assertEqual(self.render.call_args.args[2:7], ("generate", GENERATE["prompt"], SIZE, None, None))
        self.bridge.new_image_from_pngs.assert_called_once()
        files = self.bridge.new_image_from_pngs.call_args.args[0]
        with Image.open(io.BytesIO(files[0])) as generated:
            self.assertEqual(generated.format, "PNG")
            self.assertEqual(generated.size, SIZE)
            self.assertEqual(generated.convert("RGB").tobytes(), self.clean.tobytes())
        self.bridge._snapshot.assert_not_called()
        self.app.text_to_image.assert_not_called()
        self.bridge.finish.assert_not_called()

    def test_generate_over_a_selection_uses_original_bounds_and_local_mask(self):
        self.bridge.selection_rect.return_value = box = Rect(80, 48, 160, 160)
        self.bridge.capture_selection.return_value = True
        self.render.return_value = self.clean.resize((160, 160))
        self.job(generate.KIND, GENERATE)
        self.assertEqual(self.render.call_args.args[4:7], ((160, 160), None, None))
        self.bridge._snapshot.assert_not_called()
        self.bridge.capture_selection.assert_called_once_with(self.image)
        self.bridge.insert_results.assert_called_once()
        self.assertEqual(self.bridge.insert_results.call_args.args[2], box)
        self.assertTrue(self.bridge.insert_results.call_args.kwargs["use_selection_mask"])
        self.app.text_to_image.assert_not_called()
        self.committed()

    def test_edit_preserves_feathered_selection_and_holes_in_one_commit(self):
        self.mask.paste(96, (80, 48, 90, 208))
        self.mask.paste(0, (101, 72, 119, 81))
        self.job("fill", EDIT)
        self.assert_cloud_layer("edit", self.mask)
        self.assertTrue(self.svc._choice_info["edit"])

    def expansion(self):
        self.mask = Image.new("L", SIZE)
        self.mask.paste(255, (256, 0, 320, 256))
        self.source.paste((255, 255, 255, 255), (256, 0, 320, 256))
        self.render.return_value = self.source.convert("RGB")
        self.render.return_value.paste((67, 107, 151), (256, 0, 320, 256))

    def test_outpaint_is_recognized_before_normal_auto_edit(self):
        self.expansion()
        ImageDraw.Draw(self.render.return_value).ellipse((260, 68, 312, 179), fill="#dccf86")
        self.job("fill", dict(EDIT, prompt="outpaint"))
        self.assert_cloud_layer("outpaint", self.mask)

    def test_flat_gray_expansion_on_detailed_edge_uses_original_outpaint_path(self):
        self.expansion()
        self.render.return_value.paste((127, 127, 127), (256, 0, 320, 256))
        self.svc._outpaint = Mock(return_value=[self.local])
        self.job("fill", dict(EDIT, prompt="outpaint"))
        self.render.assert_called_once()
        self.svc._outpaint.assert_called_once()
        self.assertEqual(self.svc.layers, [self.local])
        self.committed()

    def test_removal_uses_shadow_support_after_local_analysis(self):
        wider = self.mask.copy()
        wider.paste(255, (220, 136, 282, 207))
        self.svc._take_cast_along = Mock(side_effect=lambda im, *args: setattr(im, "widened", wider))
        self.svc._take_rim_along = Mock()
        self.job("fill", dict(REMOVE, cast=True))
        self.assert_cloud_layer("remove", wider)
        self.assertEqual(self.render.call_args.args[6].tobytes(), wider.tobytes())
        self.svc._take_rim_along.assert_called_once_with(self.image, automatic=True)
        self.assertIn("OpenAI", self.svc.state.message)
        self.assertEqual(self.svc._choice_info["share"], round(wider.histogram()[255] / (SIZE[0] * SIZE[1]), 5))

    def test_failed_generation_reverts_to_measured_local_choice(self):
        self.bridge.active_image.return_value = None
        self.render.side_effect = RuntimeError("provider offline")
        self.job(generate.KIND, GENERATE)
        self.render.assert_called_once()
        self.app.text_to_image.assert_called_once()
        self.assertEqual(self.app.text_to_image.call_args.args[-2], FLUX3_KLEIN_ID)
        self.bridge.new_image_from_pngs.assert_not_called()

    def test_advice_can_pick_a_different_local_generator(self):
        self.bridge.active_image.return_value = None
        self.svc.configure_cloud({"providers": {"anthropic": {"enabled": True}, "openai": {"enabled": False}}})
        self.app.installed_models.return_value.append(SimpleNamespace(id=IDEOGRAM46_INT8_ID))
        self.advise.return_value = "local_type"
        self.job(generate.KIND, GENERATE)
        self.advise.assert_called_once()
        self.render.assert_not_called()
        self.app.text_to_image.assert_called_once()
        self.assertEqual(self.app.text_to_image.call_args.args[-2], IDEOGRAM46_INT8_ID)

    def test_cloud_failure_leaves_one_local_edit(self):
        self.render.side_effect = RuntimeError("provider offline")
        self.job("fill", EDIT)
        self.render.assert_called_once()
        self.svc._edit_auto.assert_called_once()
        self.assertEqual(self.svc.layers, [self.local])
        self.committed()

    def test_cloud_failure_uses_the_outpaint_path(self):
        self.expansion()
        self.render.side_effect = RuntimeError("provider offline")
        self.svc._outpaint = Mock(return_value=[self.local])
        self.job("fill", dict(EDIT, prompt="outpaint"))
        self.render.assert_called_once()
        self.svc._outpaint.assert_called_once()
        self.svc._edit_auto.assert_not_called()
        self.assertEqual(self.svc.layers, [self.local])
        self.committed()

    def test_no_op_removal_falls_back_to_local_remover(self):
        self.render.return_value = self.source.copy()
        self.job("fill", REMOVE)
        self.render.assert_called_once()
        self.svc._remove_auto.assert_called_once()
        self.assertEqual(self.svc.layers, [self.local])
        self.committed()

    def test_document_write_failure_is_not_retried(self):
        self.bridge.active_image.return_value = None
        self.bridge.new_image_from_pngs.side_effect = RuntimeError("editor failure")
        self.svc._job(generate.KIND, GENERATE.copy())
        self.assertEqual(self.svc.state.state, "error")
        self.bridge.new_image_from_pngs.assert_called_once()
        self.app.text_to_image.assert_not_called()

    def test_document_change_during_render_prevents_commit(self):
        def render(*args):
            self.bridge._revision.return_value += 1
            return self.clean

        self.render.side_effect = render
        self.svc._job("fill", EDIT.copy())
        self.assertEqual(self.svc.state.state, "error")
        self.render.assert_called_once()
        self.bridge.finish.assert_not_called()
        self.bridge.discard.assert_called_once_with(self.image)
        self.svc._edit_auto.assert_not_called()

    def test_disabled_cloud_preserves_local_automatic_edit(self):
        self.svc.configure_cloud({"enabled": False})
        self.job("fill", EDIT)
        self.svc._edit_auto.assert_called_once()
        self.render.assert_not_called()
        self.committed()

    def test_inflight_disable_stops_before_second_provider(self):
        self.svc.configure_cloud({"providers": {"anthropic": {"enabled": True}}})

        def disable(*args):
            self.svc.configure_cloud({"enabled": False})
            return "openai"

        self.advise.side_effect = disable
        self.job("fill", EDIT)
        self.advise.assert_called_once()
        self.render.assert_not_called()
        self.svc._edit_auto.assert_called_once()

    def test_cancel_drops_cloud_response_without_touching_local_queue(self):
        def interrupt(*args):
            self.svc.cancel()
            return self.clean

        self.render.side_effect = interrupt
        self.svc._job("fill", EDIT.copy())
        self.assertEqual(self.svc.state.state, "cancelled")
        self.bridge.finish.assert_not_called()
        self.app._active_backend.cancel.assert_not_called()
        self.svc._edit_auto.assert_not_called()

    def test_untrusted_advisor_result_and_error_payload_are_not_forwarded(self):
        self.svc.configure_cloud({"providers": {"anthropic": {"enabled": True}}})
        self.advise.return_value = "magnific"
        self.job("fill", EDIT)
        self.render.assert_not_called()
        self.svc._edit_auto.assert_called_once()
        self.assertNotIn("test-only", repr(self.svc.state.notices))

    def test_error_payload_is_redacted(self):
        self.render.side_effect = RuntimeError("secret-should-not-appear")
        self.job("fill", EDIT)
        self.assertNotIn("secret-should-not-appear", str(self.svc.state.notices))
        self.assertNotIn("secret-should-not-appear", str(self.app.log.mock_calls))

    def test_multiple_variations_and_explicit_controls_do_not_spend_credits(self):
        self.svc.configure_cloud({"providers": {"anthropic": {"enabled": True}}})
        from openfill_photocraft.cloud_jobs import fill

        for payload, seed, count in [
            (EDIT, 123, 1),
            (EDIT, -1, 2),
            (dict(EDIT, _reference_images=(b"ref",)), -1, 1),
            (dict(EDIT, negative="fog"), -1, 1),
            (dict(EDIT, strength=0.4), -1, 1),
            (dict(EDIT, prompt="Change the red on the bag to green and the green to red."), -1, 1),
        ]:
            self.assertIsNone(fill(self.svc, self.app, self.image, payload, seed, count))
        self.render.assert_not_called()
        self.advise.assert_not_called()

    def test_image_permission_required_before_upload(self):
        self.svc.configure_cloud({"allow_images": False})
        self.job("fill", REMOVE)
        self.svc._remove_auto.assert_called_once()
        self.render.assert_not_called()
        self.committed()

    def test_manual_generate(self):
        self.bridge.active_image.return_value = None
        self.job(generate.KIND, dict(GENERATE, model=FLUX3_KLEIN_ID))
        self.render.assert_not_called()
        self.app.text_to_image.assert_called_once()
        self.assertEqual(self.app.text_to_image.call_args.args[-2], FLUX3_KLEIN_ID)

    def test_manual_edit(self):
        self.job("fill", dict(EDIT, model="manual-model"))
        self.render.assert_not_called()
        self.svc._edit_auto.assert_not_called()
        self.app.generative_fill.assert_called_once()
        self.assertEqual(self.app.generative_fill.call_args.args[6], "manual-model")
        self.committed()

    def test_manual_removal(self):
        self.job("fill", dict(REMOVE, removal="manual-removal"))
        self.render.assert_not_called()
        self.svc._remove_auto.assert_not_called()
        self.svc._remove_with.assert_called_once_with(self.image, self.app, "manual-removal", -1, 1)
        self.committed()

    def test_select_stays_local_even_when_text_advice_is_available(self):
        self.svc.configure_cloud({"providers": {"anthropic": {"enabled": True}}})
        self.svc.selection = Mock()
        self.svc.selection.run.return_value = "Selected"
        self.job("select", {"prompt": "the apple"})
        self.svc.selection.run.assert_called_once()
        self.render.assert_not_called()
        self.advise.assert_not_called()
        self.bridge.active_image.assert_not_called()
        self.assertEqual(self.svc.state.message, "Selected")
