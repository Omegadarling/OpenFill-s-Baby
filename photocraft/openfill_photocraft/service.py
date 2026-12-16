# OpenFill for PhotoCraft
# SPDX-License-Identifier: Apache-2.0
"""The companion's engine: one OpenFill job at a time against the active PhotoCraft document.

``JobState`` is what the web page polls; ``WebRunner`` is ``App.runner_cls`` (the GTK
progress window's stand-in); ``Service`` runs fill, expand and text to image in a
worker thread and keeps the variations of the last job for the picker.
"""

from __future__ import annotations

import contextlib
import json
import re
import threading
import time
import traceback
from dataclasses import dataclass, field
from typing import Any

from openfill.app import App, NothingSelected
from openfill.backend import BackendUnavailable, GenerationCancelled, describe_error
from openfill.comfy_api import ComfyApiError
from openfill.config import model_visible, validate_generation_settings
from openfill.job_inputs import reuse_inputs
from openfill.progress import parse_preview_frame
from openfill.remote_models import H3_IMAGE_ID
from openfill.supervisor import process_name
from openfill.workflow import generate_reference_limit

from . import cast, edit_plan, generate, generate_size, outpaint, removal_plan, selection_advice
from .bridge import PCImage, PCLayer, PhotoCraftBridge
from .cloud_settings import CloudSettings
from .control import ControlClient, ControlError
from .edit_plan import AUTO_EDIT
from .engine_routes import EngineRoutes, mode_for
from .references import ReferenceImages
from .removal_advice import H3_TIP, TEXTURE_REMOVAL, recommend
from .removal_plan import AUTO_REMOVAL
from .selection import Selection, key_for
from .selection_advice import SelectionSampler, live_selection_key, selection_key
from .staged_preview import offer as offer_preview

NO_SELECTION = "Select an area first: Marquee, Lasso or Object Selection. Select > All works on the whole image."
TEXTURE_LABEL = "Local background repair"
REMOVE_SELECTION = "Select the object and its shadow, leaving some background outside the selection."
DOCUMENT_CHANGED = "The document changed while generating. Review your selection before retrying."
# How long a job's check waits once for the menu watcher (menu.Watcher.interval 0.4 s) to take out the step a pick of
# OpenFill's entry left, before it calls a changed revision a change.
PICK_SETTLE = 0.6
# Automatic Remove's note when the method that failed or left the object was the last one it had for the selection.
LAST_METHOD = "No method that rated best for a selection this size is left to try."


@dataclass
class JobState:
    """Everything the page shows about the current or last job."""

    state: str = "idle"  # idle | running | done | error | cancelled
    kind: str = ""
    title: str = ""
    model: str = ""
    fraction: float = 0.0
    text: str = ""
    message: str = ""
    started: float = 0.0
    finished: float = 0.0
    preview: bytes = b""
    preview_mime: str = ""
    preview_seq: int = 0
    preview_rect: tuple[int, int, int, int] | None = None  # the region a preview frame shows (job's first canvas)
    candidate_at: float | None = None  # hold the first finished candidate while alternatives render
    cancel_requested: bool = False
    local_removal: bool = False
    committing: bool = False  # the final PhotoCraft history operation cannot be cancelled halfway
    transfer: tuple[str, int, int] | None = None  # label, current layer and count. Zero means a single batch step.
    variations: list[str] = field(default_factory=list)  # names, best first
    variation_labels: list[str] = field(default_factory=list)  # the method or model behind each, or ""
    stage: tuple[int, int] = (0, 1)  # which of several results an automatic removal or edit is making
    stage_word: str = "Repair"  # what one of those results is called in the progress line
    shown: int = 0
    removal_summary: str = ""
    variation_set: int = 0
    notices: list[str] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def clear_preview_locked(self) -> None:
        """Forget both draft and finished frames. Caller holds the job state lock."""
        self.preview, self.preview_mime = b"", ""
        self.preview_rect = self.candidate_at = None
        self.preview_seq += 1

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            # Keep the engine's final message intact. A transfer reports the editor's
            # current operation, independently of the last sampler progress event.
            transfer = self.transfer if self.state == "running" else None
            text, current, count = transfer or (self.text, 0, 0)
            fraction = (current - 1) / count if count else 0.0
            return {
                "state": self.state,
                "kind": self.kind,
                "title": self.title,
                "model": self.model,
                "fraction": round(fraction if transfer else self.fraction, 4),
                "text": text,
                "transfer": (current, count) if transfer else None,
                "message": self.message,
                "elapsed": round((self.finished or time.time()) - self.started, 1) if self.started else 0,
                "previewSeq": self.preview_seq,
                "previewRect": self.preview_rect,
                "variations": list(self.variations),
                "variationLabels": list(self.variation_labels),
                "shown": self.shown,
                "variationSet": self.variation_set,
                "removalSummary": self.removal_summary,
                "notices": list(self.notices[-5:]),
                "committing": self.committing,
            }


class WebRunner:
    """``App.runner_cls``: the job runs in the service's worker thread; progress, preview
    frames and Cancel go through ``JobState`` instead of a GTK window."""

    def __init__(self, app: App, title: str, model_name: str, interactive: bool = True) -> None:
        self.app = app
        self.state: JobState = app.job_state  # set by Service
        with self.state.lock:
            self.state.title, self.state.model = title, model_name
            if self.state.state != "running":
                self.state.state, self.state.started, self.state.fraction = "running", time.time(), 0.0

    def _progress(self, fraction: float, text: str) -> None:
        with self.state.lock:
            index, count = self.state.stage
            fraction = max(0.0, min(1.0, float(fraction)))
            if count > 1:
                fraction, text = (index + fraction) / count, f"{self.state.stage_word} {index + 1} of {count}: {text}"
            self.state.fraction, self.state.text = fraction, str(text)

    def _preview(self, payload: bytes) -> None:
        frame = parse_preview_frame(payload)
        if frame is None:
            return
        with self.state.lock:
            if self.state.state != "running" or self.state.cancel_requested or self.state.candidate_at is not None:
                return
            self.state.preview, self.state.preview_mime = frame.data, frame.mime
            self.state.preview_seq += 1

    def _cancelled(self) -> bool:
        return self.state.cancel_requested

    def next_round(self) -> None:
        pass

    def run(self, job: Any) -> object:
        result = job(self._progress, self._preview, self._cancelled)
        if self.state.cancel_requested:
            raise GenerationCancelled("cancelled by the user after the result arrived")
        return result

    def done(self, message: str = "Done", close_after_ms: int = 1000) -> None:
        with self.state.lock:
            self.state.text = message

    def fail(self, error: BaseException) -> None:
        pass  # Service records the outcome


