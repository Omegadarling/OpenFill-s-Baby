# SPDX-License-Identifier: Apache-2.0
"""Reads of the artist's picture that PhotoCraft shows no notice for.

A PNG save of a layered document flattens it, and PhotoCraft answers with a warning and shows a notice over the
artist's work. Select's preview (``Selection.capture``), More results (``PhotoCraftBridge._read_snapshot`` with
excluded layers) and Generate's selection (``PhotoCraftBridge.capture_selection``) read through a merged copy instead,
or save only a mask, or do not read at all when the picture cannot have changed."""

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "photocraft"), str(ROOT / "gimp-openfill")]

from openfill_photocraft.bridge import PCImage, PhotoCraftBridge  # noqa: E402
from openfill_photocraft.control import ControlError  # noqa: E402
from openfill_photocraft.selection import (  # noqa: E402
    COPY_NAME,
    NO_COPY,
    PROBE_DOUBTS,
    PROBE_MORE,
    PROBE_POINTS,
    STALE,
    Selection,
    key_for,
    plain,
    same_pixels,
)
from PIL import Image, ImageDraw  # noqa: E402

SIZE = (64, 48)
FLATTENED = "1 layer(s) flattened; layers, masks and blend modes are not kept"


class Doc:
    """One PhotoCraft tab. ``kind`` says what opened it: "artist", "copy" (a layered duplicate), "merged" (a merged
    duplicate) or "mask" (a channel duplicated into a new document)."""

    def __init__(self, name, layers, kind="artist", selection=None, picture=None, size=SIZE, mode="Rgb"):
        self.name, self.kind, self.path = name, kind, f"C:/art/{name}" if kind == "artist" else None
        self.size, self.mode = size, mode
        self.layers = layers  # bottom first: {"id", "name", "visible", "color"}
        self.selection = selection  # "L" image or None
        self.picture = picture  # set for a merged or mask document
        self.channels = {}
        self.history, self.revision, self.active_layer = ["Open"], 1, layers[-1]["id"] if layers else None

    def composite(self):
        if self.picture is not None:
            return self.picture.copy()
        out = Image.new("RGBA", self.size, (0, 0, 0, 0))
        for layer in self.layers:
            if layer["visible"]:
                out.paste(Image.new("RGBA", self.size, layer["color"]), (0, 0))
        return out


class FakePhotoCraft:
    """The control client as the bridge and Selection use it: ``call`` for app.* and ui.*, ``run`` for engine commands.
    Every call is logged with the document in front at the time."""

    def __init__(self, exchange, layers=2, selection=None, warn_single=False):
        self.exchange = Path(exchange)
        colors = [(30, 60, 200, 255), (220, 30, 30, 255), (30, 200, 60, 255)]
        rows = [{"id": i + 1, "name": f"Layer {i + 1}", "visible": True, "color": colors[i]} for i in range(layers)]
        self.docs = [Doc("photo.png", rows, selection=selection)]
        self.active = 0
        self.log = []
        self.warn_single = warn_single  # an unusual single-layer document whose PNG save still warns
        self.fail_save_on = None  # a document kind whose save fails
        self.no_pixels = False  # an older PhotoCraft without document.pixel
        self.unfaithful = False  # a document whose merged copy shows other pixels than it does
        self.ids = iter(range(100, 10_000))

    @property
    def artist(self):
        return self.docs[0]

    def front(self):
        return self.docs[self.active]

    def view(self, doc):
        bounds = doc.selection.getbbox() if doc.selection is not None else None
        return {
            "name": doc.name,
            "path": doc.path,
            "width": doc.size[0],
            "height": doc.size[1],
            "revision": doc.revision,
            "mode": doc.mode,
            "depth": 8,
            "history": list(doc.history),
            "hasSelection": bounds is not None,
            "selectionBounds": [bounds[0], bounds[1], bounds[2] - bounds[0], bounds[3] - bounds[1]] if bounds else None,
            "activeLayer": doc.active_layer,
        }

    def saves(self):
        return [entry for entry in self.log if entry[0] == "app.save"]

    def calls(self, name):
        return [entry for entry in self.log if entry[0] == name]

    # the protocol ------------------------------------------------------------------------------

    def call(self, method, **params):
        self.log.append((method, params, self.active, self.front().kind))
        if method == "ui.inspect":
            documents = [
                {
                    "index": i,
                    "name": d.name,
                    "path": d.path,
                    "revision": d.revision,
                    "width": d.size[0],
                    "height": d.size[1],
                    "dirty": d.kind != "artist",
                }
                for i, d in enumerate(self.docs)
            ]
            return {"session": {"active": self.active, "documents": documents}, "document": self.view(self.front())}
        if method == "app.save":
            doc = self.front()
            if self.fail_save_on == doc.kind:
                raise ControlError("disk full")
            doc.composite().save(self.exchange / params["path"])
            layered = doc.picture is None and len(doc.layers) > 1
            warns = layered or (self.warn_single and doc.kind == "artist")
            return {"warnings": [FLATTENED] if warns else []}
        raise AssertionError(f"unexpected call {method}")

    def run(self, command, **params):
        self.log.append((command, params, self.active, self.front().kind))
        doc = self.front()
        if command == "document.inspect":
            return self.view(self.docs[params["document"]] if "document" in params else doc)
        if command == "document.activate":
            self.active = int(params["document"])
            return {}
        if command == "image.duplicate":
            if params.get("mergedOnly"):
                copy = Doc(
                    params["name"],
                    [{"id": next(self.ids), "name": "Merged", "visible": True, "color": None}],
                    "merged",
                    picture=doc.composite(),
                    size=doc.size,
                    mode=doc.mode,
                )
            else:
                copy = Doc(
                    params["name"],
                    [dict(row, id=next(self.ids)) for row in doc.layers],
                    "copy",
                    size=doc.size,
                    mode=doc.mode,
                )
            self.docs.append(copy)  # after the other tabs, under the name it was given, and in front
            self.active = len(self.docs) - 1
            return {"document": self.active, "name": copy.name}
        if command == "document.pixel":
            if self.no_pixels:
                raise ControlError("engine.execute: unknown command `document.pixel`")
            pixel = [value / 255 for value in doc.composite().getpixel((params["x"], params["y"]))]
            return [1 - pixel[0], *pixel[1:]] if self.unfaithful and doc.kind == "merged" else pixel
        if command == "layer.list":
            return {"layers": [{"id": row["id"], "name": row["name"]} for row in doc.layers]}
        if command == "layer.setProps":
            next(row for row in doc.layers if row["id"] == params["layer"])["visible"] = params["visible"]
            return {}
        if command == "select.saveSelection":
            self.docs[params["document"]].channels[params["name"]] = doc.selection.copy()
            return {}
        if command == "channel.duplicate":
            assert params["document"] == "new"
            mask = doc.channels[params["channel"]]
            self.docs.append(
                Doc(
                    params["name"],
                    [{"id": next(self.ids), "name": "Mask", "visible": True, "color": None}],
                    "mask",
                    picture=mask,
                )
            )
            self.active = len(self.docs) - 1
            return {}
        if command == "file.close":
            closed = params["document"]
            if not 0 <= closed < len(self.docs):
                raise ControlError("no active document")
            del self.docs[closed]
            if closed == self.active:
                self.active = len(self.docs) - 1  # PhotoCraft shows the last tab, not the one the copy was made of
            elif closed < self.active:
                self.active -= 1
            return {}
        raise AssertionError(f"unexpected command {command}")

    # what the artist does ---------------------------------------------------------------------

    def step(self, label):
        self.artist.history.append(label)
        self.artist.revision += 1


