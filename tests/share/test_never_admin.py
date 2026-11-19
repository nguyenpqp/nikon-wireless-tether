from __future__ import annotations

import logging
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.library.photo_library import PhotoLibrary  # noqa: E402
from app.server import access, handler  # noqa: E402
from app.server.events import CameraChanged, ShareChanged  # noqa: E402
from tests.share.case import AlbumCase, setUpModule, write_photos  # noqa: E402
from tests.support import PASSWORD  # noqa: E402


def paths_of(route: handler.Route) -> str:
    return route.path + ("DSC_0001.JPG" if route.path.endswith("/") and route.path != "/" else "")


class NeverAdminTests(AlbumCase):
    def setUp(self):
        super().setUp()
        # Give the listener a station and a share, so only the role, not a missing object, can refuse their routes.
        self.server.station = mock.Mock()
        self.server.station.camera_status.return_value = {"state": "connected", "ip": "192.0.2.7", "last_sent": None}
        self.server.share = mock.Mock()
        self.server.share.act.return_value = (200, {})
        self.mutators = [
            mock.patch.object(PhotoLibrary, "delete", side_effect=AssertionError("delete")),
            mock.patch.object(PhotoLibrary, "switch", side_effect=AssertionError("switch")),
        ]
        for patcher in self.mutators:
            patcher.start()
            self.addCleanup(patcher.stop)

    def admin_like_headers(self, port: int) -> dict:
        return {"Host": "localhost", "Origin": f"http://localhost:{port}", "Content-Type": "application/json"}

    def test_every_lan_route_and_method_from_loopback_with_localhost_headers(self):
        visitor_ok = {r.path for r in handler._GET_ROUTES if access.Role.VISITOR in r.roles}
        forbidden_text = [str(self.camera_dir).encode(), self.b.secret.encode(), b'"local": true', b"192.0.2.7", PASSWORD.encode()]
        for origin_port in (self.server.port, 8080):
            headers = self.admin_like_headers(origin_port)
            for route in (*handler._GET_ROUTES, *handler._POST_ROUTES):
                for prefix in ("", f"/a/{self.a.secret}"):
                    for method in ("GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"):
                        path = prefix + paths_of(route)
                        if path.endswith("/events") and method == "GET":
                            continue
                        with self.subTest(path=path, method=method, origin=origin_port):
                            status, _, body = self.get(path, method=method, headers=headers, body=b"{}")
                            if not prefix:
                                self.assertIn(status, (403, 501), "outside an album link nothing is served")
                            elif method == "GET" and route.path in visitor_ok and route in handler._GET_ROUTES:
                                self.assertIn(status, (200, 404))
                            else:
                                self.assertIn(status, (404, 501))
                            for text in forbidden_text:
                                self.assertNotIn(text, body)
        self.server.share.act.assert_not_called()
        self.server.share.state.assert_not_called()
        self.server.station.apply.assert_not_called()
        self.server.station.admin_settings.assert_not_called()

    def test_the_folder_payload_is_the_visitor_one(self):
        self.assertEqual(
            self.get_json(self.link(self.a, "api/folder")),
            {"name": "album-a", "path": None, "can_change": False, "local": False, "album": True},
        )

    def test_role_ignores_the_peer_address(self):
        with mock.patch("app.server.servers.is_loopback", return_value=False):
            self.assertEqual(self.get_json(self.link(self.a, "api/folder"))["local"], False)
            status, _, _ = self.get(self.link(self.a, "api/admin/settings"), headers=self.admin_like_headers(self.server.port))
            self.assertEqual(status, 404)

    def test_visitors_get_no_camera_event(self):
        album = self.albums.add(self.camera_dir)
        stream = self.stream(self.link(album, "events"))
        self.camera.notify(CameraChanged())
        self.camera.notify(ShareChanged())
        write_photos(self.camera_dir, ["CAM_0002.JPG"], seed=3)
        self.camera.add(self.camera_dir / "CAM_0002.JPG")
        self.assertEqual(stream.next()[0], "photo-added")
        self.server.station.camera_status.assert_not_called()

    def test_responses_carry_no_referrer(self):
        _, response, _ = self.get(self.link(self.a))
        self.assertEqual(response.getheader("Referrer-Policy"), "no-referrer")

    def test_the_secret_stays_out_of_the_log(self):
        with self.assertLogs("app.server.handler", logging.DEBUG) as logs:
            self.get(self.link(self.a, "api/photos"))
        self.assertTrue(logs.output)
        self.assertNotIn(self.a.secret, "\n".join(logs.output))


if __name__ == "__main__":
    unittest.main()
