from __future__ import annotations

import contextlib
import errno
import io
import json
import os
import socket
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.camera.settings import PREVIEW_CACHE_MB, THUMB_CACHE_MB, FtpSettings, Settings  # noqa: E402
from app.library.watcher import FolderWatcher  # noqa: E402
from app.server import servers  # noqa: E402
from app.system import config as config_module  # noqa: E402
from app.system.config import ConfigFile  # noqa: E402
from tests.support import AppCase, SSEClient, make_jpeg, make_read_only, setUpModule  # noqa: E402
from tether import build_parser, resolve_password  # noqa: E402
import tether  # noqa: E402


class OpenFileLimitTests(unittest.TestCase):
    def test_launch_makes_room_for_every_viewer_and_album_connection_and_the_file_it_sends(self):
        """macOS gives a program started from Terminal 256 open files, and past that the viewer and the album links stop accepting anyone."""
        try:
            import resource
        except ImportError:
            self.skipTest("only POSIX limits open files this way")
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        self.addCleanup(resource.setrlimit, resource.RLIMIT_NOFILE, (soft, hard))
        resource.setrlimit(resource.RLIMIT_NOFILE, (256, hard))
        tether.raise_open_file_limit()
        self.assertGreater(resource.getrlimit(resource.RLIMIT_NOFILE)[0], 2 * 2 * servers.MAX_CONNECTIONS)


class PasswordTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.config = Path(tmp.name) / "config.json"

    def test_no_password_is_baked_into_the_source(self):
        self.assertIsNone(build_parser().parse_args([]).password)

    def test_first_run_makes_a_typeable_password_and_keeps_it(self):
        """Eight digits are easy on the camera keypad, and the saved camera profile must survive a restart."""
        first = resolve_password(None, ConfigFile(self.config))
        self.assertRegex(first, r"^\d{8}$")
        self.assertEqual(json.loads(self.config.read_text())["password"], first)
        self.assertEqual(resolve_password(None, ConfigFile(self.config)), first)

    def test_passwords_differ_between_installs(self):
        other = self.config.with_name("other.json")
        self.assertNotEqual(resolve_password(None, ConfigFile(self.config)), resolve_password(None, ConfigFile(other)))

    def test_explicit_password_wins_and_writes_nothing(self):
        self.assertEqual(resolve_password("typed", ConfigFile(self.config)), "typed")
        self.assertFalse(self.config.exists())

    def test_saved_password_is_used_and_other_keys_survive(self):
        self.config.write_text(json.dumps({"password": "12345678"}))
        self.assertEqual(resolve_password(None, ConfigFile(self.config)), "12345678")
        self.config.write_text(json.dumps({"note": "keep"}))
        generated = resolve_password(None, ConfigFile(self.config))
        self.assertEqual(json.loads(self.config.read_text()), {"note": "keep", "password": generated})

    def test_empty_config_starts_from_the_defaults(self):
        """A power cut during a save can leave the file empty; nothing in it is worth keeping, so it must not stop every launch."""
        for left in ("", "\0" * 64):
            with self.subTest(left=left):
                self.config.write_text(left)
                generated = resolve_password(None, ConfigFile(self.config))
                self.assertEqual(json.loads(self.config.read_text()), {"password": generated})

    def test_a_read_only_config_folder_still_gives_this_launch_a_password(self):
        """A launch from a read-only home folder must still run; only the next launch loses the password."""
        folder = self.config.parent
        make_read_only(self, folder)
        with self.assertLogs(level="WARNING") as logs:
            password = resolve_password(None, ConfigFile(self.config))
        self.assertRegex(password, r"^\d{8}$")
        self.assertIn("password", logs.output[0])
        self.assertEqual(list(folder.iterdir()), [])

    def test_save_reaches_the_disk_before_it_replaces_the_old_file(self):
        """A rename that lands before the contents is what leaves an empty file after a power cut."""
        calls = mock.Mock(**{"flush.side_effect": config_module._flush_to_disk, "replace.side_effect": os.replace})
        with mock.patch("app.system.config._flush_to_disk", calls.flush), mock.patch("app.system.config.os.replace", calls.replace):
            ConfigFile(self.config).update(password="12345678")
        # The last flush is the folder's, so the rename itself survives.
        expected = ["flush", "replace"] if os.name == "nt" else ["flush", "replace", "flush"]
        self.assertEqual([name for name, _, _ in calls.mock_calls], expected)

    def test_a_volume_that_cannot_flush_still_saves_but_a_disk_error_does_not(self):
        """Some network shares refuse to flush and saved fine before the flush was added; a real I/O error must still fail the save."""
        refused = (mock.Mock(side_effect=OSError(errno.ENOTSUP, "not supported")), mock.Mock(side_effect=OSError(errno.EINVAL, "invalid")))
        with mock.patch.object(config_module, "_FLUSHES", refused):
            ConfigFile(self.config).update(password="12345678")
        self.assertEqual(json.loads(self.config.read_text()), {"password": "12345678"})
        with mock.patch.object(config_module, "_FLUSHES", (mock.Mock(side_effect=OSError(errno.EIO, "I/O error")),)), self.assertRaises(OSError):
            ConfigFile(self.config).update(password="other")
        self.assertEqual(json.loads(self.config.read_text()), {"password": "12345678"})

    def test_a_password_that_could_not_be_saved_is_written_by_the_next_save_that_works(self):
        """Otherwise a later settings save drops it, the next launch makes a new one, and the camera stops getting in."""
        folder = self.config.parent
        make_read_only(self, folder)
        config = ConfigFile(self.config)
        with self.assertLogs(level="WARNING"):
            password = resolve_password(None, config)
        os.chmod(folder, 0o755)
        config.update(http_port=8081)
        self.assertEqual(json.loads(self.config.read_text()), {"password": password, "http_port": 8081})

    def test_a_failed_save_keeps_the_old_file_and_leaves_nothing_beside_it(self):
        self.config.write_text(json.dumps({"password": "12345678"}))
        config = ConfigFile(self.config)
        with mock.patch("app.system.config._flush_to_disk", side_effect=OSError(5, "I/O error")), self.assertRaises(OSError):
            config.update(password="other")
        self.assertEqual(json.loads(self.config.read_text()), {"password": "12345678"})
        self.assertEqual(list(self.config.parent.iterdir()), [self.config])

    def test_corrupt_config_stops_instead_of_being_overwritten(self):
        self.config.write_text("{not json")
        with self.assertRaises(SystemExit):
            resolve_password(None, ConfigFile(self.config))
        self.assertEqual(self.config.read_text(), "{not json")


