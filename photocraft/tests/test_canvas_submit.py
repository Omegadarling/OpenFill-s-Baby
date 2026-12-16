# OpenFill for PhotoCraft
# SPDX-License-Identifier: Apache-2.0
"""Batch settings at the Canvas submission boundary, without an editor or engine."""

import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT.parent / "gimp-openfill")]
try:
    from openfill_photocraft.canvas_submit import submit
finally:
    del sys.path[:3]


class CanvasSeedTests(unittest.TestCase):
    def setUp(self):
        ws = self.ws = Mock(active=True, pending=False, document_key="doc", selection_key="mask", mode="fill")
        bar = ws.bar
        bar.tab.get.return_value = ws._tab.return_value = "fill"
        bar.watcher.snapshot.return_value = {
            "connected": True, "documentKey": "doc", "selectionKey": "mask", "selection": [0, 0, 160, 120],
        }
        bar.go.disabled = False
        bar.refresher.get.return_value = {}
        bar._reference_options.return_value = (0, "")
        bar.variation_count.return_value = 2
        bar.settings_view.generation_options.return_value = {}
        self.service = bar.service
        self.service.busy.return_value = False
        self.service.layers = []
        self.service._choice_kind = "fill"
        ws.drafts = {"fill": Mock()}
        ws.drafts["fill"].get.return_value = "Add blue trim"
        ws.settings = {"fill": {"seed": 42}}

    def seed_sent(self):
        self.service.start.reset_mock()
        submit(self.ws)
        self.service.start.assert_called_once()
        kind, params = self.service.start.call_args.args
        self.assertEqual((kind, params["variations"]), ("fill", 2))
        return params["seed"]

    def test_more_advances_by_results_without_changing_first_seed(self):
        self.assertEqual(self.seed_sent(), 42)
        self.service.layers.extend([object(), object()])
        self.assertEqual(self.seed_sent(), 44)
        self.service.layers.extend([object(), object()])
        self.assertEqual(self.seed_sent(), 46)
        self.service.layers.clear()
        self.assertEqual(self.seed_sent(), 42)
        self.assertEqual(self.ws.settings["fill"], {"seed": 42})

    def test_more_counts_actual_layers_and_wraps_fixed_seed_only(self):
        self.service.layers = [object()]
        for seed, expected in ((2**32 - 1, 0), (0, 1), (-1, -1), (None, -1)):
            with self.subTest(seed=seed):
                options = {} if seed is None else {"seed": seed}
                self.ws.settings["fill"] = options.copy()
                self.assertEqual(self.seed_sent(), expected)
                self.assertEqual(self.ws.settings["fill"], options)

    def test_more_does_not_submit_over_other_results_or_changed_document(self):
        self.service.layers = [object()]
        self.service._choice_kind = "expand"
        submit(self.ws)
        self.service._choice_kind = "fill"
        self.ws.bar.watcher.snapshot.return_value["documentKey"] = "other"
        submit(self.ws)
        self.service.start.assert_not_called()
        self.assertEqual(self.ws.settings["fill"]["seed"], 42)
