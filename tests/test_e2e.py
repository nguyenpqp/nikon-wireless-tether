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

from PIL import Image, ImageCms
from PIL.TiffImagePlugin import IFDRational

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nikon_tether.ftp import FtpService  # noqa: E402
from nikon_tether.library import RENDITIONS, FolderWatcher, PhotoLibrary, Prerenderer  # noqa: E402
from nikon_tether.web import IMMUTABLE, ViewerServer, is_loopback  # noqa: E402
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
        prerenderer = Prerenderer(self.library)
        prerenderer.start()
        self.addCleanup(prerenderer.stop)
        self.ftp = FtpService(self.library, USER, PASSWORD, host="127.0.0.1", port=0)
        self.web = self.make_viewer()
        self.ftp.start()
        self.web.start()
        self.addCleanup(self.web.stop)
        self.addCleanup(self.ftp.stop)

    def make_viewer(self) -> ViewerServer:
        return ViewerServer(self.library, "127.0.0.1", 0)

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

    def test_preview_has_a_1500px_long_edge_drawn_as_the_photo_is_shown(self):
        """The large view swaps the preview in at the photo's own layout, so it must keep the ratio and the orientation."""
        ftp = self.connect_ftp()
        cases = [("DSC_0004.JPG", None, (1500, 1000)), ("DSC_0005.JPG", 6, (1000, 1500))]
        for name, orientation, expected in cases:
            self.upload(ftp, name, make_jpeg(seed=6, size=(3000, 2000), orientation=orientation))
        self.assertTrue(wait_until(lambda: len(self.library.list()) == 2))
        for name, _, expected in cases:
            with self.subTest(name):
                status, ctype, body = self.http_get(f"/previews/{name}")
                self.assertEqual((status, ctype), (200, "image/jpeg"))
                with Image.open(io.BytesIO(body)) as preview:
                    self.assertEqual(preview.size, expected)

    def test_preview_and_thumb_keep_the_photos_colour_profile(self):
        """An Adobe RGB photo read without its profile is drawn as sRGB, so its colours would jump when the full photo replaces the preview."""
        profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        source = Image.open(io.BytesIO(make_jpeg(seed=9, size=(3000, 2000))))
        buf = io.BytesIO()
        source.save(buf, "JPEG", quality=90, exif=source.getexif(), icc_profile=profile)
        self.upload(self.connect_ftp(), "DSC_0008.JPG", buf.getvalue())
        self.assertTrue(wait_until(lambda: self.library.has("DSC_0008.JPG")))
        for route in ("/previews/", "/thumbs/"):
            with self.subTest(route):
                _, _, body = self.http_get(f"{route}DSC_0008.JPG")
                with Image.open(io.BytesIO(body)) as rendered:
                    self.assertEqual(rendered.info.get("icc_profile"), profile)

    def test_photo_from_the_camera_is_rendered_before_anyone_opens_it(self):
        """The viewer opens the newest shot at once, so its thumb and preview must not wait for the first request."""
        self.upload(self.connect_ftp(), "DSC_0007.JPG", make_jpeg(seed=8, size=(3000, 2000)))
        rendered = [self.photos_dir / folder / "DSC_0007.JPG" for folder in (".thumbs", ".previews")]
        self.assertTrue(wait_until(lambda: all(p.exists() for p in rendered), timeout=10))

    def test_preview_is_cached_by_the_browser_for_good(self):
        """The page adds ?v=<received_at> to the URL, so stepping back to a photo must not fetch its preview again."""
        self.upload(self.connect_ftp(), "DSC_0006.JPG", make_jpeg(seed=7))
        self.assertTrue(wait_until(lambda: self.library.has("DSC_0006.JPG")))
        conn = http.client.HTTPConnection("127.0.0.1", self.web.port, timeout=10)
        self.addCleanup(conn.close)
        conn.request("GET", "/previews/DSC_0006.JPG?v=1")
        response = conn.getresponse()
        response.read()
        self.assertEqual((response.status, response.getheader("Cache-Control")), (200, IMMUTABLE))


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
            "/previews/..%2fsecret.jpg",
            "/previews/missing.jpg",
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

    def test_cache_folders_cannot_be_written_or_entered(self):
        """The viewer serves a cached thumb or preview whenever it is newer than its photo, so a planted one would replace the picture."""
        ftp = self.connect_ftp()
        self.add_photo(ftp)
        for kind in RENDITIONS:
            with self.subTest(kind.dir):
                cached = self.library.rendition("DSC_0001.JPG", kind).read_bytes()
                targets = [f"{kind.dir}/DSC_0001.JPG", f"/{kind.dir}/DSC_0001.JPG", f"sub/../{kind.dir}/DSC_0001.JPG"]
                if os.name == "nt":
                    targets += [f"{kind.dir.upper()}/DSC_0001.JPG", f"{kind.dir}./DSC_0001.JPG"]
                for target in targets:
                    with self.subTest(target):
                        with self.assertRaises(ftplib.error_perm) as ctx:
                            self.upload(ftp, target, b"planted")
                        self.assertTrue(str(ctx.exception).startswith("550"))
                with self.assertRaises(ftplib.error_perm):
                    ftp.sendcmd(f"STOU {kind.dir}/x")
                with self.assertRaises(ftplib.error_perm):
                    ftp.cwd(kind.dir)
                self.assertEqual(self.library.rendition("DSC_0001.JPG", kind).read_bytes(), cached)
                self.assertEqual(sorted(p.name for p in (self.photos_dir / kind.dir).iterdir()), ["DSC_0001.JPG"])

    def test_cache_folders_cannot_be_created(self):
        ftp = self.connect_ftp()
        for kind in RENDITIONS:
            with self.subTest(kind.dir):
                with self.assertRaises(ftplib.error_perm):
                    ftp.mkd(kind.dir)
                self.assertFalse((self.photos_dir / kind.dir).exists())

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
        status, _, body = self.http_get("/api/photos")
        self.assertEqual(status, 200)
        return json.loads(body)

    def test_restart_lists_every_photo_in_the_folder_oldest_first(self):
        """The chosen folder is the shoot, so the viewer must show all of its photos at once, newest last, with their EXIF."""
        self.start_over_old_folder()

        photos = self.api()
        self.assertEqual([p["name"] for p in photos], ["DSC_0001.JPG", "DSC_0002.JPG", "DSC_0003.jpeg"])
        self.assertEqual(photos[0]["exif"]["model"], "NIKON Z5_2")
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


