from __future__ import annotations

import json
import socket
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.camera.settings import parse_settings  # noqa: E402
from app.camera.station import Station  # noqa: E402
from app.system.config import ConfigFile  # noqa: E402
from tests.share.case import ShareCase, request, setUpModule  # noqa: E402
from tests.support import PASSWORD, USER, free_ports, post_from_viewer, refused, wait_until  # noqa: E402


class AlbumPortTests(ShareCase):
    """The album port is changed from the Chia sẻ album dialog, and the Trong nhà links carry it."""

    def setUp(self):
        super().setUp()
        http_port, ftp_port, low = free_ports(3)
        self.raw = {"http_port": http_port, "preview_cache_mb": 256, "thumb_cache_mb": 128,
                    "ftp": {"user": USER, "password": PASSWORD, "port": ftp_port, "passive_ports": [low, low]}}
        self.start_station()
        self.album = self.add_album(self.a_dir)

    def start_station(self) -> None:
        self.applied = mock.Mock()
        self.station = Station(self.camera, parse_settings(self.raw, True), self.share.config, lambda: [], host="127.0.0.1",
                               on_applied=self.applied, share=self.share)
        self.station.start()
        self.addCleanup(self.station.stop)

    def move(self, port) -> tuple[int, dict | bytes]:
        return post_from_viewer(self.station.viewer.port, "/api/admin/share/port", body=json.dumps({"port": port}).encode())

    def album_path(self) -> str:
        return f"/a/{self.album['secret']}/api/folder"

    def test_a_new_port_serves_the_albums_and_the_old_one_closes(self):
        """Trong nhà links are http://<ip>:<port>/a/<secret>/, so the state the dialog builds them from must name the new port."""
        self.act("on")
        old, new = self.port, free_ports(1)[0]

        status, state = self.move(new)

        self.assertEqual((status, state["port"], state["listening"], state["addresses"]), (200, new, True, ["192.0.2.10"]))
        self.assertEqual(request(new, self.album_path())[0], 200)
        self.assertTrue(refused(old), "the old Trong nhà links stop working")
        self.assertEqual(self.saved()["share_port"], new, "the next launch uses it")

    def test_a_moved_port_reprints_the_terminal_instructions(self):
        """On Windows the printed firewall rule names the album port, and phones cannot reach a port without one."""
        self.act("on")
        with socket.create_server(("127.0.0.1", 0)) as other:
            self.move(other.getsockname()[1])
        self.move(self.port)
        self.applied.assert_not_called()

        self.assertEqual(self.move(free_ports(1)[0])[0], 200)

        self.applied.assert_called_once_with(self.station.settings)

    def test_funnel_follows_the_album_to_its_new_port(self):
        """The Ở xa link has no port, so it keeps working only if Funnel proxies to the port that now answers."""
        self.act("on")
        self.assertEqual(self.proxy(), f"http://127.0.0.1:{self.port}")
        new = free_ports(1)[0]

        status, state = self.move(new)

        self.assertEqual((status, state["remote"]["state"]), (200, "on"))
        self.assertEqual(self.proxy(), f"http://127.0.0.1:{new}")
        self.assertEqual(self.saved()["share_funnel"], new)

    def test_funnel_follows_the_album_even_when_saving_where_it_points_failed(self):
        """Funnel already points at the album port, so a failed save must not leave it behind on the port that closes."""
        with mock.patch("app.system.config.os.fsync", side_effect=OSError(5, "I/O error")):
            self.act("on")
        self.assertEqual(self.proxy(), f"http://127.0.0.1:{self.port}")
        new = free_ports(1)[0]

        status, state = self.move(new)

        self.assertEqual((status, state["remote"]["state"]), (200, "on"))
        self.assertEqual(self.proxy(), f"http://127.0.0.1:{new}")

    def test_a_busy_port_is_refused_and_the_old_one_keeps_serving(self):
        self.act("on")
        calls = len(self.tailscale_calls())
        with socket.create_server(("127.0.0.1", 0)) as other:
            taken = other.getsockname()[1]
            self.assertEqual(self.move(taken), (400, {"errors": {"share_port": "in_use"}}))
        self.assertEqual(request(self.port, self.album_path())[0], 200)
        self.assertEqual(self.state()["port"], self.port)
        self.assertEqual(self.saved()["share_port"], self.port)
        self.assertEqual([c for c in self.tailscale_calls()[calls:] if "status" not in c], [], "Funnel is left alone")

    def test_a_port_the_program_already_uses_is_a_conflict(self):
        self.act("on")
        ftp = self.raw["ftp"]
        for port in (ftp["port"], ftp["passive_ports"][0], self.raw["http_port"]):
            with self.subTest(port):
                self.assertEqual(self.move(port), (400, {"errors": {"share_port": "conflict"}}))
        self.assertEqual(request(self.port, self.album_path())[0], 200)

    def test_a_port_must_be_a_number_from_1_to_65535(self):
        for port in (0, 65536, "9000", True, None):
            with self.subTest(port):
                self.assertEqual(self.move(port), (400, {"errors": {"share_port": "invalid"}}))
        self.assertNotIn("share_port", self.saved())

    def test_with_sharing_off_the_port_is_only_saved_until_sharing_turns_on(self):
        new = free_ports(1)[0]
        status, state = self.move(new)
        self.assertEqual((status, state["port"], state["listening"]), (200, new, False))
        self.assertTrue(refused(new), "nobody is shared with yet")
        self.assertEqual(self.saved()["share_port"], new)
        self.act("on")
        self.assertEqual(request(new, self.album_path())[0], 200)

    def test_sharing_stuck_on_a_taken_port_comes_back_on_the_new_one(self):
        """The card tells the user to pick another port when theirs is taken, which must be enough to share again."""
        self.act("on")
        self.share.stop()
        self.station.stop()
        other = socket.create_server(("127.0.0.1", self.port))
        self.addCleanup(other.close)
        self.share = self.make_share()
        # The fake tailscale rewrites its whole state file on every call, so a check beside this launch's step could undo it.
        self.assertTrue(wait_until(lambda: self.serve() == {}), "the launch takes Funnel off the port it cannot serve")
        self.start_station()
        self.assertEqual((self.share.state()["on"], self.share.state()["error"]), (True, "port_in_use"))
        new = free_ports(1)[0]

        status, state = self.move(new)

        self.assertEqual((status, state["listening"], state["error"]), (200, True, None))
        self.assertEqual(request(new, self.album_path())[0], 200)
        self.assertTrue(wait_until(lambda: self.proxy() == f"http://127.0.0.1:{new}"))

    def save_settings(self, change: dict, ftp_change: dict | None = None) -> tuple[int, dict | bytes]:
        raw = {**self.raw, **change, "ftp": {**self.raw["ftp"], **(ftp_change or {})}}
        return post_from_viewer(self.station.viewer.port, "/api/admin/settings", body=json.dumps(raw).encode())

    def assert_settings_refuse_the_album_port(self):
        """Each field sits in another dialog than Cổng album, so the error must land on the field just typed."""
        cases = (
            ({"http_port": self.port}, None, "http_port"),
            ({}, {"port": self.port}, "ftp.port"),
            ({}, {"passive_ports": [self.port - 1, self.port + 1]}, "ftp.passive_ports"),
        )
        for change, ftp_change, field in cases:
            with self.subTest(field):
                self.assertEqual(self.save_settings(change, ftp_change), (400, {"errors": {field: "conflict"}}))
        self.assertEqual(self.station.settings, parse_settings(self.raw, True))
        self.assertNotIn("http_port", self.saved())

    def test_settings_cannot_take_the_album_port(self):
        self.act("on")
        self.assert_settings_refuse_the_album_port()
        self.assertEqual(request(self.port, self.album_path())[0], 200)

    def test_settings_cannot_take_the_album_port_while_sharing_is_off(self):
        """Bật chia sẻ opens the saved album port, which would then fail on a port the settings took meanwhile."""
        self.assert_settings_refuse_the_album_port()

    def test_a_clash_from_launch_does_not_block_other_settings(self):
        """At launch the album port may already clash, shown on the sharing card; fixing an unrelated value must still save."""
        self.station.stop()
        self.raw["http_port"] = self.port
        self.start_station()

        status, body = self.save_settings({"preview_cache_mb": 100})

        self.assertEqual((status, body["settings"]["preview_cache_mb"]), (200, 100))

    def test_a_port_that_cannot_be_saved_is_not_used(self):
        """The next launch would go back to the old port, breaking the Trong nhà links sent in between."""
        self.act("on")
        new = free_ports(1)[0]
        with mock.patch.object(ConfigFile, "update", side_effect=PermissionError("read-only")):
            self.assertEqual(self.move(new), (500, {"error": "unsaved"}))
        self.assertTrue(refused(new))
        self.assertEqual(request(self.port, self.album_path())[0], 200)


if __name__ == "__main__":
    unittest.main()
