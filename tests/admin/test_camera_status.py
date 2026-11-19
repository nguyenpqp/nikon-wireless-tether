from __future__ import annotations

import ftplib
import io
import json
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tests.admin.case import AdminCase  # noqa: E402
from tests.support import PASSWORD, USER, SSEClient, get_json, make_jpeg, next_camera, setUpModule, wait_until  # noqa: E402


class AdminCameraStatusTests(AdminCase):
    def status(self) -> dict:
        status, body = get_json(self.http_port, "/api/admin/status")
        self.assertEqual(status, 200)
        return body["camera"]

    def test_status_says_whether_the_camera_got_in_and_what_it_got_wrong(self):
        """Wrong user and wrong password need different fixes in the camera menu."""
        port = self.raw["ftp"]["port"]
        self.assertEqual(self.status(), {"state": "none", "last_sent": None})
        cases = [("someone", PASSWORD, "user"), (USER, "wrong-pw", "password")]
        for user, password, wrong in cases:
            with self.subTest(wrong=wrong):
                start = time.time()
                with self.assertRaises(ftplib.error_perm):
                    self.login(port, user, password)
                self.assertTrue(wait_until(lambda: self.status()["state"] == "login_failed" and self.status()["wrong"] == wrong))
                camera = self.status()
                self.assertEqual(camera["ip"], "127.0.0.1")
                self.assertGreaterEqual(camera["at"], start - 1)
                self.assertNotIn("wrong-pw", json.dumps(camera))

        self.login(port)
        camera = self.status()
        self.assertEqual((camera["state"], camera["ip"]), ("connected", "127.0.0.1"))

    def test_camera_reads_connected_only_during_its_session_and_keeps_its_last_upload_time(self):
        """The Z5II logs in, sends a burst and logs out, so "connected" alone would read as gone between bursts."""
        port = self.raw["ftp"]["port"]
        camera = self.login(port)
        self.assertEqual(self.status()["state"], "connected")
        before = time.time()
        camera.storbinary("STOR DSC_0001.JPG", io.BytesIO(make_jpeg(seed=1)))
        self.assertTrue(wait_until(lambda: self.status()["last_sent"] is not None))
        sent = self.status()["last_sent"]
        self.assertGreaterEqual(sent, before)
        camera.quit()
        self.assertTrue(wait_until(lambda: self.status()["state"] == "idle"))
        self.assertEqual((self.status()["last_sent"], self.status()["ip"]), (sent, "127.0.0.1"))

        self.login(port).quit()
        self.assertTrue(wait_until(lambda: self.status()["state"] == "idle"))
        self.assertEqual(self.status()["last_sent"], sent, "a session that sent nothing is not an upload")

    def test_two_sessions_read_connected_until_both_close(self):
        """A camera may open a second connection before its first one closes."""
        port = self.raw["ftp"]["port"]
        first, second = self.login(port), self.login(port)
        first.quit()
        time.sleep(0.2)
        self.assertEqual(self.status()["state"], "connected")
        second.quit()
        self.assertTrue(wait_until(lambda: self.status()["state"] == "idle"))

    def test_a_session_closed_for_a_newer_one_from_the_same_ip_no_longer_reads_connected(self):
        """A camera that lost Wi-Fi comes back on the same IP; its stale session is closed for it and must not hold the state."""
        with mock.patch("app.camera.ftp.FTP_CONNECTIONS_PER_IP", 2):
            self.assertEqual(self.save({}, {"password": "other-pw"})[0], 200)
        port = self.raw["ftp"]["port"]
        self.login(port, USER, "other-pw")
        sessions = [self.login(port, USER, "other-pw") for _ in range(2)]
        self.assertEqual(self.status()["state"], "connected")
        for session in sessions:
            session.quit()
        self.assertTrue(wait_until(lambda: self.status()["state"] == "idle"), self.status())

    def test_failed_login_stays_shown_after_its_connection_closes_until_a_login_succeeds(self):
        port = self.raw["ftp"]["port"]
        with self.assertRaises(ftplib.error_perm):
            self.login(port, USER, "wrong-pw")
        time.sleep(0.2)
        self.assertEqual(self.status()["state"], "login_failed")
        self.login(port)
        self.assertEqual(self.status()["state"], "connected")

    def test_viewers_see_the_camera_state_but_not_its_ip_or_a_failed_login(self):
        """The viewer is open to anyone on the shoot's Wi-Fi; only the admin needs to know where the camera is or what it got wrong."""
        port = self.raw["ftp"]["port"]
        admin = SSEClient(self.http_port)
        self.addCleanup(admin.close)
        with mock.patch("app.server.servers.is_loopback", return_value=False):
            viewer = SSEClient(self.http_port)
            self.addCleanup(viewer.close)
            self.assertEqual(next_camera(viewer), {"state": "none", "last_sent": None})
        self.assertEqual(next_camera(admin), {"state": "none", "last_sent": None})

        with self.assertRaises(ftplib.error_perm):
            self.login(port, USER, "wrong-pw")
        self.assertEqual(next_camera(admin)["wrong"], "password")
        camera = self.login(port)
        self.assertEqual(next_camera(admin)["ip"], "127.0.0.1")
        seen = [next_camera(viewer)]
        self.assertEqual(seen[0], {"state": "connected", "last_sent": None})
        camera.storbinary("STOR DSC_0001.JPG", io.BytesIO(make_jpeg(seed=1)))
        camera.quit()

        while seen[-1]["state"] != "idle":
            seen.append(next_camera(viewer))
        self.assertIsInstance(seen[-1]["last_sent"], float)
        for camera in seen:
            self.assertEqual(set(camera), {"state", "last_sent"})
        self.assertNotIn("127.0.0.1", json.dumps(seen))

    def test_status_during_a_save_neither_claims_the_old_login_nor_an_outage(self):
        """A page may ask while the server swaps; either answer would send the admin to the camera for nothing."""
        self.login(self.raw["ftp"]["port"])
        binding, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        real = self.station._new_ftp

        def slow_bind(ftp):
            binding.set()
            release.wait(10)
            return real(ftp)

        saved: list = []
        with mock.patch.object(self.station, "_new_ftp", side_effect=slow_bind):
            worker = threading.Thread(target=lambda: saved.append(self.save({}, {"password": "other-pw"})[0]))
            worker.start()
            self.assertTrue(binding.wait(5))
            self.assertEqual(self.status(), {"state": "none", "last_sent": None})
            release.set()
            worker.join(5)
        self.assertEqual(saved, [200])
        self.login(self.raw["ftp"]["port"], USER, "other-pw").voidcmd("NOOP")

    def test_new_settings_clear_a_login_made_with_the_old_ones(self):
        """The restart logged the camera out, so "logged in" would claim the camera already has the new values."""
        camera = self.login(self.raw["ftp"]["port"])
        camera.storbinary("STOR DSC_0001.JPG", io.BytesIO(make_jpeg(seed=1)))
        self.assertTrue(wait_until(lambda: self.status()["last_sent"] is not None))
        sse = SSEClient(self.http_port)
        self.addCleanup(sse.close)
        self.assertEqual(next_camera(sse)["state"], "connected")

        self.assertEqual(self.save({}, {"password": "other-pw"})[0], 200)
        self.assertEqual(self.status(), {"state": "none", "last_sent": None})
        self.assertEqual(next_camera(sse), {"state": "none", "last_sent": None}, "open pages learn of it without asking")


if __name__ == "__main__":
    unittest.main()
