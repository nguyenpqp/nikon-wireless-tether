from __future__ import annotations

import http.client
import io
import socket
import struct
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.server.access import is_loopback  # noqa: E402
from tests.support import AppCase, make_jpeg, setUpModule, wait_until  # noqa: E402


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


class LoopbackTests(unittest.TestCase):
    def test_only_this_machines_addresses_count_as_local(self):
        """The full path and the change button are for the person at the PC, never for a phone on the LAN."""
        for address in ("127.0.0.1", "127.5.0.1", "::1", "::ffff:127.0.0.1"):
            with self.subTest(address):
                self.assertTrue(is_loopback(address))
        for address in ("192.168.1.20", "10.0.0.5", "::ffff:192.168.1.20", "fe80::1%12", "0.0.0.0", "", "localhost"):
            with self.subTest(address):
                self.assertFalse(is_loopback(address))


if __name__ == "__main__":
    unittest.main()
