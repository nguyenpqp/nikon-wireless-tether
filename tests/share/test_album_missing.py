from __future__ import annotations

import json
import shutil
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.library.photo_library import PhotoLibrary  # noqa: E402
from app.server import servers  # noqa: E402
from tests.share.case import AlbumCase, ShareCase, Stream, request, setUpModule, write_photos  # noqa: E402
from tests.support import make_unreadable, wait_until  # noqa: E402


def by_id(state: dict, album_id: str) -> dict:
    return next(a for a in state["albums"] if a["id"] == album_id)


class AlbumMissingOnTheCardTests(ShareCase):

    def setUp(self):
        super().setUp()
        self.album = self.add_album(self.a_dir)
        self.away = self.root / "unplugged"
        self.addCleanup(lambda: self.away.exists() and not self.a_dir.exists() and self.away.rename(self.a_dir))

    def unplug(self) -> None:
        self.a_dir.rename(self.away)
        self.assertTrue(wait_until(lambda: by_id(self.state(), self.album["id"])["missing"]), "noticed though nobody opened the album")

    def admin_folder(self) -> dict:
        status, _, body = request(self.lan.port, "/api/folder")
        self.assertEqual(status, 200)
        return json.loads(body)

    def test_an_album_nobody_opened_whose_folder_cannot_be_read_turns_red(self):
        """macOS refuses Desktop and Documents to a program not given access, though the folder is there."""
        make_unreadable(self, self.a_dir)
        self.assertTrue(wait_until(lambda: by_id(self.state(), self.album["id"])["missing"]))

    def test_an_album_nobody_opened_turns_red_on_its_row_and_on_the_menu(self):
        admin = Stream(self.lan.port, "/events")
        self.addCleanup(admin.close)
        self.unplug()
        self.assertEqual(admin.next(), ("share", {}), "the page hears of it with the share dialog closed")
        row = by_id(self.state(), self.album["id"])
        self.assertEqual((row["missing"], row["count"], row["on"]), (True, None, True), "the album's own switch is left as the user set it")
        self.assertEqual((self.admin_folder()["albums_missing"], self.admin_folder()["missing"]), (True, False))
        self.assertFalse(self.a_dir.exists())

    def test_thu_lai_on_a_folder_still_gone_stays_red_and_on_one_back_clears_it(self):
        self.unplug()
        self.assertEqual(self.act("albums/retry", {"id": self.album["id"]}), (409, {"error": "missing"}))
        self.away.rename(self.a_dir)
        self.assertTrue(by_id(self.state(), self.album["id"])["missing"], "no auto-resume")

        status, state = self.act("albums/retry", {"id": self.album["id"]})
        self.assertEqual((status, by_id(state, self.album["id"])["missing"], by_id(state, self.album["id"])["count"]), (200, False, 1))
        self.assertFalse(self.admin_folder()["albums_missing"])

    def test_chon_thu_muc_khac_keeps_the_album_and_its_link_on_the_new_folder(self):
        self.unplug()
        other = self.root / "card2"
        write_photos(other, ["C_0001.JPG", "C_0002.JPG"], seed=40)
        with mock.patch("app.system.folder_dialog.choose_folder", return_value=other):
            status, state = self.act("albums/relocate", {"id": self.album["id"]})
        row = by_id(state, self.album["id"])
        self.assertEqual((status, row["path"], row["secret"], row["missing"], row["count"]), (200, str(other), self.album["secret"], False, 2))
        self.assertEqual(self.saved()["albums"][1]["folder"], str(other))

    def test_another_folder_that_already_has_an_album_is_refused(self):
        self.unplug()
        with mock.patch("app.system.folder_dialog.choose_folder", return_value=self.camera_dir):
            self.assertEqual(self.act("albums/relocate", {"id": self.album["id"]}), (409, {"error": "duplicate"}))
        self.assertTrue(by_id(self.state(), self.album["id"])["missing"])


class AlbumMissingLinkTests(AlbumCase):
    def test_a_visited_album_whose_folder_goes_closes_its_pages_and_answers_as_off(self):
        self.assertEqual(self.get(self.link(self.a))[0], 200)
        stream = self.stream(self.link(self.a, "events"))
        shutil.rmtree(self.a_dir)
        self.assertTrue(stream.closed.wait(5))
        self.assertEqual(self.get(self.link(self.a))[2], servers.OFF_PAGE)
        self.assertEqual(self.get(self.link(self.b))[0], 200, "other albums keep working")
        self.assertFalse(self.a_dir.exists())

    def test_an_album_folder_going_is_noticed_while_the_camera_is_busy(self):
        busy = threading.Event()

        def shoot():
            while not busy.wait(0.02):
                self.camera.notify(object())

        threading.Thread(target=shoot, daemon=True).start()
        self.addCleanup(busy.set)
        shutil.rmtree(self.b_dir)
        self.assertTrue(wait_until(lambda: self.albums.missing(self.b), timeout=3))

    def test_another_folder_picked_while_the_album_is_first_opened_is_the_one_it_serves(self):
        """A first visit on a slow drive can still be scanning when the admin picks another folder, which must win."""
        other = self.root / "album-c"
        write_photos(other, ["C_0001.JPG"], seed=41)
        scan = PhotoLibrary.scan

        def slow_scan(library):
            scan(library)
            if library.directory == self.a.folder:
                self.albums.relocate(self.a.id, other)

        with mock.patch.object(PhotoLibrary, "scan", slow_scan):
            self.albums.library(self.a)
        moved = next(a for a in self.albums.list() if a.id == self.a.id)
        self.assertEqual(self.albums.library(moved).directory, other.resolve())

    def test_the_receive_folder_missing_closes_its_album_and_thu_lai_brings_it_back(self):
        shooting = self.albums.shooting()
        self.camera.mark_missing(self.camera.directory)
        self.assertTrue(self.albums.missing(shooting))
        self.assertEqual(self.get(self.link(shooting))[2], servers.OFF_PAGE)

        self.albums.retry(shooting.id)
        self.assertFalse(self.camera.missing)
        self.assertEqual(self.get(self.link(shooting))[0], 200)


if __name__ == "__main__":
    unittest.main()
