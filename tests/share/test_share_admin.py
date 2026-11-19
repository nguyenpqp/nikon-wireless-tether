from __future__ import annotations

import json
import os
import queue
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.camera.settings import parse_settings  # noqa: E402
from app.camera.station import Station  # noqa: E402
from app.library.model import PREVIEW  # noqa: E402
from tests.share.case import ShareCase, Stream, request, setUpModule, write_photos  # noqa: E402
from tests.support import free_port, post_from_viewer, wait_until  # noqa: E402


class AlbumPreviewCapTests(ShareCase):
    def test_the_preview_cap_holds_for_every_album_folder(self):
        """Each album folder keeps its own .previews, which must not fill the disk any more than the camera folder's does."""
        raw = {"http_port": free_port(), "preview_cache_mb": 1024, "ftp": None}
        station = Station(self.camera, parse_settings(raw, False), self.share.config, lambda: [], host="127.0.0.1", share=self.share)
        station.start()
        self.addCleanup(station.stop)

        def previews_of(folder: Path) -> Path:
            previews = folder / PREVIEW.dir
            previews.mkdir()
            for i, name in enumerate(("OLD.JPG", "NEW.JPG")):
                # Sparse, so 60 MB each takes no time to write.
                with open(previews / name, "wb") as f:
                    f.truncate(60 << 20)
                os.utime(previews / name, (1000 + i, 1000 + i))
            return previews

        def build(folder: Path) -> None:
            added = self.add_album(folder)
            self.share.albums.library(next(a for a in self.share.albums.list() if a.id == added["id"]))

        a_previews = previews_of(self.a_dir)
        build(self.a_dir)
        status, body = post_from_viewer(station.viewer.port, "/api/admin/settings", body=json.dumps({**raw, "preview_cache_mb": 100}).encode())
        self.assertEqual(status, 200, body)
        self.assertTrue(wait_until(lambda: not (a_previews / "OLD.JPG").exists()), "an album built before the change")
        self.assertTrue((a_previews / "NEW.JPG").exists())

        b_dir = self.root / "album-b"
        write_photos(b_dir, ["B_0001.JPG"], seed=20)
        b_previews = previews_of(b_dir)
        build(b_dir)
        self.assertTrue(wait_until(lambda: not (b_previews / "OLD.JPG").exists()), "an album built after the change")
        self.assertTrue((b_previews / "NEW.JPG").exists())


class ShareAdminTests(ShareCase):
    def test_only_the_admin_sees_or_changes_sharing(self):
        album = self.add_album(self.a_dir)
        with mock.patch("app.server.servers.is_loopback", return_value=False):
            status, _, body = request(self.lan.port, "/api/admin/share")
            self.assertEqual(status, 403)
            self.assertNotIn(album["secret"].encode(), body)
            for action in ("on", "albums/add", "albums/link", "albums/remove", "albums/rename"):
                self.assertEqual(self.act(action, {"id": album["id"], "name": "x"})[0], 403)
        for origin in ("http://evil.example", None):
            self.assertEqual(post_from_viewer(self.lan.port, "/api/admin/share/on", origin)[0], 403)
        self.assertFalse(self.state()["on"])

    def test_albums_are_added_renamed_and_kept_in_the_settings_file(self):
        album = self.add_album(self.a_dir)
        self.assertEqual((album["name"], album["count"]), ("album-a", 1))
        self.assertRegex(album["secret"], r"^[A-Za-z0-9_-]{24}$")
        status, state = self.act("albums/rename", {"id": album["id"], "name": "  Đám cưới  "})
        self.assertEqual(status, 200)
        self.assertEqual(state["albums"][0]["name"], "Đám cưới")
        saved = json.loads(self.config_path.read_text())["albums"]
        self.assertEqual(saved, [{"id": album["id"], "name": "Đám cưới", "folder": str(self.a_dir), "secret": album["secret"]}])
        self.assertEqual(self.act("albums/rename", {"id": album["id"], "name": " "}), (400, {"error": "invalid_name"}))
        with mock.patch("app.system.folder_dialog.choose_folder", return_value=self.a_dir):
            self.assertEqual(self.act("albums/add"), (409, {"error": "duplicate"}))
        self.assertEqual(self.act("albums/remove", {"id": "00000000"}), (404, {"error": "no_album"}))

    def test_admin_stream_hears_of_changes_and_viewers_do_not(self):
        admin = Stream(self.lan.port, "/events")
        self.addCleanup(admin.close)
        with mock.patch("app.server.servers.is_loopback", return_value=False):
            viewer = Stream(self.lan.port, "/events")
        self.addCleanup(viewer.close)
        self.add_album(self.a_dir)
        self.assertEqual(admin.next(), ("share", {}))
        with self.assertRaises(queue.Empty):
            viewer.next(timeout=0.5)


class LaunchTests(ShareCase):
    def test_share_port_must_be_a_port(self):
        import tether

        config = mock.Mock(get=lambda key: None)
        for port in (0, 70000):
            with self.subTest(port), self.assertRaises(SystemExit):
                tether.resolve_share_port(tether.build_parser().parse_args(["--share-port", str(port)]), config)
        self.assertEqual(tether.resolve_share_port(tether.build_parser().parse_args([]), config), 8090)
        config.update.assert_not_called()

    def test_a_new_share_port_is_kept_even_when_sharing_is_already_on(self):
        """Sharing that is on is never turned on again, and the LAN links sent with the new port must keep working."""
        import tether

        config = mock.Mock(get=lambda key: {"share_port": 8090, "share_on": True}.get(key))
        self.assertEqual(tether.resolve_share_port(tether.build_parser().parse_args(["--share-port", "9000"]), config), 9000)
        config.update.assert_called_once_with(share_port=9000)

    def test_a_clash_with_the_viewer_port_shows_on_the_card_instead_of_stopping_the_launch(self):
        """Someone who never shares may well use 8090 for the viewer or the FTP passive range."""
        self.act("on")
        self.share.stop()
        self.port = self.lan.port
        again = self.make_share()
        self.assertEqual((again.state()["listening"], again.state()["error"]), (False, "port_in_use"))
        self.assertEqual(request(self.lan.port, "/api/folder")[0], 200, "the viewer keeps its port")


if __name__ == "__main__":
    unittest.main()
