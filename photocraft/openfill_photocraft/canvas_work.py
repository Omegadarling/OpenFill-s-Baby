# OpenFill for PhotoCraft
# SPDX-License-Identifier: Apache-2.0
"""Internal requests from the native Canvas bar. Never accept these flags from JSON."""

from dataclasses import dataclass


@dataclass
class CanvasRequest:
    new_image: bool = False
    margins: tuple[int, int, int, int] | None = None
    document: str = ""


def get_request(params):
    item = params.get("_canvas_request")
    return item if isinstance(item, CanvasRequest) else None


def render(service, image, app, params, seed, variations, model, request):
    """Use the existing outpaint planner on a larger memory canvas before touching PhotoCraft."""
    from PIL import Image

    from openfill import geometry

    from .bridge import PCImage

    class Draft(PCImage):
        def _inspect(self):
            return {"width": width, "height": height, "hasSelection": True}

    margins = request.margins
    if len(margins) != 4 or not any(margins) or any(
            type(v) is not int or (v != 0 and not 8 <= v <= geometry.EXPAND_LIMIT) for v in margins):
        raise ValueError("Check the expansion margins.")
    if not service._outpaint_model(app, model):
        raise RuntimeError("No enabled outpainting model is available. Check the Edit engine and models.")
    service._check_document()
    visible, _ = service.bridge._snapshot(image)
    lft, top, right, bottom = margins
    width, height = visible.width + lft + right, visible.height + top + bottom
    if geometry.fit_expand_margins(margins, visible.width, visible.height) != margins:
        raise ValueError("The requested canvas exceeds the expansion limit. Reduce the margins.")
    draft = Draft(service.bridge, image.name, image.index)
    draft.rgb_profile = image.rgb_profile
    full = Image.new("RGBA", (width, height))
    full.paste(visible, (lft, top))
    chosen = Image.new("L", full.size, 255)
    chosen.paste(0, (lft, top, lft + visible.width, top + visible.height))
    draft._snapshot = (service.bridge._revision(image), full, chosen)
    service._check_document()
    layers = service._outpaint(draft, app, params, seed, variations, model)
    if not layers or not draft.pending:
        raise RuntimeError("Could not plan an expansion for this frame. Try larger margins.")
    return draft


def commit_frame(bridge, image, draft, margins):
    """Only called beyond the normal revision, cancellation and commit checks."""
    lft, top = margins[:2]
    if image.pending:
        raise RuntimeError("Review the pending layers before expanding.")
    bridge.resize_canvas(image, draft.get_width(), draft.get_height(), lft, top)
    image.layers.extend(draft.pending)
    image.pending, image.pending_group = draft.pending, draft.pending_group
    try:
        bridge.finish(image)
    except Exception as err:
        # The user may already have edited the new canvas. Never blindly undo their work.
        raise RuntimeError(
            "The canvas grew, but PhotoCraft could not finish adding the result. "
            "Check the layers and History before trying again. Undo the resize if needed."
        ) from err
