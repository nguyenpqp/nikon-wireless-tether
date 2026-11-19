from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tests.share.case import ShareCase, Stream, request, setUpModule, write_photos  # noqa: E402
from tests.support import post_from_viewer, wait_until  # noqa: E402

LAN_NOTICE = "Trang này chỉ mở trên máy tính nhận ảnh".encode()


class ShootingAlbumTests(ShareCase):
    def shooting(self, state: dict | None = None) -> dict:
        state = state or self.state()
        shooting = [album for album in state["albums"] if album["shooting"]]
        self.assertEqual(len(shooting), 1, state["albums"])
        self.assertIs(state["albums"][0], shooting[0], "the shooting folder's album is listed first")
        return shooting[0]

    def switch_folder(self, folder: Path) -> None:
        with mock.patch("app.system.folder_dialog.choose_folder", return_value=folder):
            status, _ = post_from_viewer(self.lan.port, "/api/folder/choose")
        self.assertEqual(status, 200)
        self.assertTrue(wait_until(lambda: self.shooting()["path"] == str(folder)), "the albums follow the camera")

    def test_the_first_start_adds_the_shooting_folder_as_an_album_that_is_on(self):
        album = self.shooting()
        self.assertEqual((album["path"], album["name"], album["on"], album["count"]), (str(self.camera_dir), "camera", True, 1))
        self.assertEqual([a["secret"] for a in self.saved()["albums"]], [album["secret"]], "the link survives a restart")
        self.act("on")
        self.assertEqual(self.album_get(f"/a/{album['secret']}/api/photos"), 200)

    def test_a_restart_keeps_the_same_album_and_link(self):
        before = self.shooting()
        self.share.stop()
        self.share = self.make_share()
        self.assertEqual(self.share.state()["albums"][0]["secret"], before["secret"])
        self.assertEqual(len(self.saved()["albums"]), 1)

    def test_a_new_shooting_folder_gets_its_own_album_and_the_old_one_stays_an_ordinary_album(self):
        old = self.shooting()
        new_dir = self.root / "day-2"
        write_photos(new_dir, ["D2_0001.JPG"], seed=30)
        self.switch_folder(new_dir)
        state = self.state()
        new = self.shooting(state)
        self.assertNotEqual(new["secret"], old["secret"])
        kept = next(a for a in state["albums"] if a["id"] == old["id"])
        self.assertEqual((kept["secret"], kept["shooting"]), (old["secret"], False))
        self.act("on")
        self.assertEqual(self.album_get(f"/a/{old['secret']}/api/photos"), 200, "the old link still opens the old folder")
        self.assertEqual(self.act("albums/remove", {"id": old["id"]})[0], 200, "a former shooting album can be removed")

    def test_going_back_to_a_folder_that_has_an_album_reuses_it(self):
        first = self.shooting()
        added = self.add_album(self.a_dir)
        self.switch_folder(self.a_dir)
        self.assertEqual(self.shooting()["secret"], added["secret"], "the album already on that folder becomes the shooting one")
        self.switch_folder(self.camera_dir)
        self.assertEqual(self.shooting()["secret"], first["secret"])
        self.assertEqual(len(self.state()["albums"]), 2, "no folder ever gets a second album")
        self.assertEqual(len(self.saved()["albums"]), 2)

    def test_adding_a_folder_that_already_has_an_album_is_refused(self):
        with mock.patch("app.system.folder_dialog.choose_folder", return_value=self.camera_dir):
            self.assertEqual(self.act("albums/add"), (409, {"error": "duplicate"}))
        self.add_album(self.a_dir)
        with mock.patch("app.system.folder_dialog.choose_folder", return_value=self.a_dir / ".." / "album-a"):
            self.assertEqual(self.act("albums/add"), (409, {"error": "duplicate"}))
        self.assertEqual(len(self.state()["albums"]), 2)

    def test_the_shooting_album_can_be_renamed_relinked_and_switched_like_any_album(self):
        album = self.shooting()
        self.act("on")
        link = f"/a/{album['secret']}/api/photos"
        status, state = self.act("albums/rename", {"id": album["id"], "name": "Đám cưới"})
        self.assertEqual((status, self.shooting(state)["name"]), (200, "Đám cưới"))

        visitor = Stream(self.port, f"/a/{album['secret']}/events")
        self.addCleanup(visitor.close)
        status, state = self.act("albums/off", {"id": album["id"]})
        self.assertEqual((status, self.shooting(state)["on"]), (200, False))
        self.assertTrue(visitor.closed.wait(5), "an open page stops hearing about an album turned off")
        status, _, body = request(self.port, link)
        self.assertEqual(status, 403, "an open page's next request fails, so it reloads into the notice")
        self.assertIn("Album đang tạm tắt".encode(), body, "a visitor learns the album is only off, not that the link is dead")
        self.assertIn(b'http-equiv="refresh"', body, "the notice keeps retrying, so the page comes back once the album is on")
        self.assertIs(self.saved()["albums"][0]["on"], False)

        status, state = self.act("albums/on", {"id": album["id"]})
        self.assertEqual((status, self.shooting(state)["secret"]), (200, album["secret"]))
        self.assertEqual(self.album_get(link), 200, "turning it on again brings back the same link")

        status, state = self.act("albums/link", {"id": album["id"]})
        relinked = self.shooting(state)
        self.assertNotEqual(relinked["secret"], album["secret"])
        status, _, body = request(self.port, link)
        self.assertEqual(status, 403)
        self.assertIn("Link này không dùng được nữa".encode(), body, "an old link is gone for good and says so")
        self.assertNotIn(b'http-equiv="refresh"', body, "a link that never comes back is not retried")
        self.assertEqual(self.album_get(f"/a/{relinked['secret']}/api/photos"), 200)

    def test_an_ordinary_album_switches_off_and_on_too(self):
        added = self.add_album(self.a_dir)
        self.act("on")
        self.act("albums/off", {"id": added["id"]})
        self.assertEqual(self.album_get(f"/a/{added['secret']}/"), 403)
        self.act("albums/on", {"id": added["id"]})
        self.assertEqual(self.album_get(f"/a/{added['secret']}/api/photos"), 200)

    def test_an_album_removed_or_relinked_while_off_says_its_link_is_gone(self):
        write_photos(self.root / "album-c", ["C_0001.JPG"], seed=30)
        relinked, removed = self.add_album(self.a_dir), self.add_album(self.root / "album-c")
        self.act("on")
        for album in (relinked, removed):
            self.act("albums/off", {"id": album["id"]})
        self.act("albums/link", {"id": relinked["id"]})
        self.act("albums/remove", {"id": removed["id"]})
        for album in (relinked, removed):
            status, _, body = request(self.port, f"/a/{album['secret']}/")
            self.assertEqual(status, 403)
            self.assertIn("Link này không dùng được nữa".encode(), body, "only an album that can come back says it is off")

    def test_the_shooting_album_cannot_be_removed(self):
        album = self.shooting()
        self.assertEqual(self.act("albums/remove", {"id": album["id"]}), (409, {"error": "shooting"}))
        self.assertEqual(self.shooting()["secret"], album["secret"])

    def test_lan_clients_at_the_viewer_port_get_a_notice_without_photos_or_api(self):
        album = self.shooting()
        for path in ("/", "/api/folder", "/api/photos", "/thumbs/CAM_0001.JPG", "/photos/CAM_0001.JPG", "/events",
                     "/qrcode.js", "/api/admin/share", f"/a/{album['secret']}/"):
            with mock.patch("app.server.servers.is_loopback", return_value=False):
                status, _, body = request(self.lan.port, path)
            self.assertEqual(status, 403, path)
            self.assertIn(LAN_NOTICE, body, path)
            self.assertNotIn(album["secret"].encode(), body, "the notice never hands out an album link")
        status, _, body = request(self.lan.port, "/api/photos", headers={"X-Forwarded-For": "203.0.113.5"})
        self.assertEqual(status, 403, "Funnel or a proxy pointed at the viewer port is a LAN client too")
        self.assertIn(LAN_NOTICE, body)

    def test_this_computer_still_gets_the_admin_page(self):
        status, _, body = request(self.lan.port, "/")
        self.assertEqual(status, 200)
        self.assertIn(b'id="share"', body)
        self.assertEqual(request(self.lan.port, "/api/photos")[0], 200)
        self.assertEqual(request(self.lan.port, "/api/admin/share")[0], 200)

    def test_only_the_admin_switches_an_album(self):
        album = self.shooting()
        with mock.patch("app.server.servers.is_loopback", return_value=False):
            self.assertEqual(self.act("albums/off", {"id": album["id"]})[0], 403)
        self.assertEqual(post_from_viewer(self.lan.port, "/api/admin/share/albums/off", "http://evil.example",
                                          body=json.dumps({"id": album["id"]}).encode())[0], 403)
        self.assertTrue(self.shooting()["on"])


