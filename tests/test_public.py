from __future__ import annotations

import ftplib
import http.client
import io
import json
import logging
import os
import queue
import shutil
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.server import access, handler, servers  # noqa: E402
from app.server.events import EndStream  # noqa: E402
from app.system.config import ConfigFile  # noqa: E402
from app.camera.ftp import FtpService  # noqa: E402
from app.library.model import PREVIEW  # noqa: E402
from app.library.photo_library import PhotoLibrary  # noqa: E402
from app.system.netaddr import local_ipv4_addresses  # noqa: E402
from app.camera.settings import parse_settings  # noqa: E402
from app.share.albums import Albums  # noqa: E402
from app.share.sharing import Share  # noqa: E402
from app.share.tailscale import Tailscale  # noqa: E402
from app.camera.station import Station  # noqa: E402
from app.server.events import CameraChanged, ShareChanged  # noqa: E402
from app.server.servers import AlbumServer, RateLimit, ViewerServer  # noqa: E402
from test_e2e import SSEClient, free_port, make_jpeg, post_from_viewer, wait_until  # noqa: E402

FAKE_TAILSCALE = Path(__file__).with_name("fake_tailscale.py")
USER, PASSWORD = "nikon", "secret-pw"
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
        self.camera = PhotoLibrary(self.camera_dir)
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


def paths_of(route: handler.Route) -> str:
    return route.path + ("DSC_0001.JPG" if route.path.endswith("/") and route.path != "/" else "")


class NeverAdminTests(AlbumCase):
    def setUp(self):
        super().setUp()
        # Give the listener a station and a share, so only the role, not a missing object, can refuse their routes.
        self.server.station = mock.Mock()
        self.server.station.camera_status.return_value = {"state": "connected", "ip": "192.0.2.7", "last_sent": None}
        self.server.share = mock.Mock()
        self.server.share.act.return_value = (200, {})
        self.mutators = [
            mock.patch.object(PhotoLibrary, "delete", side_effect=AssertionError("delete")),
            mock.patch.object(PhotoLibrary, "switch", side_effect=AssertionError("switch")),
        ]
        for patcher in self.mutators:
            patcher.start()
            self.addCleanup(patcher.stop)

    def admin_like_headers(self, port: int) -> dict:
        return {"Host": "localhost", "Origin": f"http://localhost:{port}", "Content-Type": "application/json"}

    def test_every_lan_route_and_method_from_loopback_with_localhost_headers(self):
        visitor_ok = {r.path for r in handler._GET_ROUTES if access.Role.VISITOR in r.roles}
        forbidden_text = [str(self.camera_dir).encode(), self.b.secret.encode(), b'"local": true', b"192.0.2.7", PASSWORD.encode()]
        for origin_port in (self.server.port, 8080):
            headers = self.admin_like_headers(origin_port)
            for route in (*handler._GET_ROUTES, *handler._POST_ROUTES):
                for prefix in ("", f"/a/{self.a.secret}"):
                    for method in ("GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"):
                        path = prefix + paths_of(route)
                        if path.endswith("/events") and method == "GET":
                            continue
                        with self.subTest(path=path, method=method, origin=origin_port):
                            status, _, body = self.get(path, method=method, headers=headers, body=b"{}")
                            if not prefix:
                                self.assertIn(status, (403, 501), "outside an album link nothing is served")
                            elif method == "GET" and route.path in visitor_ok and route in handler._GET_ROUTES:
                                self.assertIn(status, (200, 404))
                            else:
                                self.assertIn(status, (404, 501))
                            for text in forbidden_text:
                                self.assertNotIn(text, body)
        self.server.share.act.assert_not_called()
        self.server.share.state.assert_not_called()
        self.server.station.apply.assert_not_called()
        self.server.station.admin_settings.assert_not_called()

    def test_the_folder_payload_is_the_visitor_one(self):
        self.assertEqual(
            self.get_json(self.link(self.a, "api/folder")),
            {"name": "album-a", "path": None, "can_change": False, "local": False, "album": True},
        )

    def test_role_ignores_the_peer_address(self):
        with mock.patch("app.server.servers.is_loopback", return_value=False):
            self.assertEqual(self.get_json(self.link(self.a, "api/folder"))["local"], False)
            status, _, _ = self.get(self.link(self.a, "api/admin/settings"), headers=self.admin_like_headers(self.server.port))
            self.assertEqual(status, 404)

    def test_visitors_get_no_camera_event(self):
        album = self.albums.add(self.camera_dir)
        stream = self.stream(self.link(album, "events"))
        self.camera.notify(CameraChanged())
        self.camera.notify(ShareChanged())
        write_photos(self.camera_dir, ["CAM_0002.JPG"], seed=3)
        self.camera.add(self.camera_dir / "CAM_0002.JPG")
        self.assertEqual(stream.next()[0], "photo-added")
        self.server.station.camera_status.assert_not_called()

    def test_responses_carry_no_referrer(self):
        _, response, _ = self.get(self.link(self.a))
        self.assertEqual(response.getheader("Referrer-Policy"), "no-referrer")

    def test_the_secret_stays_out_of_the_log(self):
        with self.assertLogs("app.server.handler", logging.DEBUG) as logs:
            self.get(self.link(self.a, "api/photos"))
        self.assertTrue(logs.output)
        self.assertNotIn(self.a.secret, "\n".join(logs.output))


