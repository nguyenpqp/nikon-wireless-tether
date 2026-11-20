"""A viewer keeps its likes as file names in its own browser, and asks the server for those photos by name to show only them."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.library.photo_library import PhotoLibrary  # noqa: E402
from app.server import page  # noqa: E402
from app.server.photo_api import NAMES_MAX  # noqa: E402
from app.server.servers import ViewerServer  # noqa: E402
from tests.share.case import AlbumCase, request, setUpModule, write_photos  # noqa: E402, F401
from tests.support import temp_cache  # noqa: E402


def named(*names: str) -> str:
    return "api/photos?" + urlencode([("name", n) for n in names])


class AlbumLookupTests(AlbumCase):
    def test_an_album_answers_its_own_photos_oldest_first_with_the_listing_epoch(self):
        found = self.get_json(self.link(self.a, named("A_0002.JPG", "GONE.JPG", "A_0001.JPG")))
        listing = self.get_json(self.link(self.a, "api/photos"))
        self.assertEqual(found, {"epoch": listing["epoch"], "total": 2, "id": self.a.id, "photos": listing["photos"]}, "a name the folder no longer has is left out")

    def test_names_of_another_album_are_not_found_through_this_link(self):
        self.assertEqual(self.get_json(self.link(self.a, named("B_0001.JPG", "CAM_0001.JPG")))["photos"], [])
        self.assertEqual([p["name"] for p in self.get_json(self.link(self.b, named("B_0001.JPG")))["photos"]], ["B_0001.JPG"])

    def test_a_wrong_or_changed_secret_gets_the_gone_page(self):
        self.assertEqual(self.get(f"/a/{'x' * 24}/" + named("A_0001.JPG"))[0], 403)
        old = self.link(self.a, named("A_0001.JPG"))
        self.albums.change_link(self.a.id)
        self.assertEqual(self.get(old)[0], 403)

    def test_more_names_than_the_cap_are_refused(self):
        names = [f"N_{i:04}.JPG" for i in range(NAMES_MAX + 1)]
        self.assertEqual(self.get(self.link(self.a, named(*names[:NAMES_MAX])))[0], 200)
        status, _, body = self.get(self.link(self.a, named(*names)))
        self.assertEqual((status, body), (400, f"at most {NAMES_MAX} names".encode()))

    def test_odd_names_find_nothing_and_never_leave_the_album(self):
        for name in ("", "../album-b/B_0001.JPG", "/etc/passwd", "A_0001.JPG\x00", "%2e%2e"):
            with self.subTest(name=name):
                self.assertEqual(self.get_json(self.link(self.a, named(name)))["photos"], [])

    def test_the_album_id_keeps_likes_through_a_rename_and_a_new_link_and_differs_per_album(self):
        first = self.get_json(self.link(self.a, "api/folder"))["id"]
        self.albums.rename(self.a.id, "Đám cưới")
        self.albums.change_link(self.a.id)
        renewed = next(a for a in self.albums.list() if a.id == self.a.id)
        self.assertEqual(self.get_json(self.link(renewed, "api/folder"))["id"], first)
        self.assertNotEqual(self.get_json(self.link(self.b, "api/folder"))["id"], first, "two albums on one origin keep separate likes")


class ViewerCapTests(unittest.TestCase):
    def test_the_viewer_asks_for_no_more_names_than_the_server_takes(self):
        source = (page.STATIC / "viewer" / "likes.js").read_text("utf-8")
        self.assertIn(f"const ASK_NAMES = {NAMES_MAX};", source)


class AdminLookupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name).resolve() / "shoot"
        write_photos(self.folder, ["DSC_0001.JPG", "DSC_0002.JPG", "DSC_0003.JPG"], seed=1)
        self.library = PhotoLibrary(self.folder, temp_cache(self))
        self.library.scan()
        self.server = ViewerServer(self.library, "127.0.0.1", 0)
        self.server.start()
        self.addCleanup(self.server.stop)

    def get(self, path: str, **headers: str) -> tuple[int, bytes]:
        status, _, body = request(self.server.port, path, headers={name.replace("_", "-"): value for name, value in headers.items()})
        return status, body

    def test_the_admin_finds_photos_by_name_with_their_place_in_the_listing(self):
        status, body = self.get("/" + named("DSC_0003.JPG", "DSC_0001.JPG"))
        self.assertEqual(status, 200)
        found = json.loads(body)
        self.assertEqual([(p["index"], p["name"]) for p in found["photos"]], [(0, "DSC_0001.JPG"), (2, "DSC_0003.JPG")])
        self.assertEqual((found["epoch"], found["total"]), (self.library.epoch, 3))

    def test_a_lan_client_and_funnel_on_the_viewer_port_get_the_notice(self):
        status, body = self.get("/" + named("DSC_0001.JPG"), X_Forwarded_For="192.168.1.20")
        self.assertEqual(status, 403)
        self.assertNotIn(b"DSC_0001", body)
        with mock.patch("app.server.servers.is_loopback", return_value=False):
            self.assertEqual(self.get("/" + named("DSC_0001.JPG"))[0], 403)

    def test_the_answer_names_the_folder_it_was_read_in(self):
        """A page that still holds the old folder's likes must see that the answer is about another folder before it drops any."""
        before = json.loads(self.get("/" + named("DSC_0001.JPG"))[1])
        self.assertEqual(before["id"], json.loads(self.get("/api/folder")[1])["id"])
        other = self.folder.parent / "other"
        write_photos(other, ["DSC_0001.JPG"], seed=9)
        self.library.switch(other)
        after = json.loads(self.get("/" + named("DSC_0001.JPG"))[1])
        self.assertNotEqual(after["id"], before["id"])
        self.assertEqual(after["id"], json.loads(self.get("/api/folder")[1])["id"])

    def test_the_admin_id_names_the_folder_without_its_path(self):
        status, body = self.get("/api/folder")
        folder_id = json.loads(body)["id"]
        self.assertNotIn(str(self.folder), folder_id)
        self.assertNotIn("shoot", folder_id)
        self.assertEqual(json.loads(self.get("/api/folder")[1])["id"], folder_id, "stable, so likes survive a reload")


if __name__ == "__main__":
    unittest.main()