class Service:
    """Owns the PhotoCraft connection, OpenFill's App and the one running job."""

    def __init__(self, client: ControlClient, bridge: PhotoCraftBridge) -> None:
        self.client = client
        self.bridge = bridge
        self.state = JobState()
        bridge.notify = self._notice
        bridge.on_region = self._region
        bridge.before_open = self._begin_commit
        self.app = App(interactive=True, io=bridge, runner_cls=WebRunner)
        self.app.job_state = self.state
        self.routes = EngineRoutes(self.app, bridge.profile)
        self.cloud = CloudSettings(bridge.profile)
        self._cloud_active = False
        if not self.routes.app_for("edit").settings.remote_fibo:
            self._find_comfy()
        # ComfyUI stops when this companion ends (it is what the backend serves).
        import os

        self.app.server.watch_pid = os.getpid()
        self.app.server.watch_name = process_name(os.getpid()) or "python"
        self._thread: threading.Thread | None = None
        self._operation_lock = threading.Lock()
        self._discovery_lock = threading.Lock()
        self.references = ReferenceImages()
        self.generate_references = ReferenceImages()
        self.advice_sampler = SelectionSampler(client)
        self.selection = Selection(bridge)
        self._job_app = self.app
        self._switching = False
        self.watcher = None  # menu.Watcher, set by the launcher: keeps the document's facts current
        self.engine = ""  # "" not started by us, "starting", "ready", or why it failed
        self._warm: threading.Thread | None = None
        self.image: PCImage | None = None
        self.layers: list[PCLayer] = []
        self._choice_kind = ""
        self.setup_task = ""  # the ComfyUI download this companion queued
        # The document's history before the last job, and as the job and the picker left it:
        # while it is still that, Keep and Discard can take the result back and leave one
        # clean step (Keep) or none (Discard) instead of piling deletes on top.
        self._job_base: list[str] = []
        self._expected_history: list[str] = []
        self._expected_revision: int | None = None
        self._collapsed = False  # the job's several steps were made into one (an expand)

    def _find_comfy(self) -> None:
        """First start: use the ComfyUI OpenFill for GIMP uses, or one already on this computer."""
        from openfill.comfy_setup import detect_comfy
        from openfill.config import comfy_layout

        if self.app.settings.remote_fibo:
            return
        if comfy_layout(self.app.settings.comfy_dir) is not None:
            return
        for folder in gimp_comfy_dirs():
            if comfy_layout(folder) is not None:
                self.app.use_comfy_dir(folder)
                self.app.log.info("using the ComfyUI OpenFill for GIMP uses: %s", folder)
                self.rescan_models()
                return
        found = detect_comfy()
        if found:
            self.app.use_comfy_dir(str(found[0].path))
            self.app.log.info("using the ComfyUI found at %s (%s)", found[0].path, found[0].source)
            self.rescan_models()

    def rescan_models(self) -> None:
        """The catalog plus the user's own model files in the (new) ComfyUI folder."""
        from openfill import catalog as cat
        from openfill import local_models

        app = self.app
        if app.settings.remote_fibo:
            app.refresh_remote_models(force=True)
            return
        try:
            entries = cat.load_merged(plugin_dir=app.plugin_dir, base=app.paths.base)
            found, _skipped = local_models.scan(app.models_root, entries, app.paths.base)
            app.catalog = cat.merge_entries(entries, found)
        except Exception as err:  # noqa: BLE001 - the catalog stays as it was
            app.log.warning("models not rescanned: %s", err)

    def _region(self, rect: tuple[int, int, int, int]) -> None:
        with self.state.lock:
            if self.state.state == "running" and not self.state.cancel_requested and self.state.candidate_at is None:
                self.state.preview_rect = rect

    def _notice(self, text: str) -> None:
        with self.state.lock:
            self.state.notices.append(text)
        if hasattr(self, "app"):
            self.app.log.info("notice: %s", text)

    def warm_up(self) -> None:
        """Start ComfyUI in the background so the first Generate does not wait for it (only
        when it is set up and a model is there to use)."""
        from openfill.config import comfy_layout

        app = self.app_for("edit")
        if app.settings.remote_fibo or comfy_layout(app.settings.comfy_dir) is None or not app.settings.autostart:
            return
        if not (app.has_model_for("fill") or app.has_model_for("remove")):
            return

        def run() -> None:
            self.engine = "starting"
            try:
                health = app.check_backend()
                self.engine = "ready" if health.ok else (health.detail or "not running")
            except Exception as err:  # noqa: BLE001 - shown on the bar; a job tries again
                self.engine = describe_error(err)
            app.log.info("warm-up: %s", self.engine)

        self._warm = threading.Thread(target=run, name="openfill-warm-up", daemon=True)
        self._warm.start()

    # status -------------------------------------------------------------------------

    def photocraft(self) -> dict[str, Any]:
        """The active document and its selection, or why there is none."""
        if self.watcher is not None:
            return self.watcher.snapshot()
        try:
            ui = self.client.call("ui.inspect")
            session = ui.get("session") or {}
            d = ui.get("document") or {}
            if not d:
                return {"connected": True, "document": None}
            sel = d.get("selectionBounds") if d.get("hasSelection") else None
            return {
                "connected": True,
                "document": {
                    "name": d.get("name"),
                    "width": d.get("width"),
                    "height": d.get("height"),
                    "mode": d.get("mode"),
                },
                "selection": sel,
                "documentKey": key_for(session.get("active"), d),
                "selectionKey": selection_key(
                    session.get("active"),
                    d.get("name"),
                    d.get("revision"),
                    d.get("width"),
                    d.get("height"),
                    sel,
                    d.get("activeLayer"),
                ),
            }
        except ControlError as err:
            return {"connected": False, "error": str(err)}

    def removal_advice(self, available):
        """Read pixels locally and resolve the result against this panel's visible remover inventory. Automatic where
        this engine has a rated method for the selection that was made (``_automatic``), saying how many repairs it
        makes for a selection of each size (``removal_plan.tip``)."""
        if self.busy() or self.layers:
            return {
                "status": "paused",
                "tip": "Choose a Method to compare another repair, or keep or discard the current result.",
            }
        snapshot = self.photocraft()
        app = self.app_for("remove")
        available = [mid for mid in available if model_visible(app.settings, mid, "remove")]
        first, share = self._automatic(set(available), snapshot)
        if first is not None:
            key = snapshot.get("selectionKey") or ""
            existing = app.settings.remote_fibo
            managed = None if existing else next((i for i in ("lama-big", "mat-places512") if i in available), None)
            tip = (removal_plan.TIP + removal_plan.extra_note(set(available)) if share is None
                   else removal_plan.tip(set(available), _older_name(app, available)))
            if share is not None and not removal_plan.rated(share, set(available)) and _older_name(app, available):
                first = H3_IMAGE_ID   # the older advice's method leads there; the extra method's repair is beside it
            return {
                "status": "ready" if key else "empty",
                "key": key,
                "method": AUTO_REMOVAL,
                "displayMethod": "default" if first == managed else first,
                "source": app.settings.fibo_source if existing else "",
                "tip": tip if key else "Select the object and any shadow you want removed.",
            }
        if app.settings.remote_fibo and H3_IMAGE_ID in available and model_visible(app.settings, H3_IMAGE_ID, "remove"):
            key = snapshot.get("selectionKey") or ""
            return {
                "status": "ready" if key else "empty",
                "key": key,
                "method": H3_IMAGE_ID,
                "displayMethod": H3_IMAGE_ID,
                "source": app.settings.fibo_source,
                "tip": H3_TIP if key else "Select the object and any shadow you want removed.",
            }
        result = self.advice_sampler.request(snapshot)
        if result["status"] == "ready":
            existing = app.settings.remote_fibo
            result.update(recommend(result.pop("features"), available, existing))
            result["source"] = app.settings.fibo_source if existing else ""
        return result

    def _automatic(self, available, snapshot: dict[str, Any] | None = None) -> tuple[str | None, float | None]:
        """(the method Automatic starts with on this engine, the share of the picture it was planned for), or (None, ...)
        where the older advice applies. Where the rated methods installed here make the rated plan for every size of
        selection, the share is None, as in 0.27.0. Elsewhere the selection that was made decides, by its bounds until
        the removal reads the selection itself (``_remove_auto``)."""
        first = removal_plan.first_method(available)
        if first is not None:
            return first, None
        share = selection_share(self.photocraft() if snapshot is None else snapshot)
        return (None if share is None else removal_plan.first_method(available, share)), share

    def selection_preview(self, key, *, show_mask=False):
        with self._operation_lock:
            if self.busy() or self.layers:
                raise RuntimeError("Finish the current job and keep or discard its choices before selecting.")
            return self.selection.capture(key, show_mask=show_mask)

    # jobs -------------------------------------------------------------------------------

    def busy(self) -> bool:
        return getattr(self, "_switching", False) or (self._thread is not None and self._thread.is_alive())

    def app_for(self, mode):
        return self.routes.app_for(mode) if hasattr(self, "routes") else self.app

    def cloud_status(self):
        return self.cloud.status()

    def configure_cloud(self, payload):
        with self._operation_lock:
            if self.busy() and payload != {"enabled": False}:
                raise RuntimeError("Wait for the current job to finish before changing cloud providers.")
            return self.cloud.configure(payload)

    def configure_engines(self, enabled, routes):
        if not self._operation_lock.acquire(blocking=False):
            raise RuntimeError("OpenFill is reading the canvas or checking an engine. Try again in a moment.")
        try:
            if self.busy():
                raise RuntimeError("Wait for the current job to finish before changing its engines.")
            return self.routes.save(enabled, routes)
        finally:
            self._operation_lock.release()

    def add_server(self, name, address):
        with self._operation_lock:
            source = self.routes.add_server(name, address)
        return {"id": source.id, "name": source.label, "address": source.address}

    def find_servers(self):
        from .server_discovery import discover

        if not self._discovery_lock.acquire(blocking=False):
            raise RuntimeError("A server search is already running.")
        try:
            return discover(tuple(self.routes.sources.values()))
        finally:
            self._discovery_lock.release()

    def select_source(self, source_id: str) -> dict[str, Any]:
        """Change destinations only between edits, including the connection check."""
        if not self._operation_lock.acquire(blocking=False):
            raise RuntimeError("A source change or connection check is already running.")
        try:
            if self.busy():
                raise RuntimeError("Wait for the current edit to finish before changing its source.")
            self._switching = True
            if self.app.settings.remote_fibo:
                source = self.app.select_source(source_id)
                target, name = self.app, source.label
            else:
                target = self.routes.select_shared(source_id)
                name = self.routes.describe()["shared"]
            self.engine = ""
            health = target.check_backend()
            return {
                "source": source_id,
                "name": name,
                "ok": health.ok,
                "detail": health.detail,
                "device": getattr(health, "device", ""),
            }
        finally:
            self._switching = False
            self._operation_lock.release()

    def check_backend(self, mode="edit"):
        if not self._operation_lock.acquire(blocking=False):
            raise RuntimeError("A source change or connection check is already running.")
        try:
            if self.busy():
                raise RuntimeError("Wait for the current edit to finish before checking its source.")
            self._switching = True
            app = self.app_for(mode)
            if mode_for(mode) == "select":
                from openfill.backend import HealthStatus

                from .wevisone import encoder

                try:
                    client = self.selection.model._client(app, lambda *_: None, lambda: False)
                    return HealthStatus(True, f"WeVisOne-VL is available: {encoder(client)}")
                except Exception as err:
                    return HealthStatus(False, str(err))
            return app.check_backend()
        finally:
            self._switching = False
            self._operation_lock.release()

    def start(self, kind: str, params: dict[str, Any]) -> None:
        if not self._operation_lock.acquire(blocking=False):
            if self._switching:
                raise RuntimeError("Wait for the source connection check to finish.")
            raise RuntimeError("OpenFill is reading the canvas. Try again in a moment.")
        try:
            self._start(kind, params)
        finally:
            self._operation_lock.release()

    def _references_for(self, mode):
        if mode == generate.KIND:
            return self.generate_references
        if mode in ("edit", "fill"):
            return self.references
        raise ValueError("Choose Edit or Generate for reference images.")

    def reference_rows(self, mode="fill"):
        return self._references_for(mode).rows()

    def add_reference_files(self, paths, mode="fill"):
        return self._references_for(mode).add_files(paths)

    def _start(self, kind: str, params: dict[str, Any]) -> None:
        params = dict(params)
        removing = kind == "fill" and bool(params.get("remove"))
        app = self.app_for(mode_for(kind, removing))
        expected = params.pop("engineSource", None)
        if expected is not None and expected != (app.settings.fibo_source if app.settings.remote_fibo else ""):
            raise ValueError("The engine changed. Review the current mode and try again.")
        if kind == generate.KIND and not str(params.get("prompt", "")).strip():
            raise RuntimeError(generate.PROMPT_NEEDED)
        if kind == generate.KIND:
            count = params.get("variations", 1)
            if type(count) is not int or not 1 <= count <= 5:
                raise ValueError("Choose between one and five pictures.")
            if "ratio" in params or "megapixels" in params:
                generate_size.parse(params.get("ratio"), params.get("megapixels"))
        if app.settings.remote_fibo and kind not in ("select", generate.KIND):
            if kind != "fill":
                raise RuntimeError("Choose Generate, Select, Edit, or Remove for this ComfyUI source.")
            if removing and params.get("removal", "default") in ("", "default", None):
                shown = {e.id for e in app.installed_models("remove") if model_visible(app.settings, e.id, "remove")}
                params["removal"] = TEXTURE_REMOVAL
                if self._automatic(shown)[0] is not None:
                    params["removal"] = AUTO_REMOVAL  # the rated plan, as the panels' Automatic uses it
                elif H3_IMAGE_ID in shown:
                    params["removal"] = H3_IMAGE_ID
            if not removing and not str(params.get("prompt", "")).strip():
                raise RuntimeError("Describe the desired edit or selected content.")
        if self.busy():
            raise RuntimeError("A job is already running.")
        if kind == "select":
            if self.layers:
                raise RuntimeError("Keep or discard the current choices before changing the selection.")
            self.selection.validate(params)
            params = {
                k: params[k] for k in ("action", "key", "pixels", "query", "point", "box", "operation", "whole") if k in params
            }
        if removing and "adviceKey" in params:
            key = params["adviceKey"]
            if not key or live_selection_key(self.client) != key:
                raise RuntimeError("The selection changed. Wait for the updated suggestion and press Remove again.")
            visible = []
            if params.get("removal") != TEXTURE_REMOVAL:
                visible = [e.id for e in app.installed_models("remove") if model_visible(app.settings, e.id, "remove")]
            fresh = self.removal_advice(visible)
            if (fresh.get("key"), fresh.get("method"), fresh.get("source")) != (
                key,
                params.get("removal"),
                params.get("adviceSource"),
            ):
                raise RuntimeError("The removal suggestion changed. Review the current Method and press Remove again.")
        use_references = params.get("useReferences", False)
        if not isinstance(use_references, bool):
            raise ValueError("Reference use must be on or off.")
        if use_references and (kind not in ("fill", generate.KIND) or params.get("remove")):
            raise ValueError("Reference images are available for prompted edits and Generate.")
        # Never forward client-supplied bytes. Freeze the correct mode's ordered attachments now.
        params["_reference_images"] = self._references_for(kind).snapshot() if use_references else ()
        if kind == generate.KIND and use_references and not params["_reference_images"]:
            raise ValueError("The Generate references changed. Add a reference or refresh the list.")
        local_removal = removing and params.get("removal") == TEXTURE_REMOVAL
        if removing and (local_removal or app.settings.remote_fibo):
            params.pop("generation_settings", None)
        if removing and not 1 <= int(params.get("variations", 1)) <= 5:
            raise ValueError("Choose between one and five removal variations.")
        if "generation_settings" in params:
            values = validate_generation_settings(params.pop("generation_settings"))
            settings = self.app.settings
            previous = {key: getattr(settings, key) for key in values if getattr(settings, key) != values[key]}
            if previous:
                for key in previous:
                    setattr(settings, key, values[key])
                try:
                    settings.save(self.app.paths.config)
                except OSError:
                    for key, value in previous.items():
                        setattr(settings, key, value)
                    raise
        with self.state.lock:
            self.state.state, self.state.kind, self.state.message, self.state.text = "running", kind, "", "Starting..."
            self.state.title = {
                "select": "Grow selection" if params.get("action") == "grow" else "Object selection",
                "fill": "Object Removal" if params.get("remove") else "Generative Fill",
                "expand": "Generative Expand",
                "txt2img": "Text to Image",
                generate.KIND: generate.TITLE,
            }.get(kind, kind)
            self.state.model = "WeVisOne-VL" if kind == "select" and params.get("action") != "grow" else ""
            self.state.removal_summary = ""
            self.state.notices = []  # a note about one job says nothing about the next
            self.state.stage, self.state.stage_word = (0, 1), "Repair"
            self.state.local_removal = local_removal
            self.state.fraction, self.state.started, self.state.finished = 0.0, time.time(), 0.0
            self.state.cancel_requested = False
            self.state.committing = False
            self.state.transfer = None
            self.state.clear_preview_locked()
        self._job_app = app  # immutable destination for this job, including any cancellation
        self._thread = threading.Thread(target=self._job, args=(kind, params), name="openfill-job", daemon=True)
        self._thread.start()

    def cancel(self) -> None:
        with self.state.lock:
            committing = self.state.committing
            local_removal = self.state.local_removal
            selecting = self.state.kind == "select"
            if not committing:
                self.state.cancel_requested = True
                self.state.clear_preview_locked()
        if committing:
            self._notice("The result is being added to PhotoCraft. Use Undo when it finishes to remove the edit.")
            return
        if local_removal or selecting or getattr(self, "_cloud_active", False):
            return  # The scratch fill checks cancellation before the result reaches the document.
        app = getattr(self, "_job_app", self.app)
        if app.settings.remote_fibo:
            backend = getattr(app, "_active_backend", None)
            if backend is not None:
                backend.cancel()
            return  # never interrupt another backend user or clear its shared queue
        try:
            app.server.request_cancel()
        except Exception:  # noqa: BLE001
            pass
        try:
            from openfill.comfy_api import ComfyClient

            ComfyClient(app.server.url(), timeout=3).interrupt()
        except Exception:  # noqa: BLE001
            pass

    def _job(self, kind: str, p: dict[str, Any]) -> None:
        from . import canvas_work

        request = canvas_work.get_request(p)
        new_image = bool(request and kind == generate.KIND and request.new_image)
        expanding = bool(request and kind == "fill" and request.margins)
        draft = None
        image = None
        self._guard = None  # what the steps of this job check its document against (_check_document)
        app = getattr(self, "_job_app", self.app)
        if (
            app is self.app
            and kind != "select"
            and not self.state.local_removal
            and self._warm is not None
            and self._warm.is_alive()
        ):
            with self.state.lock:
                self.state.text = "Starting the AI engine (the first time takes about a minute)..."
            self._warm.join()  # one start of ComfyUI, not two
        try:
            if kind == "select":

                def progress(fraction, message):
                    with self.state.lock:
                        self.state.fraction, self.state.text = fraction, message

                message = self.selection.run(app, p, progress, lambda: self.state.cancel_requested, self._begin_commit)
                with self.state.lock:
                    self.state.state, self.state.fraction = "done", 1.0
                    self.state.text = self.state.message = message
                return
            if p.get("adviceKey") and live_selection_key(self.client) != p["adviceKey"]:
                raise RuntimeError("The selection changed before removal started. Review the updated suggestion.")
            if request and request.document and not new_image:
                from .selection import active
                active(self.client, request.document)
            generated_count = 0
            batch_bound = False
            if kind == generate.KIND:
                from . import canvas_recents

                def transfer(label, current=0, count=0):
                    with self.state.lock:
                        self.state.transfer = label, current, count

                def created(images, document=None, layer_ids=()):
                    nonlocal generated_count, batch_bound
                    generated_count = len(images)
                    if request:
                        try:
                            complete = canvas_recents.record(self, images, p["prompt"])
                            if (complete and document is not None and generated_count == len(layer_ids) > 1
                                    and all(type(key) is int for key in layer_ids)
                                    and len(set(layer_ids)) == generated_count):
                                batch_bound = canvas_recents.bind_batch(self, document, layer_ids)
                        except Exception:  # The document was delivered even if a preview failed.
                            self.app.log.debug("Could not attach recent generation previews.", exc_info=True)

                self.bridge.on_transfer = transfer
                self.bridge.on_canvas_image = created
            use_document = not new_image and (kind != "txt2img" or p.get("target") == "layer")
            image = self.bridge.active_image() if use_document else None
            if kind not in ("txt2img", generate.KIND) and image is None:
                raise RuntimeError("Open an image in PhotoCraft first.")
            previous = getattr(self, "layers", [])
            if previous and not self.bridge.has_image(self.image):
                self._clear_choices()
                previous = []
            if previous and expanding:
                raise RuntimeError("Keep or discard the current choices before expanding.")
            if previous:
                if kind != "fill" or self._choice_kind != "fill" or image is None:
                    raise RuntimeError("Keep or discard the current choices before starting a different tool.")
                if (image.index, image.name) != (self.image.index, self.image.name):
                    raise RuntimeError("Keep or discard the current choices before generating on another document.")
                image.excluded_layers = tuple(layer.id for layer in previous if layer.id is not None)
            base: list[str] | None = None
            if image is not None:
                self.bridge.track(image)
                base = self.bridge.history(image)
            # Every job that leaves its document alone until the result goes in is checked against it before then
            # (_same_document): a first Edit too, not only a removal or added results. Nothing such a job does changes
            # what is compared: Automatic Edit's room, the shadow a removal takes and auto feather live in the job
            # (PCImage.widened, the mask bytes), and the canvas is read through a copy. An expand is left out: it
            # changes the canvas itself, round by round.
            revision = self._revision_now(image) if image is not None and kind != "expand" else None
            # A first Edit is also held to its tab, as Select is: another document brought to the front stops it. A
            # removal and added results go into their own document wherever the artist is, as they did before.
            front = kind == "fill" and not p.get("remove") and not previous
            self._guard = (image, revision, front) if revision is not None else None
            if p.get("adviceKey") and live_selection_key(self.client) != p["adviceKey"]:
                raise RuntimeError("The selection changed before removal started. Review the updated suggestion.")
            if previous and (
                not self._expected_history or base != self._expected_history or revision != self._expected_revision
            ):
                raise RuntimeError("The document changed. Keep or discard the current choices before generating again.")
            seed = int(p.get("seed", -1))
            variations = int(p.get("variations", 1))
            model = str(p.get("model") or "active")
            if expanding:
                draft = canvas_work.render(self, image, app, p, seed, variations, model, request)
            cloud_generated = False
            cloud_layers = None
            if kind == generate.KIND and model == generate.AUTO and not p.get("_reference_images"):
                from . import cloud_jobs

                cloud_generated, model = cloud_jobs.generation(self, app, image, p, seed, variations)
            elif kind == "fill" and not expanding and not p.get("remove") and model == AUTO_EDIT and not previous:
                from . import cloud_jobs

                cloud_layers = cloud_jobs.fill(self, app, image, p, seed, variations)
            if draft is not None:
                layers = draft.pending
            elif cloud_generated:
                layers = []
            elif cloud_layers is not None:
                layers = cloud_layers
                with self.state.lock:
                    self.state.removal_summary = _joined([layer.label for layer in layers], "edits")
            elif kind == "fill" and p.get("remove"):
                layers = self._remove(image, p, seed, variations)
                if p.get("removal") == AUTO_REMOVAL and not getattr(self, "_removal_older", ""):
                    with self.state.lock:
                        self.state.removal_summary = _joined([layer.label for layer in layers])
                elif 0 < len(layers) < variations:
                    label = "repair" if len(layers) == 1 else "repairs"
                    with self.state.lock:
                        self.state.removal_summary = (
                            f"{variations} requested; {len(layers)} distinct {label} for this selection."
                        )
            elif kind == "fill" and (outpainted := self._outpaint(image, app, p, seed, variations, model)) is not None:
                layers = outpainted
            elif kind == "fill" and model == AUTO_EDIT:
                layers = self._edit_auto(
                    image,
                    app,
                    str(p.get("prompt", "")),
                    str(p.get("negative", "")),
                    None if app.settings.remote_fibo and p.get("strength") is None else float(p.get("strength", 1.0)),
                    seed,
                    variations,
                    local_alternative=not previous and not p.get("_reference_images"),
                )
                with self.state.lock:
                    self.state.removal_summary = _joined([layer.label for layer in layers], "edits")
            elif kind == "fill":
                references = p.get("_reference_images", ())
                layers = app.generative_fill(
                    image,
                    str(p.get("prompt", "")),
                    str(p.get("negative", "")),
                    variations,
                    None if app.settings.remote_fibo and p.get("strength") is None else float(p.get("strength", 1.0)),
                    seed,
                    model,
                    remove=bool(p.get("remove")),
                    **({"reference_images": references} if references else {}),
                )
            elif kind == "expand":
                layers = app.generative_expand(
                    image,
                    str(p.get("prompt", "")),
                    str(p.get("negative", "")),
                    int(p.get("left", 0)),
                    int(p.get("top", 0)),
                    int(p.get("right", 0)),
                    int(p.get("bottom", 0)),
                    variations,
                    seed,
                    model,
                )
            elif kind == "txt2img":
                app.text_to_image(
                    image,
                    str(p.get("prompt", "")),
                    str(p.get("negative", "")),
                    int(p.get("width", 0)),
                    int(p.get("height", 0)),
                    variations,
                    seed,
                    model,
                    str(p.get("target", "image")),
                )
                layers = []
            elif kind == generate.KIND:
                references = p.get("_reference_images", ())
                if model in ("active", generate.AUTO):
                    shown = [e.id for e in app.installed_models(generate.CAPABILITY)
                             if model_visible(app.settings, e.id, generate.KIND)
                             and (not references or generate_reference_limit(e) >= len(references))]
                    if references and not shown:
                        raise RuntimeError("No visible generator supports this many references. "
                                           "Remove a reference or show another model in Generate.")
                    if model == generate.AUTO:
                        model = generate.choose(shown, str(p.get("prompt", "")))
                        if not model:
                            raise RuntimeError("No visible generator for Automatic. Pick a model in Generate.")
                        app.log.info("auto generate: %s", model)
                    else:
                        model = generate.default_model(shown) or model
                # Automatic can choose a different local model after cloud advice or an inventory change.
                # Older width/height-only clients keep their exact requested document dimensions.
                if image is None and "ratio" in p:
                    size = generate_size.resolve(app, model, p["ratio"], p["megapixels"])
                    p.update(width=size["width"], height=size["height"])
                app.text_to_image(
                    image,
                    str(p.get("prompt", "")),
                    str(p.get("negative", "")),
                    int(p.get("width", 0)),
                    int(p.get("height", 0)),
                    variations,
                    seed,
                    model,
                    generate.KIND,
                    **({"reference_images": references} if references else {}),
                )
                layers = []
            else:
                raise RuntimeError(f"unknown job {kind}")
            done_text = self.state.text or "Done"
            if image is not None:
                # Checked before the commit begins, so a Cancel pressed meanwhile is honoured, not refused for a result
                # the check may still drop.
                if revision is not None and not self._same_document(image, base, revision, front):
                    raise RuntimeError(DOCUMENT_CHANGED)
                self._begin_commit()
                if previous:
                    for number, layer in enumerate(layers or (), start=len(previous) + 1):
                        label = re.sub(r" \(\d+\)$", "", layer.name)
                        layer.name = f"{label} ({number})"
                        layer.visible = False
                with self.state.lock:
                    self.state.text = "Adding the result to PhotoCraft..."
                if kind == generate.KIND:
                    n = len(getattr(image, "layers", ()))
                    transfer(f"Adding {n} layers to PhotoCraft…" if n > 1 else "Adding layer to PhotoCraft…")
                if draft is not None:
                    canvas_work.commit_frame(self.bridge, image, draft, request.margins)
                else:
                    self.bridge.finish(image)  # the results reach the document here, in one step
                if kind == generate.KIND:
                    transfer("Finishing in PhotoCraft…")
                original_base = self._job_base if previous else []
                self._job_base, self._expected_history, self._collapsed = [], [], False
                self._expected_revision = None
                self._one_step(image, base)
                if previous and self._expected_history:
                    self._job_base = original_base
                if kind == generate.KIND:
                    results = getattr(image, "layers", ())
                    created(results, image, tuple(getattr(layer, "id", None) for layer in results))
            if kind == generate.KIND and variations > 1 and generated_count:
                done_text = f"{generated_count} of {variations} pictures returned."
                if batch_bound:
                    done_text += " Choose a thumbnail in Recent or switch layers in PhotoCraft."
                elif generated_count > 1:
                    done_text += " Switch layers in PhotoCraft to see the others."
                self._notice(done_text)
            self.image = image
            self.layers = previous + list(layers or [])
            choice_kind = "expand" if draft is not None else kind
            self._choice_kind = choice_kind if self.layers else ""
            if kind == "fill" and p.get("remove") and not previous:
                # Repairs Automatic left to the older advice's method (_remove_auto) are not Automatic's in this log.
                self._choice_info = {"automatic": p.get("removal") == AUTO_REMOVAL and not getattr(self, "_removal_older", ""),
                                     "share": getattr(self, "_removal_share", None), "cast": getattr(self, "_cast_words", "")}
            elif kind == "fill" and not previous:
                self._choice_info = {"edit": True, "automatic": model == AUTO_EDIT,
                                     "share": getattr(self, "_edit_share", None) if model == AUTO_EDIT else None}
            if kind == "fill" and not previous and self._choice_info.get("automatic") and self.state.started:
                # Keep only aggregate timings for this batch. Never store preview bytes or the request.
                self._choice_info["ready_ms"] = max(0, round((time.time() - self.state.started) * 1000))
                if self.state.candidate_at is not None:
                    first = self.state.candidate_at - self.state.started
                    self._choice_info["preview_ms"] = max(0, round(first * 1000))
            with self.state.lock:
                self.state.state = "done"
                self.state.fraction = 1.0
                self.state.text = self.state.message = done_text
                self.state.variations = [layer.name for layer in self.layers]
                self.state.variation_labels = [layer.label for layer in self.layers]
                if not previous:
                    self.state.variation_set += 1
                    self.state.shown = 0
        except BaseException as err:  # noqa: BLE001 - reported on the page
            cancelled = isinstance(err, GenerationCancelled) or self.state.cancel_requested
            self.app.log.warning("job %s failed: %s\n%s", kind, err, traceback.format_exc())
            with self.state.lock:
                self.state.state = "cancelled" if cancelled else "error"
                self.state.clear_preview_locked()
                if cancelled:
                    self.state.message = "Cancelled - the image was left unchanged."
                elif isinstance(err, NothingSelected):  # the core's message names GIMP's tools
                    self.state.message = REMOVE_SELECTION if p.get("remove") else NO_SELECTION
                elif kind == "select" and isinstance(err, ValueError):
                    self.state.message = str(err)
                else:
                    self.state.message = describe_error(err)
        finally:
            self._guard = None
            if kind == generate.KIND:
                self.bridge.on_canvas_image = None
                self.bridge.on_transfer = None
            if image is not None:
                self.bridge.discard(image)  # whatever did not reach the document is dropped
            with self.state.lock:
                self.state.finished = time.time()
                self.state.committing = False
                self.state.transfer = None

    def _begin_commit(self) -> None:
        """Atomically accept a late cancel or enter the indivisible history commit."""
        with self.state.lock:
            if self.state.cancel_requested:
                raise GenerationCancelled("cancelled before the result was added to PhotoCraft")
            self.state.committing = True

    def _same_document(self, image: PCImage, base: list[str] | None, revision: int, front: bool) -> bool:
        """Whether the job's document is as the job found it: the same revision and history and, for ``front`` (a first
        Edit), still the one in front. A layer moved, a selection drawn, an Undo followed by another step (the same
        history labels, a later revision) or, for ``front``, another tab brought forward all say no. ``history`` comes
        last: it brings the document to the front, so where the tab says no, the artist's tab stays in front."""
        return self._unchanged(image, revision, front) and _history_holds(self.bridge.history(image), base)

    def _unchanged(self, image: PCImage, revision: int, front: bool) -> bool:
        """The same revision and, for ``front``, still the document in front: both read without bringing it forward
        (``_revision`` finds it again by its tab and name). A pick of Filter > Plug-ins > OpenFill, made to bring the
        panel forward, is not a change (``_revision_now``); one the watcher has not taken out yet is waited for once."""
        if self._revision_now(image) != revision:
            if getattr(self, "watcher", None) is None:
                return False
            time.sleep(PICK_SETTLE)
            if self._revision_now(image) != revision:
                return False
        if not front:
            return True
        shown = self.bridge.active_image()
        return shown is not None and (shown.index, shown.name) == (image.index, image.name)

    def _revision_now(self, image: PCImage) -> int:
        """The document's revision less how far picks of OpenFill's menu entry moved it (the step a pick leaves and its
        deletion, ``menu.Watcher.own_revisions``): what the artist and OpenFill's jobs did to it. Every revision a job,
        Keep or More compares is read this way, so a pick made to bring the panel forward changes none of them."""
        revision = self.bridge._revision(image)   # first: finding the document again updates its tab index
        watcher = getattr(self, "watcher", None)
        own = watcher.own_revisions(image.index, image.name) if watcher is not None else 0
        return revision - own if own else revision

    def _check_document(self) -> None:
        """Between the steps of a job (after the shadow look-up, before each method or model of an automatic one): stop
        it when its document changed, or another tab came forward during a first Edit. Then the remaining steps do not
        spend the engine on a result that could not go in, and a tab switch is seen before the next step reads the
        document, which brings it back to the front (``PCImage._inspect``). The history waits for the commit check."""
        guard = getattr(self, "_guard", None)
        if guard is not None and not self._unchanged(*guard):
            raise RuntimeError(DOCUMENT_CHANGED)

    # Remove values of older menus (saved in the panel's settings): LaMa or MAT alone, and the
    # two-pass "LaMa + a generation model", which LaMa at full resolution replaced.
    OLD_REMOVALS = {"lama": "lama-big", "mat": "mat-places512"}

    def _remove(self, image: PCImage, p: dict[str, Any], seed: int, variations: int) -> list:
        """Stage texture or model-based removal through the usual variation and commit path."""
        app = getattr(self, "_job_app", self.app)
        how = str(p.get("removal") or "default")
        self._removal_share, self._removal_older = None, ""
        self._cast_words, self._cast_missed = "", ""
        if p.get("cast", True):
            self._take_cast_along(image, app, how)
            if how == AUTO_REMOVAL:
                self._take_rim_along(image, automatic=True)
            else:
                self._take_rim_along(image)
            self._check_document()  # the look-up can take a while, an engine start more
        if how == AUTO_REMOVAL:
            from . import cloud_jobs

            layers = None
            if not getattr(self, "layers", []):
                layers = cloud_jobs.fill(self, app, image, p, seed, variations, removing=True)
            if layers is None:
                layers = self._remove_auto(image, app, seed, variations)
        else:
            layers = self._remove_with(image, app, how, seed, variations)
        # Both when the look-up was skipped and the rim step still took the object's edge: the rim's words then say
        # only what it took (RIM_ONLY_WORDS), and the shadow the look-up would have found stays.
        if self._cast_missed:
            self._notice(CAST_MISSED[self._cast_missed])
        if self._cast_words:
            self._notice(cast.notice(self._cast_words))
        return layers

    def _take_cast_along(self, image: PCImage, app, how: str) -> None:
        """Add the selected object's own shadow and reflection to this removal's selection (see
        ``cast``). The selection model answers on the engine Select uses. This is a courtesy: whatever
        goes wrong, the removal goes ahead with the selection as the artist made it. ``app`` and ``how``
        are the removal's engine and method: the look-up may start the engine only for a removal that
        starts it anyway (``_may_start``)."""
        from PIL import Image, ImageChops

        looking = "Looking for the object's shadow and reflection..."
        try:
            visible, selection = self.bridge._snapshot(image)
            if selection is None or selection.getbbox() is None or selection.getextrema()[0] > 0:
                return
            with self.state.lock:
                self.state.text = looking

            def cancelled() -> bool:
                return self.state.cancel_requested

            def starting(_fraction, text) -> None:
                with self.state.lock:
                    self.state.text = str(text)

            select_app = self.app_for("select")
            start = self._may_start(select_app, app, how, selection, visible)
            # Asked as before unless it may start the engine, so a look-up that may not is the courtesy it always was.
            options = {"start": True, "progress": starting} if start else {}
            ask, segment = self.selection.model.questions(select_app, cancelled, cast.SECONDS, **options)
            if start:
                with self.state.lock:
                    self.state.text = looking   # after the engine's own start messages
            source = Image.new("RGB", visible.size, (112, 112, 112))
            source.paste(visible, mask=visible.getchannel("A"))
            notes: list = []
            found = cast.find(source, selection, ask, segment, cancelled, answers=notes,
                              automatic=how == AUTO_REMOVAL)
            for note in notes:
                if note.get("failed"):   # a later question failed; what was found before it stands
                    self.app.log.info("cast: %s failed (%s)", note.get("question", "a question"), note["failed"])
            if how == AUTO_REMOVAL and found.mask is None and image.widened is None and not cancelled():
                from .contact_shadow import projected

                shadow = projected(visible, selection, notes)
                if shadow is not None:
                    found = cast.Cast(shadow, "shadow", found.name)
        except GenerationCancelled:
            raise
        except Exception as err:  # noqa: BLE001 - never worth failing a removal
            if self.state.cancel_requested:
                raise
            # The shadow stays, so the artist is told why when the engine was off or too busy to be asked. An engine that
            # answered with an error of its own, or cannot answer such questions at all, is not their concern.
            self._cast_missed = _missed(err)
            self.app.log.info("cast: skipped (%s)", err)
            return
        if found.mask is None:
            self.app.log.info("cast: nothing to add for %r", found.name)
            return
        image.widened = ImageChops.lighter(selection, found.mask)
        self._cast_words = found.words
        self.app.log.info("cast: added the %s of %r", found.words, found.name)

    @staticmethod
    def _may_start(select_app, app, how: str, selection, visible=None) -> bool:
        """Whether the shadow look-up may start the selection engine: only when it is the engine this removal runs
        on (Select not routed elsewhere: ``app_for`` gives the same app for both) and the removal needs it, so it
        starts moments later anyway. Never before Local, which needs no engine, nor for an engine only the look-up
        would use. Whether the engine is one that can be started at all is the look-up's business (``wevisone``)."""
        if select_app is not app or how == TEXTURE_REMOVAL:
            return False
        if how != AUTO_REMOVAL:
            return True
        # Automatic needs the engine when a method it tries for a selection this size is installed there, besides Local;
        # where none is, when the method the older advice gives it runs there (``_older_method``, which needs the canvas).
        try:
            share = sum(level * count for level, count in enumerate(selection.histogram())) / 255 / (selection.width * selection.height)
            available = {e.id for e in app.installed_models("remove") if model_visible(app.settings, e.id, "remove")}
            tried = [method for method, _count in removal_plan.steps(share, available)]
            if not removal_plan.rated(share, available) and visible is not None:
                tried.append(_older_method(app, available, visible, selection))   # an extra method may run beside it
        except Exception:  # noqa: BLE001 - cannot tell: never start an engine for the look-up alone
            return False
        return any(method != TEXTURE_REMOVAL for method in tried)

    def _take_rim_along(self, image: PCImage, *, automatic: bool = False) -> None:
        """Add what is left of the object just outside the selection: its shaded edge and contact shadow, which the
        selection model's matte stops short of and which every method otherwise leaves as a dark line (``rim``). Runs
        after the shadow step, on its wider selection, and needs no engine. A courtesy like that step."""
        from . import rim

        try:
            visible, selection = self.bridge._snapshot(image)
            if selection is None or selection.getbbox() is None or selection.getextrema()[0] > 0:
                return
            wider = rim.widen(visible, selection)
            if automatic and not self._cast_words:
                from PIL import ImageChops

                from .contact_shadow import footprint

                shadow = footprint(visible, selection)
                if shadow is not None:
                    wider = ImageChops.lighter(wider, shadow) if wider is not None else shadow
        except Exception as err:  # noqa: BLE001 - never worth failing a removal
            self.app.log.info("rim: skipped (%s)", err)
            return
        if wider is None:
            return
        image.widened = wider
        before = selection.point(lambda v: 255 if v >= 128 else 0).histogram()[255]
        added = (wider.point(lambda v: 255 if v >= 128 else 0).histogram()[255] - before) / max(1, before)
        # A sliver (a texture line running into the selection) is taken silently: it changes nothing the artist sees.
        if added >= RIM_TOLD and not self._cast_words:
            self._cast_words = RIM_ONLY_WORDS if self._cast_missed else RIM_WORDS
        self.app.log.info("rim: added %.1f%% of the selection (the object's edge and contact shadow)", added * 100)

    def _remove_with(self, image: PCImage, app, how: str, seed: int, variations: int, *, smooth_only: bool = False) -> list:
        """One method's repairs, staged and labelled with the method for the picker. ``smooth_only``
        (Local): only where the surroundings are smooth enough to interpolate, else no repair."""
        if how == TEXTURE_REMOVAL:
            runner = WebRunner(app, "Object Removal", TEXTURE_LABEL)
            layers = runner.run(
                lambda progress, _preview, cancel: self.bridge.remove_with_texture(
                    image, variations, seed, progress, cancel, **({"smooth_only": True} if smooth_only else {})
                )
            )
            if layers or not smooth_only:
                runner.done("Background repaired.")
        else:
            if how.startswith("refine:") or how == "default":
                how = "active"
            how = self.OLD_REMOVALS.get(how, how)
            with _choices(app, **removal_plan.SETTINGS):
                layers = app.generative_fill(image, "", "", variations, 1.0, seed, how, remove=True, as_picked=how != "active")
            for index, layer in enumerate(layers):
                layer.name = "Object Removal" if len(layers) == 1 else f"Object Removal ({index + 1})"
            if image.pending_group:
                image.pending_group = "Object Removal"
        label = removal_plan.SHORT.get(how) or self._method_name(app, how) or how
        for layer in layers:
            layer.label = label
        return layers

    @staticmethod
    def _method_name(app, how: str) -> str:
        try:
            return next((entry.name for entry in app.installed_models("remove") if entry.id == how), "")
        except Exception:  # noqa: BLE001 - a label is never worth failing a finished repair
            return ""

    @reuse_inputs()
    def _remove_auto(self, image: PCImage, app, seed: int, variations: int) -> list:
        """Two repairs from the methods that rated best for a selection this size, or as many as the ones installed
        here make, and one more from an extra method tried for it (``removal_plan.EXTRAS``). A repair that leaves the
        object in place or kept the grey it was shown the selection in, or a method that fails, gives way to the next one. Nothing
        reaches the document until every repair is staged, so each method sees the original picture."""
        from .removal_check import RemovalChecks

        visible, selection = self.bridge._snapshot(image)
        if selection is None or selection.getbbox() is None:
            raise RuntimeError(REMOVE_SELECTION)
        # The bridge already cached the document mask before widening it.
        # Reuse its shape for ranking without a second PhotoCraft export.
        snapshot = getattr(image, "_snapshot", None)
        original_selection = snapshot[2] if snapshot and getattr(image, "widened", None) is selection else None
        area = sum(level * count for level, count in enumerate(selection.histogram())) / 255
        share = area / (selection.width * selection.height)
        self._removal_share = round(share, 5)
        names = {e.id: e.name for e in app.installed_models("remove") if model_visible(app.settings, e.id, "remove")}
        available = set(names)
        plan = removal_plan.steps(share, available, variations)
        told = removal_plan.size_notice(share, available)   # fewer repairs than a selection of another size gets
        wanted = max(removal_plan.results(share, available), variations)
        older = not removal_plan.rated(share, available)
        if older:
            # The advice planned by the selection's bounds; read here, it is a size none of the rated methods installed
            # on this engine is for. The older advice applies to it, as it did before Automatic planned per selection.
            how = self._removal_older = _older_method(app, available, visible, selection)
            told = (f"This selection covers {removal_plan.percent(share)} of the picture, and none of the methods that "
                    "rated best for one that size is installed here, so Automatic used "
                    f"{removal_plan.short_label(how, names.get(how, ''))}")
            if not plan:
                layers = self._remove_with(image, app, how, seed, variations)
                self._notice(told + ".")
                return layers
            # An extra method is installed for a selection this size: its repair is shown beside that method's, and
            # one that kept the guide's grey is dropped as anywhere else, with the older method's repair still there.
            beside = " and ".join(removal_plan.short_label(method, names.get(method, "")) for method, _count in plan)
            told += f", with {beside} beside it."
            plan = [(how, variations), *plan]
            wanted = sum(count for _method, count in plan)
        discarded: list[PCLayer] = []   # repairs that kept the guide's grey: never shown, not even as a last resort
        # What the progress line counts: no more repairs than the methods installed for this size can make.
        planned = min(wanted, sum(count for _method, count in plan))
        kept: list[PCLayer] = []
        kept_methods: list[str] = []
        doubtful: list[PCLayer] = []
        notes: list[str] = []
        failure: BaseException | None = None
        # Where the surroundings are smooth (a studio backdrop, a wall, a clear sky) Local can interpolate them,
        # and that repair is shown beside the rated ones: there they tend to leave a ghost or a blob.
        smooth: list[PCLayer] = []
        matched = False
        try:
            if not older:
                if 0.08 <= share <= 0.55:
                    from . import backdrop

                    smooth = backdrop.stage(self.bridge, image, visible, selection)
                    for layer in smooth:
                        layer.label = removal_plan.SHORT[TEXTURE_REMOVAL]
                    matched = bool(smooth)
                if not matched:
                    smooth = self._remove_with(image, app, TEXTURE_REMOVAL, seed, 1, smooth_only=True)
        except GenerationCancelled:
            raise
        except Exception as err:  # noqa: BLE001 - an extra; the rated methods still run
            if self.state.cancel_requested:
                raise
            self.app.log.info("auto remove: no smooth repair (%s)", err)
        image.pending, image.pending_group = [], ""
        checks = RemovalChecks(visible, selection)
        rejected = [layer for layer in smooth if checks.object_remains(layer)]
        smooth = [layer for layer in smooth if layer not in rejected]
        image.layers = [layer for layer in image.layers if layer not in rejected]
        if matched and smooth:
            offer_preview(self.state, visible, selection, smooth[0])
        for position, (method, count) in enumerate(plan):
            if len(kept) >= wanted:
                break
            self._check_document()
            label = removal_plan.short_label(method, names.get(method, ""))
            last = position == len(plan) - 1   # its note then promises no next method
            with self.state.lock:
                self.state.stage = (len(kept), planned)
            try:
                # A deferred second RORem result must use its next seed. A negative
                # seed still asks the engine to choose one at random.
                use_seed = seed + 1 if position and method == plan[0][0] and seed >= 0 else seed
                staged = self._remove_with(image, app, method, use_seed, min(count, wanted - len(kept)))
                if (position == 0 and staged and not older and share < 0.01 and count == 1
                        and method in removal_plan.FAMILIES["rorem"] and len(plan) > 1
                        and plan[1][0] in removal_plan.FAMILIES["lama"]):
                    # Only fall back to the second RORem seed when one of the
                    # two different methods failed to produce an accepted repair.
                    plan.insert(2, plan[0])
            except GenerationCancelled:
                raise
            except Exception as err:  # the next method still gets its turn
                if self.state.cancel_requested:
                    raise
                staged, failure = [], failure or err
                notes.append(f"{label} could not make a repair ({describe_error(err)}). "
                             + (LAST_METHOD if last else "Automatic went on to the next method."))
            image.pending, image.pending_group = [], ""  # held here until every repair is ready
            # A partially unchanged object can also contain the flat guide. Never put
            # such a repair in the last-resort set offered if all methods fail.
            grey = [layer for layer in staged if removal_plan.greyed(method) and checks.guide_left(layer)]
            left = [layer for layer in staged if layer not in grey and checks.object_remains(layer)]
            if left:
                notes.append(f"{label} left the object in place. {LAST_METHOD}" if last
                             else f"{label} left the object in place, so Automatic went on to the next method.")
            if grey:
                notes.append(f"{label} left the selection grey. {LAST_METHOD}" if last
                             else f"{label} left the selection grey, so Automatic went on to the next method.")
            discarded.extend(grey)
            doubtful.extend(left)
            accepted = [layer for layer in staged if layer not in left and layer not in grey]
            kept.extend(accepted)
            kept_methods.extend([method] * len(accepted))
            if accepted and not last and len(kept) < wanted:
                offer_preview(self.state, visible, selection, accepted[0])
        if not older and share >= 0.01:
            kept = checks.preferred_order(kept, kept_methods, original_selection=original_selection)
            # Use the ranked order for indices. Only method independence is
            # relevant here, so kept_methods need not be reordered.
            suspect = checks.replacements(kept, kept_methods)
            if suspect:
                extra = [layer for i, layer in enumerate(kept) if i in suspect]
                kept = [layer for i, layer in enumerate(kept) if i not in suspect]
                if len(kept) >= max(2, variations):
                    discarded.extend(extra)
                    notes.append("Automatic skipped a repair that appeared to add an object.")
                else:
                    kept.extend(extra)
                    notes.append("The last repair may contain a replacement object.")
        if not kept and doubtful and not smooth:
            kept = doubtful[:wanted]
            notes.append("Every method left part of the object. Try a wider selection, or pick a Method.")
        if matched:
            kept = smooth + kept
        else:
            kept.extend(smooth)
        if not kept:
            # Nothing to show: the first method's own reason (no selection, no background left) says why.
            raise failure or RuntimeError("No removal method made a repair. Choose a Method and try again.")
        for note in [told, *notes] if told else notes:
            self._notice(note)
        image.layers = [layer for layer in image.layers
                        if layer in kept or (layer not in doubtful and layer not in discarded)]
        for index, layer in enumerate(kept):
            layer.name = "Object Removal" if len(kept) == 1 else f"Object Removal ({index + 1})"
            layer.visible = index == 0
        image.pending, image.pending_group = kept, "Object Removal" if len(kept) > 1 else ""
        with self.state.lock:
            self.state.stage = (0, 1)
        return kept

    def _outpaint_model(self, app, model: str) -> str | None:
        """The model an edit of empty canvas runs with: for Automatic the first of ``outpaint.MODELS`` this engine
        shows, for a model the artist picked that model when it is one of them. None: the edit runs as any other."""
        if not app.settings.remote_fibo:
            return None
        try:
            shown = [e.id for e in app.installed_models("fill") if model_visible(app.settings, e.id, "edit")]
            if model == AUTO_EDIT:
                return next((known for known in outpaint.MODELS if known in shown), None)
            picked = app.active_model_id() if model in ("", "active") else model
        except Exception:  # noqa: BLE001 - cannot tell: the edit runs as any other and reports its own trouble
            return None
        return picked if picked in outpaint.MODELS and picked in shown else None

    def _outpaint(self, image: PCImage, app, p: dict[str, Any], seed: int, variations: int, model: str) -> list | None:
        """An edit of empty canvas (the area beside the picture after the canvas was grown): the picture carried on
        into it, as many results as were asked for, each band painted with the picture beside it at the picture's own
        resolution and in parts where it is long (``outpaint``). FIBO's results alternate between a wide view of the
        picture, drawn as a draft and redrawn at full resolution, and a close one. None when the edit is not one of
        empty canvas, has reference images or no model for it is shown here: it then runs as any other edit."""
        if p.get("remove") or p.get("_reference_images"):
            return None
        how = self._outpaint_model(app, model)
        if how is None:
            return None
        visible, selection = self.bridge._snapshot(image)
        megapixel, sized = outpaint.megapixels(how), outpaint.working(how)
        try:
            found = outpaint.find(visible, selection)
            parts = outpaint.plan(found, megapixel, sized=sized) if found is not None else []
            # Both views only where the wide one shows the model more than the close one does (not on a small picture).
            two = bool(parts) and how in outpaint.TWO_VIEWS and outpaint.two_views(found, megapixel, sized)
        except Exception as err:  # noqa: BLE001 - telling an outpaint apart must never stop an edit
            self.app.log.warning("outpaint: could not tell whether the selection is empty canvas (%s)", err)
            return None
        if not parts:
            return None
        prompt, negative = str(p.get("prompt", "")), str(p.get("negative", ""))
        strength = None if p.get("strength") is None else float(p.get("strength", 1.0))
        words = outpaint.instruction(prompt)
        named = self._method_name(app, how)
        label = outpaint.short_label(how, named)
        name = "Generative Fill: " + (" ".join(prompt.split())[:48].strip() or "outpaint")
        chosen = selection.point(lambda value: 255 if value >= 128 else 0)
        selected = chosen.histogram()[255]
        if model == AUTO_EDIT:
            self._edit_share = round(selected / (chosen.width * chosen.height), 5)
        views = outpaint.views(how, variations) if two else [outpaint.CLOSE] * variations
        drafts = outpaint.plan(found, megapixel, draft=True, sized=sized) if two else []
        self.app.log.info("outpaint: %d band(s) %s with %s, views %s; %d part(s), crops %s; draft in %d part(s), crops %s",
                          len(found.bands), [(band.side, band.depth) for band in found.bands], how, views, len(parts),
                          [part.context for part in parts], len(drafts), [part.context for part in drafts])
        total = sum(len(parts) + (len(drafts) if view == outpaint.WIDE else 0) for view in views)
        done = 0
        with self.state.lock:
            self.state.stage_word = "Part" if total > variations else "Result"

        def paint(todo: list, canvas, fresh: bool, settings: dict, number: int) -> tuple:
            """Paint the parts ``todo`` in order for result ``number``, each carrying on from the canvas with the
            parts before it (``fresh``: ``canvas`` is the document as it is, so the first part reads the document).
            The canvas with the parts on it, and each part's selection with its result."""
            nonlocal done
            made = []
            for part in todo:
                self._check_document()
                with self.state.lock:
                    self.state.stage = (done, total)
                chosen = outpaint.mask(found.size, part)
                image.widened, image.painted = chosen, None if fresh and not made else canvas
                with _choices(app, **settings, context_rect=part.context):
                    # A negative seed is the panel's "random": each result then draws its own.
                    staged = app.generative_fill(image, words, negative, 1, strength,
                                                 seed + number if seed >= 0 else seed, how, remove=False)
                image.pending, image.pending_group = [], ""   # held here until every result is whole
                image.layers = [layer for layer in image.layers if layer not in staged]
                canvas = outpaint.painted(canvas, staged[0], chosen)
                made.append((chosen, staged[0]))
                done += 1
            return canvas, made

        kept: list[PCLayer] = []
        notes: list[str] = []
        try:
            for number, view in enumerate(views):
                try:
                    made = None
                    if view == outpaint.WIDE:
                        # A draft with much of the picture in view, then the band redrawn over it at the picture's
                        # resolution. A draft that drew nothing is no ground for a redraw: the close view instead.
                        drafted, _ = paint(drafts, visible, True, outpaint.SETTINGS, number)
                        if outpaint.left_empty(drafted, found):
                            view = outpaint.CLOSE
                            self.app.log.info("outpaint: the draft of result %d left a band empty; the close view instead", number + 1)
                        else:
                            _, made = paint(parts, drafted, False, outpaint.REDRAW, number)
                    if made is None:
                        _, made = paint(parts, visible, True, outpaint.SETTINGS, number)
                except (GenerationCancelled, NothingSelected):
                    raise
                except Exception as err:  # the results already whole are still shown
                    if self.state.cancel_requested or not kept:
                        raise
                    notes.append(f"{label} could not make result {number + 1} ({describe_error(err)}), so the job "
                                 "stopped there.")
                    break
                kept.append(outpaint.merged(made, name, outpaint.view_label(how, view, named) if two else label))
        finally:
            image.widened, image.painted = None, None
        told = f"The selection is empty canvas, so {label} carried the picture on into it."
        if two:
            told += " " + outpaint.VIEWS
        if not outpaint.described(prompt):
            told += " " + outpaint.STEER
        if found.spare >= outpaint.SPARE * selected:
            notes.insert(0, outpaint.SPARE_NOTE)
        low = min(part.scale for part in parts)
        if low < outpaint.MIN_SCALE:
            told += (f" The new area is deep, so it was painted at {round(low * 100)}% of the picture's resolution: "
                     "growing the canvas in smaller steps keeps it sharp.")
        for note in [told, *notes]:
            self._notice(note)
        for index, layer in enumerate(kept):
            layer.name = name if len(kept) == 1 else f"{name} ({index + 1})"
            layer.visible = index == 0
        image.layers.extend(kept)
        image.pending, image.pending_group = kept, name if len(kept) > 1 else ""
        with self.state.lock:
            self.state.stage = (0, 1)
        return kept

    @reuse_inputs()
    def _edit_auto(self, image: PCImage, app, prompt: str, negative: str, strength, seed: int, variations: int,
                   *, local_alternative: bool = True) -> list:
        """Edits from the models that rated best together for this kind of edit, the likelier one first, and FIBO in
        both its modes, each with the settings it was rated with (``edit_plan.plan``). A model that fails gives way
        to the next. Nothing reaches the document until every edit is staged, so each model sees the original picture."""
        visible, selection = self.bridge._snapshot(image)
        share = 0.0
        if selection is not None and selection.getbbox() is not None:
            share = sum(level * count for level, count in enumerate(selection.histogram())) / 255 / (selection.width * selection.height)
        self._edit_share = round(share, 5)
        working, work_share = selection, share
        if local_alternative and not negative.strip() and selection is not None and 0 < share < edit_plan.WHOLE:
            from . import word_line

            try:
                line = word_line.space_for_letters(visible, selection, prompt)
                if line is not None:
                    work_share = sum(i * n for i, n in enumerate(line.histogram())) / (255 * line.width * line.height)
                    working = line
            except Exception as err:  # noqa: BLE001 - keep the exact artist mask on an uncertain line
                app.log.info("auto edit: left text selection unchanged (%s)", err)
        names = {e.id: e.name for e in app.installed_models("fill") if model_visible(app.settings, e.id, "edit")}
        plan = edit_plan.plan(prompt, work_share, set(names), working)
        if not plan:
            raise RuntimeError("None of Automatic's edit models is installed on this engine. Choose a Model and try again.")
        wanted = max(len(plan), variations) if len(plan) > 1 else variations
        kept: list[PCLayer] = []
        notes: list[str] = []
        failure: BaseException | None = None
        local = None
        local_first = False
        color_preview = False
        if local_alternative and not negative.strip() and selection is not None and 0 < share < edit_plan.WHOLE:
            from . import local_text, recolor

            # Work only on the original selection. If a known old word matched the
            # ink, fitting the new word can give a legible preview before the GPU.
            words = None
            try:
                words = local_text.request(prompt)
                method = local_text if words else recolor
                local = method.make_layer(visible, selection, prompt)
                local_first = local is not None and bool(words and words[0])
                if local is not None and not words and variations == 1 and strength in (None, 1.0):
                    # The preview stays independent of all generated alternatives.
                    color_preview = recolor.prefer_first(prompt, local, selection)
            except Exception as err:  # noqa: BLE001 - a bonus must not cost the rendered edits
                app.log.info("auto edit: skipped local alternative (%s)", err)
            if local_first or color_preview:
                offer_preview(self.state, visible, selection, local)
            if working is not selection:
                notes.append(word_line.NOTICE)
            elif words and local is not None:
                notes.append("Local text fits the new word across the spaces between the original letters.")
        found = ""
        if selection is not None and share > 0:
            # Room for the edit: the feather off the object's own rim, and a hull for a different object.
            feather = float(edit_plan.SETTINGS["auto_feather_percent"]) if edit_plan.SETTINGS["auto_feather"] else 0.0
            # A box drawn for something new is already the room it gets: only the feather moves outside it.
            found = edit_plan.shape(prompt, work_share, working)
            fitted, room = edit_plan.roomy(working, "look" if found == "spot" else found, feather)
            if fitted is not None:
                image.widened = fitted
            elif working is not selection:
                image.widened = working
            if room:
                notes.append(edit_plan.ROOM_NOTICE)
        with self.state.lock:
            self.state.stage_word = "Edit"
        # Render adjacent passes with the same weights together on a standard three-choice run.
        # Rank and seeds still belong to the original steps. Explicit extra batches retain their allocation.
        order = list(range(len(plan)))
        ranks = []
        # The loop can grow by one recovery pass if the deferred model fails.
        for position in range(len(plan) + 1):
            if position >= len(order):
                break
            if (position == 1 and len(plan) == wanted == 3 and kept
                    and plan[0].model == plan[2].model != plan[1].model):
                order[1], order[2] = 2, 1
            step = plan[order[position]]
            # The results are shared out in order: three wanted from two steps is two and one.
            left = len(order) - position
            count = (wanted - len(kept) + left - 1) // left
            if count < 1:
                break
            label = step.label or edit_plan.short_label(step.model, names.get(step.model, ""))
            self._check_document()
            with self.state.lock:
                self.state.stage = (len(kept), wanted)
            try:
                with _choices(app, **step.settings):
                    # A step may word the instruction for its model (Qwen told where a drawn box is) and run another seed.
                    # A negative seed is the panel's "random": each edit then draws its own, as every result did, so the
                    # second FIBO Replace is not -1 + OTHER_SEED, the same picture on every run.
                    offset = step.seed + (1 if position == len(plan) else 0)
                    staged = app.generative_fill(image, step.prompt or prompt, negative, count, strength,
                                                 seed + offset if seed >= 0 else seed, step.model, remove=False)
            except (GenerationCancelled, NothingSelected):
                raise
            except Exception as err:  # the next model still gets its turn
                if self.state.cancel_requested:
                    raise
                staged, failure = [], failure or err
                if position == 2 and order == [0, 2, 1] and ranks == [0, 2]:
                    # In the ranked order the last step would have received two seeds.
                    order.append(2)
                more = " Automatic tried another edit." if position + 1 < len(order) else ""
                notes.append(f"{label} could not make an edit ({describe_error(err)})." + more)
            image.pending, image.pending_group = [], ""  # held here until every edit is ready
            for layer in staged:
                layer.label = label
                ranks.append(order[position])
            kept.extend(staged)
            if staged and position + 1 < len(order) and len(kept) < wanted:
                offer_preview(self.state, visible, selection, staged[0])
        if not kept and local is None:
            raise failure or RuntimeError("No edit model made a result. Choose a Model and try again.")
        kept = [layer for _, layer in sorted(zip(ranks, kept, strict=True), key=lambda pair: pair[0])]
        if (found == "swap" and local_alternative and not negative.strip() and variations == 1
                and local is None and failure is None and strength in (None, 1.0) and share < 0.50):
            from . import edit_check

            try:
                if edit_check.prefer_second(visible, selection, plan, kept, share=share):
                    preserve = False
                    try:
                        preserve = edit_check.prefer_preserve(prompt, visible, selection, plan, kept)
                    except Exception as err:  # noqa: BLE001 - retain the leading pair's decision
                        app.log.info("auto edit: skipped material comparison (%s)", err)
                    kept[0], kept[1] = kept[1], kept[0]
                    if preserve:
                        kept.insert(0, kept.pop(2))
            except Exception as err:  # noqa: BLE001 - a failed check must never cost a rendered edit
                app.log.info("auto edit: kept planned swap order (%s)", err)
        if local is not None:
            if (kept and failure is None and not words and variations == 1 and strength in (None, 1.0)
                    and (color_preview or recolor.request(prompt))):
                try:
                    local_first = recolor.corrects_mapping(prompt, visible, local, kept[0], selection=selection)
                except Exception as err:  # noqa: BLE001 - preserve model order if the check cannot run
                    app.log.info("auto edit: skipped color comparison (%s)", err)
            image.layers.append(local)
            kept.insert(0 if local_first else len(kept), local)
        for note in notes:
            self._notice(note)
        base = re.sub(r" \(\d+\)$", "", kept[0].name)
        for index, layer in enumerate(kept):
            layer.name = base if len(kept) == 1 else f"{base} ({index + 1})"
            layer.visible = index == 0
        image.pending, image.pending_group = kept, base if len(kept) > 1 else ""
        with self.state.lock:
            self.state.stage = (0, 1)
        return kept

    # ComfyUI ----------------------------------------------------------------------------

    def comfy_preflight(self) -> dict[str, Any]:
        """What a ComfyUI download would be (Windows): its size, where it goes, and the checks
        (disk space, graphics card). ``blocked`` when it cannot run."""
        from openfill import comfy_setup

        install_dir = comfy_setup.default_install_dir()
        manifest, pre = self.app.setup_preflight(install_dir)
        chosen = manifest.chosen(pre.older_gpu, getattr(pre, "amd_build", False))
        size = comfy_setup.download_notice(chosen)
        return {
            "folder": str(install_dir),
            "size": size,
            "url": chosen.archive_url,
            "bytes": chosen.archive_size,
            "blocked": pre.blocked,
            "cpu": pre.needs_cpu_choice,
            "older_gpu": pre.older_gpu,
            "amd": bool(getattr(pre, "amd_build", False)),
            "gpu": getattr(pre, "gpu", ""),
            "text": pre.text(),
        }

    def setup_comfy(self) -> str:
        self.app._require_local_management()
        """Download and install ComfyUI's portable build (the version OpenFill for GIMP
        installs, checked against its SHA-256) as a background task. The supervisor saves the
        folder in the settings when it is done (see ``setup_progress``)."""
        from openfill import comfy_setup

        pre = self.comfy_preflight()
        if pre["blocked"]:
            raise RuntimeError(pre["text"] or "ComfyUI cannot be installed here.")
        self.setup_task = self.app.queue_comfy_setup(
            comfy_setup.default_install_dir(), bool(pre["cpu"]), bool(pre["older_gpu"]), bool(pre["amd"])
        )
        return self.setup_task

    def setup_progress(self) -> dict[str, Any] | None:
        """The ComfyUI download while it runs ({fraction, text}), its error when it failed, or
        None. When it has finished, the new folder is taken into use here."""
        from openfill import comfy_setup

        status = self.app.task_status()
        current = status.get("current") or {}
        if current.get("type") == "setup_comfy":
            state = str(current.get("state") or "")
            done, total = int(current.get("done") or 0), int(current.get("total") or 0)
            fraction = float(current.get("fraction") or comfy_setup.overall_fraction(state, done, total))
            return {"fraction": fraction, "text": setup_step_text(state, done, total)}
        task = getattr(self, "setup_task", "")
        if not task:
            return None
        last = next((h for h in status.get("history") or [] if h.get("task_id") == task), None)
        if last is None:
            return {"fraction": 0.0, "text": "Getting ready..."}
        self.setup_task = ""
        if last.get("state") != "done":
            return {"error": str(last.get("message") or last.get("state") or "the download stopped")}
        self.app.reload_settings()
        self.rescan_models()
        self.warm_up()
        return None

    # models -----------------------------------------------------------------------------

    def uninstall(self, model_id: str) -> str:
        """Delete one installed model's files (a task for the download worker). Files another
        installed model also uses stay; companion entries (the Fooocus patch) are their own
        entries and stay too. The model set active by hand falls back to the automatic choice."""
        app = self.app
        task = app.remove_model(model_id)
        if app.settings.active_model == model_id:
            app.settings.active_model = ""
            app.settings.save(app.paths.config)
        return task

    def stop_download(self, model_id: str) -> list[str]:
        """Stop downloading one model: drop its queued tasks and cancel it when it is the one
        running. Its parts (the Fooocus patch) stop too, unless another queued model needs
        them. What was downloaded stays on disk, so Download resumes it. Returns the ids
        stopped."""
        from openfill import catalog as cat

        server = self.app.server
        queued = [t for t in server.pending_tasks() if t.get("type") == "download"]
        try:
            needs = set(cat.by_id(self.app.catalog, model_id).requires_models)
        except cat.CatalogError:
            needs = set()
        others = {t.get("model_id") for t in queued} - {model_id} - needs
        for other in others:
            try:
                needs -= set(cat.by_id(self.app.catalog, other).requires_models)
            except cat.CatalogError:
                pass
        stop = {model_id} | needs
        folder = server.tasks_dir
        if folder.is_dir():
            for path in folder.glob("*.json"):
                if path.name.endswith(".running.json"):
                    continue
                try:
                    task = json.loads(path.read_text(encoding="utf-8"))
                    if task.get("type") == "download" and task.get("model_id") in stop:
                        path.unlink()
                except (OSError, ValueError):
                    pass
        current = server.task_status().get("current") or {}
        if current.get("type") == "download" and current.get("model_id") in stop:
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "cancel").write_text(str(time.time()), encoding="utf-8")
        return sorted(stop)

    def _result_view(self, image: PCImage, ids: tuple, view, *, follow=False):
        """Read tab identity, picker layers and undo state from the same editor frame."""
        from . import canvas_batch

        session = view.get("session") or {}
        inactive = "Return to the document with your results before switching pictures."
        slot = session.get("active")
        if slot != image.index and (not follow or not any(
                tab.get("index") == slot and tab.get("name") == image.name
                for tab in session.get("documents") or [])):
            raise RuntimeError(inactive)
        doc = view.get("document") or {}
        if not all(doc.get(k) is not None for k in ("history", "revision", "activeLayer", "layers", "name")):
            # Older hosts may return a reduced UI snapshot. Read the active
            # document without activating a tab, then check the session again.
            doc = self.client.run("document.inspect")
            view = self.client.call("ui.inspect")
            current = view.get("document") or {}
            if any(current.get(k, doc.get(k)) != doc.get(k) for k in ("name", "revision", "activeLayer")):
                raise RuntimeError(inactive)
            view = {**view, "document": doc}
        identity, _, active = canvas_batch._active(self.client, view)
        if identity[:2] != (slot, image.name):
            raise RuntimeError(inactive)
        rows = [r for r in canvas_batch._tree_rows(doc.get("layers") or []) if r.get("id") in ids]
        visible = {r["id"]: r.get("visible") for r in rows}
        if (len(rows) != len(ids) or len(visible) != len(ids)
                or not all(isinstance(v, bool) for v in visible.values())):
            raise RuntimeError("The result layers changed. Check the Layers panel in PhotoCraft.")
        watcher = getattr(self, "watcher", None)
        own = watcher.own_revisions(slot, image.name) if watcher is not None else 0
        history, revision = list(doc.get("history") or []), int(doc["revision"]) - own
        if slot != image.index:
            # Closing an earlier tab renumbers this one. Follow it only before
            # the first write, with a unique name (_active), all the original
            # result IDs and their group IDs, and the exact undo boundary.
            anchors = {r["id"]: (r.get("name"), r.get("parent"), r["visible"]) for r in rows}
            expected = {r.id: (r.name, r.group, r.visible) for r in self.layers}
            if (not history or history != self._expected_history or revision != self._expected_revision
                    or anchors != expected or active != ids[self.state.shown]):
                raise RuntimeError(inactive)
            image.index = slot
        return identity, active, visible, history, revision

    def _switch_result(self, image: PCImage, index: int, steps) -> None:
        """Switch committed edits or repairs. Caller holds the client sequence lock."""
        ids = tuple(layer.id for layer in self.layers)
        if None in ids or len(set(ids)) != len(ids):
            raise RuntimeError("The result layers are unavailable.")
        identity, _, visible, before, revision = self._result_view(image, ids, steps.inspect(), follow=True)
        unchanged = bool(before) and (before, revision) == (self._expected_history, self._expected_revision)
        # A partial switch must never authorize Keep or Discard to rewind the document.
        self._expected_history, self._expected_revision = [], None
        desired = {layer: layer == ids[index] for layer in ids}
        changed = [layer for layer in ids if visible[layer] != desired[layer]]
        expected = before.copy()
        # Show the new result first so a failed second write leaves artwork visible.
        for step, layer in enumerate(sorted(changed, key=desired.__getitem__, reverse=True), 1):
            view = steps.change("layer.setProps", layer=layer, visible=desired[layer])
            visible[layer] = desired[layer]
            expected.append("Layer Visibility")
            current, _, actual, history, now = self._result_view(image, ids, view)
            if (current != identity or actual != visible or now > revision + step
                    or len(history) > len(before) + step):
                raise RuntimeError("The image changed while switching results.")
            # Capped history or unfamiliar step labels cannot authorize a rewind.
            unchanged = unchanged and history == expected
        view = steps.change("layer.select", layer=ids[index])
        current, active, visible, after, final = self._result_view(image, ids, view)
        if current != identity or active != ids[index] or visible != desired:
            raise RuntimeError("The image changed while switching results.")
        for layer in self.layers:
            layer.visible = visible[layer.id]
        # Visibility changes add one history step each. Selecting the layer
        # may advance the revision without adding another history step.
        if unchanged and after == expected and len(changed) <= final - revision <= len(changed) + 1:
            self._expected_history, self._expected_revision = after, final

    def show_variation(self, index: int) -> None:
        with self._operation_lock:
            if self.busy():
                raise RuntimeError("Wait for generation to finish before picking a choice.")
            if not self.image or not (0 <= index < len(self.layers)):
                raise RuntimeError("No variations to pick from.")
            if (self._choice_kind == "fill" and isinstance(self.bridge, PhotoCraftBridge)
                    and not self.image.pending and hasattr(self.client, "sequence")):
                from .layer_steps import LayerSteps

                with self.client.sequence(), LayerSteps(self.client) as steps:
                    self._switch_result(self.image, index, steps)
            else:
                unchanged = self._unchanged_since_job()
                self.bridge.show_variation(self.image, self.layers, index)
                if unchanged:
                    self._remember_history()
                else:
                    self._expected_history = []
                    self._expected_revision = None
            with self.state.lock:
                self.state.shown = index

    def _one_step(self, image: PCImage, base: list[str] | None) -> None:
        """After a job: when it left several history steps (an expand crops the canvas, then adds
        its layers, once per round), make them one step named after the job, so one Undo takes
        it all back. Remembers the history for Keep and Discard."""
        try:
            after = self.bridge.history(image)
            if base is None or after[: len(base)] != base or len(after) == len(base):
                return
            if len(after) - len(base) > 1:
                self.bridge.collapse(image, len(base), self.state.title or "OpenFill")
                self._collapsed = True
                after = self.bridge.history(image)
            self._expected_revision = self._revision_now(image)
            self._job_base, self._expected_history = base, after
        except ControlError as err:
            self.app.log.warning("the job's steps were not made one: %s", err)

    def keep(self, which: str) -> None:
        """'selected': delete the hidden variations; 'all': keep them (hidden); 'none': delete all."""
        with self._operation_lock:
            if self.busy():
                raise RuntimeError("Wait for generation to finish before keeping or discarding choices.")
            self._keep(which)

    def _clear_choices(self) -> None:
        self.layers, self.image, self._choice_kind = [], None, ""
        self._job_base, self._expected_history, self._collapsed = [], [], False
        self._expected_revision = None
        with self.state.lock:
            self.state.variations = []
            self.state.variation_labels = []
            self.state.shown = 0
            self.state.variation_set += 1

    def _keep(self, which: str) -> None:
        if which not in ("selected", "all", "none"):
            raise ValueError("Choose Keep, Keep all, or Discard.")
        if not self.image or not self.layers:
            return
        if which == "all" or not self.bridge.has_image(self.image):
            if which == "all":
                self._log_choice(which)
            self._clear_choices()
            return
        shown = self.state.shown
        if self._unchanged_since_job():
            # Everything here works from the job's stored layers (pixels, mask, selection), not
            # from PhotoCraft's live selection, and the job is only forgotten once it worked: a
            # failure leaves the variations in the document and in the picker.
            image, base = self.image, self._job_base
            if which == "none":
                self.bridge.rewind(image, len(base))  # as if the job had not run: no step
            elif self._choice_kind != "expand" and (not self._collapsed or self._choice_kind == "fill"):
                chosen = self.layers[shown]
                try:
                    self.bridge.keep_one(image, len(base), self.layers, chosen, re.sub(r" \(\d+\)$", "", chosen.name))
                except BaseException:
                    self._remember_history()
                    raise
            else:  # an expand: its canvas stays; the hidden variations go, still one step
                for i, layer in enumerate(self.layers):
                    if i != shown and layer.id is not None:
                        self.client.run("layer.delete", layer=layer.id)
                self.bridge.collapse(image, len(base), self.state.title or "OpenFill")
        else:
            # Other document history belongs to the user. Remove only existing
            # result layers by ID, even if they were moved out of their group.
            live_ids = {layer["id"] for layer in self.bridge._flat_layers(self.image)}
            if which == "selected" and self.layers[shown].id not in live_ids:
                raise RuntimeError("The selected variation is no longer in the document.")
            for i, layer in enumerate(self.layers):
                if layer.id in live_ids and (which == "none" or i != shown):
                    self.client.run("layer.delete", layer=layer.id)
        self._log_choice(which)
        self._clear_choices()

    def _log_choice(self, which: str) -> None:
        """One line per removal or automatic edit the artist kept or discarded: the methods offered and
        the one kept. It stays in this profile and holds no pixels or prompts; the ratings behind
        Automatic can grow from it."""
        labels = [layer.label for layer in self.layers]
        if self._choice_kind != "fill" or not any(labels):
            return
        info = getattr(self, "_choice_info", None) or {}
        shown = self.state.shown
        kept = labels[shown] if which == "selected" and 0 <= shown < len(labels) else which
        row = {"t": round(time.time()), "kept": kept, "offered": labels, "automatic": bool(info.get("automatic")),
               "share": info.get("share")}
        if len(set(labels)) < len(labels) and which == "selected" and 0 <= shown < len(labels):
            row["kept_index"] = shown  # zero-based position also distinguishes two repairs with the same label
        for key in ("preview_ms", "ready_ms"):
            if key in info:
                row[key] = info[key]
        if info.get("cast"):
            row["cast"] = info["cast"]  # the shadow or reflection Remove took along with the object
        name = "edit-choices.jsonl" if info.get("edit") else "removal-choices.jsonl"
        try:
            with (self.bridge.profile / name).open("a", encoding="utf-8") as log:
                log.write(json.dumps(row) + "\n")
        except (OSError, AttributeError, TypeError):
            pass  # a note for later tuning; never worth failing a Keep

    def _remember_history(self) -> None:
        """After a Keep that failed: the document's history as it is now, so Keep can be tried
        again when the variations are still (or again) the job's last step."""
        try:
            self._expected_history = self.bridge.history(self.image)
            self._expected_revision = self._revision_now(self.image)
        except ControlError:
            self._expected_history = []
            self._expected_revision = None

    def _unchanged_since_job(self) -> bool:
        """True when the document's history is still exactly as the last job and the picker
        left it (nothing else was done since), so the job's step can be taken back."""
        if not self._expected_history or self.image is None:
            return False
        try:
            return (self.bridge.history(self.image) == self._expected_history
                    and self._revision_now(self.image) == self._expected_revision)
        except ControlError:
            return False


