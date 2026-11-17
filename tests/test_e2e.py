from __future__ import annotations

import ftplib
import http.client
import io
import json
import logging
import os
import queue
import random
import shutil
import socket
import struct
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image
from PIL.TiffImagePlugin import IFDRational

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nikon_tether.ftp import FtpService  # noqa: E402
from nikon_tether.library import FolderWatcher, PhotoLibrary  # noqa: E402
from nikon_tether.web import ViewerServer  # noqa: E402
import tether  # noqa: E402
from tether import build_parser, resolve_password  # noqa: E402

logging.basicConfig(level=logging.ERROR)

USER, PASSWORD = "nikon", "secret-pw"


def make_jpeg(seed: int = 0, size=(1200, 800), orientation: int | None = None) -> bytes:
    rng = random.Random(seed)
    base = Image.frombytes("RGB", (60, 40), rng.randbytes(60 * 40 * 3)).resize(size, Image.BICUBIC)
    exif = Image.Exif()
    exif[0x0110] = "NIKON Z5_2"
    if orientation:
        exif[0x0112] = orientation
    ifd = exif.get_ifd(0x8769)
    ifd[0x829A] = IFDRational(1, 250)
    ifd[0x829D] = IFDRational(28, 10)
    ifd[0x8827] = 400
    ifd[0x920A] = IFDRational(50, 1)
    ifd[0xA434] = "NIKKOR Z 50mm f/1.8 S"
    buf = io.BytesIO()
    base.save(buf, "JPEG", quality=90, exif=exif)
    return buf.getvalue()


