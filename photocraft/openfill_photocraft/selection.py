# SPDX-License-Identifier: Apache-2.0
"""Snapshot the artist's canvas, then apply one native, undoable selection change."""

from __future__ import annotations

import base64
import io
import math
from pathlib import Path

from PIL import Image, ImageChops

from openfill.supervisor import read_json, write_json

from .bridge import PCImage
from .control import ControlError
from .selection_advice import document_key, remember_area
from .wevisone import DEFAULT_QUERY, NothingFound, WeVisOne

STALE = "The document or selection changed. Use the updated preview and try again."
# The merged copy a layered document is read through. The document watcher ignores tabs of this name (menu.SCRATCH_NAME).
COPY_NAME = "OpenFill export"
NO_COPY = "PhotoCraft did not bring up the copy the preview is read from. OpenFill tries again in a moment."
# What tells one tab from another in the session's list (its position can change when another tab closes).
TAB_IDENTITY = ("name", "path", "width", "height")
# Where a document is sampled (fractions of its width and height) to tell its merged copy from the copy of another
# tab of the same size. PhotoCraft 0.24.3 gives a composite pixel as [r, g, b, a] from 0 to 1 in every mode and depth,
# and a document and its merged copy agree within 0.009 (CMYK; 0.002 in RGB, also under faint layers; less in 16 bit).
PROBE_POINTS = (
    (0.5, 0.5),
    (0.17, 0.21),
    (0.83, 0.19),
    (0.21, 0.81),
    (0.79, 0.83),
    (0.5, 0.16),
    (0.15, 0.5),
    (0.85, 0.52),
    (0.48, 0.86),
)
# Read as well when those all show one colour (a plain or empty background), which tells one picture from no other.
PROBE_MORE = tuple(((column + 0.5) / 4, (row + 0.5) / 4) for row in range(4) for column in range(4))
PROBE_TOLERANCE = 0.03
# A copy that differs from its unchanged document this many reads in a row is not another document's (that takes a
# click in one instant): the pixels of that document cannot be compared, and its size alone is trusted from then on.
PROBE_DOUBTS = 2
OPERATIONS = {"replace": "new", "add": "add", "subtract": "subtract"}
DEFAULT_GROW_PIXELS = 4
MAX_GROW_PIXELS = 500
# These editor history commands only change the selection. Unknown steps, Undo,
# rewritten history and missed revisions take a fresh flat export.
MASK_ONLY_EDITS = {
    "Quick Selection",
    "Object Selection",
    "Magic Wand",
    "Lasso",
    "Polygonal Lasso",
    "Magnetic Lasso",
    "Rectangular Marquee",
    "Elliptical Marquee",
    "Single Row Marquee",
    "Single Column Marquee",
    "Load Selection",
    "Load Transparency",
    "Add to Selection",
    "Subtract from Selection",
    "Intersect with Selection",
    "Select All",
    "Deselect",
    "Inverse",
    "Reselect",
    "Select Subject",
    "Select Sky",
    "Focus Area",
    "Expand Selection",
    "Contract Selection",
    "Border Selection",
    "Smooth Selection",
    "Feather Selection",
    "Grow",
    "Similar",
    "Color Range",
    "Transform Selection",
}


def valid_grow_pixels(value):
    return type(value) is int and 1 <= value <= MAX_GROW_PIXELS


def saved_grow_pixels(value):
    return value if valid_grow_pixels(value) else DEFAULT_GROW_PIXELS


def key_for(index, doc):
    return document_key(
        index,
        doc.get("name"),
        doc.get("revision"),
        doc.get("width"),
        doc.get("height"),
        doc.get("selectionBounds") if doc.get("hasSelection") else None,
        doc.get("activeLayer"),
    )


def tab_size(row):
    return (row.get("width"), row.get("height"))


def copies(tabs):
    """The tabs named as the merged copy is, lowest first."""
    return sorted(tab for tab, row in tabs.items() if row.get("name") == COPY_NAME)


def newest_copy(tabs, leftovers):
    """The tab of the merged copy just made: the last of its name when there are more of them than the
    ``leftovers`` open before it. PhotoCraft adds a new tab after the others and keeps the name it is given."""
    named = copies(tabs)
    return named[-1] if len(named) > leftovers else None


