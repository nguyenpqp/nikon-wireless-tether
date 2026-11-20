from __future__ import annotations

import json
import os
import shutil
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.library.model import PREVIEW  # noqa: E402
from app.library.photo_library import PhotoLibrary  # noqa: E402
from app.server import servers  # noqa: E402
from app.system.netaddr import local_ipv4_addresses  # noqa: E402
from tests.share.case import AlbumCase, request, setUpModule, write_photos  # noqa: E402
from tests.support import wait_until  # noqa: E402


class AlbumBoundaryTests(AlbumCase):
    def test_album_page_and_its_photos(self):
        status, response, body = self.get(self.link(self.a))
        self.assertEqual((status, response.getheader("Content-Type")), (200, "text/html; charset=utf-8"))
        self.assertIn(b"<title>Nikon Tether</title>", body)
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

    def test_a_removed_albums_folder_keeps_only_a_small_cache(self):
        """Nothing serves that folder any more, so it should not keep a full preview cache for good."""
        self.assertEqual(self.get(self.link(self.b, "previews/B_0001.JPG"))[0], 200)
        previews = self.b_dir / PREVIEW.dir
        one = (previews / "B_0001.JPG").stat().st_size
        self.camera.set_caps({PREVIEW: 2 * one})
        self.albums.remove(self.b.id)
        self.assertTrue(wait_until(lambda: not any(previews.iterdir())), "10% of a cap of two previews keeps none")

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

        with mock.patch.object(PhotoLibrary, "scan", refused), self.assertLogs("app.share", "WARNING") as logs:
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


if __name__ == "__main__":
    unittest.main()
