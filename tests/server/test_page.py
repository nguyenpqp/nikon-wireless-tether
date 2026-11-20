from __future__ import annotations

import gzip
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.library.photo_library import PhotoLibrary  # noqa: E402
from app.server import page  # noqa: E402
from app.server.servers import ViewerServer  # noqa: E402
from tests.share.case import AlbumCase, request  # noqa: E402
from tests.support import temp_cache  # noqa: E402

ADMIN_FILES = [name for name in page.SCRIPTS if name.startswith("admin/")]
VIEWER_FILES = [name for name in page.SCRIPTS if name.startswith("viewer/")]


def source(name: str) -> str:
    return (page.STATIC / name).read_text("utf-8")


def assert_viewer_page(test: unittest.TestCase, body: bytes) -> None:
    text = body.decode()
    for name in ADMIN_FILES:
        test.assertNotIn(source(name), text, name)
    for name in VIEWER_FILES:
        test.assertIn(source(name), text, name)


class ServedPageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.server = ViewerServer(PhotoLibrary(Path(tmp.name), temp_cache(self)), "127.0.0.1", 0)
        self.server.start()
        self.addCleanup(self.server.stop)

    def get(self, **headers: str):
        return request(self.server.port, "/", headers={name.replace("_", "-"): value for name, value in headers.items()})

    def test_gzip_and_plain_carry_the_same_page(self):
        status, plain, body = self.get()
        self.assertEqual(status, 200)
        self.assertIsNone(plain.getheader("Content-Encoding"))
        status, zipped, zbody = self.get(Accept_Encoding="gzip, deflate, br")
        self.assertEqual((status, zipped.getheader("Content-Encoding")), (200, "gzip"))
        self.assertEqual(gzip.decompress(zbody), body)
        self.assertLess(len(zbody), len(body) / 2)
        for r in (plain, zipped):
            self.assertEqual((r.getheader("Content-Type"), r.getheader("Cache-Control"), r.getheader("Vary")), ("text/html; charset=utf-8", "no-cache", "Accept-Encoding"))
        self.assertNotEqual(plain.getheader("ETag"), zipped.getheader("ETag"))

    def test_gzip_refused_with_q_zero_gets_the_plain_page(self):
        _, r, body = self.get(Accept_Encoding="gzip;q=0, br")
        self.assertIsNone(r.getheader("Content-Encoding"))
        self.assertTrue(body.startswith(b"<!doctype html>"))
        _, r, _ = self.get(Accept_Encoding="br;q=1, gzip;level=1;q=0.5")
        self.assertEqual(r.getheader("Content-Encoding"), "gzip")

    def test_every_listed_file_is_in_the_page_in_order(self):
        body = self.get()[2].decode()
        at = 0
        for name in (*page.STYLES, *page.SCRIPTS):
            found = body.find(source(name), at)
            self.assertGreaterEqual(found, at, name)
            at = found
        self.assertNotIn("<style></style>", body)
        self.assertNotIn("<script></script>", body)

    def test_a_revisit_with_the_tag_gets_304_without_the_page(self):
        for encoding in ("identity", "gzip"):
            with self.subTest(encoding):
                _, first, _ = self.get(Accept_Encoding=encoding)
                etag = first.getheader("ETag")
                status, r, body = self.get(Accept_Encoding=encoding, If_None_Match=etag)
                self.assertEqual((status, body, r.getheader("ETag"), r.getheader("Cache-Control")), (304, b"", etag, "no-cache"))
                self.assertIsNone(r.getheader("Content-Length"))
                status, _, body = self.get(Accept_Encoding=encoding, If_None_Match=f'"stale", W/{etag}')
                self.assertEqual((status, body), (304, b""))

    def test_a_lan_client_gets_a_notice_and_no_page_code(self):
        # A LAN phone, and Tailscale Funnel on the viewer port, see photos only through an album link.
        status, _, body = self.get(X_Forwarded_For="192.168.1.20")
        self.assertEqual(status, 403)
        self.assertIn("link album".encode(), body)
        self.assertNotIn(source("viewer/state.js").encode(), body)

    def test_the_gzip_tag_does_not_validate_the_plain_page(self):
        _, zipped, _ = self.get(Accept_Encoding="gzip")
        status, _, body = self.get(If_None_Match=zipped.getheader("ETag"))
        self.assertEqual(status, 200)
        self.assertTrue(body.startswith(b"<!doctype html>"))


class BuildTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.static = Path(tmp.name) / "static"
        shutil.copytree(page.STATIC, self.static)

    def test_the_sources_build(self):
        self.assertEqual(page.build(self.static), (page.ADMIN, page.VIEWER))

    def test_a_missing_listed_file_stops_the_build(self):
        (self.static / page.SCRIPTS[3]).unlink()
        with self.assertRaisesRegex(RuntimeError, "listed but missing"):
            page.build(self.static)

    def test_hidden_files_beside_the_sources_are_ignored(self):
        # Copying to an exFAT stick from a Mac adds ._ files, and Emacs leaves .# lock files.
        (self.static / "viewer" / "._state.js").write_bytes(b"\x00\x05\x16\x07")
        (self.static / "css" / ".#base.css").write_text("")
        self.assertEqual(page.build(self.static), (page.ADMIN, page.VIEWER))

    def test_an_unlisted_file_stops_the_build(self):
        for name in ("viewer/extra.js", "admin/setup/extra.js", "css/extra.css"):
            with self.subTest(name):
                (self.static / name).write_text("const unlisted = 1;\n")
                with self.assertRaisesRegex(RuntimeError, "not listed"):
                    page.build(self.static)
                (self.static / name).unlink()


class IconTests(unittest.TestCase):
    def test_every_icon_link_decodes_to_an_image(self):
        """A stray quote inside a data: href cuts the attribute short, and a browser that prefers that icon shows a blank tab."""
        import base64, html.parser, urllib.parse, xml.dom.minidom

        class Links(html.parser.HTMLParser):
            hrefs: list[str] = []

            def handle_starttag(self, tag, attrs):
                a = dict(attrs)
                if tag == "link" and a.get("rel") in ("icon", "apple-touch-icon"):
                    self.hrefs.append(a["href"])

        links = Links()
        links.feed(source("index.html"))
        self.assertEqual(len(links.hrefs), 3)
        for href in links.hrefs:
            head, data = href.split(",", 1)
            if head.endswith(";base64"):
                self.assertTrue(base64.b64decode(data).startswith(b"\x89PNG"), head)
            else:
                self.assertEqual(head, "data:image/svg+xml")
                svg = xml.dom.minidom.parseString(urllib.parse.unquote(data)).documentElement
                self.assertEqual(svg.getAttribute("viewBox"), "0 0 64 64")


class AlbumPageTests(AlbumCase):
    def test_an_album_page_carries_no_admin_code(self):
        status, _, body = self.get(self.link(self.a))
        self.assertEqual(status, 200)
        assert_viewer_page(self, body)


class AdminSeamTests(unittest.TestCase):
    """Viewers get no admin/, so viewer/ may reach into it only where the call runs on the admin's page alone."""

    ALLOWED = {
        # Only after /api/folder says local, which only the admin's page hears.
        ("viewer/sync.js", "startAdmin"),
        # Only once the setup card opened by itself, which startAdmin does.
        ("viewer/events.js", "closeSetup"),
        # Only on a share event, which the server sends to the admin's stream alone.
        ("viewer/events.js", "shareView"),
        ("viewer/events.js", "refreshShare"),
    }

    def test_viewer_code_reaches_admin_code_only_where_allowed(self):
        declared = {m[1] for name in ADMIN_FILES for m in re.finditer(r"^(?:async\s+)?(?:function\*?|const|let|var|class)\s+(\w+)", source(name), re.M)}
        self.assertIn("startAdmin", declared)
        without_text = re.compile(r"//[^\n]*|\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'")
        used = {(name, word) for name in VIEWER_FILES for word in declared if re.search(rf"\b{word}\b", without_text.sub('""', source(name)))}
        self.assertEqual(used, self.ALLOWED)


if __name__ == "__main__":
    unittest.main()