def rivals(tabs, size, *not_these):
    """The rows of the tabs of ``size`` other than ``not_these``: what a copy of that size could also be a copy of."""
    return [row for tab, row in tabs.items() if tab not in not_these and tab_size(row) == size]


def same_pixels(one, other):
    """Whether two samples of the same points (``Selection._sample``) can be of one picture: every channel of every
    point agrees, as a document and its merged copy do."""
    return len(one) == len(other) and all(
        abs(a - b) <= PROBE_TOLERANCE
        for first, second in zip(one, other, strict=True)
        for a, b in zip(first, second, strict=True)
    )


def plain(sample):
    """Whether every point of a sample shows the same colour."""
    return same_pixels(sample, [sample[0]] * len(sample))


def active(client, expected):
    view = client.call("ui.inspect")
    doc = view.get("document") or {}
    if not doc:
        raise ValueError("Open an image in PhotoCraft first.")
    index = (view.get("session") or {}).get("active")
    if not expected or key_for(index, doc) != expected:
        raise ValueError(STALE)
    return index, doc


class Selection:
    def __init__(self, bridge):
        self.bridge = bridge
        self.model = WeVisOne(bridge.profile)
        self.key, self.source, self.preview = "", None, None
        self.matte_key, self.matte = "", None
        self.document, self.revision, self.history = None, None, []
        # The documents (index, path, name) whose direct PNG save answered with a warning: PhotoCraft showed a
        # notice for it, so they are read through a merged copy from then on.
        self._warned = set()
        # Documents whose merged copy is not compared with them pixel by pixel any more, and the last such
        # comparison that failed, ((document, revision), times in a row): see ``_doubt``.
        self._unsampled, self._doubted = set(), None
        self._settings_path = Path(bridge.profile) / "selection-settings.json"
        stored = read_json(self._settings_path)
        self.grow_pixels = saved_grow_pixels(stored.get("grow_pixels") if isinstance(stored, dict) else None)

    def capture(self, key, *, show_mask=False):
        client = self.bridge.client
        index, doc = active(client, key)
        has_mask = bool(doc.get("hasSelection"))
        if self.key == key and (not show_mask or self.preview["maskShown"] or not has_mask):
            return self.preview

        # The active layer is left out: choosing another layer does not change the flat picture. With the same
        # revision and history nothing else did either; new steps keep it only when they all touch the selection alone.
        document = (index, doc.get("path"), doc["name"], doc["width"], doc["height"])
        history = doc.get("history") or []
        steps = history[len(self.history) :]
        revision = doc.get("revision")
        same_pixels = (
            document == self.document
            and self.source is not None
            and self.revision is not None
            and revision == self.revision + len(steps)
            and history[: len(self.history)] == self.history
            and all(step in MASK_ONLY_EDITS for step in steps)
        )
        mask = self.matte if self.matte_key == key and has_mask else None
        if show_mask and has_mask and mask is None:
            # Older PhotoCraft versions expose the exact selection through a scratch
            # document. Only the artist's explicit overlay request takes this path.
            full, mask = self.bridge._snapshot(PCImage(self.bridge, doc["name"], index))
        elif not same_pixels:
            full = self._read_flat(index, doc)
        if same_pixels:
            source = self.source
        else:
            source = Image.new("RGB", full.size, (112, 112, 112))
            source.paste(full, mask=full.getchannel("A"))
        thumb = source.copy()
        thumb.thumbnail((720, 500), Image.Resampling.LANCZOS)
        if mask is not None:
            overlay = mask.resize(thumb.size, Image.Resampling.LANCZOS).point(lambda a: round(a * 0.48))
            thumb.paste((55, 175, 255), (0, 0, *thumb.size), overlay)
        stream = io.BytesIO()
        thumb.save(stream, "JPEG", quality=90)
        preview = {
            "key": key,
            "width": doc["width"],
            "height": doc["height"],
            "maskShown": mask is not None,
            "image": base64.b64encode(stream.getvalue()).decode("ascii"),
        }
        active(client, key)
        self.document, self.revision, self.history = document, revision, history
        self.matte_key, self.matte = key, mask
        self.key, self.source, self.preview = key, source, preview
        return preview

    def _read_flat(self, index, doc):
        """The active document's flat picture. A PNG save of a layered document flattens it and PhotoCraft shows a
        notice over the artist's work each time, so a layered one is saved through a merged copy; only a single
        layer document is saved directly (a flat PNG export leaves its tab, file and history in place)."""
        client, target = self.bridge.client, (index, doc.get("path"), doc.get("name"))
        path = self.bridge._file("preview")
        try:
            if target in self._warned or len(self.bridge._layer_rows()) != 1:
                self._save_merged_copy(index, doc, path)
                return self.bridge._read(path).convert("RGBA")
            reply = client.call("app.save", path=path)
            # At most one notice for an unusual single-layer document. A warning for another tab, one the artist
            # went to just before the save, says nothing about this one.
            if isinstance(reply, dict) and reply.get("warnings") and self._tabs()[0] == index:
                self._warned.add(target)
            return self.bridge._read(path).convert("RGBA")
        finally:
            self.bridge._forget(path)

    def _tabs(self):
        """(the tab in front, {tab index: its row in the session}) for every open tab."""
        session = self.bridge.session()
        return session.get("active"), {row.get("index"): row for row in session.get("documents") or []}

    def _sample(self, size, points):
        """The composite pixels of the tab in front at ``points`` (fractions of ``size``), each (r, g, b, a) from 0
        to 1. None when this PhotoCraft cannot be asked for them: the check they are for is then left out."""
        sample = []
        for x, y in points:
            try:
                pixel = self.bridge.client.run("document.pixel", x=int(size[0] * x), y=int(size[1] * y))
            except ControlError as error:
                if "unknown command" in str(error):
                    return None
                raise
            if (
                not isinstance(pixel, (list, tuple))
                or len(pixel) != 4
                or not all(type(v) in (int, float) for v in pixel)
            ):
                return None
            sample.append(tuple(float(v) for v in pixel))
        return sample

    def _save_merged_copy(self, index, doc, path):
        """Save a merged copy of the artist's document ``index`` to ``path`` and close the copy again.

        PhotoCraft copies and saves whichever tab is in front and cannot be told which document to copy, so the
        tab in front is checked around each step, and the copy is checked to be this document's: by its size, and
        when another open tab has that size by its pixels, read from the document before the copy and from the
        copy before it is saved. The copy is the only tab this opens, saves or closes. An artist who goes to
        another tab meanwhile stays there and the read ends as stale, so a picture that may be another document's
        is never kept for this one. Two cases are put back on this document, both a click onto another tab in
        the instant before the copy is made: onto a tab of this document's size (differing pixels do not prove
        such a click, the document may have changed instead), and onto one of several tabs that share another
        size (which of them cannot be known). Showing the artist a tab they did not choose would be worse than a
        lost click. What is left: two documents of one size that show the same at every sampled point are not
        told apart, and a document in ``_unsampled`` or a PhotoCraft without document.pixel is told by size only."""
        client = self.bridge.client
        size = (doc.get("width"), doc.get("height"))
        target = (index, doc.get("path"), doc.get("name"))

        def in_front():
            front, tabs = self._tabs()
            mine = tabs.get(index) or {}
            if front != index or mine.get("name") != doc.get("name") or tab_size(mine) != size:
                raise ValueError(STALE)
            return tabs, mine

        before, mine = in_front()
        points, probe = PROBE_POINTS, None
        sampled = bool(rivals(before, size, index))
        if sampled and target not in self._unsampled:
            probe = self._sample(size, points)
            if probe is not None and plain(probe):
                more = self._sample(size, PROBE_MORE)
                points, probe = points + PROBE_MORE, None if more is None else probe + more
            before, mine = in_front()  # still in front after those reads, right before the copy
        leftovers = len(copies(before))
        home = mine  # the tab to show again once the copy is closed
        try:
            client.run("image.duplicate", name=COPY_NAME, mergedOnly=True)
            front, tabs = self._tabs()
            copy = newest_copy(tabs, leftovers)
            if copy is None or front == index:
                raise RuntimeError(NO_COPY)  # no copy, or one that did not come to the front
            if front != copy:
                raise ValueError(STALE)  # the artist chose another tab right after
            made = tab_size(tabs[copy])
            others = rivals(tabs, made, index, copy)
            if made != size or (others and not sampled):
                # Another document's copy: of another size, or of a tab of this size that was not there a moment
                # ago. The artist went to that tab just before the copy was made; with one such tab it is the
                # one they chose, so it is the tab to show again.
                home = others[0] if len(others) == 1 else mine
                raise ValueError(STALE)
            if others and probe is not None:
                theirs = self._sample(size, points)
                if self._tabs()[0] != copy:
                    raise ValueError(STALE)  # the artist left during those reads: they say nothing about the copy
                if theirs is not None and not same_pixels(probe, theirs):
                    self._doubt(target, doc.get("revision"))
                    raise ValueError(STALE)  # not this document as it was a moment ago: nothing of it is saved
                self._doubted = None
            client.call("app.save", path=path)
            if self._tabs()[0] != copy:
                raise ValueError(STALE)  # another tab came to the front while it was saved
        finally:
            self._close_copy(leftovers, home)

    def _doubt(self, target, revision):
        """Note a copy whose pixels were not the document's. Once is a click onto another tab or a change to the
        document; PROBE_DOUBTS times in a row for the same unchanged document is a document whose copy never
        matches it, which would stop every read: that document is no longer sampled."""
        same, count = self._doubted or (None, 0)
        count = count + 1 if same == (target, revision) else 1
        self._doubted = ((target, revision), count)
        if count >= PROBE_DOUBTS:
            self._unsampled.add(target)

    def _close_copy(self, leftovers, home):
        """Close the merged copy if it is open and, when closing it is what moved PhotoCraft, show ``home`` (a
        tab's row) again. PhotoCraft closes a tab by its position only, so the copy is found by its name right
        before each close, and once more if a tab the artist closed meanwhile moved it. A tab that cannot be told
        apart is left alone. Never raises: the read's own error is the one to report."""
        try:
            front, tabs = self._tabs()
            copy, was_front = newest_copy(tabs, leftovers), False
            for _ in range(2):
                if copy is None:
                    break
                was_front = was_front or front == copy
                self.bridge._close(copy)
                front, tabs = self._tabs()
                copy = newest_copy(tabs, leftovers)
            if not was_front:
                return  # a tab the artist chose is in front: nothing moves
            same = [tab for tab, row in tabs.items() if all(row.get(k) == home.get(k) for k in TAB_IDENTITY)]
            target = home.get("index") if home.get("index") in same else same[0] if len(same) == 1 else None
            if target is not None and front != target:
                self.bridge.client.run("document.activate", document=target)
        except ControlError:
            pass

    def validate(self, params):
        action = params.get("action")
        _, doc = active(self.bridge.client, params.get("key"))
        if action == "grow":
            if not doc.get("hasSelection"):
                raise ValueError("Make a selection before growing it.")
            pixels = params.get("pixels")
            if not valid_grow_pixels(pixels):
                raise ValueError(f"Choose a whole number from 1 to {MAX_GROW_PIXELS} pixels.")
            return
        if action not in ("click", "box", "describe") or params.get("operation", "replace") not in OPERATIONS:
            raise ValueError("Choose a valid selection action.")
        if type(params.get("whole", True)) is not bool:
            raise ValueError("Attached parts must be on or off.")
        if self.key != params.get("key") or self.source is None:
            raise ValueError(STALE)
        query = params.get("query", "")
        if not isinstance(query, str) or len(query) > 500 or (action == "describe" and not query.strip()):
            raise ValueError("Describe what to select in 1–500 characters.")
        if action == "click":
            point = params.get("point")
            if (
                not isinstance(point, (list, tuple))
                or len(point) != 2
                or not all(type(p) in (int, float) and math.isfinite(p) and 0 <= p < 1 for p in point)
            ):
                raise ValueError("Click inside the image preview.")
        if action == "box":
            box = params.get("box")
            if (
                not isinstance(box, (list, tuple))
                or len(box) != 4
                or not all(type(p) in (int, float) and 0 <= p <= 1 for p in box)
                or box[0] == box[2]
                or box[1] == box[3]
            ):
                raise ValueError("Drag a box around the object in the image preview.")
        if params.get("operation") == "subtract" and not doc.get("hasSelection"):
            raise ValueError("Make a selection before subtracting from it.")

    def remember_import(self, index, doc, mask):
        """Only cache the mask for the single new selection step, never a later stroke."""
        try:
            updated = self.bridge.client.run("document.inspect", document=index)
        except ControlError:
            return  # The import itself already succeeded.
        if (updated.get("revision") == doc.get("revision", 0) + 1 and updated.get("hasSelection")
                and all(updated.get(field) == doc.get(field) for field in ("name", "width", "height", "activeLayer"))):
            self.matte_key, self.matte = key_for(index, updated), mask
            remember_area(self.bridge, index, updated, mask)

    def run(self, app, params, progress, cancel, begin_commit):
        self.validate(params)
        key, action = params["key"], params["action"]
        client = self.bridge.client
        if action == "grow":
            begin_commit()
            active(client, key)
            pixels = params["pixels"]
            client.run("select.modify.expand", radius=pixels)
            message = f"Selection grew by {pixels} px."
            if pixels != self.grow_pixels:
                try:
                    write_json(self._settings_path, {"grow_pixels": pixels})
                except OSError:
                    return f"{message} Could not save this amount for next time."
                self.grow_pixels = pixels
            return message
        progress(0.05, "Finding the object with WeVisOne-VL…")
        described = params.get("query", "").strip()
        point = params.get("point") if action == "click" else None
        box = params["box"] if action == "box" else None
        unused = False
        try:
            mask = self.model.mask(app, self.source, described or DEFAULT_QUERY, point, progress, cancel, box=box)
        except NothingFound:
            if not described or action == "describe":
                raise
            # The field keeps its text after a description was used: the click or the box says what is meant now.
            progress(0.1, "Nothing there matches the description. Looking for any object…")
            mask = self.model.mask(app, self.source, DEFAULT_QUERY, point, progress, cancel, box=box)
            unused = True
        index, doc = active(client, key)
        size = (doc["width"], doc["height"])
        if mask.size != size:
            mask = mask.resize(size, Image.Resampling.BILINEAR)
        operation = OPERATIONS[params.get("operation", "replace")] if doc.get("hasSelection") else "new"
        with_parts = missed = False
        # Subtract trims a part away: what the model counts as attached to that part is no part of the trim.
        if params.get("whole", True) and operation != "subtract" and self.source.size == size:
            # The bin's wheel, the skier's skis, the umbrella in a hand: asked for, they come along.
            progress(0.7, "Looking for parts of the object the selection left out…")
            completed = self.model.whole(app, self.source, mask, described if action == "describe" else "", cancel)
            with_parts, mask = completed is not mask, completed
            missed = not with_parts and getattr(self.model, "parts_missed", False)
        guide = Image.new("RGBA", size, "white")
        guide.putalpha(mask)
        begin_commit()
        active(client, key)
        scratch, layer = self.bridge._open(guide, "mask")
        try:
            # Opening the scratch tab is deliberate. Do not redirect the result if the artist
            # has since changed the target, or switched away from our scratch tab.
            if (
                self.bridge.session().get("active") != scratch
                or key_for(index, client.run("document.inspect", document=index)) != key
            ):
                raise ValueError(STALE)
            client.run("document.activate", document=index)
            active(client, key)
            client.run(
                "select.loadSelection", channel="transparency", document=scratch, layer=layer, operation=operation
            )
            # A stroke after the import must never acquire the model's old overlay.
            known_mask = mask if operation == "new" else None
            if operation != "new" and self.matte_key == key and self.matte is not None:
                combine = ImageChops.lighter if operation == "add" else ImageChops.subtract
                known_mask = combine(self.matte, mask)
            if known_mask is not None:
                self.remember_import(index, doc, known_mask)
        finally:
            self.bridge._close(scratch)
        message = {
            "new": "Object selected.",
            "add": "Added to the selection.",
            "subtract": "Subtracted from the selection.",
        }[operation][:-1] + (", with its attached parts." if with_parts else ".")
        if unused:
            message += " Nothing there matched the description, so it was not used."
        if missed:
            message += " The engine was too busy to look for attached parts."
        return message