class LoopbackTests(unittest.TestCase):
    def test_only_this_machines_addresses_count_as_local(self):
        """The full path and the change button are for the person at the PC, never for a phone on the LAN."""
        for address in ("127.0.0.1", "127.5.0.1", "::1", "::ffff:127.0.0.1"):
            with self.subTest(address):
                self.assertTrue(is_loopback(address))
        for address in ("192.168.1.20", "10.0.0.5", "::ffff:192.168.1.20", "fe80::1%12", "0.0.0.0", "", "localhost"):
            with self.subTest(address):
                self.assertFalse(is_loopback(address))


def post_from_viewer(port: int, path: str, origin: str | None = "", content_type: str | None = "application/json",
                     body: bytes = b"{}") -> tuple[int, dict | bytes]:
    """origin="" sends this viewer's own Origin; None leaves the header out."""
    headers = {}
    if origin is not None:
        headers["Origin"] = origin or f"http://localhost:{port}"
    if content_type is not None:
        headers["Content-Type"] = content_type
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.request("POST", path, body=body, headers=headers)
        r = conn.getresponse()
        data = r.read()
        return r.status, json.loads(data) if r.getheader("Content-Type") == "application/json" else data
    finally:
        conn.close()


NOT_FROM_THIS_VIEWER = [
    (None, "application/json"),
    ("null", "application/json"),
    ("http://evil.example.com", "application/json"),
    ("http://evil.example.com:{port}", "application/json"),
    ("http://192.168.1.20:{port}", "application/json"),
    ("http://localhost:{next_port}", "application/json"),
    ("https://localhost:{port}", "application/json"),
    ("http://localhost:{port}", "text/plain"),
    ("http://localhost:{port}", "application/x-www-form-urlencoded"),
    ("http://localhost:{port}", None),
]


def not_from_this_viewer(port: int):
    for origin, content_type in NOT_FROM_THIS_VIEWER:
        yield (origin and origin.format(port=port, next_port=port + 1)), content_type