class AlbumBoundaryTests(AlbumCase):
    def test_album_page_and_its_photos(self):
        status, response, body = self.get(self.link(self.a))
        self.assertEqual((status, response.getheader("Content-Type")), (200, "text/html; charset=utf-8"))
        self.assertIn(b"NIKON TETHER", body)
        names = [p["name"] for p in self.get_json(self.link(self.a, "api/photos"))["photos"]]
        self.assertEqual(names, ["A_0001.JPG", "A_0002.JPG"])
        for kind in ("photos", "thumbs", "previews"):
            status, response, _ = self.get(self.link(self.a, f"{kind}/A_0001.JPG"))
            self.assertEqual((status, response.getheader("Content-Type")), (200, "image/jpeg"), kind)
        self.assertEqual(self.get_json(self.link(self.a, "api/photos/A_0001.JPG"))["name"], "A_0001.JPG")

    def test_link_without_slash_moves_to_the_album_page(self):
        status, response, _ = self.get(f"/a/{self.a.secret}")
        self.assertEqual((status, response.getheader("Location")), (308, f"/a/{self.a.secret}/"))

    def test_no_path_leaves_the_album(self):
        a, b = self.a.secret, self.b.secret
        attempts = [
            f"/a/{a}/photos/B_0001.JPG",
            f"/a/{a}/photos/CAM_0001.JPG",
            f"/a/{a}/photos/..%2Falbum-b%2FB_0001.JPG",
            f"/a/{a}/photos/%2E%2E%2Falbum-b%2FB_0001.JPG",
            f"/a/{a}/photos/..%252Falbum-b%252FB_0001.JPG",
            f"/a/{a}/thumbs/../../album-b/B_0001.JPG",
            f"/a/{a}/photos/{self.b_dir}/B_0001.JPG",
            f"/a/{a}/photos/%2F{str(self.b_dir).lstrip('/')}%2FB_0001.JPG",
            f"/a/{a}/api/photos/..%2Falbum-b%2FB_0001.JPG",
            f"/a/{a}/../{b}/photos/B_0001.JPG",
            f"/a/{a}%2F..%2F{b}/photos/B_0001.JPG",
            f"/a/{a}/a/{b}/photos/B_0001.JPG",
        ]
        for path in attempts:
            with self.subTest(path):
                status, _, body = self.get(path)
                self.assertIn(status, (403, 404))
                self.assertFalse(body.startswith(b"\xff\xd8"), "no JPEG bytes")

    def test_wrong_secrets_get_the_plain_gone_page(self):
        a = self.a.secret
        for path in ("/", "/api/photos", "/events", f"/a/{a[:-1]}/", f"/a/{a}x/", f"/a/{a.swapcase()}/", "/a/" + "A" * 24 + "/", "/a//"):
            with self.subTest(path):
                status, response, body = self.get(path)
                self.assertEqual(status, 403)
                self.assertEqual(response.getheader("Content-Type"), "text/html; charset=utf-8")
                self.assertIn("xin người gửi một link mới".encode(), body)

    def test_a_symlink_to_a_photo_outside_the_album_is_not_served(self):
        """A folder someone else also writes to may hold a link to a file anywhere on the PC."""
        (self.a_dir / "LINK.JPG").symlink_to(self.camera_dir / "CAM_0001.JPG")
        (self.a_dir / "SECRET.JPG").symlink_to(self.b_dir / "B_0001.JPG")
        library = self.albums.library(self.a)
        library.scan()
        self.assertTrue(library.has("LINK.JPG"))
        for rest in ("photos/LINK.JPG", "thumbs/LINK.JPG", "previews/LINK.JPG", "api/photos/LINK.JPG", "photos/SECRET.JPG"):
            with self.subTest(rest):
                self.assertEqual(self.get(self.link(self.a, rest))[0], 404)
        self.assertFalse((self.a_dir / ".thumbs" / "LINK.JPG").exists(), "nothing outside was rendered into the album")

    def test_a_symlinked_rendition_folder_is_neither_served_nor_written_through(self):
        """Rendering into a .thumbs that links elsewhere would overwrite an older photo of the same name there."""
        outside = self.root / "outside"
        write_photos(outside, ["A_0001.JPG", "A_0002.JPG"], seed=99)
        (self.a_dir / ".thumbs").symlink_to(outside, target_is_directory=True)
        os.utime(outside / "A_0001.JPG")
        os.utime(outside / "A_0002.JPG", (0, 0))
        before = (outside / "A_0002.JPG").read_bytes()
        self.assertEqual(self.get(self.link(self.a, "thumbs/A_0001.JPG"))[0], 404)
        self.assertEqual(self.get(self.link(self.a, "thumbs/A_0002.JPG"))[0], 404)
        self.assertEqual((outside / "A_0002.JPG").read_bytes(), before, "the photo outside the album is untouched")
        self.assertEqual(self.get(self.link(self.a, "photos/A_0001.JPG"))[0], 200)

    def test_a_symlink_inside_the_album_still_works(self):
        (self.a_dir / "COPY.JPG").symlink_to(self.a_dir / "A_0001.JPG")
        library = self.albums.library(self.a)
        library.scan()
        self.assertEqual(self.get(self.link(self.a, "photos/COPY.JPG"))[0], 200)

    def test_changed_and_removed_links_stop_at_once(self):
        old = self.link(self.a, "api/photos")
        stream = self.stream(self.link(self.a, "events"))
        self.albums.change_link(self.a.id)
        self.assertTrue(stream.closed.wait(5), "the open event stream ends")
        self.assertEqual(self.get(old)[0], 403)
        renewed = next(a for a in self.albums.list() if a.id == self.a.id)
        self.assertEqual(self.get(self.link(renewed, "api/photos"))[0], 200)
        b_stream = self.stream(self.link(self.b, "events"))
        self.albums.remove(self.b.id)
        self.assertTrue(b_stream.closed.wait(5))
        self.assertEqual(self.get(self.link(self.b))[0], 403)
        self.assertEqual(self.get(self.link(renewed))[0], 200, "other albums keep working")

    def test_a_missing_folder_closes_the_album_without_creating_it(self):
        gone = self.root / "unplugged"
        write_photos(gone, ["U.JPG"], seed=5)
        album = self.albums.add(gone)
        shutil.rmtree(gone)
        status, _, body = self.get(self.link(album))
        self.assertEqual(status, 503, "a drive may come back, so the link is not shown as gone")
        self.assertNotEqual(body, servers.GONE_PAGE)
        self.assertFalse(gone.exists())

    def test_an_unreadable_folder_is_unavailable_and_the_other_albums_still_work(self):
        """macOS refuses Desktop and Documents to a program not given access, though the folder is there."""
        scan = PhotoLibrary.scan

        def refused(library):
            if library.directory == self.b_dir:
                raise PermissionError("Operation not permitted")
            return scan(library)

        with mock.patch.object(PhotoLibrary, "scan", refused), self.assertLogs("app.share.albums", "WARNING") as logs:
            for _ in range(3):
                self.assertEqual(self.get(self.link(self.b))[0], 503)
            self.assertEqual(self.get(self.link(self.a, "api/folder"))[0], 200)
        self.assertEqual(len(logs.records), 1, "each visit retries, but the log says so once")

    def test_a_symlinked_partial_rendition_is_not_written_through(self):
        """A render writes <name>.tmp first, and a link in its place would carry the thumbnail onto a file elsewhere."""
        outside = self.root / "important.jpg"
        outside.write_bytes(b"keep me")
        (self.a_dir / ".thumbs").mkdir()
        (self.a_dir / ".thumbs" / "A_0001.JPG.tmp").symlink_to(outside)
        self.assertEqual(self.get(self.link(self.a, "thumbs/A_0001.JPG"))[0], 200)
        self.assertEqual(outside.read_bytes(), b"keep me")


