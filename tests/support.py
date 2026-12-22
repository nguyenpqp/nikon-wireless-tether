from __future__ import annotations

import contextlib
import ftplib
import http.client
import io
import json
import logging
import os
import queue
import random
import socket
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from PIL import Image
from PIL.TiffImagePlugin import IFDRational

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.camera.ftp import FtpService  # noqa: E402
from app.library.cache import RenditionCache  # noqa: E402
from app.library.photo_library import PhotoLibrary  # noqa: E402
from app.library.prerender import Prerenderer  # noqa: E402
from app.server.servers import ViewerServer  # noqa: E402

logging.basicConfig(level=logging.ERROR)

USER, PASSWORD = "nikon", "secret-pw"


def make_read_only(test: unittest.TestCase, folder: Path) -> None:
    """Stands in for a home folder the program cannot write to; the cleanup lets the temporary folder be deleted."""
    if os.name == "nt" or os.geteuid() == 0:
        test.skipTest("only POSIX permissions make a folder read-only, and root writes past them")
    os.chmod(folder, 0o555)
    test.addCleanup(os.chmod, folder, 0o755)


def make_unreadable(test: unittest.TestCase, folder: Path) -> None:
    if os.name == "nt" or os.geteuid() == 0:
        test.skipTest("only POSIX permissions make a folder unreadable, and root reads past them")
    os.chmod(folder, 0)
    test.addCleanup(os.chmod, folder, 0o755)


def setUpModule():
    # tether.main would otherwise render into the repo's own cache/ folder.
    import tether

    cache = tempfile.TemporaryDirectory()
    unittest.addModuleCleanup(cache.cleanup)
    # Set by hand, since some tests end every patch with mock.patch.stopall.
    unittest.addModuleCleanup(setattr, tether, "CACHE_DIR", tether.CACHE_DIR)
    tether.CACHE_DIR = Path(cache.name)


def temp_cache(test: unittest.TestCase) -> RenditionCache:
    """A cache folder of the test's own, removed with it."""
    tmp = tempfile.TemporaryDirectory()
    test.addCleanup(tmp.cleanup)
    return RenditionCache(Path(tmp.name))


def make_jpeg(seed: int = 0, size=(1200, 800), orientation: int | None = None, taken: datetime | None = None) -> bytes:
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
    if taken is not None:
        ifd[0x9003] = taken.strftime("%Y:%m:%d %H:%M:%S")
        ifd[0x9291] = f"{taken.microsecond // 10000:02d}"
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
        self.photos_dir.mkdir()
        self.library = PhotoLibrary(self.photos_dir, temp_cache(self))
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

    def rendition_path(self, kind, name: str, folder: Path | None = None) -> Path:
        return self.library.cache.target(kind, (folder or self.photos_dir) / name)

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
    def released_connections(self, server: ViewerServer | None = None):
        server = server or self.web
        released: list[socket.socket] = []
        shutdown_request = server.shutdown_request

        def release(request):
            shutdown_request(request)
            released.append(request)

        with mock.patch.object(server, "shutdown_request", release):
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
