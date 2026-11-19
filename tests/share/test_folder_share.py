from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.server.servers import ViewerServer  # noqa: E402
from tests.share.case import ShareCase, Stream, request, setUpModule  # noqa: E402
from tests.support import post_from_viewer  # noqa: E402


class FolderShareTests(ShareCase):
    VIEWER_PATHS = ("/", "/api/folder", "/api/photos", "/api/photos/CAM_0001.JPG", "/thumbs/CAM_0001.JPG", "/photos/CAM_0001.JPG", "/events")

    def from_lan(self, path: str) -> tuple[int, bytes]:
        with mock.patch("app.server.servers.is_loopback", return_value=False):
            status, _, body = request(self.lan.port, path)
        return status, body

    def lan_stream(self) -> Stream:
        with mock.patch("app.server.servers.is_loopback", return_value=False):
            stream = Stream(self.lan.port, "/events")
        self.addCleanup(stream.close)
        self.assertEqual(stream.status, 200)
        return stream

    def test_an_existing_setup_keeps_the_folder_open_to_the_lan(self):
        self.assertNotIn("share_folder", json.loads(self.config_path.read_text()) if self.config_path.exists() else {})
        state = self.state()
        self.assertEqual(state["folder"], {"path": str(self.camera_dir), "count": 1, "on": True})
        self.assertEqual(state["viewer_port"], self.lan.port, "the folder's LAN links point at this viewer")
        for path in self.VIEWER_PATHS[:-1]:
            self.assertEqual(self.from_lan(path)[0], 200, path)

    def test_turning_off_locks_out_lan_viewers_but_not_this_pc_or_album_links(self):
        album = self.add_album(self.a_dir)
        self.assertEqual(self.act("on")[0], 200)
        status, state = self.act("folder/off")
        self.assertEqual((status, state["folder"]["on"]), (200, False))
        for path in self.VIEWER_PATHS:
            status, body = self.from_lan(path)
            self.assertEqual(status, 403, path)
            self.assertIn("Thư mục đang chụp đã tắt chia sẻ".encode(), body, path)
        self.assertEqual(request(self.lan.port, "/api/photos")[0], 200, "the admin page keeps working")
        self.assertEqual(request(self.lan.port, "/thumbs/CAM_0001.JPG")[0], 200)
        self.assertEqual(self.album_get(f"/a/{album['secret']}/api/photos"), 200, "album links keep working")
        self.assertIs(json.loads(self.config_path.read_text())["share_folder"], False)

        status, state = self.act("folder/on")
        self.assertEqual((status, state["folder"]["on"]), (200, True))
        for path in self.VIEWER_PATHS[:-1]:
            self.assertEqual(self.from_lan(path)[0], 200, path)

    def test_turning_off_ends_open_lan_streams_only(self):
        on_camera = self.add_album(self.camera_dir)
        self.act("on")
        visitor = Stream(self.port, f"/a/{on_camera['secret']}/events")
        self.addCleanup(visitor.close)
        admin = Stream(self.lan.port, "/events")
        self.addCleanup(admin.close)
        viewer = self.lan_stream()
        self.act("folder/off")
        self.assertTrue(viewer.closed.wait(5), "the LAN viewer's open stream ends")
        self.assertEqual(admin.next(), ("share", {}))
        self.assertFalse(visitor.closed.wait(0.5))
        self.assertFalse(admin.closed.is_set())

    def test_a_stream_that_subscribes_as_sharing_turns_off_ends_too(self):
        real_subscribe = self.camera.subscribe

        def subscribe_late():
            q = real_subscribe()
            self.share.folder_on = False
            return q

        with mock.patch.object(self.camera, "subscribe", side_effect=subscribe_late):
            viewer = self.lan_stream()
        self.assertTrue(viewer.closed.wait(5))

    def test_funnel_or_a_proxy_on_the_viewer_port_is_refused_too(self):
        self.act("folder/off")
        status, _, _ = request(self.lan.port, "/api/photos", headers={"X-Forwarded-For": "203.0.113.5"})
        self.assertEqual(status, 403)

    def test_the_choice_survives_a_restart(self):
        self.act("folder/off")
        self.share.stop()
        again = self.make_share()
        self.assertFalse(again.state()["folder"]["on"])
        lan = ViewerServer(self.camera, "127.0.0.1", 0, share=again)
        lan.start()
        self.addCleanup(lan.stop)
        with mock.patch("app.server.servers.is_loopback", return_value=False):
            self.assertEqual(request(lan.port, "/api/folder")[0], 403)

    def test_a_choice_that_cannot_be_saved_holds_for_the_run_both_ways(self):
        stream = self.lan_stream()
        with mock.patch.object(self.share.config, "update", side_effect=OSError("read-only")):
            self.assertEqual(self.act("folder/off"), (500, {"error": "unsaved_for_run"}))
            self.assertTrue(stream.closed.wait(5))
            self.assertEqual(self.from_lan("/api/folder")[0], 403)
            self.assertEqual(self.act("folder/on"), (500, {"error": "unsaved_for_run"}))
            self.assertEqual(self.from_lan("/api/folder")[0], 200)
            self.act("folder/off")
            self.assertFalse(self.state()["folder"]["on"])
        self.share.stop()
        self.assertTrue(self.make_share().folder_on, "the next run uses the choice last saved")

    def test_only_the_admin_turns_it_off_or_on(self):
        with mock.patch("app.server.servers.is_loopback", return_value=False):
            self.assertEqual(self.act("folder/off")[0], 403)
        self.assertEqual(post_from_viewer(self.lan.port, "/api/admin/share/folder/off", "http://evil.example")[0], 403)
        self.assertTrue(self.state()["folder"]["on"])


if __name__ == "__main__":
    unittest.main()
