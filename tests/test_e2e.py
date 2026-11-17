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

from PIL import Image
from PIL.TiffImagePlugin import IFDRational

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nikon_tether.ftp import FtpService  # noqa: E402
from nikon_tether.library import FolderWatcher, PhotoLibrary  # noqa: E402
from nikon_tether.web import ViewerServer  # noqa: E402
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
        names = ["DSC_0001.JPG"]
        if (self.photos_dir / "dsc_0001.jpg").exists():
            names.append("dsc_0001.jpg")
        for name in names:
            with self.subTest(name):
                with self.assertRaises(ftplib.error_perm) as ctx:
                    ftp.storbinary(f"STOR {name}", io.BytesIO(b"overwritten"), rest=5)
                self.assertTrue(str(ctx.exception).startswith("550"))
        self.assertEqual((self.photos_dir / "DSC_0001.JPG").read_bytes(), original)

    def test_resume_completes_an_unfinished_upload(self):
        """A dropped Wi-Fi link mid-transfer is the one case REST exists for."""
        (self.photos_dir / "NOTE.TXT").write_bytes(b"hello")
        ftp = self.connect_ftp()
        ftp.storbinary("STOR NOTE.TXT", io.BytesIO(b" world"), rest=5)
        self.assertTrue(wait_until(lambda: (self.photos_dir / "NOTE.TXT").read_bytes() == b"hello world"))

    def test_resume_without_an_existing_file_is_refused(self):
        ftp = self.connect_ftp()
        with self.assertRaises(ftplib.error_perm):
            ftp.storbinary("STOR NEW.TXT", io.BytesIO(b"x"), rest=5)
        self.assertFalse((self.photos_dir / "NEW.TXT").exists())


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
    def test_scan_lists_existing_jpegs_only_oldest_first(self):
        """After a restart the viewer must still show the day's shots, but not thumbnails or other files."""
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
            self.assertEqual([p.name for p in library.list()], ["B.jpeg", "A.JPG"])
            self.assertEqual(library.list()[0].exif.model, "NIKON Z5_2")


if __name__ == "__main__":
    unittest.main(verbosity=2)