class AlbumOnTheLanTests(AlbumCase):
    album_host = "0.0.0.0"

    def test_from_a_lan_address(self):
        addresses = local_ipv4_addresses()
        if not addresses:
            self.skipTest("this machine has no LAN address")
        status, _, body = request(self.server.port, self.link(self.a, "api/folder"), host=addresses[0],
                                  headers={"Host": "localhost", "Origin": f"http://localhost:{self.server.port}"})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["album"], True)
        self.assertEqual(request(self.server.port, "/api/admin/settings", host=addresses[0])[0], 403)

    def test_from_loopback(self):
        self.assertEqual(self.get_json(self.link(self.a, "api/folder"))["local"], False)


class RateLimitTests(AlbumCase):
    def test_bucket_refills(self):
        now = [0.0]
        limit = RateLimit(per_second=2, burst=3, clock=lambda: now[0])
        self.assertEqual([limit.allow("x") for _ in range(4)], [True, True, True, False])
        self.assertTrue(limit.allow("y"), "each client has its own bucket")
        now[0] = 1.0
        self.assertEqual([limit.allow("x") for _ in range(3)], [True, True, False])

    def test_a_full_table_forgets_idle_clients(self):
        now = [0.0]
        limit = RateLimit(per_second=1, burst=2, clients=2, clock=lambda: now[0])
        limit.allow("a")
        limit.allow("b")
        now[0] = 10.0
        self.assertTrue(limit.allow("c"))
        self.assertLessEqual(len(limit._buckets), 2)

    def test_funnel_visitors_are_told_apart_by_their_forwarded_address(self):
        self.server.rate = RateLimit(per_second=0.001, burst=2)
        path = self.link(self.a, "api/folder")
        statuses = [self.get(path, headers={"X-Forwarded-For": "198.51.100.1"})[0] for _ in range(3)]
        self.assertEqual(statuses, [200, 200, 429])
        self.assertEqual(self.get(path, headers={"X-Forwarded-For": "198.51.100.2"})[0], 200)

    def test_a_lan_visitor_cannot_dodge_the_limit_with_a_forwarded_header(self):
        self.server.rate = RateLimit(per_second=0.001, burst=2)
        path = self.link(self.a, "api/folder")
        with mock.patch("app.server.servers.is_loopback", return_value=False):
            statuses = [self.get(path, headers={"X-Forwarded-For": f"203.0.113.{i}"})[0] for i in range(3)]
        self.assertEqual(statuses, [200, 200, 429])

    def test_a_post_that_never_sends_its_body_is_answered_at_once(self):
        """Visitors never post, so a promised body that never comes must not hold a server thread."""
        for path in (self.link(self.a, "api/photos/delete"), "/api/admin/settings"):
            with self.subTest(path), socket.create_connection(("127.0.0.1", self.server.port), timeout=2) as conn:
                conn.sendall(f"POST {path} HTTP/1.1\r\nHost: localhost\r\nContent-Length: 65536\r\n\r\n".encode())
                self.assertRegex(conn.recv(100), rb"^HTTP/1\.[01] (404|403) ")

    def test_a_fast_scroll_through_a_big_album_fits_the_limit(self):
        """A visitor flicking through 3000 photos asks for every thumbnail in about 15 s, and a tile refused once stays broken."""
        now = [0.0]
        limit = RateLimit(servers.RATE_PER_SECOND, servers.RATE_BURST, clock=lambda: now[0])
        allowed = 0
        for i in range(3000):
            now[0] = i * 15 / 3000
            allowed += limit.allow("family")
        self.assertEqual(allowed, 3000)

    def test_one_visitor_cannot_hold_every_server_thread(self):
        """Each open event stream holds a thread, so a leaked link must not open them without end."""
        path = self.link(self.a, "events")
        held = [self.stream(path) for _ in range(servers.STREAMS_PER_CLIENT)]
        extra = Stream(self.server.port, path)
        self.addCleanup(extra.close)
        self.assertEqual(extra.status, 429)
        self.assertEqual(self.get(self.link(self.a, "api/folder"))[0], 200, "the rest of the album still answers")
        self.albums.change_link(self.a.id)
        self.assertTrue(all(stream.closed.wait(5) for stream in held))
        renewed = next(a for a in self.albums.list() if a.id == self.a.id)
        self.assertEqual(self.stream(self.link(renewed, "events")).status, 200, "ended streams give their places back")


