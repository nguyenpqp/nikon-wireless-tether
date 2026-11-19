from __future__ import annotations

import contextlib
import errno
import ftplib
import http.client
import re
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

from PIL import Image, ImageCms, ImageOps
from PIL.TiffImagePlugin import IFDRational

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.system.config import ConfigFile  # noqa: E402
from app.camera.ftp import FtpService  # noqa: E402
from app.library.model import PREVIEW, RENDITIONS, THUMB, Abandoned, Rendition  # noqa: E402
from app.library.photo_library import RENDER_SLOTS_PER_KIND, PhotoLibrary  # noqa: E402
from app.library.prerender import Prerenderer  # noqa: E402
from app.library.watcher import FolderWatcher  # noqa: E402
from app.camera.settings import parse_settings  # noqa: E402
from app.camera.station import Station  # noqa: E402
from app.server.access import is_loopback  # noqa: E402
from app.server.events import CameraChanged  # noqa: E402
from app.server.servers import ViewerServer  # noqa: E402
from app.server import access, handler, servers  # noqa: E402
import tether  # noqa: E402
from tether import build_parser, resolve_password  # noqa: E402

logging.basicConfig(level=logging.ERROR)

USER, PASSWORD = "nikon", "secret-pw"


def patch_trash(move, available, add_cleanup) -> None:
    patcher = mock.patch.multiple("app.system.trash", move=move, available=available)
    patcher.start()
    add_cleanup(patcher.stop)


def setUpModule():
    """No test may move a file into the Trash of the machine running it; DeleteTests swaps in a scratch folder."""

    def real_trash(path):
        raise AssertionError(f"a test reached the real Trash with {path}")

    patch_trash(real_trash, lambda directory: True, unittest.addModuleCleanup)


def make_jpeg(seed: int = 0, size=(1200, 800), orientation: int | None = None) -> bytes:
    rng = random.Random(seed)
    # As busy as a real Z5II photo, whose renditions come out near the middle of their byte caps.
    base = Image.frombytes("RGB", (24, 16), rng.randbytes(24 * 16 * 3)).resize(size, Image.BICUBIC)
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
    def __init__(self, port: int, path: str = "/events", headers: dict | None = None):
        self.events: queue.Queue = queue.Queue()
        self.closed = threading.Event()
        self.conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        self.conn.request("GET", path, headers=headers or {})
        self.response = self.conn.getresponse()
        self.status = self.response.status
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
        self.closed.set()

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

    @contextlib.contextmanager
    def released_connections(self):
        released: list[socket.socket] = []
        shutdown_request = self.web.shutdown_request

        def release(request):
            shutdown_request(request)
            released.append(request)

        with mock.patch.object(self.web, "shutdown_request", release):
            yield released

    def json_get(self, path: str):
        status, data = get_json(self.web.port, path)
        self.assertEqual(status, 200, path)
        return data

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
        listed = json.loads(body)["photos"]
        self.assertEqual((status, [p["name"] for p in listed]), (200, ["DSC_0001.JPG"]))
        self.assertEqual((listed[0]["index"], listed[0]["bytes"]), (0, len(payload)))
        status, _, body = self.http_get("/api/photos/DSC_0001.JPG")
        details = json.loads(body)
        self.assertEqual(
            details["exif"],
            {
                "model": "NIKON Z5_2",
                "lens": "NIKKOR Z 50mm f/1.8 S",
                "shutter": "1/250",
                "aperture": "f/2.8",
                "iso": 400,
                "focal_length": "50mm",
            },
        )
        self.assertEqual((details["width"], details["height"], details["bytes"]), (1200, 800, len(payload)))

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
        details = self.json_get("/api/photos/DSC_0003.JPG")
        self.assertEqual((details["width"], details["height"]), (800, 1200))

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

    def test_preview_is_cached_for_a_few_hours_not_for_good(self):
        """Stepping back to a photo must not fetch its preview again, but a long shoot must not pile photos up in the browser for good."""
        self.upload(self.connect_ftp(), "DSC_0006.JPG", make_jpeg(seed=7))
        self.assertTrue(wait_until(lambda: self.library.has("DSC_0006.JPG")))
        conn = http.client.HTTPConnection("127.0.0.1", self.web.port, timeout=10)
        self.addCleanup(conn.close)
        conn.request("GET", "/previews/DSC_0006.JPG?v=1")
        response = conn.getresponse()
        response.read()
        self.assertEqual(response.status, 200)
        cache = response.getheader("Cache-Control")
        self.assertNotIn("immutable", cache)
        self.assertIn("private", cache)
        max_age = int(re.search(r"max-age=(\d+)", cache).group(1))
        self.assertTrue(0 < max_age <= 6 * 3600, cache)


