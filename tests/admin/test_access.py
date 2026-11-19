from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tests.admin.case import AdminCase  # noqa: E402
from tests.support import PASSWORD, get_json, not_from_this_viewer, post_from_viewer, setUpModule  # noqa: E402


class AdminAccessTests(AdminCase):
    def test_lan_viewer_cannot_read_or_change_settings_or_status(self):
        """Anyone on the shoot's Wi-Fi can open the viewer, and the FTP password is write access to the PC."""
        with mock.patch("app.server.servers.is_loopback", return_value=False):
            for path in ("/api/admin/settings", "/api/admin/status"):
                with self.subTest(path):
                    status, body = get_json(self.http_port, path)
                    self.assertEqual(status, 403)
                    self.assertNotIn(PASSWORD.encode(), body)
            self.assertEqual(self.save({}, {"password": "taken-over"})[0], 403)
        self.assertEqual(self.saved()["password"], PASSWORD)
        self.login(self.raw["ftp"]["port"]).voidcmd("NOOP")

    def test_change_refuses_requests_not_sent_by_this_viewer(self):
        """Any web page open in the PC's browser also connects from loopback."""
        for origin, content_type in not_from_this_viewer(self.http_port):
            with self.subTest(origin=origin, content_type=content_type):
                self.assertEqual(self.save({}, {"password": "taken-over"}, origin, content_type)[0], 403)
        self.assertEqual(self.saved()["password"], PASSWORD)

    def test_viewer_on_this_computer_reads_settings_and_lan_addresses(self):
        status, body = get_json(self.http_port, "/api/admin/settings")
        self.assertEqual((status, body), (200, {"settings": self.raw, "addresses": ["192.168.1.20"], "saved": True}))

    def test_addresses_follow_the_network_without_a_restart(self):
        """The card re-reads them while open, so a PC that joins the camera's Wi-Fi shows its new IP."""
        self.station.addresses = lambda: ["192.168.1.20", "192.168.8.2"]
        status, body = get_json(self.http_port, "/api/admin/settings")
        self.assertEqual((status, body["addresses"]), (200, ["192.168.1.20", "192.168.8.2"]))

    def test_body_that_is_not_settings_is_refused(self):
        for body in (b"not json", b"[]", b"null"):
            with self.subTest(body):
                status, answer = post_from_viewer(self.http_port, "/api/admin/settings", body=body)
                self.assertEqual(status, 400)
                self.assertIn("errors", answer)


if __name__ == "__main__":
    unittest.main()