# What the artist is told when only the object's own edge and contact shadow beside the selection went too.
RIM_WORDS = "edge and shadow"
# The same when the shadow look-up did not run (its CAST_MISSED notice is shown too): only what the rim step took,
# so the notice does not read as if the object's shadow had been looked for and removed.
RIM_ONLY_WORDS = "edge and contact shadow"
RIM_TOLD = 0.03   # the share of the selection the rim step adds before the artist is told; under it, a texture line or two
# Why a removal went ahead without looking for the object's shadow and reflection, when the artist should know.
CAST_MISSED = {
    "off": "The selection engine is not running, so the object's shadow and reflection were not looked for. "
           "Select them too if they should go.",
    "busy": cast.BUSY,
}


def _missed(err: BaseException) -> str:
    """"off", "busy" or "" for an error that stopped the shadow look-up (see CAST_MISSED)."""
    from .wevisone import EngineBusy, EngineNotRunning, refused

    if isinstance(err, EngineNotRunning):
        return "off"
    if isinstance(err, (EngineBusy, BackendUnavailable)):
        return "busy"
    if type(err) is ComfyApiError and not err.status:
        # Not reached. Refused: the engine stopped between its health check and the questions. Otherwise a wait
        # that ran out or was interrupted: busy.
        return "off" if refused(err) else "busy"
    return ""