class RestartTests(AppCase):
    def start_over_old_folder(self) -> None:
        """Stands in for a restart: the folder already holds shots, a note and a thumbnail cache."""
        now = time.time()
        for i, name in enumerate(["DSC_0001.JPG", "DSC_0002.JPG", "DSC_0003.jpeg"]):
            path = self.photos_dir / name
            path.write_bytes(make_jpeg(seed=i))
            os.utime(path, (now - 3600 + i, now - 3600 + i))
        (self.photos_dir / "notes.txt").write_text("x")
        (self.photos_dir / ".thumbs").mkdir()
        (self.photos_dir / ".thumbs" / "DSC_0001.JPG").write_bytes(make_jpeg(seed=9))
        self.library.scan()

    def api(self) -> list[dict]:
        return self.json_get("/api/photos")["photos"]

    def test_restart_lists_every_photo_in_the_folder_oldest_first(self):
        """The chosen folder is the shoot, so the viewer must list all of its photos, newest last, and still show their EXIF."""
        self.start_over_old_folder()

        photos = self.api()
        self.assertEqual([p["name"] for p in photos], ["DSC_0001.JPG", "DSC_0002.JPG", "DSC_0003.jpeg"])
        self.assertEqual([p["index"] for p in photos], [0, 1, 2])
        self.assertEqual(self.json_get("/api/photos/DSC_0001.JPG")["exif"]["model"], "NIKON Z5_2")
        for p in photos:
            self.assertEqual(self.http_get(f"/photos/{p['name']}")[0], 200)
            self.assertEqual(self.http_get(f"/thumbs/{p['name']}")[0], 200)

    def test_archive_endpoint_no_longer_exists(self):
        """Old photos are no longer a separate list, so nothing may still serve one."""
        self.start_over_old_folder()

        self.assertEqual(self.http_get("/api/archive")[0], 404)

    def test_new_upload_joins_the_existing_photos_and_is_announced(self):
        """A shot taken after the restart must land after the old ones and still reach open browsers live."""
        self.start_over_old_folder()
        sse = SSEClient(self.web.port)
        self.addCleanup(sse.close)
        self.upload(self.connect_ftp(), "DSC_0004.JPG", make_jpeg(seed=4))

        self.assertEqual(sse.events.get(timeout=5)[1]["name"], "DSC_0004.JPG")
        self.assertEqual(
            [p["name"] for p in self.api()],
            ["DSC_0001.JPG", "DSC_0002.JPG", "DSC_0003.jpeg", "DSC_0004.JPG"],
        )

    def test_file_copied_into_the_folder_joins_the_same_list(self):
        """With an external FTP server the watcher is the only intake, and its photos must not form a second list."""
        self.start_over_old_folder()
        watcher = FolderWatcher(self.library)
        (self.photos_dir / "DSC_0005.JPG").write_bytes(make_jpeg(seed=5))
        watcher.poll()
        watcher.poll()

        self.assertEqual(
            [p["name"] for p in self.api()],
            ["DSC_0001.JPG", "DSC_0002.JPG", "DSC_0003.jpeg", "DSC_0005.JPG"],
        )