def wait_until(predicate, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


class SSEClient:
    def __init__(self, port: int):
        self.events: queue.Queue = queue.Queue()
        self.conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        self.conn.request("GET", "/events")
        self.response = self.conn.getresponse()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        name = None
        data: list[str] = []
        try:
            while line := self.response.readline():
                line = line.decode().rstrip("\r\n")
                if line.startswith("event:"):
                    name = line[6:].strip()
                elif line.startswith("data:"):
                    data.append(line[5:].strip())
                elif line == "" and name:
                    self.events.put((name, json.loads("".join(data)), time.perf_counter()))
                    name, data = None, []
        except (OSError, ValueError):
            pass

    def close(self) -> None:
        self.conn.close()


class AppCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.photos_dir = self.root / "photos"
        self.library = PhotoLibrary(self.photos_dir)
        self.library.scan()
        self.ftp = FtpService(self.library, USER, PASSWORD, host="127.0.0.1", port=0)
        self.web = ViewerServer(self.library, "127.0.0.1", 0)
        self.ftp.start()
        self.web.start()
        self.addCleanup(self.web.stop)
        self.addCleanup(self.ftp.stop)

    def connect_ftp(self) -> ftplib.FTP:
        ftp = ftplib.FTP()
        ftp.connect("127.0.0.1", self.ftp.port, timeout=10)
        ftp.login(USER, PASSWORD)
        ftp.set_pasv(True)
        self.addCleanup(self._quit, ftp)
        return ftp

    @staticmethod
    def _quit(ftp: ftplib.FTP) -> None:
        try:
            ftp.close()
        except OSError:
            pass

    def upload(self, ftp: ftplib.FTP, name: str, payload: bytes) -> None:
        ftp.storbinary(f"STOR {name}", io.BytesIO(payload))

    def http_get(self, path: str) -> tuple[int, str, bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", self.web.port, timeout=10)
        try:
            conn.request("GET", path)
            r = conn.getresponse()
            return r.status, r.getheader("Content-Type", ""), r.read()
        finally:
            conn.close()


class CameraUploadTests(AppCase):
    def test_upload_reaches_browser_with_exif_and_images(self):
        """The whole point: a PASV upload shows up on connected viewers without a reload."""
        payload = make_jpeg(seed=1)
        sse = SSEClient(self.web.port)
        self.addCleanup(sse.close)
        ftp = self.connect_ftp()

        self.upload(ftp, "DSC_0001.JPG", payload)
        stored_at = time.perf_counter()
        name, photo, received_at = sse.events.get(timeout=5)
        latency_ms = (received_at - stored_at) * 1000
        print(f"\nSTOR returned -> SSE photo-added: {latency_ms:+.1f} ms (negative = event beat the 226 reply)")

        self.assertEqual(name, "photo-added")
        self.assertEqual(photo["name"], "DSC_0001.JPG")

        status, ctype, body = self.http_get("/api/photos")
        listed = json.loads(body)
        self.assertEqual((status, [p["name"] for p in listed]), (200, ["DSC_0001.JPG"]))
        exif = listed[0]["exif"]
        self.assertEqual(
            exif,
            {
                "model": "NIKON Z5_2",
                "lens": "NIKKOR Z 50mm f/1.8 S",
                "shutter": "1/250",
                "aperture": "f/2.8",
                "iso": 400,
                "focal_length": "50mm",
            },
        )
        self.assertEqual((listed[0]["width"], listed[0]["height"], listed[0]["bytes"]), (1200, 800, len(payload)))

        status, ctype, body = self.http_get("/photos/DSC_0001.JPG")
        self.assertEqual((status, ctype, body), (200, "image/jpeg", payload))

        status, ctype, body = self.http_get("/thumbs/DSC_0001.JPG")
        self.assertEqual((status, ctype), (200, "image/jpeg"))
        with Image.open(io.BytesIO(body)) as thumb:
            self.assertEqual(max(thumb.size), 320)

    def test_same_name_upload_gets_suffix_and_keeps_original(self):
        """Camera counters restart after a card format; the earlier shot must survive."""
        first, second = make_jpeg(seed=1), make_jpeg(seed=2)
        ftp = self.connect_ftp()
        self.upload(ftp, "DSC_0001.JPG", first)
        self.upload(ftp, "DSC_0001.JPG", second)

        self.assertTrue(wait_until(lambda: len(self.library.list()) == 2))
        self.assertEqual((self.photos_dir / "DSC_0001.JPG").read_bytes(), first)
        self.assertEqual((self.photos_dir / "DSC_0001-1.JPG").read_bytes(), second)
        self.assertEqual(
            sorted(p.name for p in self.library.list()), ["DSC_0001-1.JPG", "DSC_0001.JPG"]
        )

    def test_aborted_upload_never_reaches_library(self):
        """A half-written JPEG would show a grey, broken frame in the viewer."""
        payload = make_jpeg(seed=3, size=(2400, 1600))
        for how in ("clean close", "connection reset", "ABOR"):
            with self.subTest(how):
                ftp = self.connect_ftp()
                data_sock = ftp.transfercmd("STOR DSC_ABORT.JPG")
                data_sock.sendall(payload[: len(payload) // 2])
                if how == "ABOR":
                    ftp.sock.sendall(b"ABOR\r\n")
                    time.sleep(0.3)
                if how == "connection reset":
                    data_sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                data_sock.close()
                try:
                    ftp.voidresp()
                except ftplib.Error:
                    pass
                target = self.photos_dir / "DSC_ABORT.JPG"
                self.assertTrue(wait_until(lambda: not target.exists()), "partial file left on disk")
                self.assertEqual(self.library.list(), [])

    def test_non_jpeg_upload_is_kept_but_not_listed(self):
        """Sidecar files from the camera must not break the viewer."""
        ftp = self.connect_ftp()
        self.upload(ftp, "NOTE.TXT", b"hello")
        self.upload(ftp, "DSC_0002.JPG", make_jpeg(seed=4))
        self.assertTrue(wait_until(lambda: len(self.library.list()) == 1))
        self.assertEqual((self.photos_dir / "NOTE.TXT").read_bytes(), b"hello")
        self.assertEqual([p.name for p in self.library.list()], ["DSC_0002.JPG"])

    def test_portrait_orientation_swaps_reported_size(self):
        """The viewer sizes 1:1 zoom from width and height, which must match what the browser draws."""
        ftp = self.connect_ftp()
        self.upload(ftp, "DSC_0003.JPG", make_jpeg(seed=5, size=(1200, 800), orientation=6))
        self.assertTrue(wait_until(lambda: len(self.library.list()) == 1))
        photo = self.library.list()[0]
        self.assertEqual((photo.width, photo.height), (800, 1200))


class ViewerSecurityTests(AppCase):
    def test_path_traversal_is_404(self):
        """Only names the library knows may be served, even if the file exists outside the folder."""
        (self.root / "secret.jpg").write_bytes(make_jpeg(seed=9))
        ftp = self.connect_ftp()
        self.upload(ftp, "DSC_0001.JPG", make_jpeg(seed=1))
        self.assertTrue(wait_until(lambda: len(self.library.list()) == 1))

        for path in (
            "/photos/..%2f..%2fsecret",
            "/photos/..%2fsecret.jpg",
            "/thumbs/..%2fsecret.jpg",
            "/photos/../secret.jpg",
            "/photos/missing.jpg",
        ):
            with self.subTest(path):
                self.assertEqual(self.http_get(path)[0], 404)
        self.assertEqual(self.http_get("/photos/DSC_0001.JPG")[0], 200)


class HostHeaderTests(AppCase):
    def get(self, host: str | None) -> int:
        conn = http.client.HTTPConnection("127.0.0.1", self.web.port, timeout=10)
        try:
            conn.putrequest("GET", "/api/photos", skip_host=True)
            if host is not None:
                conn.putheader("Host", host)
            conn.endheaders()
            response = conn.getresponse()
            response.read()
            return response.status
        finally:
            conn.close()

    def test_domain_names_are_refused_so_dns_rebinding_cannot_read_photos(self):
        """A rebinding page reaches this server under an attacker domain; the browser then treats it as same-origin."""
        port = self.web.port
        for host in (
            f"evil.example.com:{port}",
            "evil.example.com",
            f"localhost.evil.example.com:{port}",
            f"127.0.0.1.evil.example.com:{port}",
            f"127.0.0.1@evil.example.com:{port}",
            "",
            None,
        ):
            with self.subTest(host=host):
                self.assertEqual(self.get(host), 403)

    def test_localhost_and_ip_literals_still_work_for_lan_viewers(self):
        port = self.web.port
        for host in (f"localhost:{port}", "LocalHost", f"127.0.0.1:{port}", "192.168.1.20:8080", f"[::1]:{port}", "[fe80::1]"):
            with self.subTest(host=host):
                self.assertEqual(self.get(host), 200)


class FtpIntegrityTests(AppCase):
    def add_photo(self, ftp: ftplib.FTP, name: str = "DSC_0001.JPG", seed: int = 1) -> bytes:
        payload = make_jpeg(seed=seed)
        self.upload(ftp, name, payload)
        self.assertTrue(wait_until(lambda: self.library.has(name)))
        return payload

    def test_thumbnail_cache_cannot_be_written_or_entered(self):
        """The viewer serves a cached thumb whenever it is newer than its photo, so a planted one would replace the picture."""
        ftp = self.connect_ftp()
        self.add_photo(ftp)
        status, _, thumb = self.http_get("/thumbs/DSC_0001.JPG")
        self.assertEqual(status, 200)

        targets = [".thumbs/DSC_0001.JPG", "/.thumbs/DSC_0001.JPG", "sub/../.thumbs/DSC_0001.JPG"]
        if os.name == "nt":
            targets += [".THUMBS/DSC_0001.JPG", ".thumbs./DSC_0001.JPG"]
        for target in targets:
            with self.subTest(target):
                with self.assertRaises(ftplib.error_perm) as ctx:
                    self.upload(ftp, target, b"planted")
                self.assertTrue(str(ctx.exception).startswith("550"))
        with self.assertRaises(ftplib.error_perm):
            ftp.sendcmd("STOU .thumbs/x")
        with self.assertRaises(ftplib.error_perm):
            ftp.cwd(".thumbs")
        self.assertEqual(self.http_get("/thumbs/DSC_0001.JPG")[2], thumb)
        self.assertEqual(sorted(p.name for p in (self.photos_dir / ".thumbs").iterdir()), ["DSC_0001.JPG"])

    def test_thumbnail_cache_folder_cannot_be_created(self):
        ftp = self.connect_ftp()
        with self.assertRaises(ftplib.error_perm):
            ftp.mkd(".thumbs")
        self.assertFalse((self.photos_dir / ".thumbs").exists())

    def test_resume_never_rewrites_a_photo_already_in_the_library(self):
        """REST + STOR overwrites bytes in place, which would swap a shot the viewer already shows."""
        ftp = self.connect_ftp()
        original = self.add_photo(ftp)
        for name in ["DSC_0001.JPG", "dsc_0001.jpg", "DSC_0001.JPG::$DATA", "DSC_00~1.JPG", "NEW.TXT"]:
            with self.subTest(name):
                with self.assertRaises(ftplib.error_perm) as ctx:
                    ftp.storbinary(f"STOR {name}", io.BytesIO(b"overwritten"), rest=5)
                self.assertTrue(str(ctx.exception).startswith("550"))
        self.assertEqual((self.photos_dir / "DSC_0001.JPG").read_bytes(), original)

    def test_stream_syntax_cannot_write_into_an_existing_photo(self):
        """On NTFS "x.jpg:s" targets a hidden stream of x.jpg, a path the no-overwrite check never sees."""
        ftp = self.connect_ftp()
        original = self.add_photo(ftp)
        for name in ["DSC_0001.JPG:evil", "DSC_0001.JPG::$DATA"]:
            with self.subTest(name):
                with self.assertRaises(ftplib.error_perm):
                    ftp.storbinary(f"STOR {name}", io.BytesIO(b"overwritten"))
        self.assertEqual((self.photos_dir / "DSC_0001.JPG").read_bytes(), original)
        self.assertEqual(sorted(p.name for p in self.photos_dir.iterdir() if p.is_file()), ["DSC_0001.JPG"])


class PasswordTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.config = Path(tmp.name) / "config.json"

    def test_no_password_is_baked_into_the_source(self):
        self.assertIsNone(build_parser().parse_args([]).password)

    def test_first_run_makes_a_typeable_password_and_keeps_it(self):
        """Eight digits are easy on the camera keypad, and the saved camera profile must survive a restart."""
        first = resolve_password(None, self.config)
        self.assertRegex(first, r"^\d{8}$")
        self.assertEqual(json.loads(self.config.read_text())["password"], first)
        self.assertEqual(resolve_password(None, self.config), first)

    def test_passwords_differ_between_installs(self):
        other = self.config.with_name("other.json")
        self.assertNotEqual(resolve_password(None, self.config), resolve_password(None, other))

    def test_explicit_password_wins_and_writes_nothing(self):
        self.assertEqual(resolve_password("typed", self.config), "typed")
        self.assertFalse(self.config.exists())

    def test_saved_password_is_used_and_other_keys_survive(self):
        self.config.write_text(json.dumps({"password": "12345678"}))
        self.assertEqual(resolve_password(None, self.config), "12345678")
        self.config.write_text(json.dumps({"note": "keep"}))
        generated = resolve_password(None, self.config)
        self.assertEqual(json.loads(self.config.read_text()), {"note": "keep", "password": generated})

    def test_corrupt_config_stops_instead_of_being_overwritten(self):
        self.config.write_text("{not json")
        with self.assertRaises(SystemExit):
            resolve_password(None, self.config)
        self.assertEqual(self.config.read_text(), "{not json")


class FolderWatcherTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.library = PhotoLibrary(self.dir)
        self.library.scan()

    def test_watcher_picks_up_copied_jpeg(self):
        """Fallback path: an external FTP server (IIS) writes into the folder, the viewer only watches."""
        watcher = FolderWatcher(self.library, interval=0.05)
        watcher.start()
        self.addCleanup(watcher.stop)
        sub = self.library.subscribe()
        source = self.dir.parent / f"{self.dir.name}-src.jpg"
        source.write_bytes(make_jpeg(seed=6))
        self.addCleanup(source.unlink)
        shutil.copy(source, self.dir / "DSC_0010.JPG")

        photo = sub.get(timeout=5)
        self.assertEqual(photo.name, "DSC_0010.JPG")
        self.assertEqual(photo.exif.shutter, "1/250")

    def test_watcher_does_not_announce_files_present_at_startup(self):
        """With --no-ftp the folder already holds earlier shots; only files that arrive later are new."""
        (self.dir / "OLD.JPG").write_bytes(make_jpeg(seed=1))
        self.library.scan()
        watcher = FolderWatcher(self.library)
        (self.dir / "NEW.JPG").write_bytes(make_jpeg(seed=2))
        for _ in range(3):
            watcher.poll()

        self.assertEqual([p.name for p in self.library.session()], ["NEW.JPG"])
        self.assertEqual([p.name for p in self.library.archive()], ["OLD.JPG"])

    def test_watcher_waits_for_file_to_stop_growing(self):
        """A copy in progress must not be listed half-written."""
        watcher = FolderWatcher(self.library)
        payload = make_jpeg(seed=7)
        target = self.dir / "DSC_0011.JPG"

        target.write_bytes(payload[: len(payload) // 2])
        for _ in range(4):
            watcher.poll()
        self.assertEqual(self.library.list(), [])

        target.write_bytes(payload)
        watcher.poll()
        self.assertEqual(self.library.list(), [], "size changed since the last poll, so not stable yet")
        watcher.poll()
        self.assertEqual([p.name for p in self.library.list()], ["DSC_0011.JPG"])


class RestartTests(unittest.TestCase):
    def test_scan_puts_existing_jpegs_in_archive_newest_first(self):
        """After a restart the old shots are offered separately, newest first, without thumbnails or other files."""
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory / "B.jpeg").write_bytes(make_jpeg(seed=1))
            (directory / "A.JPG").write_bytes(make_jpeg(seed=2))
            (directory / "notes.txt").write_text("x")
            (directory / ".thumbs").mkdir()
            (directory / ".thumbs" / "A.JPG").write_bytes(make_jpeg(seed=3))
            now = time.time()
            os.utime(directory / "A.JPG", (now, now))
            os.utime(directory / "B.jpeg", (now - 60, now - 60))

            library = PhotoLibrary(directory)
            library.scan()
            self.assertEqual([p.name for p in library.archive()], ["A.JPG", "B.jpeg"])
            self.assertEqual(library.archive()[1].exif.model, "NIKON Z5_2")
            self.assertEqual(library.session(), [])


class OldPhotoTests(AppCase):
    def start_over_old_folder(self) -> list[str]:
        """Stands in for a restart: shots already in the folder when the app starts."""
        names = ["DSC_0001.JPG", "DSC_0002.JPG"]
        for i, name in enumerate(names):
            (self.photos_dir / name).write_bytes(make_jpeg(seed=i))
            mtime = time.time() - 3600 + i
            os.utime(self.photos_dir / name, (mtime, mtime))
        self.library.scan()
        return names

    def api(self, path: str) -> list[str]:
        status, _, body = self.http_get(path)
        self.assertEqual(status, 200)
        return [p["name"] for p in json.loads(body)]

    def test_restart_shows_no_old_photos_live_but_offers_them_as_archive(self):
        """The viewer must start empty so only today's new shots appear, while old ones stay reachable on request."""
        names = self.start_over_old_folder()

        self.assertEqual(self.api("/api/photos"), [])
        self.assertEqual(self.api("/api/archive"), ["DSC_0002.JPG", "DSC_0001.JPG"])
        for name in names:
            self.assertEqual(self.http_get(f"/photos/{name}")[0], 200)
            self.assertEqual(self.http_get(f"/thumbs/{name}")[0], 200)

    def test_new_upload_after_restart_is_live_and_not_archived(self):
        """A shot taken now must show up live, and it must not also be listed among the old ones."""
        self.start_over_old_folder()
        sse = SSEClient(self.web.port)
        self.addCleanup(sse.close)
        self.upload(self.connect_ftp(), "DSC_0003.JPG", make_jpeg(seed=9))

        self.assertEqual(sse.events.get(timeout=5)[1]["name"], "DSC_0003.JPG")
        self.assertEqual(self.api("/api/photos"), ["DSC_0003.JPG"])
        self.assertEqual(self.api("/api/archive"), ["DSC_0002.JPG", "DSC_0001.JPG"])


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
        return self.instructions.call_args.args[0].dir

    def saved(self) -> dict:
        return json.loads(self.config.read_text())

    def test_chosen_folder_is_used_and_remembered(self):
        """The point of the dialog: the pick decides where photos go, and seeds the next launch."""
        picked = self.root / "shoot1"
        self.chooser.return_value = picked

        self.assertEqual(self.run_main(), picked)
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

    def test_last_folder_that_vanished_is_not_recreated(self):
        """An unplugged drive's old path must not be silently recreated as an empty folder on the boot disk."""
        self.config.write_text(json.dumps({"last_dir": str(self.root / "gone")}))

        self.assertEqual(self.run_main(), self.default)
        self.assertFalse((self.root / "gone").exists())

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

        tether.save_last_dir(self.config, self.root / "x")
        self.assertEqual(self.saved(), {"password": "12345678", "last_dir": str(self.root / "x")})

    def test_corrupt_config_stops_before_any_dialog(self):
        """Overwriting an unreadable config would silently reset the password the camera already knows."""
        self.config.write_text("{not json")

        with self.assertRaises(SystemExit):
            self.run_main()
        self.chooser.assert_not_called()
        self.assertEqual(self.config.read_text(), "{not json")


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


if __name__ == "__main__":
    unittest.main(verbosity=2)