def _choices(app, **options):
    """The app's own choices in place of saved settings while a job runs (``App.choosing``). An app
    without it, such as a test double, runs with what it has."""
    if getattr(type(app), "choosing", None) is None:
        return contextlib.nullcontext()
    return app.choosing(**options)


def _history_holds(now: list[str], base: list[str]) -> bool:
    """Whether the history ``now`` is ``base`` as a job found it, or that with its oldest states dropped: PhotoCraft
    keeps a limited number of states (50 by default) and drops the oldest when a step is added, also the step of a
    menu pick that OpenFill's watcher takes out again. The revision, read net of those picks, tells real changes."""
    if now == base:
        return True
    dropped = len(base) - len(now)
    return 0 < dropped < len(base) and now == base[dropped:]


def selection_share(snapshot: dict[str, Any]) -> float | None:
    """The share of the picture inside the selection's bounds, from what the panels know of the document (``photocraft``):
    the most the selection can cover, known without reading it. None without a selection."""
    try:
        document, bounds = snapshot.get("document") or {}, snapshot.get("selection")
        width, height, area = int(bounds[2]), int(bounds[3]), int(document["width"]) * int(document["height"])
    except (KeyError, IndexError, TypeError, ValueError):
        return None
    if width <= 0 or height <= 0 or area <= 0:
        return None
    return min(1.0, width * height / area)


