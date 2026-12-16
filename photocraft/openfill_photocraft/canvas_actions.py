# SPDX-License-Identifier: Apache-2.0
"""Document-checked PhotoCraft commands for the floating canvas controls."""

from __future__ import annotations

from .selection import MAX_GROW_PIXELS, active, valid_grow_pixels

_COMMANDS = {
    "undo": "history.undo",
    "redo": "history.redo",
    "fit": "view.fitOnScreen",
    "actual": "view.actualPixels",
    "zoom_in": "view.zoomIn",
    "zoom_out": "view.zoomOut",
    "edges": "view.show.selectionEdges",
    "screen": "view.screenMode.cycle",
}
_BRUSHES = ("add", "subtract")


def _check_ready(service, document_key: str) -> None:
    if not document_key:
        raise ValueError("Open an image in PhotoCraft first.")
    if service.busy():
        raise RuntimeError("Wait for the current operation to finish.")
    if service.layers:
        raise RuntimeError("Keep or discard the current choices first.")


def run_editor(service, action: str, document_key: str) -> None:
    """Run from a worker. Reject stale clicks instead of queueing them behind a job."""
    if action not in _COMMANDS and action not in _BRUSHES:
        raise ValueError("Unknown canvas action.")
    if not service._operation_lock.acquire(blocking=False):
        raise RuntimeError("OpenFill is using the canvas. Try again in a moment.")
    try:
        _check_ready(service, document_key)
        client = service.client
        _, document = active(client, document_key)
        if action in _BRUSHES:
            if action == "subtract" and not document.get("hasSelection"):
                raise ValueError("Make a selection before subtracting from it.")
            # Never fall back to the ordinary Brush or Eraser, which change artwork.
            client.run("tools.select.selectionBrush")
            client.call("ui.set", selectionBrush={"mode": action})
        else:
            client.run(_COMMANDS[action])
    finally:
        service._operation_lock.release()


def grow_selection(service, document_key: str, pixels: int) -> None:
    """Use the existing undoable Grow job. Service.start locks and checks the live key."""
    if not valid_grow_pixels(pixels):
        raise ValueError(f"Enter a whole number from 1 to {MAX_GROW_PIXELS} pixels.")
    _check_ready(service, document_key)
    service.start("select", {"action": "grow", "key": document_key, "pixels": pixels})