class FolderOpenTests(AppCase):
    """Like --no-ftp, this viewer has no on_folder_changed, and opening must still work because it changes nothing."""

    def setUp(self):
        super().setUp()
        self.opener = mock.Mock(return_value=None)
        patcher = mock.patch("nikon_tether.folder_dialog.open_folder", self.opener)
        patcher.start()
        self.addCleanup(patcher.stop)

    def open(self, origin: str | None = "", content_type: str | None = "application/json", **kw) -> tuple[int, dict | bytes]:
        return post_from_viewer(self.web.port, "/api/folder/open", origin, content_type, **kw)

    def test_viewer_on_this_computer_opens_the_current_folder(self):
        for origin in (f"http://localhost:{self.web.port}", f"http://127.0.0.1:{self.web.port}", f"http://[::1]:{self.web.port}"):
            with self.subTest(origin=origin):
                self.assertEqual(self.open(origin)[0], 204)
        self.assertEqual(self.opener.call_args_list, [mock.call(self.photos_dir)] * 3)

    def test_opens_the_folder_in_use_after_a_switch(self):
        other = self.root / "shoot2"
        self.library.switch(other)
        self.assertEqual(self.open()[0], 204)
        self.opener.assert_called_once_with(other)

    def test_page_cannot_choose_which_folder_opens(self):
        """Opening an arbitrary path would let a page launch any file on the PC."""
        elsewhere = str(self.root)
        self.assertEqual(self.open(body=json.dumps({"path": elsewhere, "dir": elsewhere}).encode())[0], 204)
        status, _ = post_from_viewer(self.web.port, f"/api/folder/open?path={elsewhere}")
        self.assertEqual(status, 204)
        self.assertEqual(self.opener.call_args_list, [mock.call(self.photos_dir)] * 2)

    def test_lan_viewer_cannot_open_the_folder(self):
        """A phone on the shoot's Wi-Fi must not be able to pop windows up on the PC."""
        with mock.patch("nikon_tether.web.is_loopback", return_value=False):
            self.assertEqual(self.open()[0], 403)
        self.opener.assert_not_called()

    def test_open_refuses_requests_not_sent_by_this_viewer(self):
        """Any web page open in the PC's browser also connects from loopback."""
        for origin, content_type in not_from_this_viewer(self.web.port):
            with self.subTest(origin=origin, content_type=content_type):
                self.assertEqual(self.open(origin, content_type)[0], 403)
        self.opener.assert_not_called()

    def test_failure_to_open_is_reported(self):
        self.opener.side_effect = FileNotFoundError(2, "No such file or directory")
        status, body = self.open()
        self.assertEqual(status, 500)
        self.assertIn(b"cannot open", body)