def chosen(box=(10, 8, 30, 24)):
    selection = Image.new("L", SIZE)
    ImageDraw.Draw(selection).rectangle(box, fill=255)
    return selection


class QuietTestCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "profile").mkdir()

    def photocraft(self, **options):
        pc = FakePhotoCraft(self.root / "exchange", **options)
        bridge = PhotoCraftBridge(pc, self.root / "exchange", self.root / "profile")
        return pc, bridge

    def assert_left_as_found(self, pc):
        self.assertEqual([doc.kind for doc in pc.docs], ["artist"])  # every scratch document closed
        self.assertEqual(pc.active, 0)  # the artist's document in front again
        self.assertEqual(list((self.root / "exchange").iterdir()), [])  # no file left behind


class SelectPreviewTests(QuietTestCase):
    def capture(self, pc, selection):
        key = key_for(pc.active, pc.view(pc.front()))
        return selection.capture(key)

    def test_a_layered_document_is_read_through_a_merged_copy(self):
        pc, bridge = self.photocraft(layers=2)
        preview = self.capture(pc, Selection(bridge))
        self.assertTrue(preview["image"])
        self.assertEqual(len(pc.calls("image.duplicate")), 1)
        self.assertTrue(pc.calls("image.duplicate")[0][1]["mergedOnly"])
        self.assertEqual(
            [entry[3] for entry in pc.saves()], ["merged"]
        )  # never while the artist's document was in front
        self.assert_left_as_found(pc)

    def test_a_single_layer_document_is_saved_directly(self):
        pc, bridge = self.photocraft(layers=1)
        self.capture(pc, Selection(bridge))
        self.assertEqual([entry[3] for entry in pc.saves()], ["artist"])
        self.assertEqual(pc.calls("image.duplicate"), [])
        self.assert_left_as_found(pc)

    def test_a_direct_save_that_warned_sends_the_next_read_through_a_copy(self):
        pc, bridge = self.photocraft(layers=1, warn_single=True)
        selection = Selection(bridge)
        self.capture(pc, selection)
        self.assertEqual([entry[3] for entry in pc.saves()], ["artist"])
        pc.step("Brush Tool")
        self.capture(pc, selection)
        self.assertEqual([entry[3] for entry in pc.saves()], ["artist", "merged"])  # one notice at most
        self.assert_left_as_found(pc)

    def test_choosing_another_layer_reads_nothing(self):
        pc, bridge = self.photocraft(layers=2)
        selection = Selection(bridge)
        first = self.capture(pc, selection)
        pc.artist.active_layer = 1  # the artist clicks the lower layer in the Layers panel
        before = len(pc.log)
        second = self.capture(pc, selection)
        new = [entry[0] for entry in pc.log[before:]]
        self.assertNotIn("app.save", new)
        self.assertNotIn("image.duplicate", new)
        self.assertNotEqual(second["key"], first["key"])
        self.assertEqual(second["image"], first["image"])

    def test_a_new_step_that_is_not_a_selection_reads_again(self):
        pc, bridge = self.photocraft(layers=2)
        selection = Selection(bridge)
        self.capture(pc, selection)
        pc.step("Lasso")  # a selection step keeps the picture
        self.capture(pc, selection)
        self.assertEqual(len(pc.saves()), 1)
        pc.step("Move")
        self.capture(pc, selection)
        self.assertEqual(len(pc.saves()), 2)
        self.assert_left_as_found(pc)

    def test_a_changed_revision_with_the_same_history_reads_again(self):
        pc, bridge = self.photocraft(layers=2)
        selection = Selection(bridge)
        self.capture(pc, selection)
        pc.artist.revision += 2  # an Undo and a new step with the same label
        self.capture(pc, selection)
        self.assertEqual(len(pc.saves()), 2)


