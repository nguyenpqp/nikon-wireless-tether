from __future__ import annotations

import http.client
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.library.photo_library import PhotoLibrary  # noqa: E402
from app.server.events import ShareChanged  # noqa: E402
from app.server.servers import AlbumServer, ViewerServer  # noqa: E402
from app.share.albums import Albums  # noqa: E402
from app.share.sharing import Share  # noqa: E402
from app.share.tailscale import Tailscale  # noqa: E402
from app.system.config import ConfigFile  # noqa: E402
from tests.support import SSEClient, free_port, make_jpeg, post_from_viewer, temp_cache  # noqa: E402

FAKE_TAILSCALE = Path(__file__).parents[1] / "fake_tailscale.py"
HOST = "pc.tail1234.ts.net"
READY = {
    "BackendState": "Running",
    "Self": {
        "DNSName": HOST + ".",
        "CapMap": {"https": None, "funnel": None, "https://tailscale.com/cap/funnel-ports?ports=443,8443,10000": None},
    },
}


def setUpModule():
    for target in ("app.system.folder_dialog.choose_folder", "app.system.folder_dialog.open_folder", "app.system.trash.move"):
        patcher = mock.patch(target, side_effect=AssertionError(f"a test reached the real {target}"))
        patcher.start()
        unittest.addModuleCleanup(patcher.stop)


def write_photos(folder: Path, names: list[str], seed: int) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    old = time.time() - 120
    for i, name in enumerate(names):
        (folder / name).write_bytes(make_jpeg(seed=seed + i, size=(400, 300)))
        os.utime(folder / name, (old + i, old + i))


def request(port: int, path: str, method: str = "GET", headers: dict | None = None, body: bytes | None = None,
            host: str = "127.0.0.1") -> tuple[int, http.client.HTTPResponse, bytes]:
    conn = http.client.HTTPConnection(host, port, timeout=10)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        r = conn.getresponse()
        return r.status, r, b"" if method == "HEAD" else r.read()
    finally:
        conn.close()


class Stream(SSEClient):
    def next(self, timeout: float = 5) -> tuple[str, dict]:
        name, data, _ = self.events.get(timeout=timeout)
        return name, data


class AlbumCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.camera_dir = self.root / "camera"
        self.a_dir = self.root / "album-a"
        self.b_dir = self.root / "album-b"
        write_photos(self.camera_dir, ["CAM_0001.JPG"], seed=1)
        write_photos(self.a_dir, ["A_0001.JPG", "A_0002.JPG"], seed=10)
        write_photos(self.b_dir, ["B_0001.JPG"], seed=20)
        self.camera = PhotoLibrary(self.camera_dir, temp_cache(self))
        self.camera.scan()
        self.config = ConfigFile(self.root / "config.json")
        self.albums = Albums(self.config, self.camera, watch_seconds=0.1)
        self.albums.start()
        self.addCleanup(self.albums.stop)
        self.a = self.albums.add(self.a_dir)
        self.b = self.albums.add(self.b_dir)
        self.server = AlbumServer(self.albums, self.album_host, 0)
        self.server.start()
        self.addCleanup(self.server.stop)

    album_host = "127.0.0.1"

    def get(self, path: str, **kw) -> tuple[int, http.client.HTTPResponse, bytes]:
        return request(self.server.port, path, **kw)

    def get_json(self, path: str) -> dict:
        status, _, body = self.get(path)
        self.assertEqual(status, 200, path)
        return json.loads(body)

    def stream(self, path: str) -> Stream:
        stream = Stream(self.server.port, path)
        self.addCleanup(stream.close)
        self.assertEqual(stream.status, 200)
        return stream

    def link(self, album, rest: str = "") -> str:
        return f"/a/{album.secret}/{rest}"


class ShareCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.camera_dir = self.root / "camera"
        self.a_dir = self.root / "album-a"
        write_photos(self.camera_dir, ["CAM_0001.JPG"], seed=1)
        write_photos(self.a_dir, ["A_0001.JPG"], seed=10)
        self.camera = PhotoLibrary(self.camera_dir, temp_cache(self))
        self.camera.scan()
        self.config_path = self.root / "config.json"
        self.tailscale_state = self.root / "tailscale.json"
        self.set_node(READY)
        self.installed = True
        self.port = free_port()
        self.share = self.make_share()
        self.lan = ViewerServer(self.camera, "127.0.0.1", 0, on_folder_changed=lambda directory: None, share=self.share)
        self.lan.start()
        self.addCleanup(self.lan.stop)

    def make_share(self) -> Share:
        config = ConfigFile(self.config_path)
        albums = Albums(config, self.camera, on_change=lambda: self.camera.notify(ShareChanged()), watch_seconds=0.1)
        tailscale = Tailscale(find=lambda: [sys.executable, str(FAKE_TAILSCALE), str(self.tailscale_state)] if self.installed else None)
        share = Share(config, albums, self.port, lambda: ["192.0.2.10"], tailscale, host="127.0.0.1")
        share.start()
        self.addCleanup(share.stop)
        return share

    def set_node(self, status: dict, serve: dict | None = None) -> None:
        self.tailscale_state.write_text(json.dumps({"status": status, "serve": serve or {}}))

    def tailscale_calls(self) -> list[list[str]]:
        return json.loads(self.tailscale_state.read_text()).get("calls", [])

    def serve(self) -> dict:
        return json.loads(self.tailscale_state.read_text())["serve"]

    def proxy(self) -> str | None:
        return self.serve().get("Web", {}).get(f"{HOST}:443", {}).get("Handlers", {}).get("/", {}).get("Proxy")

    def act(self, action: str, body: dict | None = None) -> tuple[int, dict]:
        return post_from_viewer(self.lan.port, f"/api/admin/share/{action}", body=json.dumps(body or {}).encode())

    def saved(self) -> dict:
        return json.loads(self.config_path.read_text())

    def state(self) -> dict:
        status, _, body = request(self.lan.port, "/api/admin/share")
        self.assertEqual(status, 200)
        return json.loads(body)

    def add_album(self, folder: Path) -> dict:
        with mock.patch("app.system.folder_dialog.choose_folder", return_value=folder) as chooser:
            status, state = self.act("albums/add")
        self.assertEqual(status, 200, state)
        chooser.assert_called_once_with(self.camera_dir)
        return next(a for a in state["albums"] if a["path"] == str(folder))

    def album_get(self, path: str) -> int:
        return request(self.port, path)[0]