class OpenFlagTests(unittest.TestCase):
    """Double-click launchers pass --open so the viewer appears without typing a URL."""

    class _Interrupt:
        def wait(self, timeout=None):
            raise KeyboardInterrupt

    def run_main(self, *flags: str, on_open=None) -> mock.Mock:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.http_port = s.getsockname()[1]
        with tempfile.TemporaryDirectory() as tmp,                 mock.patch("tether.webbrowser.open", side_effect=on_open) as opened,                 mock.patch("tether.print_instructions"),                 mock.patch("tether.CONFIG_PATH", Path(tmp) / "config.json"),                 mock.patch("tether.threading", mock.Mock(Event=self._Interrupt)):
            code = tether.main(["--no-ftp", "--dir", tmp, "--http-port", str(self.http_port), *flags])
        self.assertEqual(code, 0)
        return opened

    def test_open_flag_opens_viewer_once_the_http_port_is_listening(self):
        listening = []

        def on_open(url):
            with socket.create_connection(("127.0.0.1", self.http_port), timeout=2):
                listening.append(url)

        opened = self.run_main("--open", on_open=on_open)

        opened.assert_called_once_with(f"http://localhost:{self.http_port}")
        self.assertEqual(listening, [f"http://localhost:{self.http_port}"])

    def test_browser_stays_closed_without_the_flag(self):
        self.run_main().assert_not_called()


class CameraInstructionsTests(unittest.TestCase):
    """The Terminal is where the camera's FTP address is read off, so every candidate IP must be printed."""

    def printed(self, addresses: list[str]) -> str:
        settings = Settings(http_port=8080, ftp=FtpSettings("nikon", "pw", 2121, (60000, 60100)), preview_cache_mb=PREVIEW_CACHE_MB[0], thumb_cache_mb=THUMB_CACHE_MB[0])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            tether.print_instructions(Path("/photos"), settings, addresses, 8090)
        return out.getvalue()

    def test_several_ips_are_all_listed_for_the_camera_address(self):
        text = self.printed(["192.168.1.20", "10.0.0.5"])
        self.assertIn("một trong các IP bên dưới", text)
        self.assertIn("192.168.1.20", text)
        self.assertIn("10.0.0.5", text)
        self.assertNotIn("http://192.168.1.20", text, "the viewer port answers only this computer, so no LAN viewer link")

    def test_a_single_ip_is_the_address_itself(self):
        self.assertIn("Address         : 192.168.1.20\n", self.printed(["192.168.1.20"]))


if __name__ == "__main__":
    unittest.main()
