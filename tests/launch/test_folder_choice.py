from __future__ import annotations

import http.client
import io
import json
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tests.support import make_jpeg, make_read_only, setUpModule, wait_until  # noqa: E402
import tether  # noqa: E402


class FolderChoiceTests(unittest.TestCase):
    """Each launch asks where to save. Cancel, --no-dialog and --dir must all land on a sensible folder."""

    class _Interrupt:
        def wait(self, timeout=None):
            raise KeyboardInterrupt

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.config = self.root / "config.json"
        self.default = self.root / "default"
        self.chooser = mock.Mock(return_value=None)
        for patcher in (
            mock.patch("tether.CONFIG_PATH", self.config),
            mock.patch("tether.DEFAULT_DIR", self.default),
            mock.patch("tether.choose_folder", self.chooser),
            mock.patch("tether.threading", mock.Mock(Event=self._Interrupt)),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.instructions = mock.patch("tether.print_instructions").start()
        self.addCleanup(mock.patch.stopall)

    def run_main(self, *flags: str) -> Path:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.assertEqual(tether.main(["--no-ftp", "--http-port", str(port), *flags]), 0)
        return self.instructions.call_args.args[0]

    def saved(self) -> dict:
        return json.loads(self.config.read_text())

    def test_chosen_folder_is_used_and_remembered(self):
        """The point of the dialog: the pick decides where photos go, and seeds the next launch."""
        picked = self.root / "shoot1"
        self.chooser.return_value = picked

        self.assertEqual(self.run_main(), picked)
        self.assertTrue(picked.is_dir())
        self.assertEqual(self.saved()["last_dir"], str(picked))

    def test_cancel_reuses_the_last_folder(self):
        """Cancel must not strand the photographer without a folder, and the dialog opens where they last were."""
        last = self.root / "last"
        last.mkdir()
        self.config.write_text(json.dumps({"last_dir": str(last)}))

        self.assertEqual(self.run_main(), last)
        self.chooser.assert_called_once_with(last)

    def test_cancel_on_first_run_falls_back_to_the_default_folder(self):
        self.assertEqual(self.run_main(), self.default)
        self.chooser.assert_called_once_with(self.default)

    def test_last_folder_that_vanished_is_used_missing_and_not_recreated(self):
        self.config.write_text(json.dumps({"last_dir": str(self.root / "gone")}))

        self.assertEqual(self.run_main(), self.root / "gone")
        self.assertFalse((self.root / "gone").exists())
        self.assertFalse(self.default.exists())

    def test_dir_flag_skips_the_dialog_and_is_remembered(self):
        """Scripted launches name the folder themselves, and a later interactive launch should open there."""
        explicit = self.root / "explicit"

        self.assertEqual(self.run_main("--dir", str(explicit)), explicit)
        self.chooser.assert_not_called()
        self.assertEqual(self.saved()["last_dir"], str(explicit))

    def test_no_dialog_flag_skips_the_dialog_for_headless_use(self):
        """Over ssh there is no screen to show a dialog on, so it must never be attempted."""
        last = self.root / "last"
        last.mkdir()
        self.config.write_text(json.dumps({"last_dir": str(last)}))

        self.assertEqual(self.run_main("--no-dialog"), last)
        self.chooser.assert_not_called()

    def test_saving_the_folder_keeps_the_ftp_password(self):
        """The camera profile stores the password, so losing it when last_dir is written would break the camera."""
        self.config.write_text(json.dumps({"password": "12345678"}))

        self.run_main("--dir", str(self.root / "x"))
        self.assertEqual({k: v for k, v in self.saved().items() if k != "albums"}, {"password": "12345678", "last_dir": str(self.root / "x")})

    def test_read_only_config_folder_does_not_stop_the_launch(self):
        """A home folder the program cannot write to must still give a working launch with the folder and port asked for."""
        home = self.root / "home"
        home.mkdir()
        make_read_only(self, home)
        self.chooser.return_value = self.root / "picked"
        with mock.patch("tether.CONFIG_PATH", home / "config.json"):
            self.assertEqual(self.run_main("--share-port", "22350"), self.root / "picked")
            self.assertEqual(self.run_main("--dir", str(self.root / "flag"), "--share-port", "22351"), self.root / "flag")
        self.assertEqual(self.instructions.call_args.args[3], 22351)
        self.assertEqual(list(home.iterdir()), [])

    def test_photo_folder_that_cannot_be_made_stops_with_a_message(self):
        """Without a folder there is nowhere for the camera's photos to go, so the launch stops and says which folder."""
        locked = self.root / "locked"
        locked.mkdir()
        make_read_only(self, locked)
        with mock.patch("sys.stderr", new=io.TextIOWrapper(io.BytesIO(), encoding="utf-8")) as err:
            self.assertEqual(tether.main(["--no-ftp", "--http-port", "22352", "--dir", str(locked / "shoot")]), 1)
            err.flush()
            self.assertIn(str(locked / "shoot"), err.buffer.getvalue().decode())

    def test_cache_folder_that_cannot_be_made_stops_with_a_message(self):
        """Without it no thumbnail or preview can be made, so the launch stops and says which folder."""
        locked = self.root / "program"
        locked.mkdir()
        make_read_only(self, locked)
        with mock.patch("tether.CACHE_DIR", locked / "cache"), \
                mock.patch("sys.stderr", new=io.TextIOWrapper(io.BytesIO(), encoding="utf-8")) as err:
            self.assertEqual(tether.main(["--no-ftp", "--http-port", "22353", "--dir", str(self.root / "shoot")]), 1)
            err.flush()
            self.assertIn(str(locked / "cache"), err.buffer.getvalue().decode())

    def test_corrupt_config_stops_before_any_dialog(self):
        """Overwriting an unreadable config would silently reset the password the camera already knows."""
        self.config.write_text("{not json")

        with self.assertRaises(SystemExit):
            self.run_main()
        self.chooser.assert_not_called()
        self.assertEqual(self.config.read_text(), "{not json")


class FolderSwitchLaunchTests(unittest.TestCase):
    """main() decides whether the viewer may switch folders and where the choice is remembered."""

    class _Interrupt:
        def wait(self, timeout=None):
            raise KeyboardInterrupt

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.config = self.root / "config.json"
        self.config.write_text(json.dumps({"password": "12345678"}))
        self.other = self.root / "shoot2"
        self.other.mkdir()

    @staticmethod
    def free_port() -> int:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            return s.getsockname()[1]

    def run_main(self, *flags: str, while_running) -> None:
        self.http_port = self.free_port()
        with mock.patch("tether.webbrowser.open", side_effect=lambda url: while_running()), \
                mock.patch("tether.print_instructions"), \
                mock.patch("tether.CONFIG_PATH", self.config), \
                mock.patch("app.system.folder_dialog.choose_folder", return_value=self.other), \
                mock.patch("tether.threading", mock.Mock(Event=self._Interrupt)):
            # Below the ephemeral range, so a free port handed out for FTP or the page never falls inside the passive range.
            code = tether.main(["--open", "--dir", str(self.root / "photos"), "--http-port", str(self.http_port), "--passive-ports", "40000-40010", *flags])
        self.assertEqual(code, 0)

    def request(self, method: str, path: str) -> tuple[int, bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", self.http_port, timeout=10)
        try:
            headers = {"Origin": f"http://localhost:{self.http_port}", "Content-Type": "application/json"}
            conn.request(method, path, body=b"{}" if method == "POST" else None, headers=headers)
            r = conn.getresponse()
            return r.status, r.read()
        finally:
            conn.close()

    def test_switched_folder_is_remembered_for_the_next_launch(self):
        results = []
        self.run_main("--ftp-port", str(self.free_port()), while_running=lambda: results.append(self.request("POST", "/api/folder/choose")))

        self.assertEqual(results[0][0], 200)
        saved = json.loads(self.config.read_text())
        self.assertEqual({k: v for k, v in saved.items() if k != "albums"}, {"password": "12345678", "last_dir": str(self.other)})
        self.assertEqual([a["folder"] for a in saved["albums"]], [str(self.root / "photos"), str(self.other)], "each shooting folder got an album")

    def test_switch_that_cannot_be_remembered_still_answers_and_says_so(self):
        """The switch already happened, so the page must hear back, and learn the next launch will not reopen this folder."""
        home = self.root / "home"
        home.mkdir()
        self.config = home / "config.json"
        self.config.write_text(json.dumps({"password": "12345678"}))
        make_read_only(self, home)
        results = []
        self.run_main("--ftp-port", str(self.free_port()), while_running=lambda: results.append(self.request("POST", "/api/folder/choose")))

        status, body = results[0][0], json.loads(results[0][1])
        self.assertEqual((status, body["changed"], body["saved"], body["path"]), (200, True, False, str(self.other)))
        self.assertEqual(json.loads(self.config.read_text()), {"password": "12345678"})

    def test_default_launch_follows_photos_copied_into_and_removed_from_the_folder(self):
        """With FTP on nothing watched the folder, so photos copied in by hand never reached the viewer."""
        photo = self.root / "photos" / "DSC_0001.JPG"

        def listed() -> list[str]:
            return [p["name"] for p in json.loads(self.request("GET", "/api/photos")[1])["photos"]]

        def copy_then_remove():
            photo.write_bytes(make_jpeg(seed=1, size=(120, 80)))
            seen.append(wait_until(lambda: listed() == ["DSC_0001.JPG"], timeout=10))
            photo.unlink()
            seen.append(wait_until(lambda: listed() == [], timeout=10))

        seen = []
        self.run_main("--ftp-port", str(self.free_port()), while_running=copy_then_remove)
        self.assertEqual(seen, [True, True])

    def test_no_ftp_mode_cannot_switch_because_the_external_server_keeps_its_folder(self):
        """IIS keeps writing to the folder it was set up with, so a switch would split the shoot in two."""
        results = []
        self.run_main("--no-ftp", while_running=lambda: results.extend(
            [self.request("GET", "/api/folder"), self.request("POST", "/api/folder/choose")]
        ))

        folder = json.loads(results[0][1])
        self.assertEqual(folder["can_change"], False)
        self.assertEqual(folder["local"], True, "the PC's own viewer still opens in single-photo mode")
        self.assertEqual(results[1][0], 403)
        self.assertEqual(json.loads(self.config.read_text())["last_dir"], str(self.root / "photos"))

    def test_no_ftp_mode_still_opens_the_folder_on_this_computer(self):
        results = []
        with mock.patch("app.system.folder_dialog.open_folder") as opener:
            self.run_main("--no-ftp", while_running=lambda: results.append(self.request("POST", "/api/folder/open")))
        self.assertEqual(results[0][0], 204)
        opener.assert_called_once_with((self.root / "photos").resolve())


if __name__ == "__main__":
    unittest.main()
