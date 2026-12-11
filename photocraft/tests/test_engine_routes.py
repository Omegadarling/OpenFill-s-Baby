"""Per-mode engine changes cannot redirect a job, its cancellation or its inventory."""

import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "photocraft"), str(ROOT / "gimp-openfill")]

from openfill_photocraft.engine_routes import HELPER, SHARED, EngineRoutes, mode_for  # noqa: E402
from openfill_photocraft.service import JobState, Service  # noqa: E402

from openfill.config import Settings  # noqa: E402


class RoutingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.profile = Path(temp.name)
        (self.profile / "selection-engine.json").write_text('{"port": 18777}')
        self.app = Mock()
        self.app.settings = Settings(remote_fibo=True)
        self.routes = EngineRoutes(self.app, self.profile)
        self.choices = dict(select=HELPER, edit="http://localhost:19901", remove="http://localhost:19902")

    def test_default_uses_one_engine_even_with_old_selection_config(self):
        self.assertFalse(self.routes.enabled)
        for mode in ("select", "fill", "remove", "expand", "txt2img", "generate"):
            self.assertIs(self.routes.app_for(mode), self.app)
        self.assertFalse(self.routes.sessions)

    def test_independent_servers_survive_switches_and_persist(self):
        self.routes.save(True, self.choices)
        pick, edit, remove = [self.routes.app_for(k) for k in ("select", "edit", "remove")]
        self.assertTrue(pick.selection_helper)
        self.assertEqual(remove.server.url(), self.choices["remove"])
        self.assertEqual(edit.server.url(), self.choices["edit"])
        self.routes.save(False, self.choices)
        self.assertIs(self.routes.app_for("edit"), self.app)
        self.routes.save(True, self.choices)
        self.assertIs(self.routes.app_for("edit"), edit)
        self.assertIs(self.routes.app_for("remove"), remove)
        self.assertEqual(EngineRoutes(self.app, self.profile).describe(), self.routes.describe())
        self.assertEqual(self.app.settings, Settings(remote_fibo=True))

    def test_atomic_validation_keeps_old_assignments(self):
        saved = self.routes.save(True, self.choices)
        old = self.routes.path.read_bytes()
        for value in (HELPER, "not-a-source", "http://someone:secret@host", "https://host:99999"):
            with self.assertRaises(ValueError):
                self.routes.save(False, dict(self.choices, remove=value))
            self.assertEqual(self.routes.path.read_bytes(), old)
            self.assertEqual(self.routes.describe(), saved)

    def test_model_choice_and_shared_preferences(self):
        settings = self.routes.base.settings
        self.routes.save(True, self.choices)
        edit = self.routes.app_for("edit")
        edit.settings.active_model = "a-model-on-the-edit-server"
        edit.settings.save(edit.paths.config)
        self.assertEqual(json.loads(edit.paths.config.read_text()), {"active_model": edit.settings.active_model})
        self.assertNotEqual(settings.active_model, edit.settings.active_model)
        settings.fibo_edit_mode = "replace"
        self.assertEqual(edit.settings.fibo_edit_mode, "replace")
        restarted = EngineRoutes(self.app, self.profile)
        self.assertEqual(restarted.app_for("fill").settings.active_model, edit.settings.active_model)

    def test_generate_has_an_engine_of_its_own(self):
        self.assertEqual((mode_for("generate"), mode_for("fill")), ("generate", "edit"))
        self.assertEqual(mode_for(mode_for("generate")), "generate")  # the service resolves a route twice
        own = "http://localhost:19903"
        described = self.routes.save(True, dict(self.choices, generate=own))
        self.assertEqual(described["routes"]["generate"], own)
        self.assertEqual(self.routes.app_for("generate").server.url(), own)
        self.assertEqual(self.routes.app_for("fill").server.url(), self.choices["edit"])
        self.assertEqual(self.routes.app_for("txt2img").server.url(), self.choices["edit"])  # Create stays with Edit
        self.assertEqual(EngineRoutes(self.app, self.profile).describe(), described)
        self.routes.save(False, dict(self.choices, generate=own))
        self.assertIs(self.routes.app_for("generate"), self.app)

    def test_assignments_from_before_generate_had_its_own_engine_keep_it_on_edits(self):
        # A three-engine choice, as the panels sent it and as engine-routing.json held it until now.
        self.routes.save(True, self.choices)
        self.assertEqual(self.routes.routes["generate"], self.choices["edit"])
        self.assertIs(self.routes.app_for("generate"), self.routes.app_for("fill"))
        old = {"enabled": True, "routes": {mode: self.routes.routes[mode] for mode in ("select", "edit", "remove")}}
        self.routes.path.write_text(json.dumps(old), encoding="utf-8")
        reopened = EngineRoutes(self.app, self.profile)
        self.assertTrue(reopened.enabled)
        self.assertEqual(reopened.routes["generate"], self.choices["edit"])
        self.assertEqual(reopened.app_for("generate").server.url(), self.choices["edit"])

    def test_generate_takes_any_engine_but_the_select_helper(self):
        modes = {choice["id"]: choice["modes"] for choice in self.routes.describe()["choices"]}
        self.assertEqual(modes[HELPER], ["select"])
        self.assertTrue(all("generate" in offered for key, offered in modes.items() if key != HELPER))
        with self.assertRaises(ValueError):
            self.routes.save(True, dict(self.choices, generate=HELPER))
        with self.assertRaisesRegex(ValueError, "Generate, Select, Edit and Remove"):
            self.routes.save(True, {"select": SHARED})

    def test_busy_assignment_and_cancel_stay_with_running_engine(self):
        self.routes.save(True, self.choices)
        service = Service.__new__(Service)
        service.app, service.routes = self.app, self.routes
        service._operation_lock = threading.Lock()
        service._thread = Mock()
        service._thread.is_alive.return_value = True
        service.state = JobState()
        service._job_app = self.routes.app_for("remove")
        service._job_app._active_backend = Mock()
        with self.assertRaisesRegex(RuntimeError, "current job"):
            service.configure_engines(False, dict.fromkeys(self.choices, SHARED))
        service.cancel()
        service._job_app._active_backend.cancel.assert_called_once_with()
        self.app._active_backend.cancel.assert_not_called()