class AlbumBoundsTests(AlbumCase):
    """The album listener faces the internet, so it holds the LAN viewer's ceilings, apart from the LAN viewer's own."""

    def open_stream(self, album, client: str) -> Stream:
        stream = Stream(self.server.port, self.link(album, "events"), headers={"X-Forwarded-For": client})
        self.addCleanup(stream.close)
        return stream

    def assert_hears_a_new_photo(self, stream: Stream) -> None:
        self.assertEqual(stream.next()[0], "photo-added")

    def test_streams_over_the_cap_end_the_oldest_on_its_own_album(self):
        """Each album's pages listen to that album's library, so the oldest stream is ended on the library it listens to."""
        with mock.patch("app.server.servers.MAX_STREAMS", 2):
            oldest = self.open_stream(self.a, "198.51.100.1")
            kept = self.open_stream(self.b, "198.51.100.2")
            newest = self.open_stream(self.b, "198.51.100.3")
        self.assertEqual(newest.status, 200)
        self.assertTrue(oldest.closed.wait(5))
        write_photos(self.b_dir, ["B_0002.JPG"], seed=21)
        for stream in (kept, newest):
            self.assert_hears_a_new_photo(stream)

    def test_a_visitor_turned_away_from_a_stream_ends_nobody_elses(self):
        with mock.patch("app.server.servers.MAX_STREAMS", 2), mock.patch.object(AlbumServer, "streams_per_client", 1):
            mine = self.open_stream(self.a, "198.51.100.1")
            theirs = self.open_stream(self.b, "198.51.100.2")
            self.assertEqual(self.open_stream(self.a, "198.51.100.1").status, 429)
        write_photos(self.a_dir, ["A_0003.JPG"], seed=13)
        write_photos(self.b_dir, ["B_0002.JPG"], seed=21)
        self.assert_hears_a_new_photo(mine)
        self.assert_hears_a_new_photo(theirs)

    def test_album_visitors_cannot_take_the_lan_viewers_streams_or_connections(self):
        """A leaked link may fill the album listener; the family at home and the admin page must still get in."""
        with mock.patch("app.server.servers.MAX_CONNECTIONS", 2):
            album_server = AlbumServer(self.albums, "127.0.0.1", 0)
            lan = ViewerServer(self.camera, "127.0.0.1", 0)
        for server in (album_server, lan):
            server.start()
            self.addCleanup(server.stop)
        with mock.patch("app.server.servers.MAX_STREAMS", 1):
            lan_stream = SSEClient(lan.port)
            self.addCleanup(lan_stream.close)
            self.stream(self.link(self.a, "events"))
        path = self.camera_dir / "CAM_0002.JPG"
        path.write_bytes(make_jpeg(seed=2, size=(400, 300)))
        self.camera.add(path)
        self.assertEqual(lan_stream.events.get(timeout=5)[0], "photo-added")

        idle = [socket.create_connection(("127.0.0.1", album_server.port), timeout=5) for _ in range(2)]
        for sock in idle:
            self.addCleanup(sock.close)
        time.sleep(0.2)
        status, response, _ = request(album_server.port, self.link(self.a, "api/folder"))
        self.assertEqual((status, response.getheader("Retry-After")), (503, "2"))
        self.assertEqual(request(lan.port, "/api/folder")[0], 200)

    def test_a_visitor_over_the_rate_is_told_when_to_ask_again(self):
        """The page retries a 429 after Retry-After, the way it retries a busy server's 503."""
        self.server.rate = RateLimit(per_second=0.001, burst=1)
        path = self.link(self.a, "api/folder")
        self.assertEqual(self.get(path)[0], 200)
        status, response, _ = self.get(path)
        self.assertEqual((status, response.getheader("Retry-After")), (429, "1"))

    def test_albums_keep_following_the_camera_after_a_burst_of_events(self):
        """An album on the folder the camera moves to must hear of it, however many photos landed before."""
        moved = threading.Event()
        with mock.patch("app.library.photo_library.EVENTS_KEPT", 0):
            albums = Albums(self.config, self.camera, on_change=moved.set, watch_seconds=0.1)
        albums.start()
        self.addCleanup(albums.stop)
        self.camera.notify(CameraChanged())
        self.camera.switch(self.b_dir)
        self.assertTrue(moved.wait(5))


