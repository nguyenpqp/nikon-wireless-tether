from __future__ import annotations

import contextlib
import io
import os
import re
import socket
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.server.servers import RateLimit  # noqa: E402
from tests.share.case import AlbumCase  # noqa: E402
from tests.support import AppCase, make_jpeg, setUpModule  # noqa: E402


def exchange(port: int, raw: bytes, quiet: float = 0.7) -> bytes:
    """Every byte the server sends back on one connection, until it closes or falls quiet."""
    received = b""
    with socket.create_connection(("127.0.0.1", port), timeout=quiet) as sock:
        sock.sendall(raw)
        with contextlib.suppress(TimeoutError, ConnectionError):
            while chunk := sock.recv(65536):
                received += chunk
    return received


def replies(raw: bytes) -> list[int]:
    return [int(status) for status in re.findall(rb"HTTP/1\.1 (\d{3}) ", raw)]


def with_body(head: str, body: bytes) -> dict[str, bytes]:
    return {
        "Content-Length": f"{head}Content-Length: {len(body)}\r\n\r\n".encode() + body,
        "a second Content-Length": f"{head}Content-Length: 0\r\nContent-Length: {len(body)}\r\n\r\n".encode() + body,
        "chunked": f"{head}Transfer-Encoding: chunked\r\n\r\n{len(body):x}\r\n".encode() + body + b"\r\n0\r\n\r\n",
    }


class AlbumBodyTests(AlbumCase):
    def test_a_get_body_is_never_run_as_more_requests(self):
        """Funnel's proxy sends every visitor over the same connections, so a hidden request answers someone else or poses as another visitor."""
        self.server.rate = RateLimit(per_second=0.001, burst=2)
        path = self.link(self.a, "api/folder")
        hidden = b"".join(f"GET {path} HTTP/1.1\r\nHost: x\r\nX-Forwarded-For: 203.0.113.{i}\r\n\r\n".encode() for i in range(5))
        head = f"GET {path} HTTP/1.1\r\nHost: x\r\nX-Forwarded-For: 198.51.100.%d\r\n"
        for i, framing in enumerate(with_body(head, hidden)):
            with self.subTest(framing):
                raw = with_body(head % i, hidden)[framing]
                self.assertEqual(replies(exchange(self.server.port, raw)), [200])

    def test_a_url_that_cannot_be_parsed_is_answered_without_a_traceback(self):
        """Anyone on the Wi-Fi could otherwise bury the terminal's real messages."""
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(replies(exchange(self.server.port, b"GET http://[ HTTP/1.1\r\nHost: x\r\n\r\n")), [403])
        self.assertEqual(err.getvalue(), "")


class ViewerFramingTests(AppCase):
    def photo(self, extra: bytes) -> Path:
        path = self.photos_dir / "BIG.JPG"
        path.write_bytes(make_jpeg(seed=1) + extra)
        os.utime(path, (1, 1))
        self.library.scan()
        return path

    def test_a_request_hidden_in_a_proxied_get_never_reaches_the_admin(self):
        """The hidden request carries no X-Forwarded-For, so it would pass for the PC's own browser."""
        opened = []
        self.enterContext(mock.patch("app.system.folder_dialog.open_folder", opened.append))
        hidden = (
            "GET /api/folder HTTP/1.1\r\nHost: localhost\r\n\r\n"
            f"POST /api/folder/open HTTP/1.1\r\nHost: localhost\r\nOrigin: http://localhost:{self.web.port}\r\n"
            "Content-Type: application/json\r\nContent-Length: 2\r\n\r\n{}"
        ).encode()
        for framing, raw in with_body("GET / HTTP/1.1\r\nHost: 127.0.0.1\r\nX-Forwarded-For: 203.0.113.5\r\n", hidden).items():
            with self.subTest(framing):
                received = exchange(self.web.port, raw)
                self.assertEqual(replies(received), [403])
                self.assertNotIn(str(self.photos_dir).encode(), received)
        self.assertEqual(opened, [])

    def test_a_url_that_cannot_be_parsed_is_answered(self):
        self.assertEqual(replies(exchange(self.web.port, b"GET http://[ HTTP/1.1\r\nHost: localhost\r\n\r\n")), [404])

    def test_no_other_site_can_frame_the_admin_page(self):
        """A click on a page laid over the frame would press the admin's own buttons, with the admin's own Origin."""
        self.assertIn(b"\r\nX-Frame-Options: DENY\r\n", exchange(self.web.port, b"GET / HTTP/1.1\r\nHost: localhost\r\n\r\n"))

    def start_slow_download(self) -> socket.socket:
        sock = socket.socket()
        self.addCleanup(sock.close)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8192)
        sock.connect(("127.0.0.1", self.web.port))
        sock.sendall(b"GET /photos/BIG.JPG HTTP/1.1\r\nHost: localhost\r\n\r\n")
        time.sleep(0.2)
        return sock

    def rest_of(self, sock: socket.socket) -> tuple[bytes, bool]:
        """The body received, and whether the server closed the connection."""
        received = b""
        sock.settimeout(1)
        try:
            while chunk := sock.recv(1 << 20):
                received += chunk
        except TimeoutError:
            return received.partition(b"\r\n\r\n")[2], False
        return received.partition(b"\r\n\r\n")[2], True

    def test_a_photo_that_grows_while_sent_stops_at_its_declared_length(self):
        """Bytes past Content-Length would be read as the start of the next reply on this connection."""
        path = self.photo(b"\0" * 20_000_000)
        declared = path.stat().st_size
        sock = self.start_slow_download()
        with path.open("ab") as f:
            f.write(b"HTTP/1.1 200 OK\r\n\r\n")
        self.assertEqual(len(self.rest_of(sock)[0]), declared)

    @unittest.skipIf(sys.platform == "win32", "Windows may refuse to cut a file that is open")
    def test_a_photo_that_shrinks_while_sent_closes_the_connection(self):
        """The next reply on this connection would otherwise be read as the missing bytes."""
        path = self.photo(b"\0" * 20_000_000)
        declared = path.stat().st_size
        sock = self.start_slow_download()
        os.truncate(path, 10_000_000)
        body, closed = self.rest_of(sock)
        self.assertLess(len(body), declared)
        self.assertTrue(closed)


if __name__ == "__main__":
    unittest.main()