class MigrationTests(ShareCase):
    def setUp(self):
        self.old_config = {}
        super().setUp()

    def make_share(self):
        if self.old_config and not self.config_path.exists():
            self.config_path.write_text(json.dumps(self.old_config))
        return super().make_share()

    def restart_with(self, saved: dict) -> None:
        self.share.stop()
        self.config_path.unlink(missing_ok=True)
        self.old_config = saved
        self.share = self.make_share()

    def test_a_shooting_folder_switched_off_before_gets_an_album_that_starts_off(self):
        self.restart_with({"share_folder": False, "share_on": True})
        albums = self.share.state()["albums"]
        self.assertEqual([(a["path"], a["on"]) for a in albums], [(str(self.camera_dir), False)])
        self.assertNotIn("share_folder", self.saved(), "the old switch is read once")
        self.assertIs(self.saved()["share_on"], True, "other settings stay")
        self.share.stop()
        self.share = super().make_share()
        self.assertFalse(self.share.state()["albums"][0]["on"])

    def test_a_shooting_folder_left_on_gets_an_album_that_is_on(self):
        self.restart_with({"share_folder": True})
        self.assertTrue(self.share.state()["albums"][0]["on"])
        self.assertNotIn("share_folder", self.saved())

    def test_an_album_already_on_the_shooting_folder_keeps_working(self):
        old = {"id": "0123abcd", "name": "Studio", "folder": str(self.camera_dir), "secret": "s" * 24}
        self.restart_with({"share_folder": False, "albums": [old]})
        albums = self.share.state()["albums"]
        self.assertEqual([(a["id"], a["on"], a["shooting"]) for a in albums], [("0123abcd", True, True)])
        self.assertNotIn("share_folder", self.saved())

    def test_a_hand_edited_on_that_is_not_true_or_false_keeps_the_link_switched_off(self):
        odd = {"id": "0123abcd", "name": "Studio", "folder": str(self.camera_dir), "secret": "s" * 24, "on": "false"}
        self.restart_with({"albums": [odd]})
        self.assertEqual([(a["id"], a["on"]) for a in self.share.state()["albums"]], [("0123abcd", False)])

    def test_an_unreadable_entry_stays_in_the_file_when_the_launch_saves(self):
        broken = {"id": "0123abcd", "name": "", "folder": str(self.a_dir), "secret": "short"}
        self.restart_with({"share_folder": True, "albums": [broken]})
        self.assertIn(broken, self.saved()["albums"], "a hand edit with a typo can still be fixed")
        self.assertEqual([a["path"] for a in self.share.state()["albums"]], [str(self.camera_dir)])

    def test_another_spelling_of_a_folder_is_the_same_folder(self):
        if not (self.root / "CAMERA").exists():
            self.skipTest("the disk tells upper and lower case apart")
        old = {"id": "0123abcd", "name": "Studio", "folder": str(self.root / "CAMERA"), "secret": "s" * 24}
        self.restart_with({"albums": [old, {**old, "id": "4567cdef", "folder": str(self.camera_dir), "secret": "t" * 24}]})
        self.assertEqual([(a["id"], a["shooting"]) for a in self.share.state()["albums"]], [("0123abcd", True)])
        self.share.act("on", {})
        for path in ("api/photos", "photos/CAM_0001.JPG", "thumbs/CAM_0001.JPG"):
            self.assertEqual(self.album_get(f"/a/{'s' * 24}/{path}"), 200, path)

    def test_duplicates_in_an_old_config_merge_into_the_oldest_link(self):
        first = {"id": "0000aaaa", "name": "A cũ", "folder": str(self.a_dir), "secret": "a" * 24}
        again = {"id": "1111bbbb", "name": "A mới", "folder": str(self.a_dir / ".." / "album-a"), "secret": "b" * 24}
        shooting = {"id": "2222cccc", "name": "Máy ảnh", "folder": str(self.camera_dir), "secret": "c" * 24}
        self.restart_with({"albums": [first, shooting, again, {**shooting, "id": "3333dddd", "secret": "d" * 24}]})
        albums = self.share.state()["albums"]
        self.assertEqual([a["id"] for a in albums], ["2222cccc", "0000aaaa"])
        self.assertEqual([a["id"] for a in self.saved()["albums"]], ["0000aaaa", "2222cccc"])
        self.share.act("on", {})
        self.assertEqual(self.album_get(f"/a/{'b' * 24}/api/photos"), 403, "the newer duplicate's link is gone")
        self.assertEqual(self.album_get(f"/a/{'a' * 24}/api/photos"), 200)


if __name__ == "__main__":
    unittest.main()