class LiveAlbumTests(AlbumCase):
    def setUp(self):
        super().setUp()
        self.ftp = FtpService(self.camera, USER, PASSWORD, host="127.0.0.1", port=0)
        self.ftp.start()
        self.addCleanup(self.ftp.stop)
        self.remembered: list[Path] = []
        self.lan = ViewerServer(self.camera, "127.0.0.1", 0, on_folder_changed=self.remembered.append)
        self.lan.start()
        self.addCleanup(self.lan.stop)
        self.on_camera = self.albums.add(self.camera_dir)

    def upload(self, name: str, seed: int) -> None:
        ftp = ftplib.FTP()
        ftp.connect("127.0.0.1", self.ftp.port, timeout=10)
        ftp.login(USER, PASSWORD)
        try:
            ftp.storbinary(f"STOR {name}", io.BytesIO(make_jpeg(seed=seed, size=(400, 300))))
        finally:
            ftp.quit()

    def switch_camera(self, folder: Path) -> None:
        with mock.patch("app.system.folder_dialog.choose_folder", return_value=folder):
            status, body = post_from_viewer(self.lan.port, "/api/folder/choose")
        self.assertEqual(status, 200, body)

    def test_an_upload_reaches_the_album_as_fast_as_the_lan(self):
        album = self.stream(self.link(self.on_camera, "events"))
        started = time.perf_counter()
        self.upload("DSC_0100.JPG", seed=100)
        name, data = album.next()
        self.assertEqual((name, data["name"]), ("photo-added", "DSC_0100.JPG"))
        self.assertLess(time.perf_counter() - started, 2, "no polling delay")
        self.assertEqual(self.get(self.link(self.on_camera, "thumbs/DSC_0100.JPG"))[0], 200)

    def test_an_admin_delete_reaches_the_album(self):
        album = self.stream(self.link(self.on_camera, "events"))
        epoch = self.camera.page(None, 1)[0]
        with mock.patch("app.system.trash.available", return_value=False):
            status, body = post_from_viewer(self.lan.port, "/api/photos/delete",
                                            body=json.dumps({"epoch": epoch, "indexes": [0], "permanent": True}).encode())
        self.assertEqual(status, 200, body)
        name, data = album.next()
        self.assertEqual((name, data["indexes"]), ("photos-deleted", [0]))

    def test_a_request_caught_by_a_camera_move_never_reaches_the_new_folder(self):
        """The camera's next folder is private; a request that picked the camera's library just before the move must not read it."""
        private = self.root / "private"
        write_photos(private, ["CAM_0001.JPG", "PRIVATE.JPG"], seed=50)
        pick = self.albums.library

        def picked_then_moved(album):
            library = pick(album)
            if library is self.camera:
                self.camera.switch(private)
            return library

        for rest, refused in (("api/photos", 503), ("photos/CAM_0001.JPG", 404), ("thumbs/CAM_0001.JPG", 404), ("api/photos/CAM_0001.JPG", 404)):
            with self.subTest(rest), mock.patch.object(self.albums, "library", picked_then_moved):
                status, _, body = self.get(self.link(self.on_camera, rest))
                self.assertEqual(status, refused, body[:200])
                self.assertNotIn(b"PRIVATE", body)
            self.camera.switch(self.camera_dir)
        with mock.patch.object(self.albums, "library", picked_then_moved):
            stream = self.stream(self.link(self.on_camera, "events"))
        self.assertTrue(stream.closed.wait(5), "the page reconnects instead of hearing the private folder")
        self.assertFalse((private / ".thumbs").exists(), "nothing rendered from the private folder")
        self.camera.switch(self.camera_dir)
        self.assertIs(self.albums.library(self.on_camera), self.camera)
        look_up = self.camera.path

        def looked_up_then_moved(name):
            path = look_up(name)
            self.camera.switch(private)
            return path

        for rest in ("api/photos/CAM_0001.JPG", "thumbs/CAM_0001.JPG"):
            with self.subTest(rest, moved="after the check"), mock.patch.object(self.camera, "path", looked_up_then_moved):
                status, _, body = self.get(self.link(self.on_camera, rest))
                self.assertEqual(status, 404, body[:200])
            self.camera.switch(self.camera_dir)

    def test_a_stream_caught_by_a_link_change_ends(self):
        """A stream whose request passed the old link just before it changed subscribes too late to hear EndStream."""
        pick = self.albums.library

        def picked_then_changed(album):
            library = pick(album)
            self.albums.change_link(album.id)
            return library

        with mock.patch.object(self.albums, "library", picked_then_changed):
            stream = self.stream(self.link(self.a, "events"))
        self.assertTrue(stream.closed.wait(5), "the old link's page hears nothing more of the album")

    def test_a_stream_caught_by_the_camera_moving_onto_its_album_ends(self):
        """The album's own library is retired at once, and a stream subscribing to it afterwards would never hear another photo."""
        own = self.albums.library(self.b)
        retired = own.subscribe()
        self.addCleanup(own.unsubscribe, retired)
        pick = self.albums.library
        heard = []

        def picked_then_moved(album):
            library = pick(album)
            if library is own:
                self.camera.switch(self.b_dir)
                heard.append(retired.get(timeout=5))
            return library

        with mock.patch.object(self.albums, "library", picked_then_moved):
            stream = self.stream(self.link(self.b, "events"))
        self.assertEqual([type(item) for item in heard], [EndStream], "the own library was retired before the stream subscribed")
        self.assertTrue(stream.closed.wait(5), "the page reconnects to the camera's live library")

    def test_the_camera_moving_onto_an_album_during_its_first_scan_leaves_one_library(self):
        """One folder has one library, or two would render and trim the same cache folders against each other."""
        scan = PhotoLibrary.scan

        def scan_then_move(library):
            scan(library)
            if library is not self.camera and library.directory == self.b_dir:
                self.camera.switch(self.b_dir)

        with mock.patch.object(PhotoLibrary, "scan", scan_then_move):
            self.assertIs(self.albums.library(self.b), self.camera)
        self.assertNotIn(self.b.id, self.albums._own, "no second library left on the camera's folder")

    def test_funnel_pointed_at_the_lan_viewer_is_never_admin(self):
        """Funnel connects from loopback too; were it ever to point at the viewer's port, its visitors must not be the admin."""
        # Host as an internet visitor may set it: Funnel routes by the TLS name.
        funnel = {"Host": "localhost", "X-Forwarded-For": "198.51.100.1", "Origin": f"http://localhost:{self.lan.port}",
                  "Content-Type": "application/json"}
        status, _, body = request(self.lan.port, "/api/folder", headers=funnel)
        self.assertEqual(status, 200)
        self.assertEqual({k: json.loads(body)[k] for k in ("local", "path", "can_change")}, {"local": False, "path": None, "can_change": False})
        self.assertEqual(request(self.lan.port, "/api/folder/open", "POST", funnel, b"{}")[0], 403)
        self.assertTrue(json.loads(request(self.lan.port, "/api/folder")[2])["local"], "the admin's own browser still is")

    def test_camera_moving_away_leaves_the_album_on_its_folder(self):
        album = self.stream(self.link(self.on_camera, "events"))
        shoot2 = self.root / "shoot2"
        shoot2.mkdir()
        self.switch_camera(shoot2)
        self.assertTrue(album.closed.wait(5), "the page reconnects to the album's own library")
        names = [p["name"] for p in self.get_json(self.link(self.on_camera, "api/photos"))["photos"]]
        self.assertEqual(names, ["CAM_0001.JPG"])
        again = self.stream(self.link(self.on_camera, "events"))
        self.upload("DSC_0200.JPG", seed=200)
        self.assertTrue(wait_until(lambda: self.camera.has("DSC_0200.JPG")))
        with self.assertRaises(queue.Empty, msg="the camera's new folder is not this album"):
            again.next(timeout=1)

    def test_camera_moving_onto_an_album_folder_makes_it_live(self):
        b = self.stream(self.link(self.b, "events"))
        self.switch_camera(self.b_dir)
        self.assertTrue(b.closed.wait(5), "the page leaves the album's own library")
        b = self.stream(self.link(self.b, "events"))
        started = time.perf_counter()
        self.upload("DSC_0300.JPG", seed=300)
        name, data = b.next()
        self.assertEqual((name, data["name"]), ("photo-added", "DSC_0300.JPG"))
        self.assertLess(time.perf_counter() - started, 2)

    def test_an_album_on_an_unplugged_drive_comes_back_live(self):
        library = self.albums.library(self.a)
        self.a_dir.rename(self.root / "unplugged")
        time.sleep(0.3)
        self.assertEqual(self.get(self.link(self.a, "api/photos"))[0], 503, "not the stale listing")
        (self.root / "unplugged").rename(self.a_dir)
        write_photos(self.a_dir, ["A_0003.JPG"], seed=30)
        self.assertTrue(wait_until(lambda: library.has("A_0003.JPG"), timeout=5), "the watcher outlived the missing folder")

    def test_a_file_copied_into_another_album_shows_up(self):
        stream = self.stream(self.link(self.a, "events"))
        write_photos(self.root / "incoming", ["A_0003.JPG"], seed=13)
        shutil.copy2(self.root / "incoming" / "A_0003.JPG", self.a_dir / "A_0003.JPG")
        name, data = stream.next(timeout=5)
        self.assertEqual((name, data["name"]), ("photo-added", "A_0003.JPG"))


class ShareCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.camera_dir = self.root / "camera"
        self.a_dir = self.root / "album-a"
        write_photos(self.camera_dir, ["CAM_0001.JPG"], seed=1)
        write_photos(self.a_dir, ["A_0001.JPG"], seed=10)
        self.camera = PhotoLibrary(self.camera_dir)
        self.camera.scan()
        self.config_path = self.root / "config.json"
        self.tailscale_state = self.root / "tailscale.json"
        self.set_node(READY)
        self.installed = True
        self.port = free_port()
        self.share = self.make_share()
        self.lan = ViewerServer(self.camera, "127.0.0.1", 0, share=self.share)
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

    def act(self, action: str, body: dict | None = None) -> tuple[int, dict]:
        return post_from_viewer(self.lan.port, f"/api/admin/share/{action}", body=json.dumps(body or {}).encode())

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


class AlbumPreviewCapTests(ShareCase):
    def test_the_preview_cap_holds_for_every_album_folder(self):
        """Each album folder keeps its own .previews, which must not fill the disk any more than the camera folder's does."""
        raw = {"http_port": free_port(), "preview_cache_mb": 1024, "ftp": None}
        station = Station(self.camera, parse_settings(raw, False), self.share.config, lambda: [], host="127.0.0.1", share=self.share)
        station.start()
        self.addCleanup(station.stop)

        def previews_of(folder: Path) -> Path:
            previews = folder / PREVIEW.dir
            previews.mkdir()
            for i, name in enumerate(("OLD.JPG", "NEW.JPG")):
                # Sparse, so 60 MB each takes no time to write.
                with open(previews / name, "wb") as f:
                    f.truncate(60 << 20)
                os.utime(previews / name, (1000 + i, 1000 + i))
            return previews

        def build(folder: Path) -> None:
            added = self.add_album(folder)
            self.share.albums.library(next(a for a in self.share.albums.list() if a.id == added["id"]))

        a_previews = previews_of(self.a_dir)
        build(self.a_dir)
        status, body = post_from_viewer(station.viewer.port, "/api/admin/settings", body=json.dumps({**raw, "preview_cache_mb": 100}).encode())
        self.assertEqual(status, 200, body)
        self.assertTrue(wait_until(lambda: not (a_previews / "OLD.JPG").exists()), "an album built before the change")
        self.assertTrue((a_previews / "NEW.JPG").exists())

        b_dir = self.root / "album-b"
        write_photos(b_dir, ["B_0001.JPG"], seed=20)
        b_previews = previews_of(b_dir)
        build(b_dir)
        self.assertTrue(wait_until(lambda: not (b_previews / "OLD.JPG").exists()), "an album built after the change")
        self.assertTrue((b_previews / "NEW.JPG").exists())


