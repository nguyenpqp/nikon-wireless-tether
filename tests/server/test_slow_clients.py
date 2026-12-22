from __future__ import annotations

import http.client
import socket
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.server.servers import ViewerServer  # noqa: E402
from tests.support import AppCase, SSEClient, get_json, make_jpeg, setUpModule, wait_until  # noqa: E402


def closed_by_server(sock: socket.socket, timeout: float, trickle: bytes = b"") -> float | None:
    """Seconds until the server hangs up, sending one byte of <trickle> every 0.1 s meanwhile; None if it never does."""
    start = time.monotonic()
    sock.settimeout(0.1)
    while time.monotonic() - start < timeout:
        try:
            if sock.recv(65536) == b"":
                return time.monotonic() - start
        except TimeoutError:
            pass
        except ConnectionError:
            return time.monotonic() - start
        if trickle:
            try:
                sock.sendall(trickle)
            except ConnectionError:
                return time.monotonic() - start
    return None


class SlowClientTests(AppCase):
    """Anyone on the Wi-Fi reaches both listeners, and a client that sends or reads a byte at a time must not keep everyone else out."""

    def connect(self, port: int | None = None) -> socket.socket:
        sock = socket.create_connection(("127.0.0.1", port or self.web.port), timeout=5)
        self.addCleanup(sock.close)
        return sock

    def small_viewer(self, connections: int) -> ViewerServer:
        with mock.patch("app.server.servers.MAX_CONNECTIONS", connections):
            viewer = ViewerServer(self.library, "127.0.0.1", 0)
        viewer.start()
        self.addCleanup(viewer.stop)
        return viewer

    def test_a_request_head_sent_a_byte_at_a_time_is_cut_off(self):
        """Each byte would otherwise restart the idle timeout, so a few hundred such connections held every slot for good."""
        self.enterContext(mock.patch("app.server.servers.HEAD_SECONDS", 0.5))
        sock = self.connect()
        sock.sendall(b"GET /api/folder HTTP/1.1\r\nX-a: ")
        took = closed_by_server(sock, timeout=5, trickle=b"a")
        self.assertIsNotNone(took, "the trickled head was never cut off")
        self.assertLess(took, 2)

    def test_a_connection_that_never_sends_a_request_is_cut_off(self):
        self.enterContext(mock.patch("app.server.servers.HEAD_SECONDS", 0.5))
        took = closed_by_server(self.connect(), timeout=5)
        self.assertIsNotNone(took, "the silent connection was never cut off")
        self.assertLess(took, 2)

    def test_heads_that_never_finish_make_room_for_a_newcomer(self):
        """Without this, reopening each cut-off connection at once would still keep every slot taken."""
        self.enterContext(mock.patch("app.server.servers.RECLAIM_HEAD_SECONDS", 0.2))
        viewer = self.small_viewer(2)
        for _ in range(2):
            self.connect(viewer.port).sendall(b"GET /api/folder HTTP/1.1\r\n")
        time.sleep(0.3)
        self.assertEqual(get_json(viewer.port, "/api/folder")[0], 200)

    def test_one_device_on_the_wifi_cannot_take_every_connection(self):
        """Heads finished just before they may be reclaimed, request after request, would otherwise keep every newcomer out."""
        self.enterContext(mock.patch("app.server.servers.CONNECTIONS_PER_ADDRESS", 2))
        self.enterContext(mock.patch("app.server.servers.is_loopback", return_value=False))
        viewer = self.small_viewer(4)
        for _ in range(2):
            self.connect(viewer.port)
        time.sleep(0.2)
        self.assertEqual(get_json(viewer.port, "/api/folder")[0], 503, "a third connection from the same address")

    def test_refused_connections_do_not_hold_up_everyone_else(self):
        """One thread accepts every connection, so a pause for each refused one lets a single device stall the viewer and the albums."""
        self.enterContext(mock.patch("app.server.servers.CONNECTIONS_PER_ADDRESS", 1))
        self.enterContext(mock.patch("app.server.servers.is_loopback", return_value=False))
        viewer = self.small_viewer(4)
        self.connect(viewer.port)
        time.sleep(0.2)
        start = time.monotonic()
        for _ in range(100):
            self.connect(viewer.port)
        self.assertEqual(get_json(viewer.port, "/api/folder")[0], 503)
        self.assertLess(time.monotonic() - start, 2)

    def test_refused_connections_are_all_closed(self):
        self.enterContext(mock.patch("app.server.servers.CONNECTIONS_PER_ADDRESS", 1))
        self.enterContext(mock.patch("app.server.servers.is_loopback", return_value=False))
        viewer = self.small_viewer(4)
        self.connect(viewer.port)
        time.sleep(0.2)
        with self.released_connections(viewer) as released:
            for _ in range(5):
                self.connect(viewer.port)
            self.assertTrue(wait_until(lambda: len(released) == 5))

    def test_the_pcs_own_browser_has_no_per_address_cap(self):
        """The admin page and Funnel's proxy, which carries every album visitor, both connect from loopback."""
        self.enterContext(mock.patch("app.server.servers.CONNECTIONS_PER_ADDRESS", 1))
        viewer = self.small_viewer(4)
        self.connect(viewer.port)
        time.sleep(0.2)
        self.assertEqual(get_json(viewer.port, "/api/folder")[0], 200)

    def test_a_request_cut_off_mid_head_never_runs(self):
        """Its headers end where the cut came, so the request would run without the ones still to come."""
        self.enterContext(mock.patch("app.server.servers.HEAD_SECONDS", 0.3))
        opened = []
        self.enterContext(mock.patch("app.system.folder_dialog.open_folder", opened.append))
        sock = self.connect()
        sock.sendall(
            f"POST /api/folder/open HTTP/1.1\r\nHost: 127.0.0.1\r\nOrigin: http://localhost:{self.web.port}\r\n"
            "Content-Type: application/json\r\nContent-Length: 2\r\n".encode()
        )
        self.assertIsNotNone(closed_by_server(sock, timeout=3))
        time.sleep(0.2)
        self.assertEqual(opened, [], "the cut-off request opened the folder")

    def test_a_kept_alive_connection_may_wait_longer_than_a_head_takes(self):
        """A browser keeps a connection open between photos; only a request that has begun must hurry."""
        self.enterContext(mock.patch("app.server.servers.HEAD_SECONDS", 0.3))
        conn = http.client.HTTPConnection("127.0.0.1", self.web.port, timeout=5)
        self.addCleanup(conn.close)
        for _ in range(2):
            conn.request("GET", "/api/folder")
            response = conn.getresponse()
            response.read()
            self.assertEqual(response.status, 200)
            time.sleep(0.6)

    def test_a_reply_drained_too_slowly_gives_its_connection_back(self):
        """A visitor reading a big photo a few bytes at a time would otherwise hold a thread for as long as they like."""
        self.enterContext(mock.patch("app.server.servers.SEND_GRACE_SECONDS", 0.3))
        self.enterContext(mock.patch("app.server.servers.SEND_MIN_BYTES_PER_SECOND", 10**9))
        big = self.photos_dir / "BIG.JPG"
        Image.effect_noise((2000, 1500), 128).convert("RGB").save(big, quality=95)
        self.library.add(big)
        viewer = self.small_viewer(1)
        slow = socket.socket()
        self.addCleanup(slow.close)
        slow.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
        slow.connect(("127.0.0.1", viewer.port))
        slow.sendall(b"GET /photos/BIG.JPG HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        time.sleep(0.1)
        self.assertEqual(get_json(viewer.port, "/api/folder")[0], 503, "the slow reader holds the only connection")
        self.assertTrue(wait_until(lambda: get_json(viewer.port, "/api/folder")[0] == 200, timeout=3))
        received = 0
        slow.settimeout(2)
        while chunk := slow.recv(65536):
            received += len(chunk)
        self.assertLess(received, big.stat().st_size, "the slow reply was cut off, not finished")

    def test_an_event_stream_outlives_the_reply_budget(self):
        """A stream has no length and stays open for hours; only replies of known length are timed."""
        self.enterContext(mock.patch("app.server.servers.SEND_GRACE_SECONDS", 0.2))
        self.enterContext(mock.patch("app.server.servers.HEAD_SECONDS", 0.2))
        sse = SSEClient(self.web.port)
        self.addCleanup(sse.close)
        time.sleep(0.8)
        path = self.photos_dir / "DSC_0001.JPG"
        path.write_bytes(make_jpeg(seed=3, size=(300, 200)))
        self.library.add(path)
        self.assertEqual(sse.events.get(timeout=5)[0], "photo-added")


if __name__ == "__main__":
    unittest.main()