class FolderSwitchTests(AppCase):
    def setUp(self):
        self.remembered: list[Path] = []
        super().setUp()
        self.other = self.root / "shoot2"
        self.other.mkdir()
        now = time.time()
        for i, name in enumerate(["DSC_0100.JPG", "DSC_0101.JPG"]):
            (self.other / name).write_bytes(make_jpeg(seed=20 + i))
            os.utime(self.other / name, (now - 60 + i, now - 60 + i))
        self.chooser = mock.Mock(return_value=None)
        patcher = mock.patch("nikon_tether.folder_dialog.choose_folder", self.chooser)
        patcher.start()
        self.addCleanup(patcher.stop)

    def make_viewer(self) -> ViewerServer:
        return ViewerServer(self.library, "127.0.0.1", 0, on_folder_changed=self.remembered.append)

    def origin(self) -> str:
        return f"http://localhost:{self.web.port}"

    def choose(self, origin: str | None = "", content_type: str | None = "application/json") -> tuple[int, dict | bytes]:
        return post_from_viewer(self.web.port, "/api/folder/choose", origin, content_type)

    def folder(self) -> dict:
        status, _, body = self.http_get("/api/folder")
        self.assertEqual(status, 200)
        return json.loads(body)

    def names(self) -> list[str]:
        return [p["name"] for p in json.loads(self.http_get("/api/photos")[2])]

    def test_viewer_on_this_computer_sees_the_full_path_and_may_change_it(self):
        self.assertEqual(self.folder(), {"name": "photos", "path": str(self.photos_dir), "can_change": True, "local": True})

    def test_lan_viewer_sees_only_the_folder_name_and_cannot_change_it(self):
        """Anyone on the shoot's Wi-Fi can open the viewer; they must not learn the PC's paths or move the shoot."""
        with mock.patch("nikon_tether.web.is_loopback", return_value=False):
            self.assertEqual(self.folder(), {"name": "photos", "path": None, "can_change": False, "local": False})
            self.assertEqual(self.choose()[0], 403)
        self.chooser.assert_not_called()

    def test_choose_refuses_requests_not_sent_by_this_viewer(self):
        """Any web page open in the PC's browser also connects from loopback, so Origin and a JSON body are what tell the viewer apart."""
        port = self.web.port
        for origin, content_type in not_from_this_viewer(port):
            with self.subTest(origin=origin, content_type=content_type):
                self.assertEqual(self.choose(origin, content_type)[0], 403)
        self.chooser.assert_not_called()
        for origin in (f"http://localhost:{port}", f"http://127.0.0.1:{port}", f"http://[::1]:{port}"):
            with self.subTest(origin=origin):
                self.assertEqual(self.choose(origin), (200, {"changed": False}))

    def test_cancel_keeps_the_current_folder(self):
        self.upload(self.connect_ftp(), "DSC_0001.JPG", make_jpeg(seed=1))
        self.assertTrue(wait_until(lambda: self.library.has("DSC_0001.JPG")))

        self.assertEqual(self.choose(), (200, {"changed": False}))
        self.chooser.assert_called_once_with(self.photos_dir)
        self.assertEqual(self.library.directory, self.photos_dir)
        self.assertEqual(self.names(), ["DSC_0001.JPG"])
        self.assertEqual(self.remembered, [])

    def test_picking_a_folder_switches_viewers_camera_and_next_launch(self):
        """After the switch the open pages, the camera's next upload and the next launch must all use the new folder."""
        sse = SSEClient(self.web.port)
        self.addCleanup(sse.close)
        self.chooser.return_value = self.other

        status, body = self.choose()

        self.assertEqual(status, 200)
        self.assertEqual(body, {"changed": True, "name": "shoot2", "path": str(self.other.resolve()), "can_change": True, "local": True})
        self.assertEqual(sse.events.get(timeout=5)[:2], ("folder-changed", {"name": "shoot2"}))
        self.assertEqual(self.names(), ["DSC_0100.JPG", "DSC_0101.JPG"])
        self.assertEqual(self.http_get("/photos/DSC_0100.JPG")[2], (self.other / "DSC_0100.JPG").read_bytes())
        self.assertEqual(self.http_get("/thumbs/DSC_0101.JPG")[0], 200)
        self.assertEqual(self.remembered, [self.other.resolve()])

        camera = self.connect_ftp()
        photos = sorted(n for n in camera.nlst() if not n.startswith("."))
        self.assertEqual(photos, ["DSC_0100.JPG", "DSC_0101.JPG"], "a new login must start in the new folder")
        payload = make_jpeg(seed=30)
        self.upload(camera, "DSC_0102.JPG", payload)
        self.assertEqual(sse.events.get(timeout=5)[1]["name"], "DSC_0102.JPG")
        self.assertEqual((self.other / "DSC_0102.JPG").read_bytes(), payload)
        self.assertFalse((self.photos_dir / "DSC_0102.JPG").exists())
        self.assertEqual(self.names(), ["DSC_0100.JPG", "DSC_0101.JPG", "DSC_0102.JPG"])

    def test_photos_in_the_chosen_folder_are_rendered_before_anyone_opens_them(self):
        """After a switch the viewer opens the newest photo of the new folder at once, so its preview must already be waiting."""
        self.chooser.return_value = self.other
        self.assertEqual(self.choose()[0], 200)
        rendered = [self.other / folder / name for folder in (".thumbs", ".previews") for name in ("DSC_0100.JPG", "DSC_0101.JPG")]
        self.assertTrue(wait_until(lambda: all(p.exists() for p in rendered), timeout=10))

    def test_camera_still_logged_in_from_before_the_switch_uploads_into_the_new_folder(self):
        """The camera keeps its FTP session for the whole shoot, so its next photo must not land in the folder just left."""
        ftp = self.connect_ftp()
        self.chooser.return_value = self.other
        self.assertEqual(self.choose()[0], 200)

        fresh, clash = make_jpeg(seed=31), make_jpeg(seed=32)
        self.upload(ftp, "DSC_0200.JPG", fresh)
        self.upload(ftp, "DSC_0100.JPG", clash)

        self.assertTrue(wait_until(lambda: len(self.library.list()) == 4))
        self.assertEqual((self.other / "DSC_0200.JPG").read_bytes(), fresh)
        self.assertEqual((self.other / "DSC_0100-1.JPG").read_bytes(), clash)
        self.assertNotEqual((self.other / "DSC_0100.JPG").read_bytes(), clash, "the earlier shot must survive")
        self.assertEqual([p.name for p in self.photos_dir.iterdir() if p.is_file()], [])
        self.assertEqual(self.names(), ["DSC_0100.JPG", "DSC_0101.JPG", "DSC_0200.JPG", "DSC_0100-1.JPG"])

    def test_old_session_cannot_plant_thumbnails_in_the_folder_it_left(self):
        """A planted thumb in the old folder would replace a picture there once the user switches back."""
        ftp = self.connect_ftp()
        self.upload(ftp, "DSC_0001.JPG", make_jpeg(seed=1))
        self.assertTrue(wait_until(lambda: self.library.has("DSC_0001.JPG")))
        self.assertEqual(self.http_get("/thumbs/DSC_0001.JPG")[0], 200)
        old_thumbs = self.photos_dir / ".thumbs"
        before = sorted(p.name for p in old_thumbs.iterdir())
        old_preview = self.photos_dir / ".previews" / "DSC_0001.JPG"
        self.assertTrue(wait_until(old_preview.exists, timeout=10))
        preview = old_preview.read_bytes()
        self.chooser.return_value = self.other
        self.assertEqual(self.choose()[0], 200)

        targets = [".thumbs/DSC_0001.JPG", ".thumbs/x.jpg", "/.thumbs/x.jpg", ".previews/DSC_0001.JPG", "/.previews/x.jpg"]
        if os.name == "nt":
            targets += [".THUMBS/x.jpg", ".thumbs./x.jpg", ".thumbs /x.jpg", ".PREVIEWS/x.jpg", ".previews./x.jpg"]
        for target in targets:
            with self.subTest(target):
                with self.assertRaises(ftplib.error_perm) as ctx:
                    self.upload(ftp, target, b"planted")
                self.assertTrue(str(ctx.exception).startswith("550"))
        for folder in (".thumbs", ".previews"):
            with self.assertRaises(ftplib.error_perm):
                ftp.cwd(folder)
        self.assertEqual(sorted(p.name for p in old_thumbs.iterdir()), before)
        self.assertEqual(sorted(p.name for p in old_preview.parent.iterdir()), ["DSC_0001.JPG"])
        self.assertEqual(old_preview.read_bytes(), preview)

    def test_truncated_upload_from_an_old_session_leaves_nothing_behind(self):
        ftp = self.connect_ftp()
        self.chooser.return_value = self.other
        self.assertEqual(self.choose()[0], 200)
        payload = make_jpeg(seed=33, size=(2400, 1600))

        data_sock = ftp.transfercmd("STOR DSC_CUT.JPG")
        data_sock.sendall(payload[: len(payload) // 2])
        data_sock.close()
        ftp.voidresp()

        self.assertTrue(wait_until(lambda: not (self.photos_dir / "DSC_CUT.JPG").exists()))
        self.assertFalse((self.other / "DSC_CUT.JPG").exists())
        self.assertEqual(self.names(), ["DSC_0100.JPG", "DSC_0101.JPG"])

    def test_second_choose_while_the_dialog_is_open_is_refused(self):
        """Two stacked dialogs on the PC would race to decide the folder."""
        opened, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def slow_dialog(initial):
            opened.set()
            release.wait(10)
            return None

        self.chooser.side_effect = slow_dialog
        first: list = []
        worker = threading.Thread(target=lambda: first.append(self.choose()))
        worker.start()
        self.assertTrue(opened.wait(5))

        self.assertEqual(self.choose()[0], 409)
        release.set()
        worker.join(5)
        self.assertEqual(first, [(200, {"changed": False})])
        self.assertEqual(self.chooser.call_count, 1)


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
                mock.patch("nikon_tether.folder_dialog.choose_folder", return_value=self.other), \
                mock.patch("tether.threading", mock.Mock(Event=self._Interrupt)):
            code = tether.main(["--open", "--dir", str(self.root / "photos"), "--http-port", str(self.http_port), *flags])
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
        self.assertEqual(json.loads(self.config.read_text()), {"password": "12345678", "last_dir": str(self.other)})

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
        with mock.patch("nikon_tether.folder_dialog.open_folder") as opener:
            self.run_main("--no-ftp", while_running=lambda: results.append(self.request("POST", "/api/folder/open")))
        self.assertEqual(results[0][0], 204)
        opener.assert_called_once_with((self.root / "photos").resolve())


if __name__ == "__main__":
    unittest.main(verbosity=2)