class ShareAdminTests(ShareCase):
    def test_only_the_admin_sees_or_changes_sharing(self):
        album = self.add_album(self.a_dir)
        with mock.patch("app.server.servers.is_loopback", return_value=False):
            status, _, body = request(self.lan.port, "/api/admin/share")
            self.assertEqual(status, 403)
            self.assertNotIn(album["secret"].encode(), body)
            for action in ("on", "albums/add", "albums/link", "albums/remove", "albums/rename"):
                self.assertEqual(self.act(action, {"id": album["id"], "name": "x"})[0], 403)
        for origin in ("http://evil.example", None):
            self.assertEqual(post_from_viewer(self.lan.port, "/api/admin/share/on", origin)[0], 403)
        self.assertFalse(self.state()["on"])

    def test_albums_are_added_renamed_and_kept_in_the_settings_file(self):
        album = self.add_album(self.a_dir)
        self.assertEqual((album["name"], album["count"]), ("album-a", 1))
        self.assertRegex(album["secret"], r"^[A-Za-z0-9_-]{24}$")
        status, state = self.act("albums/rename", {"id": album["id"], "name": "  Đám cưới  "})
        self.assertEqual(status, 200)
        self.assertEqual(state["albums"][0]["name"], "Đám cưới")
        saved = json.loads(self.config_path.read_text())["albums"]
        self.assertEqual(saved, [{"id": album["id"], "name": "Đám cưới", "folder": str(self.a_dir), "secret": album["secret"]}])
        self.assertEqual(self.act("albums/rename", {"id": album["id"], "name": " "}), (400, {"error": "invalid_name"}))
        with mock.patch("app.system.folder_dialog.choose_folder", return_value=self.a_dir):
            self.assertEqual(self.act("albums/add"), (409, {"error": "duplicate"}))
        self.assertEqual(self.act("albums/remove", {"id": "00000000"}), (404, {"error": "no_album"}))

    def test_admin_stream_hears_of_changes_and_viewers_do_not(self):
        admin = Stream(self.lan.port, "/events")
        self.addCleanup(admin.close)
        with mock.patch("app.server.servers.is_loopback", return_value=False):
            viewer = Stream(self.lan.port, "/events")
        self.addCleanup(viewer.close)
        self.add_album(self.a_dir)
        self.assertEqual(admin.next(), ("share", {}))
        with self.assertRaises(queue.Empty):
            viewer.next(timeout=0.5)


