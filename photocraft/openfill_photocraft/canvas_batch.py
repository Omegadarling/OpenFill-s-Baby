# OpenFill for PhotoCraft
# SPDX-License-Identifier: Apache-2.0
"""Short-lived links from Generate thumbnails to the exact delivered layers."""

from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass

from .layer_steps import LayerSteps
from .selection import key_for

_CHANGED = "The image or layers changed. Use PhotoCraft’s Layers panel to switch pictures."


@dataclass(frozen=True)
class Batch:
    document: tuple
    key: str
    layers: tuple
    shown: int


def _active(client, view=None):
    if view is None:
        view = client.call("ui.inspect")
    session = view.get("session") or {}
    index = session.get("active")
    doc = view.get("document") or {}
    name = doc.get("name")
    tabs = [tab for tab in session.get("documents") or [] if tab.get("name") == name]
    if (index is None or not name or len(tabs) != 1 or tabs[0].get("index") != index
            or doc.get("revision") is None or doc.get("activeLayer") is None):
        raise ValueError(_CHANGED)
    tab = tabs[0]
    identity = (index, name, tab.get("path"), tab.get("id"), doc.get("width"), doc.get("height"))
    return identity, key_for(index, doc), doc["activeLayer"]


def _tree_rows(rows, parent=None):
    for row in rows:
        yield {**row, "parent": row.get("parent", parent)}
        if row.get("children"):
            yield from _tree_rows(row["children"], row["id"])


def _read(client, ids, document, key=None, *, transition=None, view=None):
    if view is None:
        view = client.call("ui.inspect")
    identity, current, active = _active(client, view)
    if identity[:len(document)] != document or (key is not None and key != current):
        raise ValueError(_CHANGED)
    # The editor supplies the active tab, revision and layer tree together.
    # Fall back to a separate list and a second identity check on older hosts.
    tree = view["document"].get("layers") or []
    matches = [r for r in _tree_rows(tree) if r.get("id") in ids]
    found = {r["id"]: r for r in matches}
    if len(matches) != len(found):
        raise ValueError(_CHANGED)
    separate = len(found) != len(ids) or any("name" not in r or "visible" not in r for r in matches)
    if separate:
        rows = client.run("layer.list", flat=True, document=identity[0])["layers"]
        found = {r["id"]: r for r in rows if r.get("id") in ids}
    if len(found) != len(ids) or active not in ids:
        raise ValueError(_CHANGED)
    layers = tuple((i, found[i].get("name"), found[i].get("parent")) for i in ids)
    visible = tuple(found[i].get("visible") for i in ids)
    if any(not isinstance(v, bool) for v in visible) or (separate and (identity, current, active) != _active(client)):
        raise ValueError(_CHANGED)
    if transition is not None:
        previous, expected = transition
        # A successful reply alone doesn't mean the visibility change landed.
        # Never hide the old picture until its replacement is actually visible.
        if layers != previous.layers or visible != tuple(i in expected for i in range(len(ids))):
            raise ValueError(_CHANGED)
        return
    if visible.count(True) != 1:
        raise ValueError(_CHANGED)
    shown = visible.index(True)
    if ids[shown] != active:
        raise ValueError(_CHANGED)
    return Batch(identity, current, layers, shown)


def capture(service, image, ids):
    if (not 2 <= len(ids) <= 5 or len(set(ids)) != len(ids)
            or any(type(i) is not int for i in ids)):
        return None
    return _read(service.client, ids, (image.index, image.name))


def switch(service, batch, choice):
    """Run off Tk. Never activate a document, reconstruct a stack, or delete a layer."""
    if not service._operation_lock.acquire(blocking=False):
        raise ValueError("Wait for OpenFill to finish before switching pictures.")
    try:
        if service.busy() or service.layers:
            raise ValueError("Finish the current operation before switching pictures.")
        if getattr(service, "_canvas_batch", None) is not batch or not 0 <= choice < len(batch.layers):
            raise ValueError(_CHANGED)
        ids = tuple(row[0] for row in batch.layers)
        client = service.client
        with getattr(client, "sequence", nullcontext)(), LayerSteps(client) as steps:
            if _read(client, ids, batch.document, batch.key, view=steps.inspect()) != batch:
                raise ValueError(_CHANGED)
            if choice == batch.shown:
                return batch
            # PhotoCraft permits a document on layer.list but not setProps or select.
            # _read checks the active tab. Recheck before every later change.
            # Show first so even a partial failure leaves visible artwork.
            view = steps.change("layer.setProps", layer=ids[choice], visible=True)
            _read(client, ids, batch.document, transition=(batch, (batch.shown, choice)), view=view)
            view = steps.change("layer.setProps", layer=ids[batch.shown], visible=False)
            _read(client, ids, batch.document, transition=(batch, (choice,)), view=view)
            view = steps.change("layer.select", layer=ids[choice])
            updated = _read(client, ids, batch.document, view=view)
        if updated.layers != batch.layers or updated.shown != choice:
            raise ValueError(_CHANGED)
        service._canvas_batch = updated
        return updated
    finally:
        service._operation_lock.release()