def _older_name(app, available) -> str:
    """The short name of the method ``_older_method`` gives, where it is known before the canvas is read (H3), for the
    advice to name; else "" (the colours and edges around the selection decide it)."""
    shown = H3_IMAGE_ID in available and model_visible(app.settings, H3_IMAGE_ID, "remove")
    return removal_plan.short_label(H3_IMAGE_ID) if app.settings.remote_fibo and shown else ""


def _older_method(app, available, visible, selection) -> str:
    """The method the older advice gives a selection where none of the rated methods is installed for one its size:
    H3 on an engine that shows it, else the one the colours and edges around the selection suggest (``recommend``,
    measured here on the job's own copy of the canvas instead of the panel's samples)."""
    if app.settings.remote_fibo and H3_IMAGE_ID in available:
        return H3_IMAGE_ID
    try:
        left, top, right, bottom = selection.getbbox()
        rgba = visible if visible.mode == "RGBA" else visible.convert("RGBA")   # no copy of the whole canvas for ~150 pixels

        def pixel(x, y):
            return tuple(value / 255 for value in rgba.getpixel((x, y)))

        features = selection_advice.inspect_pixels(rgba.size, (left, top, right - left, bottom - top), pixel)
    except Exception:  # noqa: BLE001 - nothing to measure: Local needs no engine and always has a repair
        return TEXTURE_REMOVAL
    return recommend(features, available, app.settings.remote_fibo)["method"]


