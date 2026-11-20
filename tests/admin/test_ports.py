from __future__ import annotations

import http.client
import socket
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.camera.settings import parse_settings  # noqa: E402
from app.camera.station import Station  # noqa: E402
from app.system.config import ConfigFile  # noqa: E402
from tests.admin.case import AdminCase  # noqa: E402
from tests.support import PASSWORD, USER, SSEClient, free_port, get_json, next_camera, post_from_viewer, refused, setUpModule, wait_until  # noqa: E402


class AdminHttpPortTests(AdminCase):
    def test_new_web_port_serves_and_the_old_one_is_released(self):
        """The admin page moves itself to the new port; viewers left on the old one must notice instead of hanging on."""
        old_port = self.http_port
        stream = socket.create_connection(("127.0.0.1", old_port), timeout=5)
        self.addCleanup(stream.close)
        stream.sendall(b"GET /events HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        opened = b""
        while b"retry: 2000" not in opened:
            chunk = stream.recv(4096)
            self.assertTrue(chunk, "the event stream must open")
            opened += chunk
        new_port = free_port()

        status, body = self.save({"http_port": new_port})

        self.assertEqual((status, body["settings"]["http_port"]), (200, new_port))
        self.assertEqual(get_json(new_port, "/api/admin/settings")[1]["settings"]["http_port"], new_port)
        self.assertEqual(self.http_get(new_port, "/")[0], 200)
        self.assertTrue(wait_until(lambda: refused(old_port)))
        try:
            while stream.recv(4096):
                pass
        except TimeoutError:
            self.fail("the open event stream on the old port must end")
        self.assertEqual(self.saved()["http_port"], new_port)
        self.login(self.raw["ftp"]["port"]).voidcmd("NOOP")

    def test_taken_web_port_keeps_the_old_viewer(self):
        with socket.socket() as blocker:
            blocker.bind(("127.0.0.1", 0))
            blocker.listen()
            taken = blocker.getsockname()[1]
            old_port = self.http_port

            self.assertEqual(self.save({"http_port": taken}), (400, {"errors": {"http_port": "in_use"}}))

        self.assertEqual(self.http_port, old_port)
        self.assertEqual(self.http_get(old_port, "/")[0], 200)
        self.assertNotIn("http_port", self.saved())

    def test_web_port_waits_for_a_valid_ftp_change_saved_with_it(self):
        """One Save is one change: a taken FTP port must not leave the viewer moved and the camera unchanged."""
        with socket.socket() as blocker:
            blocker.bind(("127.0.0.1", 0))
            blocker.listen()
            new_http = free_port()
            status, _ = self.save({"http_port": new_http}, {"port": blocker.getsockname()[1]})
        self.assertEqual(status, 400)
        self.assertTrue(refused(new_http), "the new web port must be released again")
        self.assertEqual(self.http_get(self.http_port, "/")[0], 200)

    def test_terminal_that_cannot_print_still_moves_the_page_and_releases_the_old_port(self):
        """Printing the new values is a courtesy; a closed Terminal must not leave the page unanswered and the old port open."""
        self.applied.side_effect = BrokenPipeError(32, "Broken pipe")
        old_port, new_port = self.http_port, free_port()

        self.assertEqual(self.save({"http_port": new_port})[0], 200)
        self.assertTrue(wait_until(lambda: refused(old_port)))
        self.assertEqual(get_json(new_port, "/api/admin/settings")[0], 200)

    def test_folder_dialog_still_open_from_the_old_port_blocks_a_second_one(self):
        """Two stacked dialogs on the PC would race to decide the folder, whichever port the page is on now."""
        opened, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def slow_dialog(initial):
            opened.set()
            release.wait(10)
            return None

        def choose_on_the_old_port():
            try:
                post_from_viewer(old_port, "/api/folder/choose")
            except OSError:
                pass  # the port change closes this connection while the dialog stays open

        old_port, new_port = self.http_port, free_port()
        with mock.patch("app.system.folder_dialog.choose_folder", side_effect=slow_dialog) as chooser:
            worker = threading.Thread(target=choose_on_the_old_port)
            worker.start()
            self.assertTrue(opened.wait(5))
            self.assertEqual(self.save({"http_port": new_port})[0], 200)

            self.assertEqual(post_from_viewer(new_port, "/api/folder/choose")[0], 409)
            release.set()
            worker.join(5)
        self.assertEqual(chooser.call_count, 1)

    @staticmethod
    def http_get(port: int, path: str) -> tuple[int, bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        try:
            conn.request("GET", path)
            r = conn.getresponse()
            return r.status, r.read()
        finally:
            conn.close()


class AdminWildcardHostTests(AdminCase):
    """A real launch listens on every address, and SO_REUSEADDR lets that bind succeed beside a loopback-only listener."""

    host = "0.0.0.0"

    def test_web_port_another_program_holds_on_loopback_keeps_the_old_viewer(self):
        """The page would move to http://localhost:<port>, reach the other program, and lose the admin page for good."""
        old_port = self.http_port
        for family, address in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")):
            with self.subTest(address), socket.socket(family) as blocker:
                try:
                    blocker.bind((address, 0))
                except OSError:
                    self.skipTest(f"{address} cannot be bound here")
                blocker.listen()

                self.assertEqual(self.save({"http_port": blocker.getsockname()[1]}), (400, {"errors": {"http_port": "in_use"}}))
                self.assertEqual(self.http_port, old_port)
                self.assertEqual(get_json(old_port, "/")[0], 200)
        self.assertNotIn("http_port", self.saved())

    def test_launch_on_a_web_port_another_program_holds_on_loopback_stops_instead(self):
        """--open would show the other program at http://localhost:<port> as if it were this viewer."""
        ftp_port = free_port()
        with socket.socket() as blocker:
            blocker.bind(("127.0.0.1", 0))
            blocker.listen()
            raw = {**self.raw, "http_port": blocker.getsockname()[1], "ftp": {**self.raw["ftp"], "port": ftp_port}}
            station = Station(self.library, parse_settings(raw, True), ConfigFile(self.config_path), lambda: [], host=self.host)
            with self.assertRaises(OSError):
                station.start()
        self.assertTrue(refused(ftp_port), "the FTP port must not stay bound")


class AdminNoFtpTests(AdminCase):
    """With --no-ftp an external server receives the photos, so only the viewer's port is this program's to change."""

    ftp_enabled = False

    def test_settings_have_no_ftp_part_and_refuse_one(self):
        self.assertEqual(get_json(self.http_port, "/api/admin/settings")[1]["settings"], {"http_port": self.raw["http_port"], "preview_cache_mb": 256, "thumb_cache_mb": 128, "ftp": None})
        ftp = {"user": USER, "password": PASSWORD, "port": free_port(), "passive_ports": [60000, 60100]}
        self.assertEqual(self.save({"ftp": ftp}), (400, {"errors": {"ftp": "invalid"}}))

    def test_camera_status_says_ftp_is_off(self):
        self.assertEqual(get_json(self.http_port, "/api/admin/status")[1]["camera"], {"state": "ftp_off", "last_sent": None})
        sse = SSEClient(self.http_port)
        self.addCleanup(sse.close)
        self.assertEqual(next_camera(sse), {"state": "ftp_off", "last_sent": None})

    def test_cache_caps_can_change_without_ftp(self):
        """An external FTP server fills the folder just the same, so its thumbnails and previews need the same caps."""
        status, body = self.save({"preview_cache_mb": 500, "thumb_cache_mb": 64})
        self.assertEqual((status, body["settings"]["preview_cache_mb"], body["settings"]["thumb_cache_mb"]), (200, 500, 64))
        self.assertEqual((self.saved()["preview_cache_mb"], self.saved()["thumb_cache_mb"]), (500, 64))

    def test_web_port_can_still_change(self):
        new_port = free_port()
        self.assertEqual(self.save({"http_port": new_port})[0], 200)
        self.assertEqual(get_json(new_port, "/api/admin/settings")[0], 200)


if __name__ == "__main__":
    unittest.main()
