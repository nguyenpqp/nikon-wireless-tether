from __future__ import annotations

import ftplib
import io
import json
import queue
import shutil
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.camera.ftp import FtpService  # noqa: E402
from app.library.model import RENDITIONS, THUMB  # noqa: E402
from app.library.photo_library import PhotoLibrary  # noqa: E402
from app.server.events import EndStream  # noqa: E402
from app.server.servers import ViewerServer  # noqa: E402
from tests.share.case import AlbumCase, request, setUpModule, write_photos  # noqa: E402
from tests.support import PASSWORD, USER, make_jpeg, post_from_viewer, wait_until  # noqa: E402


class LiveAlbumTests(AlbumCase):
    def setUp(self):
        super().setUp()
        self.ftp = FtpService(self.camera, USER, PASSWORD, host="127.0.0.1", port=0)
        self.ftp.start()
        self.addCleanup(self.ftp.stop)
        self.remembered: list[Path] = []
        self.lan = ViewerServer(self.camera, "127.0.0.1", 0, on_folder_changed=self.remembered.append)
        self.lan.start()
        self.addCleanup(self.lan.stop)
        self.on_camera = self.albums.shooting()

    def upload(self, name: str, seed: int) -> None:
        ftp = ftplib.FTP()
        ftp.connect("127.0.0.1", self.ftp.port, timeout=10)
        ftp.login(USER, PASSWORD)
        try:
            ftp.storbinary(f"STOR {name}", io.BytesIO(make_jpeg(seed=seed, size=(400, 300))))
        finally:
            ftp.quit()

    def switch_camera(self, folder: Path) -> None:
        with mock.patch("app.system.folder_dialog.choose_folder", return_value=folder):
            status, body = post_from_viewer(self.lan.port, "/api/folder/choose")
        self.assertEqual(status, 200, body)

    def test_an_upload_reaches_the_album_as_fast_as_the_lan(self):
        album = self.stream(self.link(self.on_camera, "events"))
        started = time.perf_counter()
        self.upload("DSC_0100.JPG", seed=100)
        name, data = album.next()
        self.assertEqual((name, data["name"]), ("photo-added", "DSC_0100.JPG"))
        self.assertLess(time.perf_counter() - started, 2, "no polling delay")
        self.assertEqual(self.get(self.link(self.on_camera, "thumbs/DSC_0100.JPG"))[0], 200)

    def test_an_admin_delete_reaches_the_album(self):
        album = self.stream(self.link(self.on_camera, "events"))
        epoch = self.camera.page(None, 1)[0]
        with mock.patch("app.system.trash.available", return_value=False):
            status, body = post_from_viewer(self.lan.port, "/api/photos/delete",
                                            body=json.dumps({"epoch": epoch, "indexes": [0], "permanent": True}).encode())
        self.assertEqual(status, 200, body)
        name, data = album.next()
        self.assertEqual((name, data["indexes"]), ("photos-deleted", [0]))

    def test_a_request_caught_by_a_camera_move_never_reaches_the_new_folder(self):
        """The camera's next folder is private; a request that picked the camera's library just before the move must not read it."""
        private = self.root / "private"
        write_photos(private, ["CAM_0001.JPG", "PRIVATE.JPG"], seed=50)
        pick = self.albums.library

        def picked_then_moved(album):
            library = pick(album)
            if library is self.camera:
                self.camera.switch(private)
            return library

        for rest, refused in (("api/photos", 503), ("photos/CAM_0001.JPG", 404), ("thumbs/CAM_0001.JPG", 404), ("api/photos/CAM_0001.JPG", 404)):
            with self.subTest(rest), mock.patch.object(self.albums, "library", picked_then_moved):
                status, _, body = self.get(self.link(self.on_camera, rest))
                self.assertEqual(status, refused, body[:200])
                self.assertNotIn(b"PRIVATE", body)
            self.camera.switch(self.camera_dir)
        with mock.patch.object(self.albums, "library", picked_then_moved):
            stream = self.stream(self.link(self.on_camera, "events"))
        self.assertTrue(stream.closed.wait(5), "the page reconnects instead of hearing the private folder")
        rendered = [self.camera.cache.target(kind, private / name) for kind in RENDITIONS for name in ("CAM_0001.JPG", "PRIVATE.JPG")]
        self.assertFalse(any(p.exists() for p in rendered), "nothing rendered from the private folder")
        self.camera.switch(self.camera_dir)
        self.assertIs(self.albums.library(self.on_camera), self.camera)
        look_up = self.camera.path

        def looked_up_then_moved(name):
            path = look_up(name)
            self.camera.switch(private)
            return path

        with self.subTest(moved="after the check"), mock.patch.object(self.camera, "path", looked_up_then_moved):
            status, _, body = self.get(self.link(self.on_camera, "api/photos/CAM_0001.JPG"))
            self.assertEqual(status, 404, body[:200])
        self.camera.switch(self.camera_dir)
        with self.subTest(moved="after the check, rendering"), mock.patch.object(self.camera, "path", looked_up_then_moved):
            status, _, body = self.get(self.link(self.on_camera, "thumbs/CAM_0001.JPG"))
        self.assertEqual(status, 200, "the thumb is made from the very file that was checked, which is the album's")
        self.assertEqual(body, self.camera.cache.target(THUMB, self.camera_dir / "CAM_0001.JPG").read_bytes())
        self.assertFalse(self.camera.cache.target(THUMB, private / "CAM_0001.JPG").exists(), "nothing rendered from the private folder")
        self.camera.switch(self.camera_dir)

    def test_a_rename_reaches_open_pages_of_that_album_only(self):
        renamed, other, on_camera = (self.stream(self.link(album, "events")) for album in (self.a, self.b, self.on_camera))
        self.albums.rename(self.a.id, "Đám cưới")
        self.albums.rename(self.on_camera.id, "Đang chụp")
        self.assertEqual(renamed.next()[0], "album-renamed", "a page on the album's own library hears of the new name")
        self.assertEqual(on_camera.next()[0], "album-renamed", "so does a page on the camera's library")
        self.assertEqual(self.get_json(self.link(self.a, "api/folder"))["name"], "Đám cưới", "the page reads the new name")
        with self.assertRaises(queue.Empty, msg="another album's page hears nothing"):
            other.next(timeout=0.5)
        self.assertFalse(renamed.closed.is_set(), "a rename keeps the page's stream, unlike turning the album off")

    def test_a_stream_caught_by_a_link_change_ends(self):
        """A stream whose request passed the old link just before it changed subscribes too late to hear EndStream."""
        pick = self.albums.library

        def picked_then_changed(album):
            library = pick(album)
            self.albums.change_link(album.id)
            return library

        with mock.patch.object(self.albums, "library", picked_then_changed):
            stream = self.stream(self.link(self.a, "events"))
        self.assertTrue(stream.closed.wait(5), "the old link's page hears nothing more of the album")

    def test_a_stream_caught_by_the_camera_moving_onto_its_album_ends(self):
        """The album's own library is retired at once, and a stream subscribing to it afterwards would never hear another photo."""
        own = self.albums.library(self.b)
        retired = own.subscribe()
        self.addCleanup(own.unsubscribe, retired)
        pick = self.albums.library
        heard = []

        def picked_then_moved(album):
            library = pick(album)
            if library is own:
                self.camera.switch(self.b_dir)
                heard.append(retired.get(timeout=5))
            return library

        with mock.patch.object(self.albums, "library", picked_then_moved):
            stream = self.stream(self.link(self.b, "events"))
        self.assertEqual([type(item) for item in heard], [EndStream], "the own library was retired before the stream subscribed")
        self.assertTrue(stream.closed.wait(5), "the page reconnects to the camera's live library")

    def test_the_camera_moving_onto_an_album_during_its_first_scan_leaves_one_library(self):
        """One folder has one library, or two would render and trim the same cache folders against each other."""
        scan = PhotoLibrary.scan

        def scan_then_move(library):
            scan(library)
            if library is not self.camera and library.directory == self.b_dir:
                self.camera.switch(self.b_dir)

        with mock.patch.object(PhotoLibrary, "scan", scan_then_move):
            self.assertIs(self.albums.library(self.b), self.camera)
        self.assertNotIn(self.b.id, self.albums._own, "no second library left on the camera's folder")

    def test_funnel_pointed_at_the_lan_viewer_is_never_admin(self):
        """Funnel connects from loopback too; were it ever to point at the viewer's port, its visitors must not be the admin."""
        # Host as an internet visitor may set it: Funnel routes by the TLS name.
        funnel = {"Host": "localhost", "X-Forwarded-For": "198.51.100.1", "Origin": f"http://localhost:{self.lan.port}",
                  "Content-Type": "application/json"}
        status, _, body = request(self.lan.port, "/api/folder", headers=funnel)
        self.assertEqual(status, 403)
        self.assertNotIn(str(self.camera_dir).encode(), body)
        self.assertEqual(request(self.lan.port, "/api/folder/open", "POST", funnel, b"{}")[0], 403)
        self.assertTrue(json.loads(request(self.lan.port, "/api/folder")[2])["local"], "the admin's own browser still is")

    def test_camera_moving_away_leaves_the_album_on_its_folder(self):
        album = self.stream(self.link(self.on_camera, "events"))
        shoot2 = self.root / "shoot2"
        shoot2.mkdir()
        self.switch_camera(shoot2)
        self.assertTrue(album.closed.wait(5), "the page reconnects to the album's own library")
        names = [p["name"] for p in self.get_json(self.link(self.on_camera, "api/photos"))["photos"]]
        self.assertEqual(names, ["CAM_0001.JPG"])
        again = self.stream(self.link(self.on_camera, "events"))
        self.upload("DSC_0200.JPG", seed=200)
        self.assertTrue(wait_until(lambda: self.camera.has("DSC_0200.JPG")))
        with self.assertRaises(queue.Empty, msg="the camera's new folder is not this album"):
            again.next(timeout=1)

    def test_camera_moving_onto_an_album_folder_makes_it_live(self):
        b = self.stream(self.link(self.b, "events"))
        self.switch_camera(self.b_dir)
        self.assertTrue(b.closed.wait(5), "the page leaves the album's own library")
        b = self.stream(self.link(self.b, "events"))
        started = time.perf_counter()
        self.upload("DSC_0300.JPG", seed=300)
        name, data = b.next()
        self.assertEqual((name, data["name"]), ("photo-added", "DSC_0300.JPG"))
        self.assertLess(time.perf_counter() - started, 2)

    def test_an_album_on_an_unplugged_drive_comes_back_live(self):
        library = self.albums.library(self.a)
        self.a_dir.rename(self.root / "unplugged")
        time.sleep(0.3)
        self.assertEqual(self.get(self.link(self.a, "api/photos"))[0], 503, "not the stale listing")
        (self.root / "unplugged").rename(self.a_dir)
        write_photos(self.a_dir, ["A_0003.JPG"], seed=30)
        self.assertTrue(wait_until(lambda: library.has("A_0003.JPG"), timeout=5), "the watcher outlived the missing folder")

    def test_a_file_copied_into_another_album_shows_up(self):
        stream = self.stream(self.link(self.a, "events"))
        write_photos(self.root / "incoming", ["A_0003.JPG"], seed=13)
        shutil.copy2(self.root / "incoming" / "A_0003.JPG", self.a_dir / "A_0003.JPG")
        name, data = stream.next(timeout=5)
        self.assertEqual((name, data["name"]), ("photo-added", "A_0003.JPG"))


if __name__ == "__main__":
    unittest.main()
