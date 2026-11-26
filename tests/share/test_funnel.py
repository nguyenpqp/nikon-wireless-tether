from __future__ import annotations

import json
import socket
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.system.config import ConfigFile  # noqa: E402
from tests.share.case import HOST, READY, ShareCase, setUpModule  # noqa: E402
from tests.support import free_port, wait_until  # noqa: E402


class FunnelTests(ShareCase):
    def test_turning_on_serves_the_lan_and_funnel(self):
        album = self.add_album(self.a_dir)
        status, state = self.act("on")
        self.assertEqual(status, 200, state)
        self.assertEqual(state["remote"], {"state": "on", "url": f"https://{HOST}", "detail": None})
        self.assertIn(["funnel", "--bg", "--yes", "--https=443", str(self.port)], self.tailscale_calls())
        self.assertEqual(self.album_get(f"/a/{album['secret']}/api/folder"), 200)
        saved = json.loads(self.config_path.read_text())
        self.assertEqual((saved["share_on"], saved["share_port"]), (True, self.port))
        calls = len(self.tailscale_calls())
        self.act("on")
        self.assertNotIn(["funnel", "--bg"], [c[:2] for c in self.tailscale_calls()[calls:]])

    def test_turning_off_stops_its_own_funnel_and_the_listener(self):
        album = self.add_album(self.a_dir)
        self.act("on")
        status, state = self.act("off")
        self.assertEqual((status, state["on"], state["remote"]), (200, False, None))
        self.assertIn(["funnel", "--https=443", "--yes", "off"], self.tailscale_calls())
        with self.assertRaises(OSError):
            self.album_get(f"/a/{album['secret']}/")

    def test_someone_elses_funnel_on_443_is_left_alone(self):
        serve = {"Web": {f"{HOST}:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:3000"}}}}, "AllowFunnel": {f"{HOST}:443": True}}
        self.set_node(READY, serve)
        status, state = self.act("on")
        self.assertEqual(state["remote"]["state"], "busy")
        self.act("off")
        self.assertEqual({c[1] for c in self.tailscale_calls() if c[0] == "funnel"}, {"status"}, "only read, never changed")
        self.assertEqual(self.serve(), serve)

    def test_each_tailscale_problem_is_named_and_changes_nothing(self):
        def without(cap):
            return {**READY, "Self": {**READY["Self"], "CapMap": {k: v for k, v in READY["Self"]["CapMap"].items() if not k.startswith(cap)}}}

        only_8443 = {**READY, "Self": {**READY["Self"], "CapMap": {"https": None, "funnel": None, "https://tailscale.com/cap/funnel-ports?ports=8443": None}}}
        cases = [
            ("missing", None),
            ("needs_login", {"BackendState": "NeedsLogin"}),
            ("stopped", {"BackendState": "Stopped"}),
            ("no_https", without("https")),
            ("no_funnel", without("funnel")),
            ("port_blocked", only_8443),
        ]
        album = self.add_album(self.a_dir)
        for expected, status in cases:
            with self.subTest(expected):
                self.installed = status is not None
                self.set_node(status or {})
                code, state = self.act("on")
                self.assertEqual((code, state["remote"]["state"]), (200, expected))
                self.assertEqual([c for c in self.tailscale_calls() if c[:2] == ["funnel", "--bg"]], [])
                self.assertEqual(self.album_get(f"/a/{album['secret']}/api/folder"), 200, "LAN links work without Tailscale")
                self.act("off")

    def test_a_foreground_funnel_on_443_is_left_alone(self):
        """A `tailscale funnel` running in a terminal keeps its config under Foreground, apart from the --bg one."""
        serve = {"Foreground": {"session": {"TCP": {"443": {"HTTPS": True}}, "Web": {f"{HOST}:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:3000"}}}}}}}
        self.set_node(READY, serve)
        status, state = self.act("on")
        self.assertEqual(state["remote"]["state"], "busy")
        self.assertEqual({c[1] for c in self.tailscale_calls() if c[0] == "funnel"}, {"status"}, "only read, never changed")

    def test_a_new_share_port_moves_its_own_funnel(self):
        """--share-port moves the album port between launches; the Funnel this program made must follow it."""
        album = self.add_album(self.a_dir)
        self.act("on")
        self.share.stop()
        self.port = free_port()
        again = self.make_share()
        self.assertTrue(wait_until(lambda: self.proxy() == f"http://127.0.0.1:{self.port}"), "the launch re-points Funnel")
        self.assertEqual(again.state()["remote"]["state"], "on")
        self.assertEqual(self.album_get(f"/a/{album['secret']}/api/folder"), 200)

    def test_turning_off_while_tailscale_is_down_finishes_at_the_next_launch(self):
        self.act("on")
        running = json.loads(self.tailscale_state.read_text())
        self.tailscale_state.write_text(json.dumps({**running, "status": {**READY, "BackendState": "Stopped"}}))
        self.assertEqual(self.act("off")[0], 200)
        self.assertTrue(self.serve(), "Tailscale could not be reached")
        self.share.stop()
        self.tailscale_state.write_text(json.dumps({**json.loads(self.tailscale_state.read_text()), "status": READY}))
        self.make_share()
        self.assertTrue(wait_until(lambda: self.serve() == {}), "the program's Funnel is gone")
        self.assertTrue(wait_until(lambda: json.loads(self.config_path.read_text())["share_funnel"] is None), "and is not retried again")

    def test_sharing_turns_on_for_this_run_when_it_cannot_be_saved(self):
        """A read-only home folder only costs the next launch its memory of sharing, as with every other setting."""
        album = self.add_album(self.a_dir)
        with mock.patch.object(ConfigFile, "update", side_effect=PermissionError("read-only")), \
                self.assertLogs("app.system.config", "WARNING"):
            status, state = self.act("on")
        self.assertEqual((status, state["on"], state["listening"]), (200, True, True))
        self.assertEqual(self.album_get(f"/a/{album['secret']}/"), 200)

    def test_turning_off_closes_the_album_port_even_when_it_cannot_be_saved(self):
        album = self.add_album(self.a_dir)
        self.act("on")
        with mock.patch.object(ConfigFile, "update", side_effect=PermissionError("read-only")):
            self.assertEqual(self.act("off"), (500, {"error": "unsaved"}))
        with self.assertRaises(OSError):
            self.album_get(f"/a/{album['secret']}/")
        self.assertEqual(self.serve(), {}, "Funnel is off with the listener")

    def test_a_late_funnel_step_follows_the_latest_switch(self):
        """'Kiểm tra lại' then 'Tắt chia sẻ' can overlap; Funnel must end as the last switch left it."""
        self.act("on")
        self.act("off")
        self.share._follow()
        self.assertEqual(self.serve(), {})

    def test_funnel_never_publishes_another_program_on_the_album_port(self):
        """Funnel proxies to 127.0.0.1:<port>, so whatever holds the port while this program cannot would be on the internet."""
        self.act("on")
        self.share.stop()
        # Even without the saved Funnel port, which a failed save would leave out.
        ConfigFile(self.config_path).update(share_funnel=None)
        other = socket.create_server(("127.0.0.1", self.port))
        self.addCleanup(other.close)
        again = self.make_share()
        self.assertTrue(wait_until(lambda: self.serve() == {}), "the launch turns Funnel off")
        self.assertEqual((again.state()["listening"], again.state()["error"]), (False, "port_in_use"))

    def test_turning_on_while_turning_off_is_kept_for_the_next_launch(self):
        """An off still waiting on tailscale must not save over an on that came after it."""
        self.act("on")
        follow = self.share._follow
        arrived = []

        def on_arrives_meanwhile():
            if not arrived:
                arrived.append(None)
                arrived[0] = self.act("on")[0]
            return follow()

        with mock.patch.object(self.share, "_follow", on_arrives_meanwhile):
            self.act("off")
        self.assertEqual(arrived, [200])
        self.assertTrue(self.state()["on"])
        self.assertIs(json.loads(self.config_path.read_text())["share_on"], True)

    def test_checking_again_reaches_funnel_when_the_settings_file_is_read_only(self):
        """Kiểm tra lại turns on what is already on; a read-only settings file must not stop it reaching Funnel."""
        self.set_node({**READY, "BackendState": "Stopped"})
        self.assertEqual(self.act("on")[1]["remote"]["state"], "stopped")
        self.set_node(READY)
        with mock.patch.object(ConfigFile, "update", side_effect=PermissionError("read-only")):
            status, state = self.act("on")
        self.assertEqual((status, state["remote"]["state"]), (200, "on"))

    def test_showing_the_card_starts_no_folder_watcher(self):
        """Nobody can visit while sharing is off, so the card counts photos without watching every album folder."""
        watchers = lambda: sum(t.name == "folder-watcher" for t in threading.enumerate())
        before = watchers()
        album = self.add_album(self.a_dir)
        self.assertEqual(album["count"], 1)
        self.state()
        self.assertEqual(watchers(), before)

    def test_a_cli_error_is_shown(self):
        self.act("on")
        state = json.loads(self.tailscale_state.read_text())
        self.tailscale_state.write_text(json.dumps({**state, "fail": "boom from tailscaled"}))
        self.assertEqual(self.state()["remote"], {"state": "failed", "url": None, "detail": "boom from tailscaled"})

    def test_links_survive_a_restart(self):
        album = self.add_album(self.a_dir)
        self.act("on")
        self.lan.stop()
        self.share.stop()
        calls = len(self.tailscale_calls())
        again = self.make_share()
        self.assertTrue(again.on)
        self.assertEqual(self.album_get(f"/a/{album['secret']}/api/folder"), 200)
        self.assertEqual(self.tailscale_calls()[calls:], [], "Funnel keeps its own setting; a launch changes nothing")


if __name__ == "__main__":
    unittest.main()