class FolderShareTests(ShareCase):
    VIEWER_PATHS = ("/", "/api/folder", "/api/photos", "/api/photos/CAM_0001.JPG", "/thumbs/CAM_0001.JPG", "/photos/CAM_0001.JPG", "/events")

    def from_lan(self, path: str) -> tuple[int, bytes]:
        with mock.patch("app.server.servers.is_loopback", return_value=False):
            status, _, body = request(self.lan.port, path)
        return status, body

    def lan_stream(self) -> Stream:
        with mock.patch("app.server.servers.is_loopback", return_value=False):
            stream = Stream(self.lan.port, "/events")
        self.addCleanup(stream.close)
        self.assertEqual(stream.status, 200)
        return stream

    def test_an_existing_setup_keeps_the_folder_open_to_the_lan(self):
        self.assertNotIn("share_folder", json.loads(self.config_path.read_text()) if self.config_path.exists() else {})
        state = self.state()
        self.assertEqual(state["folder"], {"path": str(self.camera_dir), "count": 1, "on": True})
        self.assertEqual(state["viewer_port"], self.lan.port, "the folder's LAN links point at this viewer")
        for path in self.VIEWER_PATHS[:-1]:
            self.assertEqual(self.from_lan(path)[0], 200, path)

    def test_turning_off_locks_out_lan_viewers_but_not_this_pc_or_album_links(self):
        album = self.add_album(self.a_dir)
        self.assertEqual(self.act("on")[0], 200)
        status, state = self.act("folder/off")
        self.assertEqual((status, state["folder"]["on"]), (200, False))
        for path in self.VIEWER_PATHS:
            status, body = self.from_lan(path)
            self.assertEqual(status, 403, path)
            self.assertIn("Thư mục đang chụp đã tắt chia sẻ".encode(), body, path)
        self.assertEqual(request(self.lan.port, "/api/photos")[0], 200, "the admin page keeps working")
        self.assertEqual(request(self.lan.port, "/thumbs/CAM_0001.JPG")[0], 200)
        self.assertEqual(self.album_get(f"/a/{album['secret']}/api/photos"), 200, "album links keep working")
        self.assertIs(json.loads(self.config_path.read_text())["share_folder"], False)

        status, state = self.act("folder/on")
        self.assertEqual((status, state["folder"]["on"]), (200, True))
        for path in self.VIEWER_PATHS[:-1]:
            self.assertEqual(self.from_lan(path)[0], 200, path)

    def test_turning_off_ends_open_lan_streams_only(self):
        on_camera = self.add_album(self.camera_dir)
        self.act("on")
        visitor = Stream(self.port, f"/a/{on_camera['secret']}/events")
        self.addCleanup(visitor.close)
        admin = Stream(self.lan.port, "/events")
        self.addCleanup(admin.close)
        viewer = self.lan_stream()
        self.act("folder/off")
        self.assertTrue(viewer.closed.wait(5), "the LAN viewer's open stream ends")
        self.assertEqual(admin.next(), ("share", {}))
        self.assertFalse(visitor.closed.wait(0.5))
        self.assertFalse(admin.closed.is_set())

    def test_a_stream_that_subscribes_as_sharing_turns_off_ends_too(self):
        real_subscribe = self.camera.subscribe

        def subscribe_late():
            q = real_subscribe()
            self.share.folder_on = False
            return q

        with mock.patch.object(self.camera, "subscribe", side_effect=subscribe_late):
            viewer = self.lan_stream()
        self.assertTrue(viewer.closed.wait(5))

    def test_funnel_or_a_proxy_on_the_viewer_port_is_refused_too(self):
        self.act("folder/off")
        status, _, _ = request(self.lan.port, "/api/photos", headers={"X-Forwarded-For": "203.0.113.5"})
        self.assertEqual(status, 403)

    def test_the_choice_survives_a_restart(self):
        self.act("folder/off")
        self.share.stop()
        again = self.make_share()
        self.assertFalse(again.state()["folder"]["on"])
        lan = ViewerServer(self.camera, "127.0.0.1", 0, share=again)
        lan.start()
        self.addCleanup(lan.stop)
        with mock.patch("app.server.servers.is_loopback", return_value=False):
            self.assertEqual(request(lan.port, "/api/folder")[0], 403)

    def test_a_choice_that_cannot_be_saved_holds_for_the_run_both_ways(self):
        stream = self.lan_stream()
        with mock.patch.object(self.share.config, "update", side_effect=OSError("read-only")):
            self.assertEqual(self.act("folder/off"), (500, {"error": "unsaved_for_run"}))
            self.assertTrue(stream.closed.wait(5))
            self.assertEqual(self.from_lan("/api/folder")[0], 403)
            self.assertEqual(self.act("folder/on"), (500, {"error": "unsaved_for_run"}))
            self.assertEqual(self.from_lan("/api/folder")[0], 200)
            self.act("folder/off")
            self.assertFalse(self.state()["folder"]["on"])
        self.share.stop()
        self.assertTrue(self.make_share().folder_on, "the next run uses the choice last saved")

    def test_only_the_admin_turns_it_off_or_on(self):
        with mock.patch("app.server.servers.is_loopback", return_value=False):
            self.assertEqual(self.act("folder/off")[0], 403)
        self.assertEqual(post_from_viewer(self.lan.port, "/api/admin/share/folder/off", "http://evil.example")[0], 403)
        self.assertTrue(self.state()["folder"]["on"])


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
        """--share-port is the card's advice when the port is taken; the Funnel this program made must follow it."""
        album = self.add_album(self.a_dir)
        self.act("on")
        self.share.stop()
        self.port = free_port()
        again = self.make_share()
        proxy = lambda: self.serve().get("Web", {}).get(f"{HOST}:443", {}).get("Handlers", {}).get("/", {}).get("Proxy")
        self.assertTrue(wait_until(lambda: proxy() == f"http://127.0.0.1:{self.port}"), "the launch re-points Funnel")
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

    def test_a_failed_save_leaves_nothing_listening(self):
        """The card says off when the settings file cannot be written, so the album port must not answer either."""
        album = self.add_album(self.a_dir)
        with mock.patch.object(ConfigFile, "update", side_effect=PermissionError("read-only")):
            self.assertEqual(self.act("on"), (500, {"error": "unsaved"}))
        self.assertFalse(self.state()["listening"])
        with self.assertRaises(OSError):
            self.album_get(f"/a/{album['secret']}/")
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

    def test_checking_again_needs_no_save_when_sharing_is_on(self):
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


class LaunchTests(ShareCase):
    def test_share_port_must_be_a_port(self):
        import tether

        config = mock.Mock(get=lambda key: None)
        for port in (0, 70000):
            with self.subTest(port), self.assertRaises(SystemExit):
                tether.resolve_share_port(tether.build_parser().parse_args(["--share-port", str(port)]), config)
        self.assertEqual(tether.resolve_share_port(tether.build_parser().parse_args([]), config), 8090)
        config.update.assert_not_called()

    def test_a_new_share_port_is_kept_even_when_sharing_is_already_on(self):
        """Sharing that is on is never turned on again, and the LAN links sent with the new port must keep working."""
        import tether

        config = mock.Mock(get=lambda key: {"share_port": 8090, "share_on": True}.get(key))
        self.assertEqual(tether.resolve_share_port(tether.build_parser().parse_args(["--share-port", "9000"]), config), 9000)
        config.update.assert_called_once_with(share_port=9000)

    def test_a_clash_with_the_viewer_port_shows_on_the_card_instead_of_stopping_the_launch(self):
        """Someone who never shares may well use 8090 for the viewer or the FTP passive range."""
        self.act("on")
        self.share.stop()
        self.port = self.lan.port
        again = self.make_share()
        self.assertEqual((again.state()["listening"], again.state()["error"]), (False, "port_in_use"))
        self.assertEqual(request(self.lan.port, "/api/folder")[0], 200, "the viewer keeps its port")


if __name__ == "__main__":
    unittest.main()
