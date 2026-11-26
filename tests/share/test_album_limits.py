from __future__ import annotations

import socket
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.server import servers  # noqa: E402
from app.server.events import CameraChanged  # noqa: E402
from app.server.servers import AlbumServer, RateLimit, ViewerServer  # noqa: E402
from app.share.albums import Albums  # noqa: E402
from tests.share.case import AlbumCase, Stream, request, setUpModule, write_photos  # noqa: E402
from tests.support import SSEClient, make_jpeg  # noqa: E402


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
        for path in (self.link(self.a, "api/folder/choose"), "/api/admin/settings"):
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
        (self.a_dir / "A_0003.JPG").write_bytes(make_jpeg(seed=13, size=(400, 300)))
        write_photos(self.b_dir, ["B_0002.JPG"], seed=21)
        self.assert_hears_a_new_photo(mine)
        self.assert_hears_a_new_photo(theirs)

    def test_album_visitors_cannot_take_the_admin_pages_streams_or_connections(self):
        """A leaked link may fill the album listener; the admin page must still get in."""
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


if __name__ == "__main__":
    unittest.main()
