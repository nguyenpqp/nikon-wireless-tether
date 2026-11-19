from __future__ import annotations

import socket
import sys
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.server.servers import RateLimit  # noqa: E402
from tests.share.case import AlbumCase, setUpModule  # noqa: E402


class VisitorLimitTests(AlbumCase):
    """A leaked link reaches the album listener from anywhere, and one visitor must not crowd out the rest."""

    def slow_download(self, client: str) -> socket.socket:
        """A download of the big photo that the visitor never reads."""
        sock = socket.socket()
        self.addCleanup(sock.close)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
        sock.connect(("127.0.0.1", self.server.port))
        sock.sendall(f"GET {self.link(self.a, 'photos/BIG.JPG')} HTTP/1.1\r\nHost: x\r\nX-Forwarded-For: {client}\r\n\r\n".encode())
        sock.settimeout(5)
        self.assertTrue(sock.recv(12).startswith(b"HTTP/1.1 200"))
        return sock

    def statuses(self, forwarded: list[str]) -> list[int]:
        path = self.link(self.a, "api/folder")
        return [self.get(path, headers={"X-Forwarded-For": f})[0] for f in forwarded]

    def test_slow_downloads_from_one_visitor_leave_room_for_others(self):
        """Each download holds a thread for as long as the visitor takes to read it."""
        self.enterContext(mock.patch("app.server.servers.REQUESTS_PER_CLIENT", 2))
        big = self.a_dir / "BIG.JPG"
        Image.effect_noise((2000, 1500), 128).convert("RGB").save(big, quality=95)
        self.albums.library(self.a).add(big)
        for _ in range(2):
            self.slow_download("198.51.100.1")
        status, response, _ = self.get(self.link(self.a, "api/folder"), headers={"X-Forwarded-For": "198.51.100.1"})
        self.assertEqual((status, response.getheader("Retry-After")), (429, "1"))
        self.assertEqual(self.statuses(["198.51.100.2"]), [200], "another visitor still gets in")

    def test_a_finished_request_gives_its_place_back(self):
        self.enterContext(mock.patch("app.server.servers.REQUESTS_PER_CLIENT", 1))
        self.assertEqual(self.statuses(["198.51.100.1"] * 5), [200] * 5)

    def test_entries_a_visitor_puts_before_the_proxys_own_count_for_nothing(self):
        """Tailscale's proxy names the visitor last, so changing the entries before it must not make a new visitor."""
        self.server.rate = RateLimit(per_second=0.001, burst=2)
        forwarded = [f"203.0.113.{i}, 198.51.100.7" for i in range(3)]
        self.assertEqual(self.statuses(forwarded), [200, 200, 429])

    def test_an_ipv6_visitor_is_one_64_block(self):
        """A home or a rented server gets a whole /64, so each of its addresses is the same visitor."""
        self.server.rate = RateLimit(per_second=0.001, burst=2)
        same_block = ["2001:db8:1:2::1", "2001:db8:1:2::ffff", "2001:db8:1:2:aaaa::1"]
        self.assertEqual(self.statuses(same_block), [200, 200, 429])
        self.assertEqual(self.statuses(["2001:db8:1:3::1"]), [200], "the next block is someone else")

    def test_a_forwarded_name_that_is_not_an_address_still_tells_visitors_apart(self):
        """Another proxy may name visitors some other way, and lumping them all together would put every one under one limit."""
        self.server.rate = RateLimit(per_second=0.001, burst=1)
        self.assertEqual(self.statuses(["visitor-a", "visitor-b", "visitor-a"]), [200, 200, 429])


if __name__ == "__main__":
    unittest.main()
