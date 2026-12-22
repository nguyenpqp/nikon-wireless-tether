from __future__ import annotations

import json
import os
import shutil
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.library.model import THUMB  # noqa: E402
from app.server.servers import ViewerServer  # noqa: E402
from tests.support import AppCase, SSEClient, make_jpeg, not_from_this_viewer, post_from_viewer, setUpModule, wait_until  # noqa: E402


class FolderSwitchTests(AppCase):
    def setUp(self):
        self.remembered: list[Path] = []
        super().setUp()
        self.other = self.root / "shoot2"
        self.other.mkdir()
        now = time.time()
        for i, name in enumerate(["DSC_0100.JPG", "DSC_0101.JPG"]):
            (self.other / name).write_bytes(make_jpeg(seed=20 + i))
            os.utime(self.other / name, (now - 60 + i, now - 60 + i))
        self.chooser = mock.Mock(return_value=None)
        patcher = mock.patch("app.system.folder_dialog.choose_folder", self.chooser)
        patcher.start()
        self.addCleanup(patcher.stop)

    def make_viewer(self) -> ViewerServer:
        return ViewerServer(self.library, "127.0.0.1", 0, on_folder_changed=lambda directory: self.remembered.append(directory) or True)

    def origin(self) -> str:
        return f"http://localhost:{self.web.port}"

    def choose(self, origin: str | None = "", content_type: str | None = "application/json") -> tuple[int, dict | bytes]:
        return post_from_viewer(self.web.port, "/api/folder/choose", origin, content_type)

    def folder(self) -> dict:
        status, _, body = self.http_get("/api/folder")
        self.assertEqual(status, 200)
        return json.loads(body)

    def names(self) -> list[str]:
        return [p["name"] for p in self.json_get("/api/photos")["photos"]]

    def test_viewer_on_this_computer_sees_the_full_path_and_may_change_it(self):
        self.assertEqual(self.folder(), {"name": "photos", "path": str(self.photos_dir), "can_change": True, "local": True, "album": False, "id": mock.ANY, "missing": False, "albums_missing": False})

    def test_lan_client_learns_nothing_and_cannot_change_the_folder(self):
        """Anyone on the shoot's Wi-Fi can reach the viewer port; they must not learn the PC's paths or move the shoot."""
        with mock.patch("app.server.servers.is_loopback", return_value=False):
            status, _, body = self.http_get("/api/folder")
            self.assertEqual(status, 403)
            self.assertNotIn(str(self.photos_dir).encode(), body)
            self.assertEqual(self.choose()[0], 403)
        self.chooser.assert_not_called()

    def test_choose_refuses_requests_not_sent_by_this_viewer(self):
        """Any web page open in the PC's browser also connects from loopback, so Origin and a JSON body are what tell the viewer apart."""
        port = self.web.port
        for origin, content_type in not_from_this_viewer(port):
            with self.subTest(origin=origin, content_type=content_type):
                self.assertEqual(self.choose(origin, content_type)[0], 403)
        self.chooser.assert_not_called()
        for origin in (f"http://localhost:{port}", f"http://127.0.0.1:{port}", f"http://[::1]:{port}"):
            with self.subTest(origin=origin):
                self.assertEqual(self.choose(origin), (200, {"changed": False}))

    def test_cancel_keeps_the_current_folder(self):
        self.upload(self.connect_ftp(), "DSC_0001.JPG", make_jpeg(seed=1))
        self.assertTrue(wait_until(lambda: self.library.has("DSC_0001.JPG")))

        self.assertEqual(self.choose(), (200, {"changed": False}))
        self.chooser.assert_called_once_with(self.photos_dir)
        self.assertEqual(self.library.directory, self.photos_dir)
        self.assertEqual(self.names(), ["DSC_0001.JPG"])
        self.assertEqual(self.remembered, [])

    def test_a_new_folder_typed_in_the_dialog_is_made(self):
        """The Windows and Linux dialogs let the user type a folder that is not there yet."""
        new = self.photos_dir.parent / "shoot3"
        self.chooser.return_value = new
        self.assertEqual(self.choose()[0], 200)
        self.assertTrue(new.is_dir())

    def test_picking_a_folder_switches_viewers_camera_and_next_launch(self):
        """After the switch the open pages, the camera's next upload and the next launch must all use the new folder."""
        sse = SSEClient(self.web.port)
        self.addCleanup(sse.close)
        self.chooser.return_value = self.other

        before = self.folder()["id"]
        status, body = self.choose()

        self.assertEqual(status, 200)
        self.assertEqual(body, {"changed": True, "saved": True, "name": "shoot2", "path": str(self.other.resolve()), "can_change": True, "local": True, "album": False, "id": mock.ANY, "missing": False, "albums_missing": False})
        self.assertNotEqual(body["id"], before, "likes made in the old folder do not show in the new one")
        self.assertEqual(sse.events.get(timeout=5)[:2], ("folder-changed", {"name": "shoot2", "epoch": self.json_get("/api/photos")["epoch"]}))
        self.assertEqual(self.names(), ["DSC_0100.JPG", "DSC_0101.JPG"])
        self.assertEqual(self.http_get("/photos/DSC_0100.JPG")[2], (self.other / "DSC_0100.JPG").read_bytes())
        self.assertEqual(self.http_get("/thumbs/DSC_0101.JPG")[0], 200)
        self.assertEqual(self.remembered, [self.other.resolve()])

        camera = self.connect_ftp()
        photos = sorted(n for n in camera.nlst() if not n.startswith("."))
        self.assertEqual(photos, ["DSC_0100.JPG", "DSC_0101.JPG"], "a new login must start in the new folder")
        payload = make_jpeg(seed=30)
        self.upload(camera, "DSC_0102.JPG", payload)
        self.assertEqual(sse.events.get(timeout=5)[1]["name"], "DSC_0102.JPG")
        self.assertEqual((self.other / "DSC_0102.JPG").read_bytes(), payload)
        self.assertFalse((self.photos_dir / "DSC_0102.JPG").exists())
        self.assertEqual(self.names(), ["DSC_0100.JPG", "DSC_0101.JPG", "DSC_0102.JPG"])

    def test_switch_starts_a_new_listing_so_open_pages_drop_their_indexes(self):
        """Indexes count from the oldest photo of one folder, so a page holding them must be able to tell the folder changed."""
        before = self.json_get("/api/photos")["epoch"]
        self.chooser.return_value = self.other
        self.assertEqual(self.choose()[0], 200)
        after = self.json_get("/api/photos")
        self.assertNotEqual(after["epoch"], before)
        self.assertEqual([(p["index"], p["name"]) for p in after["photos"]], [(0, "DSC_0100.JPG"), (1, "DSC_0101.JPG")])

    def test_photos_in_the_chosen_folder_are_rendered_only_when_a_viewer_asks(self):
        """Rendering every photo of a large folder up front kept a core busy long after startup, so only what a viewer shows gets rendered."""
        self.chooser.return_value = self.other
        self.assertEqual(self.choose()[0], 200)
        self.assertEqual(self.http_get("/thumbs/DSC_0101.JPG")[0], 200)
        time.sleep(0.5)
        rendered = [p for p in self.library.cache.root.rglob("*") if p.is_file()]
        self.assertEqual(rendered, [self.rendition_path(THUMB, "DSC_0101.JPG", self.other)])

    def test_camera_still_logged_in_from_before_the_switch_uploads_into_the_new_folder(self):
        """The camera keeps its FTP session for the whole shoot, so its next photo must not land in the folder just left."""
        ftp = self.connect_ftp()
        self.chooser.return_value = self.other
        self.assertEqual(self.choose()[0], 200)

        fresh, clash = make_jpeg(seed=31), make_jpeg(seed=32)
        self.upload(ftp, "DSC_0200.JPG", fresh)
        self.upload(ftp, "DSC_0100.JPG", clash)

        self.assertTrue(wait_until(lambda: len(self.library.list()) == 4))
        self.assertEqual((self.other / "DSC_0200.JPG").read_bytes(), fresh)
        self.assertEqual((self.other / "DSC_0100-1.JPG").read_bytes(), clash)
        self.assertNotEqual((self.other / "DSC_0100.JPG").read_bytes(), clash, "the earlier shot must survive")
        self.assertEqual([p.name for p in self.photos_dir.iterdir() if p.is_file()], [])
        self.assertEqual(self.names(), ["DSC_0100.JPG", "DSC_0101.JPG", "DSC_0200.JPG", "DSC_0100-1.JPG"])

    def upload_from_an_old_session(self, move) -> bytes:
        """One photo written under the folder just left, with <move> in place of the move into the current one."""
        self.library.switch(self.other)
        payload = make_jpeg(seed=34)
        late = self.photos_dir / "DSC_0300.JPG"
        late.write_bytes(payload)
        with mock.patch("app.library.photo_library.shutil.move", move):
            self.library.add(late)
        return payload

    def test_viewers_are_answered_while_a_late_photo_is_copied_to_another_drive(self):
        """Between two drives the move is a copy, and a slow drive would freeze every page and album for its length."""
        real_move, waited = shutil.move, []

        def move(source, target):
            asking = threading.Thread(target=self.library.list, daemon=True)
            asking.start()
            asking.join(2)
            waited.append(asking.is_alive())
            return real_move(source, target)

        self.upload_from_an_old_session(move)
        self.assertEqual(waited, [False])

    def test_a_late_photo_follows_a_folder_switched_again_while_it_moves(self):
        third = self.root / "shoot3"
        third.mkdir()
        real_move = shutil.move

        def move(source, target):
            real_move(source, target)
            if self.library.directory == self.other:
                # On its own thread, so a move under the lock fails this test and does not hang it.
                switching = threading.Thread(target=self.library.switch, args=(third,), daemon=True)
                switching.start()
                switching.join(2)

        payload = self.upload_from_an_old_session(move)
        self.assertEqual((third / "DSC_0300.JPG").read_bytes(), payload)
        self.assertFalse((self.other / "DSC_0300.JPG").exists())
        self.assertEqual(self.names(), ["DSC_0300.JPG"])

    def test_truncated_upload_from_an_old_session_leaves_nothing_behind(self):
        ftp = self.connect_ftp()
        self.chooser.return_value = self.other
        self.assertEqual(self.choose()[0], 200)
        payload = make_jpeg(seed=33, size=(2400, 1600))

        data_sock = ftp.transfercmd("STOR DSC_CUT.JPG")
        data_sock.sendall(payload[: len(payload) // 2])
        data_sock.close()
        ftp.voidresp()

        self.assertTrue(wait_until(lambda: not (self.photos_dir / "DSC_CUT.JPG").exists()))
        self.assertFalse((self.other / "DSC_CUT.JPG").exists())
        self.assertEqual(self.names(), ["DSC_0100.JPG", "DSC_0101.JPG"])

    def test_second_choose_while_the_dialog_is_open_is_refused(self):
        """Two stacked dialogs on the PC would race to decide the folder."""
        opened, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def slow_dialog(initial):
            opened.set()
            release.wait(10)
            return None

        self.chooser.side_effect = slow_dialog
        first: list = []
        worker = threading.Thread(target=lambda: first.append(self.choose()))
        worker.start()
        self.assertTrue(opened.wait(5))

        self.assertEqual(self.choose()[0], 409)
        release.set()
        worker.join(5)
        self.assertEqual(first, [(200, {"changed": False})])
        self.assertEqual(self.chooser.call_count, 1)


if __name__ == "__main__":
    unittest.main()
