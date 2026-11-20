from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.camera.settings import parse_settings  # noqa: E402
from tests.support import free_port, free_ports, ftp_login, get_json, post_from_viewer, setUpModule  # noqa: E402
import tether  # noqa: E402


class AdminLaunchTests(unittest.TestCase):
    """What the admin page saves is what the next launch runs with, unless a flag says otherwise for that launch."""

    class _Interrupt:
        def wait(self, timeout=None):
            raise KeyboardInterrupt

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.config = self.root / "config.json"
        self.config.write_text(json.dumps({"password": "12345678"}))

    def run_main(self, *flags: str, while_running) -> mock.Mock:
        with mock.patch("tether.webbrowser.open", side_effect=lambda url: while_running()), \
                mock.patch("tether.print_instructions") as instructions, \
                mock.patch("tether.local_ipv4_addresses", return_value=[]), \
                mock.patch("tether.CONFIG_PATH", self.config), \
                mock.patch("tether.threading", mock.Mock(Event=self._Interrupt)):
            code = tether.main(["--open", "--dir", str(self.root / "photos"), *flags])
        self.assertEqual(code, 0)
        return instructions

    def test_settings_saved_on_the_admin_page_are_used_by_the_next_launch(self):
        http_port, ftp_port, new_http, new_ftp = free_ports(4)
        new = {"http_port": new_http, "preview_cache_mb": 512, "thumb_cache_mb": 64,
               "ftp": {"user": "z5ii", "password": "n3w_Pass", "port": new_ftp, "passive_ports": [61000, 61010]}}
        results = []
        first = self.run_main("--http-port", str(http_port), "--ftp-port", str(ftp_port), while_running=lambda: results.append(
            post_from_viewer(http_port, "/api/admin/settings", body=json.dumps(new).encode())[0]
        ))
        self.assertEqual(results, [200])
        self.assertEqual(first.call_args.args[1], parse_settings(new, True), "the terminal shows the new values too")

        def camera_and_viewer():
            ftp_login(new_ftp, "z5ii", "n3w_Pass").close()
            results.append(get_json(new_http, "/api/admin/settings")[1]["settings"])

        self.run_main(while_running=camera_and_viewer)
        self.assertEqual(results[1:], [new])

    def test_flag_wins_for_its_launch_and_is_not_saved(self):
        saved_port, flag_port, http_port = free_ports(3)
        self.config.write_text(json.dumps({"password": "12345678", "ftp_port": saved_port}))
        results = []
        self.run_main("--ftp-port", str(flag_port), "--http-port", str(http_port), while_running=lambda: results.append(
            ftp_login(flag_port, "nikon", "12345678").close()
        ))
        self.assertEqual(results, [None])
        self.assertEqual(json.loads(self.config.read_text())["ftp_port"], saved_port)

    def test_unusable_saved_value_stops_with_a_message_before_the_folder_dialog(self):
        """A hand-edited config must not start a server the camera can never log in to, nor waste a folder pick first."""
        self.config.write_text(json.dumps({"password": "12345678", "user": "has space"}))
        with mock.patch("tether.CONFIG_PATH", self.config), mock.patch("tether.webbrowser.open") as opened, \
                mock.patch("tether.choose_folder") as chooser:
            with self.assertRaises(SystemExit) as ctx:
                tether.main(["--http-port", str(free_port())])
        self.assertIn("--user", str(ctx.exception.code))
        chooser.assert_not_called()
        opened.assert_not_called()

    def test_unusable_saved_preview_cap_names_its_key(self):
        """The cap has no flag, so the message must point at the key to fix in the config file."""
        self.config.write_text(json.dumps({"password": "12345678", "preview_cache_mb": 10}))
        with mock.patch("tether.CONFIG_PATH", self.config), mock.patch("tether.choose_folder") as chooser:
            with self.assertRaises(SystemExit) as ctx:
                tether.main(["--http-port", str(free_port())])
        self.assertIn("preview_cache_mb", str(ctx.exception.code))
        chooser.assert_not_called()

    def test_unusable_saved_thumb_cap_names_its_key(self):
        """No version saved a thumb cap above 512, so one there was typed by hand and is refused like any other."""
        for value in (31, 513):
            with self.subTest(value):
                self.config.write_text(json.dumps({"password": "12345678", "thumb_cache_mb": value}))
                with mock.patch("tether.CONFIG_PATH", self.config), mock.patch("tether.choose_folder") as chooser:
                    with self.assertRaises(SystemExit) as ctx:
                        tether.main(["--http-port", str(free_port())])
                self.assertIn("thumb_cache_mb", str(ctx.exception.code))
                chooser.assert_not_called()

    def test_a_fresh_config_gets_the_default_caps(self):
        http_port = free_port()
        results = []
        self.run_main("--http-port", str(http_port), "--no-ftp", while_running=lambda: results.append(get_json(http_port, "/api/admin/settings")[1]["settings"]))
        self.assertEqual((results[0]["thumb_cache_mb"], results[0]["preview_cache_mb"]), (128, 256))

    def test_a_cap_saved_above_the_new_maximum_is_lowered_and_the_launch_goes_on(self):
        """Older versions allowed previews up to 1048576 MB, and their users must not find the program refusing to start."""
        self.config.write_text(json.dumps({"password": "12345678", "preview_cache_mb": 1048576}))
        http_port = free_port()
        results = []

        def admin_page():
            results.append(get_json(http_port, "/api/admin/settings")[1]["settings"])
            change = {**results[0], "thumb_cache_mb": 256}
            results.append(post_from_viewer(http_port, "/api/admin/settings", body=json.dumps(change).encode())[0])

        with self.assertLogs(level="WARNING") as logs:
            self.run_main("--http-port", str(http_port), "--no-ftp", while_running=admin_page)
        self.assertEqual(results[0]["preview_cache_mb"], 1024, "the dialog shows the cap in force")
        self.assertEqual(results[1], 200, "the dialog still saves")
        saved = json.loads(self.config.read_text())
        self.assertEqual((saved["preview_cache_mb"], saved["thumb_cache_mb"]), (1024, 256), "the lowered cap is written back, so the next launch says nothing")
        self.assertTrue(any("preview_cache_mb 1048576" in line for line in logs.output), logs.output)

    def test_a_launch_stopped_by_another_setting_leaves_the_old_preview_cap_saved(self):
        """A launch that refuses to start must not have rewritten the config the user is about to fix."""
        self.config.write_text(json.dumps({"password": "12345678", "preview_cache_mb": 1048576, "thumb_cache_mb": 9999}))
        with mock.patch("tether.CONFIG_PATH", self.config), mock.patch("tether.choose_folder") as chooser, self.assertRaises(SystemExit):
            tether.main(["--http-port", str(free_port())])
        self.assertEqual(json.loads(self.config.read_text())["preview_cache_mb"], 1048576)
        chooser.assert_not_called()


if __name__ == "__main__":
    unittest.main()