class LargeFolderTests(AppCase):
    def seed(self, count: int, size=(60, 40)) -> None:
        payload = make_jpeg(seed=1, size=size)
        now = time.time()
        for i in range(count):
            path = self.photos_dir / f"DSC_{i:04d}.JPG"
            path.write_bytes(payload)
            os.utime(path, (now - 1000 + i, now - 1000 + i))
        self.library.scan()

    def page(self, query: str = "") -> dict:
        return self.json_get(f"/api/photos{query}")

    def test_pages_cover_the_folder_once_each_without_reading_exif(self):
        """The viewer fetches only the part of a large folder it shows, so walking the pages must yield every photo once, in order."""
        self.seed(25)
        newest = self.page("?limit=10")
        self.assertEqual((newest["total"], [p["index"] for p in newest["photos"]]), (25, list(range(15, 25))))
        self.assertEqual(set(newest["photos"][0]), {"index", "name", "received_at", "bytes"})
        seen: list[dict] = []
        before = 25
        while before > 0:
            photos = self.page(f"?before={before}&limit=10")["photos"]
            seen = photos + seen
            before = photos[0]["index"]
        self.assertEqual([p["name"] for p in seen], [f"DSC_{i:04d}.JPG" for i in range(25)])
        self.assertEqual([p["index"] for p in seen], list(range(25)))

    def test_bad_page_arguments_are_refused_and_limits_are_capped(self):
        self.seed(3)
        for query in ("?before=x", "?limit=", "?limit=2.5"):
            with self.subTest(query):
                self.assertEqual(self.http_get(f"/api/photos{query}")[0], 400)
        self.assertEqual(len(self.page("?limit=0")["photos"]), 1)
        self.assertEqual(self.page("?before=99&limit=2")["photos"], self.page("?limit=2")["photos"])
        self.assertEqual(self.page("?before=-4")["photos"], [])

    def test_a_new_photo_takes_the_next_index_and_older_pages_stay_put(self):
        """A page fetched before a shot arrives must still line up with the event that announces it."""
        self.seed(5)
        older = self.page("?before=3&limit=2")
        sse = SSEClient(self.web.port)
        self.addCleanup(sse.close)
        self.upload(self.connect_ftp(), "DSC_9999.JPG", make_jpeg(seed=2))

        name, added, _ = sse.events.get(timeout=5)
        self.assertEqual((name, added["index"], added["name"]), ("photo-added", 5, "DSC_9999.JPG"))
        self.assertEqual(self.page("?before=3&limit=2"), {**older, "total": 6})
        newest = self.page("?limit=1")
        self.assertEqual([{**p, "epoch": newest["epoch"]} for p in newest["photos"]], [added])

    def test_unreadable_file_already_in_the_folder_is_listed_and_fails_alone(self):
        """Listing no longer opens files, so a JPEG cut short by a crash is listed; it must fail by itself, not break the list or the server."""
        self.seed(2)
        whole = make_jpeg(seed=3)
        cut = self.photos_dir / "DSC_CUT.JPG"
        cut.write_bytes(whole[: len(whole) // 2])
        os.utime(cut, (time.time() - 3600,) * 2)
        self.library.scan()

        self.assertIn("DSC_CUT.JPG", [p["name"] for p in self.page()["photos"]])
        details = self.json_get("/api/photos/DSC_CUT.JPG")
        self.assertEqual((details["width"], details["height"]), (1200, 800), "size and EXIF sit at the start of the file, which a cut file keeps")
        self.assertEqual(self.http_get("/thumbs/DSC_CUT.JPG")[0], 500)
        self.assertEqual(self.http_get("/thumbs/DSC_0001.JPG")[0], 200)

    def test_listed_photo_with_data_after_its_end_marker_shows_its_details(self):
        """Listing and drawing a photo never look at its tail, so its details must not either: size and EXIF sit at the start of the file."""
        self.seed(1)
        trailer = self.photos_dir / "DSC_TAIL.JPG"
        trailer.write_bytes(make_jpeg(seed=6) + b"trailer written after the image" * 4)
        os.utime(trailer, (time.time() - 3600,) * 2)
        self.library.scan()

        details = self.json_get("/api/photos/DSC_TAIL.JPG")
        self.assertEqual((details["width"], details["height"], details["exif"]["model"]), (1200, 800, "NIKON Z5_2"))
        self.assertEqual(self.http_get("/thumbs/DSC_TAIL.JPG")[0], 200)

    def test_details_that_cannot_be_read_yet_are_read_again_when_asked_again(self):
        """A read can fail for a moment (a file still being copied, a scanner holding it); remembering that failure would hide the EXIF until a restart."""
        self.seed(1)
        whole = make_jpeg(seed=5)
        late = self.photos_dir / "DSC_LATE.JPG"
        late.write_bytes(b"")
        os.utime(late, (time.time() - 3600,) * 2)
        self.library.scan()
        self.assertIsNone(self.json_get("/api/photos/DSC_LATE.JPG")["exif"]["model"])

        late.write_bytes(whole)
        self.assertEqual(self.json_get("/api/photos/DSC_LATE.JPG")["exif"]["model"], "NIKON Z5_2")

    def test_photo_still_arriving_when_the_folder_is_listed_is_announced_once_whole(self):
        """A folder can be re-listed while the camera is sending; listing the half file would leave it broken with no event when it completes."""
        self.seed(2)
        whole = make_jpeg(seed=4)
        arriving = self.photos_dir / "DSC_0500.JPG"
        arriving.write_bytes(whole[: len(whole) // 2])
        self.library.scan()
        self.assertEqual([p["name"] for p in self.page()["photos"]], ["DSC_0000.JPG", "DSC_0001.JPG"])

        sse = SSEClient(self.web.port)
        self.addCleanup(sse.close)
        arriving.write_bytes(whole)
        self.library.add(arriving)

        name, added, _ = sse.events.get(timeout=5)
        self.assertEqual((name, added["index"], added["bytes"]), ("photo-added", 2, len(whole)))
        self.assertEqual(self.json_get("/api/photos/DSC_0500.JPG")["exif"]["model"], "NIKON Z5_2")

    def test_many_viewers_asking_for_the_same_thumbs_at_once_all_get_whole_images(self):
        """Thumbs are rendered when asked for, so parallel requests for one photo must never see a half-written file."""
        self.seed(4, size=(2400, 1600))
        results: list[tuple[int, int]] = []

        def fetch(name: str) -> None:
            status, _, body = self.http_get(f"/thumbs/{name}")
            with Image.open(io.BytesIO(body)) as thumb:
                thumb.load()
                results.append((status, max(thumb.size)))

        threads = [threading.Thread(target=fetch, args=(f"DSC_{i % 4:04d}.JPG",)) for i in range(16)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        self.assertEqual(results, [(200, 320)] * 16)

    def test_previews_a_viewer_skipped_past_are_not_rendered_ahead_of_a_new_shot(self):
        """Holding an arrow key asks for a preview of every photo passed and cancels each; rendering those would hold up the photo the user stops on and the next shot."""
        self.seed(RENDER_SLOTS_PER_KIND + 6)
        names = [p.name for p in self.library.list()]
        busy, skipped = names[:RENDER_SLOTS_PER_KIND], names[RENDER_SLOTS_PER_KIND:]
        gate = threading.Event()
        self.addCleanup(gate.set)
        rendering: list[str] = []
        real_open = Image.open

        def held_open(path, *args, **kwargs):
            if Path(path).name in busy:
                rendering.append(Path(path).name)
                gate.wait(10)
            return real_open(path, *args, **kwargs)

        with mock.patch("app.library.photo_library.Image.open", held_open), self.released_connections() as let_go:
            for name in busy:
                threading.Thread(target=self.http_get, args=(f"/previews/{name}",), daemon=True).start()
            self.assertTrue(wait_until(lambda: len(rendering) == len(busy)))
            for name in skipped:
                with socket.create_connection(("127.0.0.1", self.web.port), timeout=10) as sock:
                    sock.sendall(f"GET /previews/{name} HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n".encode())
            self.assertTrue(wait_until(lambda: len(let_go) == len(skipped)), "a cancelled request must give up while every render slot is taken")

            self.upload(self.connect_ftp(), "DSC_NEW.JPG", make_jpeg(seed=8))
            self.assertTrue(wait_until(lambda: (self.photos_dir / ".thumbs" / "DSC_NEW.JPG").exists()))
            time.sleep(0.2)  # the prerenderer has moved on to the preview and waits for a slot
            gate.set()
            previews = self.photos_dir / ".previews"
            self.assertTrue(wait_until(lambda: (previews / "DSC_NEW.JPG").exists()))
        self.assertEqual(sorted(p.name for p in previews.glob("*.JPG")), sorted(busy + ["DSC_NEW.JPG"]))


class BoundedMemoryTests(AppCase):
    """A long shoot keeps adding photos, so nothing the server keeps per photo may grow with the folder."""

    def seed(self, count: int) -> list[str]:
        now = time.time()
        names = [f"DSC_{i:04d}.JPG" for i in range(count)]
        for i, name in enumerate(names):
            path = self.photos_dir / name
            path.write_bytes(make_jpeg(seed=60 + i, size=(300, 200)))
            os.utime(path, (now - 1000 + i, now - 1000 + i))
        self.library.scan()
        return names

    def on_disk(self, kind: Rendition = PREVIEW) -> dict[str, int]:
        folder = self.photos_dir / kind.dir
        return {p.name: p.stat().st_size for p in folder.iterdir()} if folder.exists() else {}

    def test_details_of_photos_viewed_long_ago_are_read_again_not_kept(self):
        """Stepping through a whole shoot would otherwise keep every photo's EXIF in memory until the folder changes."""
        names = self.seed(5)
        with mock.patch("app.library.photo_library.DETAILS_KEPT", 3):
            for name in names:
                self.json_get(f"/api/photos/{name}")
            self.assertLessEqual(len(self.library._details), 3)
            self.assertEqual(self.json_get(f"/api/photos/{names[0]}")["width"], 300, "a photo dropped from memory is read from its file again")

    def test_nothing_is_kept_per_file_once_its_requests_end(self):
        """A lock kept for every rendition ever served grows with the folder; renders that gave up must let theirs go too."""
        names = self.seed(3)
        for name in names:
            for route in ("thumbs", "previews"):
                self.assertEqual(self.http_get(f"/{route}/{name}")[0], 200)
        target = self.photos_dir / PREVIEW.dir / "DSC_0009.JPG"
        with self.library._claim(target) as busy, busy.lock:
            (self.photos_dir / "DSC_0009.JPG").write_bytes(make_jpeg(seed=9))
            self.library.scan()
            with self.assertRaises(Abandoned):
                with self.library.rendition("DSC_0009.JPG", PREVIEW, abandoned=lambda: True):
                    pass
        self.assertTrue(wait_until(lambda: not self.library._claims), self.library._claims)

    def test_renditions_over_their_cap_go_least_recently_served_first_and_photos_never_do(self):
        """A long shoot fills the disk with renditions nobody looks at again; the ones seen lately stay, and the photos are the user's own."""
        for kind, route, other in ((PREVIEW, "previews", THUMB), (THUMB, "thumbs", PREVIEW)):
            with self.subTest(kind.dir):
                names = self.seed(6)
                for name in names:
                    self.assertEqual(self.http_get(f"/thumbs/{name}")[0], 200)
                    self.assertEqual(self.http_get(f"/previews/{name}")[0], 200)
                served = [names[i] for i in (3, 0, 5, 1, 4, 2)]
                for name in served:
                    time.sleep(0.01)
                    self.assertEqual(self.http_get(f"/{route}/{name}")[0], 200)
                sizes = self.on_disk(kind)
                originals = {name: (self.photos_dir / name).read_bytes() for name in names}
                cap = sum(sizes[name] for name in served[-3:])

                self.library.set_cap(kind, cap)

                self.assertTrue(wait_until(lambda: sum(self.on_disk(kind).values()) <= cap))
                kept = self.on_disk(kind)
                self.assertTrue(0 < len(kept) < len(names), kept)
                self.assertEqual(served[-len(kept):], [name for name in served if name in kept], "only the least recently served go")
                self.assertEqual({name: (self.photos_dir / name).read_bytes() for name in names}, originals)
                self.assertEqual(sorted(self.on_disk(other)), names, "each kind has its own cap")
                self.assertEqual(self.http_get(f"/{route}/{served[0]}")[0], 200, "a trimmed rendition is made again when asked")
                self.library.set_cap(kind, kind.cap)

    @unittest.skipIf(sys.platform == "win32" or os.geteuid() == 0, "needs a folder the server cannot list")
    def test_a_cache_folder_that_cannot_be_listed_leaves_the_other_one_capped(self):
        """A .thumbs left unreadable, say by copying a folder from another account, must not let .previews fill the disk."""
        names = self.seed(4)
        for name in names:
            self.assertEqual(self.http_get(f"/previews/{name}")[0], 200)
        thumbs = self.photos_dir / THUMB.dir
        thumbs.mkdir(exist_ok=True)
        thumbs.chmod(0)
        self.addCleanup(thumbs.chmod, 0o755)
        cap = min(self.on_disk(PREVIEW).values())
        with self.assertLogs("app.library.photo_library", "WARNING"):
            self.library.set_cap(PREVIEW, cap)
            self.assertTrue(wait_until(lambda: sum(self.on_disk(PREVIEW).values()) <= cap), self.on_disk(PREVIEW))

    def test_every_rendition_fits_its_byte_cap_even_for_the_busiest_photo(self):
        """Visitors on a slow home uplink wait on these files, so their size is a promise, not an average."""
        rng = random.Random(7)
        noise = Image.frombytes("RGB", (3000, 2000), rng.randbytes(3000 * 2000 * 3))
        buf = io.BytesIO()
        noise.save(buf, "JPEG", quality=95)
        (self.photos_dir / "DSC_BUSY.JPG").write_bytes(buf.getvalue())
        calm = Image.frombytes("RGB", (12, 8), rng.randbytes(12 * 8 * 3)).resize((3000, 2000), Image.BICUBIC)
        calm.save(self.photos_dir / "DSC_CALM.JPG", "JPEG", quality=95)
        self.library.scan()
        for kind, route in ((THUMB, "thumbs"), (PREVIEW, "previews")):
            for name in ("DSC_BUSY.JPG", "DSC_CALM.JPG"):
                with self.subTest(kind=kind.dir, name=name):
                    status, _, body = self.http_get(f"/{route}/{name}")
                    self.assertEqual(status, 200)
                    self.assertLessEqual(len(body), kind.max_bytes)
                    with Image.open(io.BytesIO(body)) as made:
                        made.load()
                        if name == "DSC_CALM.JPG":
                            self.assertEqual(max(made.size), kind.size, "a photo that fits keeps the full size")

    def test_a_rendition_made_before_the_cap_is_made_again(self):
        """Folders keep renditions from older versions, and those may be over the cap."""
        names = self.seed(1)
        self.assertEqual(self.http_get(f"/previews/{names[0]}")[0], 200)
        target = self.photos_dir / PREVIEW.dir / names[0]
        target.write_bytes(target.read_bytes() + b"\0" * PREVIEW.max_bytes)
        status, _, body = self.http_get(f"/previews/{names[0]}")
        self.assertEqual(status, 200)
        self.assertLessEqual(len(body), PREVIEW.max_bytes)
        self.assertLessEqual(target.stat().st_size, PREVIEW.max_bytes)

    def test_partial_renders_left_behind_are_removed_but_not_one_being_written(self):
        """A crash or a full disk mid-render leaves a .tmp file that nothing would ever delete."""
        names = self.seed(2)
        self.assertEqual(self.http_get(f"/thumbs/{names[0]}")[0], 200)
        folder = self.photos_dir / THUMB.dir
        leftover, writing = folder / f"{names[0]}.tmp", folder / f"{names[1]}.tmp"
        leftover.write_bytes(b"half")
        writing.write_bytes(b"half")
        with self.library._claim(folder / names[1]):
            self.library.trim()
        self.assertEqual((leftover.exists(), writing.exists()), (False, True))
        self.assertTrue((folder / names[0]).exists())

    @unittest.skipIf(sys.platform == "win32", "making a symlink needs extra rights on Windows")
    def test_trim_never_deletes_through_a_linked_cache_folder(self):
        """Album folders are any folder the admin picks, and a .previews linked elsewhere must not lose that folder's files."""
        self.seed(1)
        elsewhere = self.root / "documents"
        elsewhere.mkdir()
        (elsewhere / "letter.pdf").write_bytes(b"x" * 1000)
        (self.photos_dir / PREVIEW.dir).symlink_to(elsewhere, target_is_directory=True)
        self.library.set_cap(PREVIEW, 1)
        self.library.trim()
        self.assertTrue((elsewhere / "letter.pdf").exists())

    def test_preview_in_use_is_left_until_its_reply_ends(self):
        """The trim runs while phones fetch previews, so it must never remove one between finding it and sending it."""
        names = self.seed(2)
        with self.library.rendition(names[0], PREVIEW) as path:
            self.library.set_cap(PREVIEW, 1)
            self.library.trim()
            self.assertTrue(path.exists())
        self.library.trim()
        self.assertEqual(self.on_disk(), {})

        self.library.set_cap(PREVIEW, 1)
        replies, stop = [], threading.Event()

        def trim():
            while not stop.is_set():
                self.library.trim()

        trimmer = threading.Thread(target=trim)
        trimmer.start()
        self.addCleanup(trimmer.join)
        self.addCleanup(stop.set)
        for _ in range(15):
            for name in names:
                status, _, body = self.http_get(f"/previews/{name}")
                replies.append((status, body.endswith(b"\xff\xd9")))
        self.assertEqual(replies, [(200, True)] * len(replies))

    def test_trim_starts_by_itself_when_previews_grow_past_the_cap(self):
        """Nobody presses a button during a shoot; rendering new previews is what must keep the folder under the cap."""
        names = self.seed(8)
        self.assertEqual(self.http_get(f"/previews/{names[0]}")[0], 200)
        cap = 3 * self.on_disk()[names[0]]
        self.library.set_cap(PREVIEW, cap)
        for name in names[1:]:
            self.assertEqual(self.http_get(f"/previews/{name}")[0], 200)
        self.assertTrue(wait_until(lambda: sum(self.on_disk().values()) <= cap), self.on_disk())
        self.assertIn(names[-1], self.on_disk())


class ServingLimitTests(AppCase):
    """Viewers and cameras come and go for hours; what each holds on the server must have a ceiling and be let go."""

    def add(self, name: str, seed: int) -> None:
        path = self.photos_dir / name
        path.write_bytes(make_jpeg(seed=seed, size=(300, 200)))
        self.library.add(path)

    def test_a_viewer_that_stops_reading_events_is_dropped_not_queued_for(self):
        """A phone asleep with its stream open would otherwise collect every later event in the server's memory."""
        with mock.patch("app.library.photo_library.EVENTS_KEPT", 3):
            stalled = self.library.subscribe()
        for i in range(5):
            self.add(f"DSC_{i:04d}.JPG", seed=70 + i)
        events = []
        while not stalled.empty():
            events.append(stalled.get_nowait())
        self.assertEqual([type(e).__name__ for e in events], ["Added"] * 3 + ["FellBehind"])
        self.assertNotIn(stalled, self.library._subscribers)

    def test_camera_news_for_a_viewer_that_stopped_reading_is_bounded_too(self):
        """Every camera session and upload is news on the streams, and the camera's own thread must never wait on a viewer."""
        with mock.patch("app.library.photo_library.EVENTS_KEPT", 3):
            stalled = self.library.subscribe()
        flood = threading.Thread(target=lambda: [self.library.notify(CameraChanged()) for _ in range(10)], daemon=True)
        flood.start()
        flood.join(5)
        waited = flood.is_alive()
        events = []
        while flood.is_alive() or not stalled.empty():
            with contextlib.suppress(queue.Empty):
                events.append(stalled.get(timeout=0.1))
        self.assertFalse(waited, "notify waited for a stream that stopped reading")
        self.assertEqual([type(e).__name__ for e in events], ["CameraChanged"] * 3 + ["FellBehind"])

    def test_ending_a_full_stream_for_a_newer_one_never_holds_up_the_camera(self):
        """A stream at its event limit can also be the oldest over the stream limit; ending it twice must not block an upload."""
        with mock.patch("app.library.photo_library.EVENTS_KEPT", 3), mock.patch("app.server.servers.MAX_STREAMS", 1):
            scope = access.Scope(access.Role.VIEWER, self.library, "/events")
            stalled = self.library.subscribe()
            self.web.open_stream(scope, stalled)
            for i in range(3):
                self.add(f"DSC_{i:04d}.JPG", seed=90 + i)
            self.web.open_stream(scope, self.library.subscribe())
        upload = threading.Thread(target=self.add, args=("DSC_0003.JPG", 93), daemon=True)
        upload.start()
        upload.join(5)
        waited = upload.is_alive()
        events = []
        while upload.is_alive() or not stalled.empty():
            with contextlib.suppress(queue.Empty):
                events.append(stalled.get(timeout=0.1))
        self.assertFalse(waited, "the upload waited for a stream that was already ended")
        self.assertEqual([type(e).__name__ for e in events], ["Added"] * 3 + ["FellBehind"])

    def test_event_stream_of_a_viewer_that_fell_behind_ends_so_the_page_reconnects(self):
        with mock.patch("app.library.photo_library.EVENTS_KEPT", 0):
            stream = socket.create_connection(("127.0.0.1", self.web.port), timeout=5)
            self.addCleanup(stream.close)
            stream.sendall(b"GET /events HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
            opened = b""
            while b"retry: 2000" not in opened:
                opened += stream.recv(4096)
        self.add("DSC_0001.JPG", seed=71)
        rest = b""
        while chunk := stream.recv(4096):
            rest += chunk
        self.assertNotIn(b"photo-added", rest)

    def test_a_new_event_stream_over_the_limit_ends_the_oldest(self):
        """Tabs left open keep their streams for good, and enough of them would take every connection."""
        def open_stream():
            stream = socket.create_connection(("127.0.0.1", self.web.port), timeout=5)
            self.addCleanup(stream.close)
            stream.sendall(b"GET /events HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
            opened = b""
            while b"retry: 2000" not in opened:
                opened += stream.recv(4096)
            return stream

        with mock.patch("app.server.servers.MAX_STREAMS", 2):
            oldest, kept = open_stream(), open_stream()
            newest = open_stream()
        while oldest.recv(4096):
            pass
        self.add("DSC_0001.JPG", seed=72)
        for stream in (kept, newest):
            got = b""
            while b"photo-added" not in got:
                got += stream.recv(4096)

    def _full_viewer(self, limit):
        """A viewer with every one of its <limit> connections kept alive after one answered request."""
        with mock.patch("app.server.servers.MAX_CONNECTIONS", limit):
            viewer = ViewerServer(self.library, "127.0.0.1", 0)
        viewer.start()
        self.addCleanup(viewer.stop)
        kept = []
        for _ in range(limit):
            conn = http.client.HTTPConnection("127.0.0.1", viewer.port, timeout=5)
            self.addCleanup(conn.close)
            conn.request("GET", "/api/folder")
            conn.getresponse().read()
            kept.append(conn)
        return viewer, kept

    def test_a_viewer_over_the_limit_takes_the_place_of_the_longest_idle_connection(self):
        """Each phone keeps up to six connections open between requests, so 43 phones would fill the server and the next get 503."""
        self.enterContext(mock.patch("app.server.servers.RECLAIM_IDLE_SECONDS", 0.1))
        viewer, kept = self._full_viewer(2)
        time.sleep(0.2)
        self.assertEqual(get_json(viewer.port, "/api/folder")[0], 200)
        self.assertEqual(kept[0].sock.recv(1), b"", "the connection idle the longest is closed")
        kept[1].request("GET", "/api/folder")
        self.assertEqual(kept[1].getresponse().status, 200, "the other idle connection is kept")

    def test_a_connection_that_has_begun_its_next_request_is_not_closed_for_a_new_one(self):
        """Closing it would lose that request; the browser sees an error for a photo it asked for."""
        self.enterContext(mock.patch("app.server.servers.RECLAIM_IDLE_SECONDS", 0.1))
        viewer, kept = self._full_viewer(2)
        kept[0].sock.sendall(b"GET /api/fol")
        time.sleep(0.2)
        self.assertEqual(get_json(viewer.port, "/api/folder")[0], 200)
        self.assertEqual(kept[1].sock.recv(1), b"", "the connection with nothing on the way is closed instead")
        kept[0].sock.sendall(b"der HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        self.assertTrue(kept[0].sock.recv(12).startswith(b"HTTP/1.1 200"), "the request already on its way is answered")

    def test_a_connection_answered_a_moment_ago_is_not_closed_for_a_new_one(self):
        """A browser sends its next request on a connection right after the last answer, so closing it then would lose that request."""
        viewer, (kept,) = self._full_viewer(1)
        self.assertEqual(get_json(viewer.port, "/api/folder")[0], 503)
        kept.request("GET", "/api/folder")
        self.assertEqual(kept.getresponse().status, 200)
        time.sleep(servers.RECLAIM_IDLE_SECONDS + 0.2)
        self.assertEqual(get_json(viewer.port, "/api/folder")[0], 200, "once it has been idle a while it makes room")

    def test_connections_over_the_limit_get_a_503_when_none_is_idle_and_idle_ones_are_closed(self):
        """Each connection holds a thread; one that has not been answered yet is about to send its request and is never closed for another."""
        with mock.patch("app.server.servers.MAX_CONNECTIONS", 2):
            viewer = ViewerServer(self.library, "127.0.0.1", 0)
        viewer.start()
        self.addCleanup(viewer.stop)
        held = [socket.create_connection(("127.0.0.1", viewer.port), timeout=5) for _ in range(2)]
        for sock in held:
            self.addCleanup(sock.close)
        time.sleep(0.2)
        self.assertEqual(get_json(viewer.port, "/api/folder")[0], 503)
        held.pop().close()
        self.assertTrue(wait_until(lambda: get_json(viewer.port, "/api/folder")[0] == 200))

        self.assertTrue(0 < handler._Handler.timeout <= 300, "idle connections must be closed by default")
        with mock.patch.object(handler._Handler, "timeout", 0.3):
            quiet = socket.create_connection(("127.0.0.1", self.web.port), timeout=5)
            self.addCleanup(quiet.close)
            self.assertEqual(quiet.recv(1), b"", "an idle connection is closed by the server")

    def test_ftp_sessions_over_the_total_limit_are_refused(self):
        """Something on the Wi-Fi opening sessions without end must not exhaust the server the camera needs."""
        with mock.patch.multiple("app.camera.ftp", FTP_CONNECTIONS=3, FTP_CONNECTIONS_PER_IP=0):
            ftp = FtpService(self.library, USER, PASSWORD, host="127.0.0.1", port=0)
        ftp.start()
        self.addCleanup(ftp.stop)
        # The listening socket counts towards pyftpdlib's limit.
        for _ in range(2):
            self.addCleanup(AppCase._quit, ftp_login(ftp.port, USER, PASSWORD))
        refused_session = ftplib.FTP()
        self.addCleanup(refused_session.close)
        with self.assertRaises(ftplib.error_temp) as ctx:
            refused_session.connect("127.0.0.1", ftp.port, timeout=10)
        self.assertTrue(str(ctx.exception).startswith("421"))

    def test_a_new_ftp_session_over_the_per_ip_limit_replaces_the_oldest(self):
        """A camera whose Wi-Fi keeps dropping leaves sessions open until they time out, and must still get back in at once."""
        with mock.patch("app.camera.ftp.FTP_CONNECTIONS_PER_IP", 2):
            ftp = FtpService(self.library, USER, PASSWORD, host="127.0.0.1", port=0)
        ftp.start()
        self.addCleanup(ftp.stop)
        oldest, kept = ftp_login(ftp.port, USER, PASSWORD), ftp_login(ftp.port, USER, PASSWORD)
        self.addCleanup(oldest.close)
        self.addCleanup(AppCase._quit, kept)
        newest = ftp_login(ftp.port, USER, PASSWORD)
        self.addCleanup(AppCase._quit, newest)
        self.assertTrue(newest.voidcmd("NOOP").startswith("200"))
        self.assertTrue(kept.voidcmd("NOOP").startswith("200"))
        with self.assertRaises((EOFError, OSError, ftplib.Error)):
            oldest.voidcmd("NOOP")

    def test_a_backlog_of_renders_keeps_only_the_newest_photos(self):
        """A burst of shots faster than rendering would queue every one; the viewer renders an older one when it is opened."""
        rendering, finish = threading.Event(), threading.Event()
        transpose = ImageOps.exif_transpose

        def slow_once(image):
            if not rendering.is_set():
                rendering.set()
                finish.wait(5)
            return transpose(image)

        with mock.patch("app.library.prerender.PRERENDER_KEPT_PHOTOS", 1), \
                mock.patch("app.library.photo_library.ImageOps.exif_transpose", side_effect=slow_once):
            self.add("DSC_0000.JPG", seed=80)
            self.assertTrue(rendering.wait(5))
            for i in range(1, 5):
                self.add(f"DSC_{i:04d}.JPG", seed=80 + i)
            time.sleep(0.2)
            finish.set()
            newest = [self.photos_dir / kind.dir / "DSC_0004.JPG" for kind in RENDITIONS]
            self.assertTrue(wait_until(lambda: all(p.exists() for p in newest)))
            time.sleep(0.3)
        skipped = [self.photos_dir / kind.dir / f"DSC_{i:04d}.JPG" for kind in RENDITIONS for i in (1, 2, 3)]
        self.assertEqual([p.name for p in skipped if p.exists()], [])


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
            "/api/photos/..%2fsecret.jpg",
            "/api/photos/missing.jpg",
        ):
            with self.subTest(path):
                self.assertEqual(self.http_get(path)[0], 404)
        self.assertEqual(self.http_get("/photos/DSC_0001.JPG")[0], 200)


class ClientDisconnectTests(AppCase):
    def stderr_after_one_connection(self, use) -> str:
        with self.released_connections() as released, mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            sock = socket.create_connection(("127.0.0.1", self.web.port), timeout=10)
            try:
                use(sock)
            finally:
                sock.close()
            self.assertTrue(wait_until(lambda: released))
        return err.getvalue()

    def test_browser_dropping_a_connection_prints_nothing(self):
        """Browsers reset connections whenever the viewer skips a photo; a traceback for each would bury the terminal's real messages."""

        def reset_after_a_reply(sock):
            sock.sendall(b"GET /api/folder HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
            response = http.client.HTTPResponse(sock)
            response.begin()
            response.read()
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))

        self.assertEqual(self.stderr_after_one_connection(reset_after_a_reply), "")

    def test_a_real_error_in_a_request_is_still_printed(self):
        def ask_for_a_page(sock):
            sock.sendall(b"GET /api/photos HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
            sock.recv(1)

        with mock.patch.object(self.library, "page", side_effect=RuntimeError("listing broke")):
            self.assertIn("RuntimeError: listing broke", self.stderr_after_one_connection(ask_for_a_page))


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
                with self.library.rendition("DSC_0001.JPG", kind) as path:
                    cached = path.read_bytes()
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
                with self.library.rendition("DSC_0001.JPG", kind) as path:
                    self.assertEqual(path.read_bytes(), cached)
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

    def test_corrupt_config_stops_instead_of_being_overwritten(self):
        self.config.write_text("{not json")
        with self.assertRaises(SystemExit):
            resolve_password(None, ConfigFile(self.config))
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

        photo = sub.get(timeout=5).photo
        self.assertEqual(photo.name, "DSC_0010.JPG")
        self.assertEqual(self.library.details(photo.name)[1].exif.shutter, "1/250")

    def test_watcher_forgets_files_that_left_before_they_were_whole(self):
        """A copy given up halfway and deleted would otherwise keep its entry for as long as the program runs."""
        watcher = FolderWatcher(self.library)
        half = self.dir / "DSC_0020.JPG"
        half.write_bytes(make_jpeg(seed=7)[:500])
        watcher.poll()
        self.assertIn("DSC_0020.JPG", watcher._last_size)
        half.unlink()
        watcher.poll()
        self.assertEqual(watcher._last_size, {})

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

    def test_listed_photo_finished_later_by_another_ftp_server_is_announced_in_its_place(self):
        """With --no-ftp the folder is listed while another server may still be writing a photo it resumes later; viewers must not keep the cut-off copy."""
        payload = make_jpeg(seed=8)
        target = self.dir / "DSC_0012.JPG"
        target.write_bytes(payload[: len(payload) // 2])
        os.utime(target, (time.time() - 3600,) * 2)
        self.library.scan()
        [cut] = self.library.list()
        sub = self.library.subscribe()
        watcher = FolderWatcher(self.library)
        for _ in range(3):
            watcher.poll()
        self.assertTrue(sub.empty(), "a file that stays cut off is no news")

        target.write_bytes(payload)
        watcher.poll()
        watcher.poll()

        [photo] = self.library.list()
        self.assertEqual(sub.get_nowait().photo, photo)
        self.assertTrue(sub.empty())
        self.assertEqual((photo.index, photo.bytes), (cut.index, len(payload)), "viewers keep their place, so the photo keeps its index")
        self.assertNotEqual(photo.received_at, cut.received_at, "image URLs carry received_at, and browsers cache them for good")
        self.assertEqual(self.library.details(photo.name)[1].exif.model, "NIKON Z5_2")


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

        self.run_main("--dir", str(self.root / "x"))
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
        patcher = mock.patch("app.system.folder_dialog.open_folder", self.opener)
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
        with mock.patch("app.server.servers.is_loopback", return_value=False):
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
        patcher = mock.patch("app.system.folder_dialog.choose_folder", self.chooser)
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
        return [p["name"] for p in self.json_get("/api/photos")["photos"]]

    def test_viewer_on_this_computer_sees_the_full_path_and_may_change_it(self):
        self.assertEqual(self.folder(), {"name": "photos", "path": str(self.photos_dir), "can_change": True, "local": True, "album": False})

    def test_lan_viewer_sees_only_the_folder_name_and_cannot_change_it(self):
        """Anyone on the shoot's Wi-Fi can open the viewer; they must not learn the PC's paths or move the shoot."""
        with mock.patch("app.server.servers.is_loopback", return_value=False):
            self.assertEqual(self.folder(), {"name": "photos", "path": None, "can_change": False, "local": False, "album": False})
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
        self.assertEqual(body, {"changed": True, "name": "shoot2", "path": str(self.other.resolve()), "can_change": True, "local": True, "album": False})
        self.assertEqual(sse.events.get(timeout=5)[:2], ("folder-changed", {"name": "shoot2", "epoch": self.json_get("/api/photos")["epoch"]}))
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

    def test_switch_starts_a_new_listing_so_open_pages_drop_their_indexes(self):
        """Indexes count from the oldest photo of one folder, so a page holding them must be able to tell the folder changed."""
        before = self.json_get("/api/photos")["epoch"]
        self.chooser.return_value = self.other
        self.assertEqual(self.choose()[0], 200)
        after = self.json_get("/api/photos")
        self.assertNotEqual(after["epoch"], before)
        self.assertEqual([(p["index"], p["name"]) for p in after["photos"]], [(0, "DSC_0100.JPG"), (1, "DSC_0101.JPG")])

    def test_photos_in_the_chosen_folder_are_rendered_only_when_a_viewer_asks(self):
        """Rendering every photo of a large folder up front kept a core busy long after startup, so only what a viewer shows gets rendered."""
        self.chooser.return_value = self.other
        self.assertEqual(self.choose()[0], 200)
        self.assertEqual(self.http_get("/thumbs/DSC_0101.JPG")[0], 200)
        time.sleep(0.5)
        rendered = sorted(str(p.relative_to(self.other)) for p in self.other.glob(".*/*"))
        self.assertEqual(rendered, [".thumbs/DSC_0101.JPG"])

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


class DeleteTests(AppCase):
    def setUp(self):
        super().setUp()
        self.trash_dir = self.root / "Trash"
        self.trash_dir.mkdir()
        self.has_trash = True
        self.trash_move = mock.Mock(side_effect=lambda path: shutil.move(path, self.trash_dir / path.name))
        patch_trash(self.trash_move, lambda directory: self.has_trash, self.addCleanup)
        self.originals = {}
        now = time.time()
        for i in range(4):
            path = self.photos_dir / f"DSC_000{i}.JPG"
            path.write_bytes(make_jpeg(seed=40 + i, size=(120, 80)))
            os.utime(path, (now - 100 + i, now - 100 + i))
            self.originals[path.name] = path.read_bytes()
        self.library.scan()

    def delete(self, indexes: list[int], epoch: str | None = None, permanent: bool = False, origin: str | None = "",
               content_type: str | None = "application/json") -> tuple[int, dict | bytes]:
        body = json.dumps({"epoch": epoch or self.epoch(), "indexes": indexes, "permanent": permanent}).encode()
        return post_from_viewer(self.web.port, "/api/photos/delete", origin, content_type, body)

    def epoch(self) -> str:
        return self.json_get("/api/photos")["epoch"]

    def listed(self) -> list[tuple[int, str]]:
        return [(p["index"], p["name"]) for p in self.json_get("/api/photos")["photos"]]

    def on_disk(self) -> list[str]:
        return sorted(p.name for p in self.photos_dir.glob("*.JPG"))

    def renditions(self, name: str) -> list[bool]:
        return [(self.photos_dir / kind.dir / name).exists() for kind in RENDITIONS]

    def test_delete_waits_for_a_render_of_the_photo_so_it_leaves_no_rendition(self):
        """A render still reading the photo would block the move on Windows and write its preview back after the delete removed it."""
        rendering, finish = threading.Event(), threading.Event()
        transpose = ImageOps.exif_transpose

        def slow_transpose(image):
            rendering.set()
            finish.wait(5)
            return transpose(image)

        with mock.patch("app.library.photo_library.ImageOps.exif_transpose", side_effect=slow_transpose):
            render = threading.Thread(target=lambda: self.http_get("/previews/DSC_0000.JPG"))
            render.start()
            self.addCleanup(render.join)
            self.assertTrue(rendering.wait(5))
            results = []
            deleting = threading.Thread(target=lambda: results.append(self.delete([0])))
            deleting.start()
            time.sleep(0.3)
            self.assertEqual(results, [], "the delete must wait for the render")
            finish.set()
            deleting.join(10)
        self.assertEqual(results[0][0], 200)
        self.assertEqual(self.renditions("DSC_0000.JPG"), [False, False])
        self.assertNotIn("DSC_0000.JPG", self.on_disk())

    def test_lan_viewer_cannot_delete(self):
        """Anyone on the shoot's Wi-Fi can open the viewer; only the PC's own browser may throw photos away."""
        with mock.patch("app.server.servers.is_loopback", return_value=False):
            self.assertEqual(self.delete([0])[0], 403)
            self.assertEqual(self.http_get("/api/folder/trash")[0], 403)
        self.assertEqual(len(self.on_disk()), 4)
        self.trash_move.assert_not_called()

    def test_delete_refuses_requests_not_sent_by_this_viewer(self):
        """Any web page open in the PC's browser also connects from loopback, and must not be able to empty the folder."""
        epoch = self.epoch()
        for origin, content_type in not_from_this_viewer(self.web.port):
            with self.subTest(origin=origin, content_type=content_type):
                self.assertEqual(self.delete([0, 1, 2, 3], epoch, origin=origin, content_type=content_type)[0], 403)
        self.assertEqual(len(self.on_disk()), 4)
        self.trash_move.assert_not_called()

    def test_deleted_photo_goes_to_the_trash_without_its_renditions_and_open_pages_hear_of_it(self):
        """The admin culls a shot: it must be restorable from the Trash, its cached copies must not linger, and every viewer must drop it."""
        for name in self.originals:
            for route in ("/thumbs/", "/previews/"):
                self.assertEqual(self.http_get(route + name)[0], 200)
        before = self.epoch()
        sse = SSEClient(self.web.port)
        self.addCleanup(sse.close)

        self.assertEqual(self.delete([1], before), (200, {"deleted": ["DSC_0001.JPG"], "failed": []}))

        self.assertEqual((self.trash_dir / "DSC_0001.JPG").read_bytes(), self.originals["DSC_0001.JPG"])
        self.assertEqual(self.on_disk(), ["DSC_0000.JPG", "DSC_0002.JPG", "DSC_0003.JPG"])
        self.assertEqual(self.renditions("DSC_0001.JPG"), [False, False])
        self.assertEqual(self.renditions("DSC_0002.JPG"), [True, True])
        name, event, _ = sse.events.get(timeout=5)
        after = self.epoch()
        self.assertNotEqual(after, before, "indexes moved, so a page still asking by the old ones must be able to tell")
        self.assertEqual((name, event), ("photos-deleted", {"epoch": before, "next_epoch": after, "indexes": [1], "total": 3}))
        self.assertEqual(self.listed(), [(0, "DSC_0000.JPG"), (1, "DSC_0002.JPG"), (2, "DSC_0003.JPG")])
        self.assertEqual(self.http_get("/photos/DSC_0001.JPG")[0], 404)

    def test_many_photos_go_at_once_and_the_next_shot_takes_the_next_index(self):
        """Pages append a new shot at index total, so the listing left after a delete must be dense again."""
        self.assertEqual(self.delete([3, 0, 2]), (200, {"deleted": ["DSC_0000.JPG", "DSC_0002.JPG", "DSC_0003.JPG"], "failed": []}))
        self.assertEqual(self.listed(), [(0, "DSC_0001.JPG")])
        sse = SSEClient(self.web.port)
        self.addCleanup(sse.close)
        self.upload(self.connect_ftp(), "DSC_0004.JPG", make_jpeg(seed=50))
        name, added, _ = sse.events.get(timeout=5)
        self.assertEqual((name, added["index"], added["epoch"]), ("photo-added", 1, self.epoch()))

    def test_delete_asked_from_a_listing_that_changed_is_refused(self):
        """Indexes only mean something within one listing: after a folder switch they point at other photos with possibly the same names."""
        before = self.epoch()
        other = self.root / "shoot2"
        other.mkdir()
        (other / "DSC_0000.JPG").write_bytes(make_jpeg(seed=60))
        self.library.switch(other)
        self.assertEqual(self.delete([0], before), (409, {"error": "stale"}))
        self.assertTrue((other / "DSC_0000.JPG").exists())

        self.library.switch(self.photos_dir)
        first = self.epoch()
        self.assertEqual(self.delete([0], first)[0], 200)
        self.assertEqual(self.delete([0], first), (409, {"error": "stale"}), "the photo at index 0 is now another one")
        self.assertEqual(self.on_disk(), ["DSC_0001.JPG", "DSC_0002.JPG", "DSC_0003.JPG"])

    def test_delete_happens_only_the_way_the_popup_said(self):
        """The popup tells the admin whether photos go to the Trash or are gone for good, and the server must not do the other."""
        self.assertEqual(self.json_get("/api/folder/trash"), {"trash": True})
        self.assertEqual(self.delete([0], permanent=True), (409, {"error": "trash"}))

        self.has_trash = False
        self.assertEqual(self.json_get("/api/folder/trash"), {"trash": False})
        self.assertEqual(self.delete([0], permanent=False), (409, {"error": "trash"}))
        self.assertEqual(len(self.on_disk()), 4)

        self.assertEqual(self.delete([0], permanent=True), (200, {"deleted": ["DSC_0000.JPG"], "failed": []}))
        self.assertEqual(self.on_disk(), ["DSC_0001.JPG", "DSC_0002.JPG", "DSC_0003.JPG"])
        self.trash_move.assert_not_called()

    def test_photo_still_being_received_stays_and_the_others_still_go(self):
        """With --no-ftp another server may still be writing a listed photo; moving it mid-write would split the shot."""
        with (self.photos_dir / "DSC_0001.JPG").open("ab") as f:
            f.write(b"more")
        self.assertEqual(self.delete([0, 1]), (200, {"deleted": ["DSC_0000.JPG"], "failed": [{"name": "DSC_0001.JPG", "reason": "receiving"}]}))
        self.assertEqual(self.listed()[0], (0, "DSC_0001.JPG"))

    def test_photo_edited_in_place_long_ago_can_still_be_deleted(self):
        """Its size no longer matches the listing, but nothing is writing to it, so refusing it as still arriving would refuse it forever."""
        path = self.photos_dir / "DSC_0001.JPG"
        with path.open("ab") as f:
            f.write(b"edited")
        os.utime(path, (time.time() - 3600,) * 2)
        self.assertEqual(self.delete([1]), (200, {"deleted": ["DSC_0001.JPG"], "failed": []}))

    def test_photo_the_trash_refuses_is_reported_and_the_others_still_go(self):
        def refuse_one(path):
            if path.name == "DSC_0002.JPG":
                raise PermissionError(13, "Permission denied")
            shutil.move(path, self.trash_dir / path.name)

        self.trash_move.side_effect = refuse_one
        self.assertEqual(self.delete([1, 2]), (200, {"deleted": ["DSC_0001.JPG"], "failed": [{"name": "DSC_0002.JPG", "reason": "failed"}]}))
        self.assertEqual(self.listed(), [(0, "DSC_0000.JPG"), (1, "DSC_0002.JPG"), (2, "DSC_0003.JPG")])
        self.assertIn("DSC_0002.JPG", self.on_disk())

    def test_new_shot_that_takes_a_deleted_photos_name_mid_delete_stays_listed(self):
        """Once the file has moved to the Trash its name is free, and the camera's next shot may take it before the delete finishes."""
        shot = make_jpeg(seed=70)

        def move_then_shoot(path):
            shutil.move(path, self.trash_dir / path.name)
            if path.name == "DSC_0001.JPG":
                path.write_bytes(shot)
                self.library.add(path)

        self.trash_move.side_effect = move_then_shoot
        self.assertEqual(self.delete([1, 2])[0], 200)
        self.assertEqual(self.listed(), [(0, "DSC_0000.JPG"), (1, "DSC_0003.JPG"), (2, "DSC_0001.JPG")])
        self.assertEqual(self.http_get("/photos/DSC_0001.JPG")[2], shot)

    def test_photo_that_cannot_even_be_looked_at_is_reported_and_the_others_still_go(self):
        real_stat = Path.stat

        def stat(path, *args, **kwargs):
            if path.name == "DSC_0002.JPG":
                raise PermissionError(13, "Permission denied")
            return real_stat(path, *args, **kwargs)

        with mock.patch.object(Path, "stat", stat):
            status, body = self.delete([1, 2])
        self.assertEqual((status, body), (200, {"deleted": ["DSC_0001.JPG"], "failed": [{"name": "DSC_0002.JPG", "reason": "failed"}]}))

    def test_photos_already_in_the_trash_leave_the_listing_when_a_later_one_breaks(self):
        """Left listed, they would show as broken tiles on every page until a restart."""
        def break_on_second(path):
            if path.name == "DSC_0002.JPG":
                raise RuntimeError("unexpected")
            shutil.move(path, self.trash_dir / path.name)

        self.trash_move.side_effect = break_on_second
        with self.assertRaises(RuntimeError):
            self.library.delete(self.epoch(), [1, 2], permanent=False)
        self.assertEqual(self.listed(), [(0, "DSC_0000.JPG"), (1, "DSC_0002.JPG"), (2, "DSC_0003.JPG")])

    def test_photo_already_removed_by_hand_leaves_the_listing(self):
        (self.photos_dir / "DSC_0000.JPG").unlink()
        self.assertEqual(self.delete([0]), (200, {"deleted": ["DSC_0000.JPG"], "failed": []}))
        self.assertEqual(len(self.listed()), 3)
        # The macOS Trash reports a missing file as a plain error, which would keep it listed as a failure.
        self.trash_move.assert_not_called()

    def test_malformed_requests_delete_nothing(self):
        epoch = self.epoch()
        bodies = [b"not json", b"[]", b"{}"] + [
            json.dumps({"epoch": epoch, "indexes": [0], "permanent": False, **change}).encode()
            for change in ({"indexes": "0"}, {"indexes": [True]}, {"indexes": [0.0]}, {"indexes": [4]}, {"indexes": [-1]},
                           {"permanent": "no"}, {"epoch": 1})
        ] + [json.dumps({"epoch": epoch, "indexes": [0]}).encode()]
        for body in bodies:
            with self.subTest(body):
                self.assertEqual(post_from_viewer(self.web.port, "/api/photos/delete", body=body)[0], 400)
        self.assertEqual(len(self.on_disk()), 4)

    def test_selection_larger_than_the_old_body_limit_still_goes_in_one_request(self):
        """Selecting a whole large folder sends one index per photo, well past the 64 KB the other routes need."""
        body = json.dumps({"epoch": self.epoch(), "indexes": [0] * 40000, "permanent": False}).encode()
        self.assertGreater(len(body), 65536)
        self.assertEqual(post_from_viewer(self.web.port, "/api/photos/delete", body=body), (200, {"deleted": ["DSC_0000.JPG"], "failed": []}))

    def test_new_shots_are_still_rendered_after_a_delete(self):
        """The prerenderer listens to the same events, and a delete must not stop it."""
        self.assertEqual(self.delete([0])[0], 200)
        self.upload(self.connect_ftp(), "DSC_0009.JPG", make_jpeg(seed=9, size=(3000, 2000)))
        rendered = [self.photos_dir / kind.dir / "DSC_0009.JPG" for kind in RENDITIONS]
        self.assertTrue(wait_until(lambda: all(p.exists() for p in rendered), timeout=10))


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
                mock.patch("app.system.folder_dialog.choose_folder", return_value=self.other), \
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
        with mock.patch("app.system.folder_dialog.open_folder") as opener:
            self.run_main("--no-ftp", while_running=lambda: results.append(self.request("POST", "/api/folder/open")))
        self.assertEqual(results[0][0], 204)
        opener.assert_called_once_with((self.root / "photos").resolve())


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def free_ports(count: int) -> list[int]:
    """Distinct ports that were all free at once."""
    sockets = [socket.socket() for _ in range(count)]
    try:
        for s in sockets:
            s.bind(("127.0.0.1", 0))
        return [s.getsockname()[1] for s in sockets]
    finally:
        for s in sockets:
            s.close()


def get_json(port: int, path: str) -> tuple[int, dict | bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.request("GET", path)
        r = conn.getresponse()
        data = r.read()
        return r.status, json.loads(data) if r.getheader("Content-Type") == "application/json" else data
    finally:
        conn.close()


def ftp_login(port: int, user: str, password: str) -> ftplib.FTP:
    ftp = ftplib.FTP()
    ftp.connect("127.0.0.1", port, timeout=10)
    try:
        ftp.login(user, password)
    except BaseException:
        ftp.close()
        raise
    ftp.set_pasv(True)
    return ftp


def next_camera(sse: SSEClient) -> dict:
    while True:
        name, data, _ = sse.events.get(timeout=5)
        if name == "camera":
            return data


def refused(port: int) -> bool:
    try:
        socket.create_connection(("127.0.0.1", port), timeout=2).close()
    except ConnectionRefusedError:
        return True
    return False


class AdminCase(unittest.TestCase):
    """The admin page on the PC changes the FTP and web settings of the running servers."""

    ftp_enabled = True
    host = "127.0.0.1"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.config_path = self.root / "config.json"
        self.config_path.write_text(json.dumps({"password": PASSWORD, "last_dir": "/kept"}))
        self.library = PhotoLibrary(self.root / "photos")
        self.library.scan()
        ftp_port, http_port, low = free_ports(3)
        self.raw = {"http_port": http_port, "preview_cache_mb": 1024, "ftp": None}
        if self.ftp_enabled:
            self.raw["ftp"] = {"user": USER, "password": PASSWORD, "port": ftp_port, "passive_ports": [low, low]}
        self.applied = mock.Mock()
        self.station = Station(
            self.library,
            parse_settings(self.raw, self.ftp_enabled),
            ConfigFile(self.config_path),
            lambda: ["192.168.1.20"],
            host=self.host,
            on_folder_changed=mock.Mock(),
            on_applied=self.applied,
            auth_failed_timeout=0.05,
        )
        self.station.start()
        self.addCleanup(lambda: self.station.stop())

    @property
    def http_port(self) -> int:
        return self.station.viewer.port

    def save(self, change: dict, ftp_change: dict | None = None, origin: str | None = "",
             content_type: str | None = "application/json") -> tuple[int, dict | bytes]:
        raw = {**self.raw, **change}
        if ftp_change is not None:
            raw["ftp"] = {**raw["ftp"], **ftp_change}
        port = self.http_port
        return post_from_viewer(port, "/api/admin/settings", origin, content_type, json.dumps(raw).encode())

    def login(self, port: int, user: str = USER, password: str = PASSWORD) -> ftplib.FTP:
        ftp = ftp_login(port, user, password)
        self.addCleanup(AppCase._quit, ftp)
        return ftp

    def saved(self) -> dict:
        return json.loads(self.config_path.read_text())


class AdminFtpSettingsTests(AdminCase):
    def test_camera_logs_in_with_the_new_settings_and_the_old_ones_fail(self):
        """The admin types new values on the page, the camera is re-entered with them, and nothing is restarted by hand."""
        old_port = self.raw["ftp"]["port"]
        new_port = free_port()
        status, body = self.save({}, {"user": "z5ii", "password": "n3w_Pass!", "port": new_port})

        self.assertEqual(status, 200)
        self.assertEqual(body["settings"]["ftp"], {"user": "z5ii", "password": "n3w_Pass!", "port": new_port,
                                                   "passive_ports": self.raw["ftp"]["passive_ports"]})
        camera = self.login(new_port, "z5ii", "n3w_Pass!")
        camera.storbinary("STOR DSC_0001.JPG", io.BytesIO(make_jpeg(seed=1)))
        self.assertTrue(wait_until(lambda: self.library.has("DSC_0001.JPG")))
        self.assertTrue(refused(old_port), "the old FTP port must be released")
        for user, password in ((USER, PASSWORD), ("z5ii", PASSWORD), (USER, "n3w_Pass!")):
            with self.subTest(user=user, password=password):
                with self.assertRaises(ftplib.error_perm) as ctx:
                    self.login(new_port, user, password)
                self.assertTrue(str(ctx.exception).startswith("530"))

    def test_new_password_on_the_same_port_logs_the_camera_out(self):
        """A session kept open from before would hide a wrong password in the camera until its next reconnect."""
        port = self.raw["ftp"]["port"]
        session = self.login(port)

        self.assertEqual(self.save({}, {"password": "other-pw"})[0], 200)

        with self.assertRaises((EOFError, OSError, ftplib.Error)):
            session.voidcmd("NOOP")
        with self.assertRaises(ftplib.error_perm):
            self.login(port)
        self.login(port, USER, "other-pw").voidcmd("NOOP")

    def test_saving_unchanged_values_keeps_the_camera_connected(self):
        """Pressing Save by habit in the middle of a shoot must not cut an upload or log the camera out."""
        session = self.login(self.raw["ftp"]["port"])
        self.assertEqual(self.save({})[0], 200)
        session.voidcmd("NOOP")
        self.applied.assert_not_called()

    def test_preview_cap_is_checked_applied_and_saved_without_logging_the_camera_out(self):
        """The admin may shrink the previews' disk use mid-shoot, which must not cut the camera's upload."""
        session = self.login(self.raw["ftp"]["port"])
        with mock.patch.object(self.library, "set_cap", wraps=self.library.set_cap) as applied:
            status, body = self.save({"preview_cache_mb": 100})
        self.assertEqual((status, body["settings"]["preview_cache_mb"]), (200, 100))
        applied.assert_called_once_with(PREVIEW, 100 << 20)
        self.assertEqual(self.saved()["preview_cache_mb"], 100)
        session.voidcmd("NOOP")
        self.assertEqual(self.save({"preview_cache_mb": 1048576})[0], 200)
        for value in (99, 1048577, 0, -1, True, "1024", 1024.0, None):
            with self.subTest(value):
                self.assertEqual(self.save({"preview_cache_mb": value}), (400, {"errors": {"preview_cache_mb": "invalid"}}))
        self.assertEqual(self.saved()["preview_cache_mb"], 1048576)

    def test_passive_range_is_the_one_saved(self):
        """The firewall is opened for exactly this range, so a data port outside it would block every upload."""
        low = next(p for p in free_ports(20) if p + 2 <= 65535 and all(refused(q) for q in (p + 1, p + 2)))
        self.assertEqual(self.save({}, {"passive_ports": [low, low + 2]})[0], 200)

        camera = self.login(self.raw["ftp"]["port"])
        for _ in range(3):
            _, data_port = camera.makepasv()
            self.assertIn(data_port, range(low, low + 3))
        camera.storbinary("STOR DSC_0002.JPG", io.BytesIO(make_jpeg(seed=2)))
        self.assertTrue(wait_until(lambda: self.library.has("DSC_0002.JPG")))

    def test_invalid_values_are_refused_field_by_field_and_nothing_changes(self):
        """The page puts each error under its own field, and the camera keeps working on the old values meanwhile."""
        before = self.saved()
        status, body = self.save(
            {"http_port": "8080"},
            {"user": "has space", "password": "abc", "port": 70000, "passive_ports": [61000, 60000]},
        )

        self.assertEqual(status, 400)
        self.assertEqual(body, {"errors": {
            "http_port": "invalid", "ftp.user": "invalid", "ftp.password": "invalid",
            "ftp.port": "invalid", "ftp.passive_ports": "invalid",
        }})
        self.login(self.raw["ftp"]["port"]).voidcmd("NOOP")
        self.assertEqual(self.saved(), before)
        self.assertEqual(get_json(self.http_port, "/api/admin/settings")[1]["settings"], self.raw)
        self.applied.assert_not_called()

    def test_rules_shown_on_the_page_accept_what_cameras_need(self):
        """Eight digits are what a first run generates; the edges of each rule must hold."""
        accepted = [
            ({}, {"password": "12345678"}),
            ({}, {"password": "!#$%&'()*+,-./:;<=>?@[]^_`{|}~" + "ab"}),
            ({}, {"user": "a"}),
            ({}, {"user": "A" * 32, "password": "p" * 32}),
            ({}, {"passive_ports": [1024, 1024]}),
        ]
        for change, ftp_change in accepted:
            with self.subTest(ftp_change):
                self.assertEqual(self.save(change, ftp_change)[0], 200)
        refused_values = [
            {"user": ""}, {"user": "A" * 33}, {"user": "tên"}, {"password": "abc"}, {"password": "p" * 33},
            {"password": "has space"}, {"password": "mật-khẩu"}, {"port": 0}, {"port": True}, {"port": 21.0},
            {"passive_ports": [1023, 2000]}, {"passive_ports": [60000]}, {"passive_ports": "60000-60100"},
        ]
        for ftp_change in refused_values:
            with self.subTest(ftp_change):
                status, body = self.save({}, ftp_change)
                self.assertEqual(status, 400)
                self.assertEqual(list(body["errors"]), ["ftp." + next(iter(ftp_change))])

    def test_anonymous_user_is_refused_because_it_would_let_anyone_upload(self):
        """pyftpdlib skips the password check for "anonymous", so anyone on the Wi-Fi could write into the shoot."""
        for user in ("anonymous", "Anonymous"):
            with self.subTest(user):
                self.assertEqual(self.save({}, {"user": user}), (400, {"errors": {"ftp.user": "reserved"}}))
        with self.assertRaises(ftplib.error_perm):
            self.login(self.raw["ftp"]["port"], "anonymous", "any-password")
        self.login(self.raw["ftp"]["port"]).voidcmd("NOOP")
        self.assertNotIn("user", self.saved())

    def test_ports_that_clash_with_each_other_are_refused(self):
        """FTP, its data ports and the viewer cannot share a port, and only one of them would get it."""
        http_port = self.http_port
        low = self.raw["ftp"]["passive_ports"][0]
        cases = [
            ({}, {"port": http_port}, {"ftp.port": "conflict", "http_port": "conflict"}),
            ({}, {"passive_ports": [low, low + 10], "port": low + 5}, {"ftp.passive_ports": "conflict"}),
            ({"http_port": low}, {}, {"ftp.passive_ports": "conflict"}),
        ]
        for change, ftp_change, errors in cases:
            with self.subTest(change=change, ftp_change=ftp_change):
                self.assertEqual(self.save(change, ftp_change), (400, {"errors": errors}))

    def test_taken_ftp_port_keeps_the_old_server_and_says_so(self):
        """Another program on the chosen port must not leave the camera with no server at all."""
        with socket.socket() as blocker:
            blocker.bind(("127.0.0.1", 0))
            blocker.listen()
            taken = blocker.getsockname()[1]

            status, body = self.save({}, {"port": taken, "password": "other-pw"})

        self.assertEqual((status, body), (400, {"errors": {"ftp.port": "in_use"}}))
        self.login(self.raw["ftp"]["port"]).voidcmd("NOOP")
        self.assertEqual(self.saved()["password"], PASSWORD)

    def test_vanished_photo_folder_keeps_the_running_servers_and_says_so(self):
        """pyftpdlib needs the folder to start, so a restart would leave the camera with no server and the page blaming the input."""
        ftp_port = self.raw["ftp"]["port"]
        shutil.rmtree(self.root / "photos")
        new_http = free_port()
        for change in ({}, {"http_port": new_http}):
            with self.subTest(change):
                self.assertEqual(self.save(change, {"password": "other-pw"}), (400, {"errors": {"": "folder_missing"}}))
                self.login(ftp_port).voidcmd("NOOP")
        self.assertTrue(refused(new_http), "the new web port must not stay bound")

        (self.root / "photos").mkdir()
        self.assertEqual(self.save({"http_port": new_http}, {"password": "other-pw"})[0], 200)
        self.login(ftp_port, USER, "other-pw").voidcmd("NOOP")

    def test_ftp_that_cannot_be_brought_back_is_reported_and_a_resave_restarts_it(self):
        """Saving the same values again is how the admin retries, so it must not be skipped while the camera has no server."""
        ftp_port = self.raw["ftp"]["port"]
        sse = SSEClient(self.http_port)
        self.addCleanup(sse.close)
        self.assertEqual(next_camera(sse)["state"], "none")
        taken = OSError(errno.EADDRINUSE, "Address already in use")
        with mock.patch.object(self.station, "_new_ftp", side_effect=taken):
            status, body = self.save({}, {"password": "other-pw"})
        self.assertEqual((status, body["errors"].get("")), (400, "ftp_down"))
        self.assertTrue(refused(ftp_port))
        self.assertEqual(get_json(self.http_port, "/api/admin/status")[1]["camera"], {"state": "ftp_down", "last_sent": None})
        self.assertEqual(next_camera(sse)["state"], "ftp_down", "every open page shows that the camera cannot send")

        self.assertEqual(self.save({})[0], 200)
        self.assertEqual(next_camera(sse)["state"], "none")
        self.login(ftp_port).voidcmd("NOOP")
        self.assertEqual(get_json(self.http_port, "/api/admin/status")[1]["camera"]["state"], "connected")

    def test_ftp_that_binds_but_cannot_start_brings_the_old_server_back(self):
        ftp_port = self.raw["ftp"]["port"]
        real_start = FtpService.start
        for ftp_change in ({"password": "other-pw"}, {"port": free_port()}):
            with self.subTest(ftp_change):
                calls = []

                def fails_once(service):
                    calls.append(service)
                    if len(calls) == 1:
                        raise RuntimeError("can't start new thread")
                    real_start(service)

                with mock.patch.object(FtpService, "start", fails_once):
                    self.assertEqual(self.save({}, ftp_change)[0], 500)
                self.login(ftp_port).voidcmd("NOOP")
                if "port" in ftp_change:
                    self.assertTrue(refused(ftp_change["port"]), "the port the new server bound must be released")

    def test_ftp_that_cannot_start_at_all_is_reported_down_and_a_resave_restarts_it(self):
        ftp_port = self.raw["ftp"]["port"]
        with mock.patch.object(FtpService, "start", side_effect=RuntimeError("can't start new thread")):
            status, body = self.save({}, {"password": "other-pw"})
        self.assertEqual((status, body["errors"].get("")), (400, "ftp_down"))
        self.assertTrue(refused(ftp_port))
        self.assertEqual(get_json(self.http_port, "/api/admin/status")[1]["camera"], {"state": "ftp_down", "last_sent": None})

        self.assertEqual(self.save({}, {"password": "other-pw"})[0], 200)
        self.login(ftp_port, USER, "other-pw").voidcmd("NOOP")

    def test_viewer_that_binds_but_cannot_start_leaves_ftp_and_the_web_port_as_they_were(self):
        """Otherwise the camera needs a password the page does not show, and the new port stays taken by this program."""
        ftp_port, new_http = self.raw["ftp"]["port"], free_port()
        with mock.patch.object(ViewerServer, "start", side_effect=RuntimeError("can't start new thread")):
            self.assertEqual(self.save({"http_port": new_http}, {"password": "other-pw"})[0], 500)
        self.assertTrue(refused(new_http), "the new web port must be released")
        self.login(ftp_port).voidcmd("NOOP")
        self.assertEqual(get_json(self.http_port, "/api/admin/settings")[1]["settings"], self.raw)

    def test_retry_on_a_taken_port_while_ftp_is_down_brings_the_old_server_back(self):
        """The admin may try another port to recover; that port being taken must not keep the camera without a server."""
        ftp_port = self.raw["ftp"]["port"]
        with mock.patch.object(self.station, "_new_ftp", side_effect=OSError(errno.EADDRINUSE, "Address already in use")):
            self.assertEqual(self.save({}, {"password": "other-pw"})[1]["errors"][""], "ftp_down")
        with socket.socket() as blocker:
            blocker.bind(("127.0.0.1", 0))
            blocker.listen()
            self.assertEqual(self.save({}, {"port": blocker.getsockname()[1]}), (400, {"errors": {"ftp.port": "in_use"}}))
        self.login(ftp_port).voidcmd("NOOP")
        self.assertEqual(get_json(self.http_port, "/api/admin/status")[1]["camera"]["state"], "connected")

    def test_unexpected_failure_while_switching_keeps_the_old_servers(self):
        ftp_port, old_http, new_http = self.raw["ftp"]["port"], self.http_port, free_port()
        self.login(ftp_port)
        real, calls = self.station._new_ftp, []

        def fails_once(ftp):
            calls.append(ftp)
            if len(calls) == 1:
                raise RuntimeError("boom")
            return real(ftp)

        with mock.patch.object(self.station, "_new_ftp", side_effect=fails_once):
            status, _ = self.save({"http_port": new_http}, {"password": "other-pw"})
        self.assertEqual(status, 500)
        self.assertEqual(get_json(old_http, "/api/admin/status")[1]["camera"], {"state": "none", "last_sent": None}, "the restart cut the camera's session")
        self.login(ftp_port).voidcmd("NOOP")
        self.assertTrue(refused(new_http), "the new web port must not stay bound")
        self.assertEqual(get_json(old_http, "/api/admin/settings")[1]["settings"], self.raw)

    def test_saving_keeps_other_keys_and_writes_only_what_changed(self):
        """A --password given for one launch must not be saved by an unrelated edit, and the folder must survive."""
        new_port = free_port()
        self.assertEqual(self.save({}, {"port": new_port})[0], 200)
        self.assertEqual(self.saved(), {"password": PASSWORD, "last_dir": "/kept", "ftp_port": new_port})
        self.applied.assert_called_once_with(parse_settings({**self.raw, "ftp": {**self.raw["ftp"], "port": new_port}}, True))

    def test_hand_edit_made_while_running_survives_a_save(self):
        """The README says the config file may be edited by hand; a later save must not put the old contents back."""
        self.config_path.write_text(json.dumps({**self.saved(), "note": "typed by hand"}))
        self.assertEqual(self.save({}, {"password": "other-pw"})[0], 200)
        self.assertEqual(self.saved(), {"password": "other-pw", "last_dir": "/kept", "note": "typed by hand"})

    def test_settings_that_cannot_be_saved_still_run_and_the_page_says_so_until_a_resave_writes_them(self):
        """Otherwise the next launch quietly goes back to the old password and the camera stops getting in."""
        with mock.patch.object(ConfigFile, "update", side_effect=PermissionError(13, "read-only")):
            status, body = self.save({}, {"password": "other-pw"})
        self.assertEqual((status, body["settings"]["ftp"]["password"], body["saved"]), (200, "other-pw", False))
        self.login(self.raw["ftp"]["port"], USER, "other-pw").voidcmd("NOOP")
        self.assertFalse(get_json(self.http_port, "/api/admin/settings")[1]["saved"], "a reloaded page must still warn")

        status, body = self.save({}, {"password": "other-pw"})
        self.assertEqual((status, body["saved"]), (200, True))
        self.assertEqual(self.saved()["password"], "other-pw")
        self.applied.assert_called_once()  # the retry changed nothing, so the Terminal must not announce new settings

    def test_ports_cannot_move_onto_the_other_servers_port_in_one_save(self):
        """The new port is bound before the old server lets go, so the page must say why instead of blaming another program."""
        ftp_port, http_port = self.raw["ftp"]["port"], self.http_port
        self.assertEqual(self.save({"http_port": ftp_port}, {"port": http_port}),
                         (400, {"errors": {"http_port": "held", "ftp.port": "held"}}))
        self.assertEqual(self.save({"http_port": ftp_port}, {"port": free_port()}), (400, {"errors": {"http_port": "held"}}))
        self.login(ftp_port).voidcmd("NOOP")

    def test_second_save_while_one_is_being_applied_is_refused(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        self.applied.side_effect = lambda settings: (entered.set(), release.wait(10))
        first: list = []
        worker = threading.Thread(target=lambda: first.append(self.save({}, {"password": "first-pw"})[0]))
        worker.start()
        self.assertTrue(entered.wait(5))

        self.assertEqual(self.save({}, {"password": "second-pw"})[0], 409)
        release.set()
        worker.join(5)
        self.assertEqual(first, [200])
        self.assertEqual(self.saved()["password"], "first-pw")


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


class AdminHttpPortTests(AdminCase):
    def test_new_web_port_serves_and_the_old_one_is_released(self):
        """The admin page moves itself to the new port; viewers left on the old one must notice instead of hanging on."""
        old_port = self.http_port
        stream = socket.create_connection(("127.0.0.1", old_port), timeout=5)
        self.addCleanup(stream.close)
        stream.sendall(b"GET /events HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        opened = b""
        while b"retry: 2000" not in opened:
            chunk = stream.recv(4096)
            self.assertTrue(chunk, "the event stream must open")
            opened += chunk
        new_port = free_port()

        status, body = self.save({"http_port": new_port})

        self.assertEqual((status, body["settings"]["http_port"]), (200, new_port))
        self.assertEqual(get_json(new_port, "/api/admin/settings")[1]["settings"]["http_port"], new_port)
        self.assertEqual(self.http_get(new_port, "/")[0], 200)
        self.assertTrue(wait_until(lambda: refused(old_port)))
        try:
            while stream.recv(4096):
                pass
        except TimeoutError:
            self.fail("the open event stream on the old port must end")
        self.assertEqual(self.saved()["http_port"], new_port)
        self.login(self.raw["ftp"]["port"]).voidcmd("NOOP")

    def test_taken_web_port_keeps_the_old_viewer(self):
        with socket.socket() as blocker:
            blocker.bind(("127.0.0.1", 0))
            blocker.listen()
            taken = blocker.getsockname()[1]
            old_port = self.http_port

            self.assertEqual(self.save({"http_port": taken}), (400, {"errors": {"http_port": "in_use"}}))

        self.assertEqual(self.http_port, old_port)
        self.assertEqual(self.http_get(old_port, "/")[0], 200)
        self.assertNotIn("http_port", self.saved())

    def test_web_port_waits_for_a_valid_ftp_change_saved_with_it(self):
        """One Save is one change: a taken FTP port must not leave the viewer moved and the camera unchanged."""
        with socket.socket() as blocker:
            blocker.bind(("127.0.0.1", 0))
            blocker.listen()
            new_http = free_port()
            status, _ = self.save({"http_port": new_http}, {"port": blocker.getsockname()[1]})
        self.assertEqual(status, 400)
        self.assertTrue(refused(new_http), "the new web port must be released again")
        self.assertEqual(self.http_get(self.http_port, "/")[0], 200)

    def test_terminal_that_cannot_print_still_moves_the_page_and_releases_the_old_port(self):
        """Printing the new values is a courtesy; a closed Terminal must not leave the page unanswered and the old port open."""
        self.applied.side_effect = BrokenPipeError(32, "Broken pipe")
        old_port, new_port = self.http_port, free_port()

        self.assertEqual(self.save({"http_port": new_port})[0], 200)
        self.assertTrue(wait_until(lambda: refused(old_port)))
        self.assertEqual(get_json(new_port, "/api/admin/settings")[0], 200)

    def test_folder_dialog_still_open_from_the_old_port_blocks_a_second_one(self):
        """Two stacked dialogs on the PC would race to decide the folder, whichever port the page is on now."""
        opened, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def slow_dialog(initial):
            opened.set()
            release.wait(10)
            return None

        def choose_on_the_old_port():
            try:
                post_from_viewer(old_port, "/api/folder/choose")
            except OSError:
                pass  # the port change closes this connection while the dialog stays open

        old_port, new_port = self.http_port, free_port()
        with mock.patch("app.system.folder_dialog.choose_folder", side_effect=slow_dialog) as chooser:
            worker = threading.Thread(target=choose_on_the_old_port)
            worker.start()
            self.assertTrue(opened.wait(5))
            self.assertEqual(self.save({"http_port": new_port})[0], 200)

            self.assertEqual(post_from_viewer(new_port, "/api/folder/choose")[0], 409)
            release.set()
            worker.join(5)
        self.assertEqual(chooser.call_count, 1)

    @staticmethod
    def http_get(port: int, path: str) -> tuple[int, bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        try:
            conn.request("GET", path)
            r = conn.getresponse()
            return r.status, r.read()
        finally:
            conn.close()


class AdminWildcardHostTests(AdminCase):
    """A real launch listens on every address, and SO_REUSEADDR lets that bind succeed beside a loopback-only listener."""

    host = "0.0.0.0"

    def test_web_port_another_program_holds_on_loopback_keeps_the_old_viewer(self):
        """The page would move to http://localhost:<port>, reach the other program, and lose the admin page for good."""
        old_port = self.http_port
        for family, address in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")):
            with self.subTest(address), socket.socket(family) as blocker:
                try:
                    blocker.bind((address, 0))
                except OSError:
                    self.skipTest(f"{address} cannot be bound here")
                blocker.listen()

                self.assertEqual(self.save({"http_port": blocker.getsockname()[1]}), (400, {"errors": {"http_port": "in_use"}}))
                self.assertEqual(self.http_port, old_port)
                self.assertEqual(get_json(old_port, "/")[0], 200)
        self.assertNotIn("http_port", self.saved())

    def test_launch_on_a_web_port_another_program_holds_on_loopback_stops_instead(self):
        """--open would show the other program at http://localhost:<port> as if it were this viewer."""
        ftp_port = free_port()
        with socket.socket() as blocker:
            blocker.bind(("127.0.0.1", 0))
            blocker.listen()
            raw = {**self.raw, "http_port": blocker.getsockname()[1], "ftp": {**self.raw["ftp"], "port": ftp_port}}
            station = Station(self.library, parse_settings(raw, True), ConfigFile(self.config_path), lambda: [], host=self.host)
            with self.assertRaises(OSError):
                station.start()
        self.assertTrue(refused(ftp_port), "the FTP port must not stay bound")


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


class AdminNoFtpTests(AdminCase):
    """With --no-ftp an external server receives the photos, so only the viewer's port is this program's to change."""

    ftp_enabled = False

    def test_settings_have_no_ftp_part_and_refuse_one(self):
        self.assertEqual(get_json(self.http_port, "/api/admin/settings")[1]["settings"], {"http_port": self.raw["http_port"], "preview_cache_mb": 1024, "ftp": None})
        ftp = {"user": USER, "password": PASSWORD, "port": free_port(), "passive_ports": [60000, 60100]}
        self.assertEqual(self.save({"ftp": ftp}), (400, {"errors": {"ftp": "invalid"}}))

    def test_camera_status_says_ftp_is_off(self):
        self.assertEqual(get_json(self.http_port, "/api/admin/status")[1]["camera"], {"state": "ftp_off", "last_sent": None})
        sse = SSEClient(self.http_port)
        self.addCleanup(sse.close)
        self.assertEqual(next_camera(sse), {"state": "ftp_off", "last_sent": None})

    def test_preview_cap_can_change_without_ftp(self):
        """An external FTP server fills the folder just the same, so its previews need the same cap."""
        status, body = self.save({"preview_cache_mb": 500})
        self.assertEqual((status, body["settings"]["preview_cache_mb"]), (200, 500))
        self.assertEqual(self.saved()["preview_cache_mb"], 500)

    def test_web_port_can_still_change(self):
        new_port = free_port()
        self.assertEqual(self.save({"http_port": new_port})[0], 200)
        self.assertEqual(get_json(new_port, "/api/admin/settings")[0], 200)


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
        new = {"http_port": new_http, "preview_cache_mb": 2048,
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