def _joined(labels: list[str], noun: str = "repairs") -> str:
    """The panel's done line after an automatic removal or edit: which methods made the results."""
    names = [label for label in labels if label]
    if len(names) < 2:
        return ""
    count = {2: "Two", 3: "Three", 4: "Four", 5: "Five"}.get(len(names), str(len(names)))
    return f"{count} {noun}: {', '.join(names[:-1])} and {names[-1]}. Keep the {'better' if len(names) == 2 else 'best'} one."


SETUP_STEPS = {
    "verifying": "Checking the download...",
    "unpacking": "Unpacking ComfyUI (a few minutes)...",
    "nodes": "Installing the inpaint nodes...",
    "packages": "Installing packages...",
}


def setup_step_text(state: str, done: int, total: int) -> str:
    """What the ComfyUI download is doing, for the panel."""
    from openfill import catalog as cat

    if state == "downloading":
        return f"Downloading ComfyUI: {cat.human_size(done)} of {cat.human_size(total)}"
    if state == "unpacking" and total:
        return f"Unpacking ComfyUI: {cat.human_size(done)} of about {cat.human_size(total)}"
    return SETUP_STEPS.get(state, "Getting ready...")


def gimp_comfy_dirs() -> list[str]:
    """ComfyUI folders set in OpenFill for GIMP's settings (newest GIMP first)."""
    import json
    import os
    import sys
    from pathlib import Path

    home = Path.home()
    if sys.platform == "win32":
        bases = [Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming") / "GIMP"]
    elif sys.platform == "darwin":
        bases = [home / "Library" / "Application Support" / "GIMP"]
    else:
        config = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
        bases = [config / "GIMP", home / ".var" / "app" / "org.gimp.GIMP" / "config" / "GIMP"]
    found = []
    for base in bases:
        for cfg in sorted(base.glob("*/openfill/config.json"), reverse=True):
            try:
                folder = json.loads(cfg.read_text(encoding="utf-8")).get("comfy_dir")
            except (OSError, ValueError):
                continue
            if isinstance(folder, str) and folder and folder not in found:
                found.append(folder)
    return found
