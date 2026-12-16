# OpenFill for PhotoCraft
# SPDX-License-Identifier: Apache-2.0
"""Submit Canvas choices through the guarded job service."""

from .canvas_work import CanvasRequest
from .edit_plan import AUTO_EDIT


def submit(ws, margins=None):
    bar, mode = ws.bar, ws.mode
    service = bar.service
    if not ws.active or ws.pending or service.busy() or bar.tab.get() != ws._tab():
        return
    if service.layers and (mode not in ("remove", "fill") or service._choice_kind != "fill"):
        ws.notice("Keep or discard the current results first.")
        return
    if mode == "remove":
        bar.generate(canvas=True)
        ws.sync()
        return
    if mode not in ws.drafts:
        return
    if bar.go.disabled:
        ws.notice("Check the model and reference settings before running.")
        return
    pc = bar.watcher.snapshot()
    if (not pc.get("connected") or pc.get("waiting") or (pc.get("documentKey") or "") != ws.document_key
            or pc.get("selectionKey") != ws.selection_key):
        ws.notice("The document changed. Check the current image and try again.")
        return
    prompt = ws.drafts[mode].get().strip()
    params = {"model": bar._model(), "prompt": prompt, "variations": bar.variation_count(mode),
              "negative": "", "seed": -1, **ws.settings[mode]}
    facts = bar.refresher.get()
    if "source" in facts:
        params["engineSource"] = facts["source"]
    request = CanvasRequest(document=ws.document_key)
    kind = mode
    if mode == "generate":
        if not prompt:
            ws.notice("Describe the picture you want to generate.")
            return
        request.new_image = ws.target == "image" or not pc.get("document")
        if request.new_image:
            try:
                params.update(bar.creation_params(prompt))
            except ValueError as err:
                ws.notice(str(err))
                return
        if service.reference_rows(mode):
            params["useReferences"] = True
    elif mode == "fill":
        if not pc.get("selection"):
            ws.notice("Make a selection or Select All to edit the whole image.")
            return
        # + More continues past the existing edit layers. Keep the original seed
        # in Advanced for a fresh run, and leave random seeds to the engine.
        if service.layers and params["seed"] >= 0:
            params["seed"] = (params["seed"] + len(service.layers)) % (1 << 32)
        if bar._reference_options(facts)[0] and service.reference_rows():
            params["useReferences"] = True
        if not service.app_for("fill").settings.remote_fibo:
            params.setdefault("strength", 1.0)
    elif mode == "expand":
        if not pc.get("document") or not margins or not any(margins):
            ws.notice("Open an image and choose the margins to expand.")
            return
        if service.app_for("fill").settings.remote_fibo:
            # The shared engine's band planner works on an empty selection around the image.
            kind = "fill"
            request.margins = tuple(margins)
            params["model"] = AUTO_EDIT
            params["prompt"] = prompt or "outpaint"
        else:
            left, top, right, bottom = margins
            params.update(left=left, top=top, right=right, bottom=bottom)
    params["_canvas_request"] = request
    try:
        if mode != "generate":
            values = bar.settings_view.generation_options()
            if values is None:
                ws.panel("generation")
                ws.notice("Check generation settings before continuing.")
                return
            if values:
                params["generation_settings"] = values
        service.start(kind, params)
    except Exception as err:  # noqa: BLE001 - service reports setup and stale-document errors here
        ws.notice(str(err))
        return
    if mode != "generate":
        bar.settings_view.generation_submitted()
    bar._remember(prompt)
    bar._save_prefs()
    bar._say("")
    ws.sync()
