# SPDX-License-Identifier: Apache-2.0
"""The Select mode label is not a probe of the engine."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT.parent / "gimp-openfill")]
try:
    from openfill_photocraft import canvas_strip
finally:
    del sys.path[:3]


class EngineDotTests(unittest.TestCase):
    def test_select_is_neutral_and_explains_the_manual_check(self):
        for status, expected in (("Select", canvas_strip.DIM), ("Ready", canvas_strip.MINT),
                                 ("Not set up", "#ffbd73")):
            with self.subTest(status=status), patch.object(canvas_strip.ui, "dot") as dot:
                strip = Mock()
                canvas_strip.Strip._paint_engine(strip, SimpleNamespace(status=status, source="Studio"))
                self.assertEqual(dot.call_args.args[0], expected)
                tooltip = strip._button.call_args_list[0].args[2]
                self.assertIn("check the connection" if status == "Select" else status, tooltip)