class ArtistChangesTabTests(QuietTestCase):
    """The copy a layered document is read through takes a moment. An artist who clicks another tab meanwhile
    stays there, and the picture that may be the other document's is never kept for this one."""

    def two_documents(self, when):
        """Two of the artist's documents; they click the second one at ``when`` (a command the read sends)."""
        pc, bridge = self.photocraft(layers=2)
        pc.docs.append(Doc("other.png", [{"id": 50, "name": "Background", "visible": True, "color": (9, 9, 9, 255)}]))
        send_call, send_run = pc.call, pc.run

        def call(method, **params):
            if method == when:
                pc.active = 1
            return send_call(method, **params)

        def run(command, **params):
            done = send_run(command, **params)
            if command == when:
                pc.active = 1  # right after PhotoCraft did it
            return done

        pc.call, pc.run = call, run
        return pc, Selection(bridge)

    def assert_the_artist_stays_and_nothing_is_kept(self, pc, selection):
        self.assertEqual([doc.name for doc in pc.docs], ["photo.png", "other.png"])  # the copy is closed
        self.assertEqual(pc.active, 1)  # the tab the artist chose is still in front
        self.assertEqual([entry for entry in pc.calls("document.activate") if entry[1]["document"] == 0], [])
        self.assertEqual((selection.key, selection.source, selection.preview), ("", None, None))

    def test_a_click_on_another_tab_just_before_the_save_is_not_undone(self):
        pc, selection = self.two_documents("app.save")
        key = key_for(0, pc.view(pc.docs[0]))
        with self.assertRaisesRegex(ValueError, STALE):
            selection.capture(key)
        self.assert_the_artist_stays_and_nothing_is_kept(pc, selection)

    def test_a_click_on_another_tab_right_after_the_copy_is_made_saves_nothing(self):
        pc, selection = self.two_documents("image.duplicate")
        key = key_for(0, pc.view(pc.docs[0]))
        with self.assertRaisesRegex(ValueError, STALE):
            selection.capture(key)
        self.assertEqual(pc.saves(), [])
        self.assert_the_artist_stays_and_nothing_is_kept(pc, selection)

    def test_a_copy_that_was_never_made_is_an_error_and_the_artists_document_is_not_saved(self):
        pc, bridge = self.photocraft(layers=2)
        send = pc.run
        pc.run = lambda command, **params: {} if command == "image.duplicate" else send(command, **params)
        selection = Selection(bridge)
        with self.assertRaisesRegex(RuntimeError, NO_COPY):
            selection.capture(key_for(0, pc.view(pc.artist)))
        self.assertEqual(pc.saves(), [])
        self.assertEqual(pc.calls("file.close"), [])  # nothing of the artist's is closed
        self.assert_left_as_found(pc)

    def test_a_read_nobody_interrupts_puts_the_artists_document_back_in_front(self):
        pc, bridge = self.photocraft(layers=2)
        pc.docs.append(Doc("other.png", [{"id": 50, "name": "Background", "visible": True, "color": (9, 9, 9, 255)}]))
        selection = Selection(bridge)
        preview = selection.capture(key_for(0, pc.view(pc.artist)))
        self.assertTrue(preview["image"])
        self.assertEqual(([doc.name for doc in pc.docs], pc.active), (["photo.png", "other.png"], 0))


def before(pc, when, action, times=1, nth=1):
    """Have ``action`` run right before PhotoCraft handles the call or command ``when``, from its ``nth`` time on
    and ``times`` times: what the artist, or a failure, does in the moment between two of the read's steps."""
    send_call, send_run, left, seen = pc.call, pc.run, [times], [0]

    def fire(name):
        if name != when:
            return
        seen[0] += 1
        if seen[0] >= nth and left[0]:
            left[0] -= 1
            action()

    def call(method, **params):
        fire(method)
        return send_call(method, **params)

    def run(command, **params):
        fire(command)
        return send_run(command, **params)

    pc.call, pc.run = call, run


class CopyOfTheRightDocumentTests(QuietTestCase):
    """PhotoCraft copies whichever tab is in front and cannot be told which document to copy. A click on another
    tab in the moment before the copy is made must not leave that tab's picture kept for this document."""

    def documents(self, size=SIZE, mode="Rgb"):
        """The layered photo.png in front and, unless ``size`` is None, a second document of that size."""
        pc, bridge = self.photocraft(layers=2)
        pc.artist.mode = mode
        if size:
            pc.docs.append(
                Doc(
                    "other.png", [{"id": 50, "name": "Background", "visible": True, "color": (9, 9, 9, 255)}], size=size
                )
            )
        return pc, Selection(bridge)

    def assert_nothing_kept(self, selection):
        self.assertEqual((selection.key, selection.source, selection.preview), ("", None, None))

    def pixels_read(self, pc):
        """The kind of document in front for each document.pixel call."""
        return [entry[3] for entry in pc.calls("document.pixel")]

    @staticmethod
    def dotted(*dots, size=SIZE):
        """A transparent canvas with a blue dot at each of ``dots`` (fractions of the canvas)."""
        picture = Image.new("RGBA", size, (0, 0, 0, 0))
        for x, y in dots:
            picture.putpixel((int(size[0] * x), int(size[1] * y)), (0, 0, 255, 255))
        return picture

    def test_a_click_just_before_the_copy_onto_a_tab_of_another_size_is_not_undone(self):
        pc, selection = self.documents(size=(100, 80))
        before(pc, "image.duplicate", lambda: setattr(pc, "active", 1))
        with self.assertRaisesRegex(ValueError, STALE):
            selection.capture(key_for(0, pc.view(pc.docs[0])))
        self.assertEqual([doc.name for doc in pc.docs], ["photo.png", "other.png"])  # the copy is closed
        self.assertEqual(pc.active, 1)  # the tab the artist chose
        self.assertEqual([entry for entry in pc.calls("document.activate") if entry[1]["document"] == 0], [])
        self.assertEqual(pc.saves(), [])  # the other document's copy was never saved
        self.assertEqual(pc.calls("document.pixel"), [])  # its size alone said whose copy it was
        self.assert_nothing_kept(selection)

    def test_with_several_tabs_of_that_other_size_the_artist_is_put_back_and_nothing_is_saved(self):
        pc, selection = self.documents(size=(100, 80))
        pc.docs.append(
            Doc(
                "third.png",
                [{"id": 60, "name": "Background", "visible": True, "color": (5, 5, 5, 255)}],
                size=(100, 80),
            )
        )
        before(pc, "image.duplicate", lambda: setattr(pc, "active", 1))
        with self.assertRaisesRegex(ValueError, STALE):
            selection.capture(key_for(0, pc.view(pc.docs[0])))
        self.assertEqual(([doc.name for doc in pc.docs], pc.active), (["photo.png", "other.png", "third.png"], 0))
        self.assertEqual(pc.saves(), [])
        self.assert_nothing_kept(selection)

    def test_a_click_just_before_the_copy_onto_a_tab_of_the_same_size_keeps_and_saves_nothing(self):
        for mode in ("Rgb", "Cmyk", "Grayscale"):  # the pixels are compared as PhotoCraft gives them, in any mode
            with self.subTest(mode=mode):
                pc, selection = self.documents(mode=mode)
                before(pc, "image.duplicate", lambda pc=pc: setattr(pc, "active", 1))
                with self.assertRaisesRegex(ValueError, STALE):
                    selection.capture(key_for(0, pc.view(pc.docs[0])))
                self.assertEqual([doc.name for doc in pc.docs], ["photo.png", "other.png"])
                points = len(PROBE_POINTS) + len(PROBE_MORE)  # a plain picture: the further points are read too
                self.assertEqual(self.pixels_read(pc), ["artist"] * points + ["merged"] * points)
                self.assertTrue(all(entry[2] == 0 for entry in pc.calls("document.pixel")[:points]))  # this document
                self.assertEqual(pc.saves(), [])  # found out before the save
                self.assertEqual(pc.active, 0)  # differing pixels do not prove a click: nobody is moved to a tab
                self.assert_nothing_kept(selection)

    def test_a_click_while_this_documents_pixels_are_read_copies_nothing(self):
        pc, selection = self.documents()
        before(pc, "document.pixel", lambda: setattr(pc, "active", 1), nth=5)
        with self.assertRaisesRegex(ValueError, STALE):
            selection.capture(key_for(0, pc.view(pc.docs[0])))
        self.assertEqual(pc.calls("image.duplicate"), [])
        self.assertEqual(([doc.name for doc in pc.docs], pc.active), (["photo.png", "other.png"], 1))
        self.assert_nothing_kept(selection)

    def test_a_click_while_the_copys_pixels_are_read_saves_nothing_of_the_tab_clicked(self):
        pc, bridge = self.photocraft(layers=2)
        twin = [
            {"id": 50 + i, "name": f"L{i}", "visible": True, "color": pc.artist.layers[-1]["color"]} for i in range(2)
        ]
        pc.docs.append(Doc("other.png", twin))  # the same picture: its pixels cannot give the click away
        selection = Selection(bridge)
        last = 2 * (len(PROBE_POINTS) + len(PROBE_MORE))
        before(pc, "document.pixel", lambda: setattr(pc, "active", 1), nth=last)
        with self.assertRaisesRegex(ValueError, STALE):
            selection.capture(key_for(0, pc.view(pc.docs[0])))
        self.assertEqual(pc.saves(), [])  # a flat save of that layered tab would bring up PhotoCraft's notice
        self.assertEqual(([doc.name for doc in pc.docs], pc.active), (["photo.png", "other.png"], 1))
        self.assert_nothing_kept(selection)

    def test_leaving_while_the_copys_pixels_are_read_is_not_held_against_the_document(self):
        pc, selection = self.documents()
        reads = 2 * (len(PROBE_POINTS) + len(PROBE_MORE))  # of one undisturbed read: this document, then its copy
        key = key_for(0, pc.view(pc.docs[0]))
        for _ in range(PROBE_DOUBTS + 1):
            before(pc, "document.pixel", lambda: setattr(pc, "active", 1), nth=reads // 2 + 3)  # during the copy's
            with self.assertRaisesRegex(ValueError, STALE):
                selection.capture(key)
            self.assertEqual(([doc.name for doc in pc.docs], pc.active), (["photo.png", "other.png"], 1))
            pc.call, pc.run = type(pc).call.__get__(pc), type(pc).run.__get__(pc)  # the hook is spent
            pc.active = 0  # and the artist comes back
        self.assertEqual((selection._unsampled, selection._doubted), (set(), None))  # the check stays on

    def test_with_several_tabs_of_this_size_a_click_onto_one_of_them_keeps_nothing(self):
        pc, selection = self.documents()
        pc.docs.append(Doc("third.png", [{"id": 60, "name": "Background", "visible": True, "color": (5, 5, 5, 255)}]))
        for clicked in (1, 2):
            with self.subTest(clicked=clicked):
                pc.active = 0
                before(pc, "image.duplicate", lambda clicked=clicked: setattr(pc, "active", clicked))
                with self.assertRaisesRegex(ValueError, STALE):
                    selection.capture(key_for(0, pc.view(pc.docs[0])))
                self.assertEqual(
                    ([doc.name for doc in pc.docs], pc.active), (["photo.png", "other.png", "third.png"], 0)
                )
                self.assertEqual(pc.saves(), [])
                self.assert_nothing_kept(selection)
                pc.call, pc.run = type(pc).call.__get__(pc), type(pc).run.__get__(pc)
                selection._doubted = None  # two clicks in two instants in a row do not happen; each is the first

    def test_a_pixel_read_that_fails_fails_the_read(self):
        pc, selection = self.documents()

        def fail():
            raise ControlError("timed out")

        before(pc, "document.pixel", fail, nth=4)
        with self.assertRaisesRegex(ControlError, "timed out"):
            selection.capture(key_for(0, pc.view(pc.docs[0])))
        self.assertEqual(pc.calls("image.duplicate"), [])  # it never got to the copy
        self.assert_nothing_kept(selection)

    def test_with_a_tab_of_this_size_open_a_copy_of_another_size_is_still_told_by_its_size(self):
        pc, selection = self.documents()
        pc.docs.append(
            Doc(
                "wide.png", [{"id": 60, "name": "Background", "visible": True, "color": (5, 5, 5, 255)}], size=(100, 80)
            )
        )
        before(pc, "image.duplicate", lambda: setattr(pc, "active", 2))
        with self.assertRaisesRegex(ValueError, STALE):
            selection.capture(key_for(0, pc.view(pc.docs[0])))
        self.assertEqual(([doc.name for doc in pc.docs], pc.active), (["photo.png", "other.png", "wide.png"], 2))
        self.assertNotIn("merged", self.pixels_read(pc))  # the copy's pixels were not needed to know
        self.assertIsNone(selection._doubted)
        self.assert_nothing_kept(selection)

    def test_two_nearly_empty_pictures_are_told_apart_by_the_further_points(self):
        pc, bridge = self.photocraft(layers=2)
        pc.artist.picture = self.dotted((0.3, 0.3))  # its dot is on none of the points
        pc.docs.append(Doc("other.png", [], picture=self.dotted(PROBE_MORE[5])))  # empty at the first points too
        selection = Selection(bridge)
        before(pc, "image.duplicate", lambda: setattr(pc, "active", 1))
        with self.assertRaisesRegex(ValueError, STALE):
            selection.capture(key_for(0, pc.view(pc.docs[0])))
        self.assertEqual(pc.saves(), [])
        self.assert_nothing_kept(selection)

    def test_a_picture_with_something_at_the_first_points_needs_no_further_ones(self):
        pc, bridge = self.photocraft(layers=2)
        pc.artist.picture = self.dotted(PROBE_POINTS[3])
        pc.docs.append(Doc("other.png", [{"id": 50, "name": "Background", "visible": True, "color": (9, 9, 9, 255)}]))
        selection = Selection(bridge)
        self.assertTrue(selection.capture(key_for(0, pc.view(pc.docs[0])))["image"])
        self.assertEqual(self.pixels_read(pc), ["artist"] * len(PROBE_POINTS) + ["merged"] * len(PROBE_POINTS))

    def test_a_document_of_this_size_that_appears_just_before_the_copy_is_not_taken_for_this_one(self):
        pc, selection = self.documents(size=None)  # nothing to mistake it for, so nothing was sampled

        def open_another():
            pc.docs.append(Doc("new.png", [{"id": 70, "name": "Background", "visible": True, "color": (9, 9, 9, 255)}]))
            pc.active = 1

        before(pc, "image.duplicate", open_another)
        with self.assertRaisesRegex(ValueError, STALE):
            selection.capture(key_for(0, pc.view(pc.docs[0])))
        self.assertEqual(([doc.name for doc in pc.docs], pc.active), (["photo.png", "new.png"], 1))
        self.assertEqual(pc.saves(), [])
        self.assert_nothing_kept(selection)

    def test_another_document_at_this_tab_position_is_not_copied(self):
        pc, bridge = self.photocraft(layers=2)
        row = {"name": "Background", "visible": True, "color": (9, 9, 9, 255)}
        pc.docs.insert(0, Doc("first.png", [dict(row, id=40)]))
        pc.docs.append(Doc("later.png", [dict(row, id=50), dict(row, id=51)]))
        pc.active = 1  # photo.png, the middle tab

        def close_the_first_and_go_to_the_last():
            del pc.docs[0]  # photo.png is now the first tab and later.png sits where it was
            pc.active = 1

        before(pc, "layer.list", close_the_first_and_go_to_the_last)
        selection = Selection(bridge)
        with self.assertRaisesRegex(ValueError, STALE):
            selection.capture(key_for(1, pc.view(pc.docs[1])))
        self.assertEqual(pc.calls("image.duplicate"), [])
        self.assertEqual(pc.saves(), [])
        self.assert_nothing_kept(selection)

    def test_a_click_before_the_read_looks_at_the_tabs_copies_nothing(self):
        pc, selection = self.documents()
        pc.docs[1].layers.append({"id": 51, "name": "Top", "visible": True, "color": (9, 9, 9, 255)})
        before(pc, "layer.list", lambda: setattr(pc, "active", 1))
        with self.assertRaisesRegex(ValueError, STALE):
            selection.capture(key_for(0, pc.view(pc.docs[0])))
        self.assertEqual(pc.calls("image.duplicate"), [])
        self.assertEqual(pc.saves(), [])
        self.assertEqual(([doc.name for doc in pc.docs], pc.active), (["photo.png", "other.png"], 1))
        self.assert_nothing_kept(selection)

    def test_with_a_tab_of_the_same_size_open_an_undisturbed_read_still_works(self):
        pc, selection = self.documents()
        preview = selection.capture(key_for(0, pc.view(pc.docs[0])))
        self.assertTrue(preview["image"])
        self.assertEqual(selection.source.getpixel((5, 5)), (220, 30, 30))  # this document's top layer
        points = len(PROBE_POINTS) + len(PROBE_MORE)
        self.assertEqual(self.pixels_read(pc), ["artist"] * points + ["merged"] * points)
        self.assertEqual([entry[3] for entry in pc.saves()], ["merged"])
        self.assertEqual(([doc.name for doc in pc.docs], pc.active), (["photo.png", "other.png"], 0))

    def test_without_a_tab_of_the_same_size_no_pixel_is_read(self):
        for other in (None, (100, 80)):
            with self.subTest(other=other):
                pc, selection = self.documents(size=other)
                selection.capture(key_for(0, pc.view(pc.docs[0])))
                self.assertEqual(pc.calls("document.pixel"), [])

    def test_a_photocraft_that_cannot_be_asked_for_pixels_still_gives_the_preview(self):
        pc, selection = self.documents()
        pc.no_pixels = True
        self.assertTrue(selection.capture(key_for(0, pc.view(pc.docs[0])))["image"])
        self.assertEqual(selection.source.getpixel((5, 5)), (220, 30, 30))
        self.assertEqual(([doc.name for doc in pc.docs], pc.active), (["photo.png", "other.png"], 0))

    def test_a_document_whose_copy_never_matches_it_stops_being_sampled_instead_of_never_loading(self):
        pc, selection = self.documents()
        pc.unfaithful = True
        key = key_for(0, pc.view(pc.docs[0]))
        for _ in range(PROBE_DOUBTS):
            with self.assertRaisesRegex(ValueError, STALE):
                selection.capture(key)
            self.assertEqual(([doc.name for doc in pc.docs], pc.active), (["photo.png", "other.png"], 0))
            self.assertEqual(pc.saves(), [])
        reads = len(pc.calls("document.pixel"))
        self.assertTrue(selection.capture(key)["image"])  # its size is trusted from here on
        self.assertEqual(len(pc.calls("document.pixel")), reads)
        self.assertEqual(selection.source.getpixel((5, 5)), (220, 30, 30))

    def test_one_copy_that_does_not_match_is_not_held_against_a_document_that_changed(self):
        pc, selection = self.documents()
        pc.unfaithful = True
        for _ in range(PROBE_DOUBTS + 1):  # a change between the reads each time: never twice for the same picture
            with self.assertRaisesRegex(ValueError, STALE):
                selection.capture(key_for(0, pc.view(pc.docs[0])))
            pc.step("Brush Tool")
        self.assertEqual(selection._unsampled, set())
        pc.unfaithful = False
        self.assertTrue(selection.capture(key_for(0, pc.view(pc.docs[0])))["image"])
        self.assertIsNone(selection._doubted)  # a copy that matched clears the count

    def test_a_merged_copy_left_open_earlier_is_neither_mistaken_for_the_new_one_nor_closed(self):
        pc, bridge = self.photocraft(layers=2)
        pc.docs.append(
            Doc(
                COPY_NAME,
                [{"id": 60, "name": "Merged", "visible": True, "color": None}],
                "merged",
                picture=Image.new("RGBA", SIZE, (1, 2, 3, 255)),
            )
        )
        selection = Selection(bridge)
        selection.capture(key_for(0, pc.view(pc.artist)))
        self.assertEqual(selection.source.getpixel((5, 5)), (220, 30, 30))
        self.assertEqual(([doc.name for doc in pc.docs], pc.active), (["photo.png", COPY_NAME], 0))
        self.assertEqual(
            len(pc.calls("document.pixel")), 2 * (len(PROBE_POINTS) + len(PROBE_MORE))
        )  # it is a tab of this size too

    def test_of_two_tabs_that_look_the_same_in_the_list_the_one_at_its_own_position_is_shown_again(self):
        pc, bridge = self.photocraft(layers=2)
        twin = Doc("photo.png", [{"id": 50, "name": "Background", "visible": True, "color": (9, 9, 9, 255)}])
        pc.docs.insert(0, twin)  # same name, path and size, before it
        pc.docs.append(
            Doc(
                "wide.png", [{"id": 60, "name": "Background", "visible": True, "color": (5, 5, 5, 255)}], size=(100, 80)
            )
        )  # the last tab: the one PhotoCraft shows when the copy closes
        pc.active = 1
        selection = Selection(bridge)
        self.assertTrue(selection.capture(key_for(1, pc.view(pc.docs[1])))["image"])
        self.assertEqual(selection.source.getpixel((5, 5)), (220, 30, 30))
        self.assertEqual(pc.active, 1)

    def test_a_warning_for_another_tab_is_not_held_against_this_document(self):
        pc, bridge = self.photocraft(layers=1)
        pc.docs.append(
            Doc(
                "layered.png",
                [{"id": 50 + i, "name": f"L{i}", "visible": True, "color": (9, 9, 9, 255)} for i in range(2)],
            )
        )
        selection = Selection(bridge)
        before(pc, "app.save", lambda: setattr(pc, "active", 1))  # the click lands between the two steps
        with self.assertRaisesRegex(ValueError, STALE):
            selection.capture(key_for(0, pc.view(pc.docs[0])))
        self.assertEqual(selection._warned, set())
        self.assert_nothing_kept(selection)


class CopyIsClosedTests(QuietTestCase):
    """Whatever goes wrong after the copy is made, it does not stay open in front of the artist's work."""

    def fail(self, pc, after, times):
        """ui.inspect fails ``times`` times, starting right after the command or call ``after``."""
        send_call, send_run, state = pc.call, pc.run, {"armed": False, "left": times}

        def run(command, **params):
            try:
                return send_run(command, **params)
            finally:
                state["armed"] = state["armed"] or command == after

        def call(method, **params):
            if method == "ui.inspect" and state["armed"] and state["left"]:
                state["left"] -= 1
                raise ControlError("timed out")
            try:
                return send_call(method, **params)
            finally:
                state["armed"] = state["armed"] or method == after

        pc.call, pc.run = call, run

    def test_a_failed_look_right_after_the_copy_still_closes_it(self):
        pc, bridge = self.photocraft(layers=2)
        self.fail(pc, "image.duplicate", times=1)
        with self.assertRaisesRegex(ControlError, "timed out"):
            Selection(bridge).capture(key_for(0, pc.view(pc.artist)))
        self.assertEqual(pc.saves(), [])
        self.assert_left_as_found(pc)

    def test_when_photocraft_stops_answering_nothing_is_closed_by_guesswork(self):
        pc, bridge = self.photocraft(layers=2)
        self.fail(pc, "image.duplicate", times=99)
        with self.assertRaisesRegex(ControlError, "timed out"):  # the read's own error, not the clean-up's
            Selection(bridge).capture(key_for(0, pc.view(pc.artist)))
        self.assertEqual(pc.calls("file.close"), [])

    def test_a_failed_clean_up_does_not_hide_why_the_read_failed(self):
        pc, bridge = self.photocraft(layers=2)
        pc.fail_save_on = "merged"  # the save of the copy fails, and then PhotoCraft stops answering
        self.fail(pc, "app.save", times=99)
        with self.assertRaisesRegex(ControlError, "disk full"):
            Selection(bridge).capture(key_for(0, pc.view(pc.artist)))

    def test_a_copy_whose_reply_was_lost_is_closed(self):
        pc, bridge = self.photocraft(layers=2)
        send = pc.run

        def run(command, **params):
            done = send(command, **params)
            if command == "image.duplicate":
                raise ControlError("timed out")  # PhotoCraft made the copy; its answer never arrived
            return done

        pc.run = run
        with self.assertRaisesRegex(ControlError, "timed out"):
            Selection(bridge).capture(key_for(0, pc.view(pc.artist)))
        self.assert_left_as_found(pc)

    def test_a_copy_that_does_not_come_to_the_front_is_an_error_not_a_silent_retry(self):
        pc, bridge = self.photocraft(layers=2)
        send = pc.run

        def run(command, **params):
            done = send(command, **params)
            if command == "image.duplicate":
                pc.active = 0  # left behind the document
            return done

        pc.run = run
        with self.assertRaisesRegex(RuntimeError, NO_COPY):
            Selection(bridge).capture(key_for(0, pc.view(pc.artist)))
        self.assertEqual(pc.saves(), [])
        self.assertEqual(pc.calls("document.activate"), [])
        self.assert_left_as_found(pc)

    def test_a_tab_the_artist_closes_meanwhile_does_not_leave_the_copy_open(self):
        pc, bridge = self.photocraft(layers=2)
        pc.docs.insert(
            0,
            Doc(
                "other.png",
                [{"id": 50, "name": "Background", "visible": True, "color": (9, 9, 9, 255)}],
                size=(100, 80),
            ),
        )
        pc.active = 1  # photo.png, the second tab, is in front

        def close_the_first_tab():
            del pc.docs[0]
            pc.active -= 1

        before(pc, "file.close", close_the_first_tab)  # between the look at the tabs and the close of the copy
        with self.assertRaisesRegex(ValueError, STALE):  # the document moved to another tab position
            Selection(bridge).capture(key_for(1, pc.view(pc.docs[1])))
        self.assertEqual(([doc.name for doc in pc.docs], pc.active), (["photo.png"], 0))


class SamePixelsTests(unittest.TestCase):
    def test_every_channel_of_every_point_has_to_agree(self):
        red = (0.8, 0.1, 0.1, 1.0)
        self.assertTrue(same_pixels([red] * 3, [red] * 3))
        self.assertTrue(same_pixels([red] * 3, [(0.81, 0.09, 0.11, 0.99)] * 3))  # what a merge rounds away
        self.assertFalse(same_pixels([red] * 3, [red, red, (0.8, 0.1, 0.2, 1.0)]))  # one channel of one point
        self.assertFalse(same_pixels([red] * 3, [red, red, (0.8, 0.1, 0.1, 0.5)]))  # its transparency
        self.assertFalse(same_pixels([red] * 3, [red] * 2))

    def test_a_plain_sample_is_one_colour_at_every_point(self):
        clear = (0.0, 0.0, 0.0, 0.0)
        self.assertTrue(plain([clear] * 9))
        self.assertTrue(plain([(1.0, 1.0, 1.0, 1.0), (0.99, 1.0, 0.98, 1.0)]))
        self.assertFalse(plain([clear] * 8 + [(0.0, 0.0, 1.0, 1.0)]))


class SnapshotTests(QuietTestCase):
    def test_more_results_read_the_picture_from_a_merged_copy(self):
        pc, bridge = self.photocraft(layers=2, selection=chosen())
        image = PCImage(bridge, "photo.png", 0)
        image.excluded_layers = (2,)  # the red layer on top: a choice from the first job
        visible, selection = bridge._read_snapshot(image)
        self.assertEqual([entry[3] for entry in pc.saves()], ["merged", "mask"])
        self.assertEqual(visible.getpixel((0, 0)), (30, 60, 200, 255))  # the excluded layer is not in the picture
        self.assertEqual(list(selection.getdata()), list(chosen().getdata()))
        self.assertTrue(all(row["visible"] for row in pc.artist.layers))  # the artist's layers untouched
        self.assert_left_as_found(pc)

    def test_every_scratch_document_closes_when_a_save_fails(self):
        for kind in ("merged", "mask"):
            with self.subTest(kind=kind):
                pc, bridge = self.photocraft(layers=2, selection=chosen())
                pc.fail_save_on = kind
                image = PCImage(bridge, "photo.png", 0)
                image.excluded_layers = (2,)
                with self.assertRaises(ControlError):
                    bridge._read_snapshot(image)
                self.assertEqual([doc.kind for doc in pc.docs], ["artist"])
                self.assertEqual(pc.active, 0)

    def test_without_excluded_layers_the_read_is_as_before(self):
        pc, bridge = self.photocraft(layers=2, selection=chosen())
        image = PCImage(bridge, "photo.png", 0)
        visible, selection = bridge._read_snapshot(image)
        self.assertEqual([entry[3] for entry in pc.saves()], ["merged", "mask"])
        self.assertEqual(len(pc.calls("image.duplicate")), 1)
        self.assertEqual(visible.getpixel((0, 0)), (220, 30, 30, 255))
        self.assertIsNotNone(selection)
        self.assert_left_as_found(pc)


class CaptureSelectionTests(QuietTestCase):
    def test_only_the_mask_is_saved(self):
        pc, bridge = self.photocraft(layers=2, selection=chosen())
        image = PCImage(bridge, "photo.png", 0)
        self.assertTrue(bridge.capture_selection(image))
        self.assertEqual([entry[3] for entry in pc.saves()], ["mask"])
        self.assertEqual(image.selection, chosen().tobytes())
        self.assertEqual(len(image.selection), SIZE[0] * SIZE[1])
        self.assert_left_as_found(pc)

    def test_nothing_selected_reads_nothing(self):
        pc, bridge = self.photocraft(layers=2)
        image = PCImage(bridge, "photo.png", 0)
        self.assertFalse(bridge.capture_selection(image))
        self.assertIsNone(image.selection)
        self.assertEqual(pc.saves(), [])
        self.assertEqual(pc.calls("image.duplicate"), [])
        self.assert_left_as_found(pc)

    def test_a_failed_save_still_closes_both_scratch_documents(self):
        pc, bridge = self.photocraft(layers=2, selection=chosen())
        pc.fail_save_on = "mask"
        image = PCImage(bridge, "photo.png", 0)
        with self.assertRaises(ControlError):
            bridge.capture_selection(image)
        self.assertIsNone(image.selection)
        self.assertEqual([doc.kind for doc in pc.docs], ["artist"])
        self.assertEqual(pc.active, 0)


if __name__ == "__main__":
    unittest.main()
