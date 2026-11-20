from __future__ import annotations

import ftplib
import http.client
import re
import io
import json
import os
import socket
import struct
import sys
import time
import unittest
from pathlib import Path

from PIL import Image, ImageCms

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.library.model import RENDITIONS  # noqa: E402
from tests.support import AppCase, SSEClient, make_jpeg, setUpModule, wait_until  # noqa: E402


OLD_CACHE_FOLDERS = (".thumbs", ".previews")

class CameraUploadTests(AppCase):
    def test_upload_reaches_browser_with_exif_and_images(self):
        """The whole point: a PASV upload shows up on connected viewers without a reload."""
        payload = make_jpeg(seed=1)
        sse = SSEClient(self.web.port)
        self.addCleanup(sse.close)
        ftp = self.connect_ftp()

        self.upload(ftp, "DSC_0001.JPG", payload)
        stored_at = time.perf_counter()
        name, photo, received_at = sse.events.get(timeout=5)
        latency_ms = (received_at - stored_at) * 1000
        print(f"\nSTOR returned -> SSE photo-added: {latency_ms:+.1f} ms (negative = event beat the 226 reply)")

        self.assertEqual(name, "photo-added")
        self.assertEqual(photo["name"], "DSC_0001.JPG")

        status, ctype, body = self.http_get("/api/photos")
        listed = json.loads(body)["photos"]
        self.assertEqual((status, [p["name"] for p in listed]), (200, ["DSC_0001.JPG"]))
        self.assertEqual((listed[0]["index"], listed[0]["bytes"]), (0, len(payload)))
        status, _, body = self.http_get("/api/photos/DSC_0001.JPG")
        details = json.loads(body)
        self.assertEqual(
            details["exif"],
            {
                "model": "NIKON Z5_2",
                "lens": "NIKKOR Z 50mm f/1.8 S",
                "shutter": "1/250",
                "aperture": "f/2.8",
                "iso": 400,
                "focal_length": "50mm",
            },
        )
        self.assertEqual((details["width"], details["height"], details["bytes"]), (1200, 800, len(payload)))

        status, ctype, body = self.http_get("/photos/DSC_0001.JPG")
        self.assertEqual((status, ctype, body), (200, "image/jpeg", payload))

        status, ctype, body = self.http_get("/thumbs/DSC_0001.JPG")
        self.assertEqual((status, ctype), (200, "image/jpeg"))
        with Image.open(io.BytesIO(body)) as thumb:
            self.assertEqual(max(thumb.size), 320)

    def test_same_name_upload_gets_suffix_and_keeps_original(self):
        """Camera counters restart after a card format; the earlier shot must survive."""
        first, second = make_jpeg(seed=1), make_jpeg(seed=2)
        ftp = self.connect_ftp()
        self.upload(ftp, "DSC_0001.JPG", first)
        self.upload(ftp, "DSC_0001.JPG", second)

        self.assertTrue(wait_until(lambda: len(self.library.list()) == 2))
        self.assertEqual((self.photos_dir / "DSC_0001.JPG").read_bytes(), first)
        self.assertEqual((self.photos_dir / "DSC_0001-1.JPG").read_bytes(), second)
        self.assertEqual(
            sorted(p.name for p in self.library.list()), ["DSC_0001-1.JPG", "DSC_0001.JPG"]
        )

    def test_aborted_upload_never_reaches_library(self):
        """A half-written JPEG would show a grey, broken frame in the viewer."""
        payload = make_jpeg(seed=3, size=(2400, 1600))
        for how in ("clean close", "connection reset", "ABOR"):
            with self.subTest(how):
                ftp = self.connect_ftp()
                data_sock = ftp.transfercmd("STOR DSC_ABORT.JPG")
                data_sock.sendall(payload[: len(payload) // 2])
                if how == "ABOR":
                    ftp.sock.sendall(b"ABOR\r\n")
                    time.sleep(0.3)
                if how == "connection reset":
                    data_sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                data_sock.close()
                try:
                    ftp.voidresp()
                except ftplib.Error:
                    pass
                target = self.photos_dir / "DSC_ABORT.JPG"
                self.assertTrue(wait_until(lambda: not target.exists()), "partial file left on disk")
                self.assertEqual(self.library.list(), [])

    def test_non_jpeg_upload_is_kept_but_not_listed(self):
        """Sidecar files from the camera must not break the viewer."""
        ftp = self.connect_ftp()
        self.upload(ftp, "NOTE.TXT", b"hello")
        self.upload(ftp, "DSC_0002.JPG", make_jpeg(seed=4))
        self.assertTrue(wait_until(lambda: len(self.library.list()) == 1))
        self.assertEqual((self.photos_dir / "NOTE.TXT").read_bytes(), b"hello")
        self.assertEqual([p.name for p in self.library.list()], ["DSC_0002.JPG"])

    def test_portrait_orientation_swaps_reported_size(self):
        """The viewer sizes 1:1 zoom from width and height, which must match what the browser draws."""
        ftp = self.connect_ftp()
        self.upload(ftp, "DSC_0003.JPG", make_jpeg(seed=5, size=(1200, 800), orientation=6))
        self.assertTrue(wait_until(lambda: len(self.library.list()) == 1))
        details = self.json_get("/api/photos/DSC_0003.JPG")
        self.assertEqual((details["width"], details["height"]), (800, 1200))

    def test_preview_has_a_1500px_long_edge_drawn_as_the_photo_is_shown(self):
        """The large view swaps the preview in at the photo's own layout, so it must keep the ratio and the orientation."""
        ftp = self.connect_ftp()
        cases = [("DSC_0004.JPG", None, (1500, 1000)), ("DSC_0005.JPG", 6, (1000, 1500))]
        for name, orientation, expected in cases:
            self.upload(ftp, name, make_jpeg(seed=6, size=(3000, 2000), orientation=orientation))
        self.assertTrue(wait_until(lambda: len(self.library.list()) == 2))
        for name, _, expected in cases:
            with self.subTest(name):
                status, ctype, body = self.http_get(f"/previews/{name}")
                self.assertEqual((status, ctype), (200, "image/jpeg"))
                with Image.open(io.BytesIO(body)) as preview:
                    self.assertEqual(preview.size, expected)

    def test_preview_and_thumb_keep_the_photos_colour_profile(self):
        """An Adobe RGB photo read without its profile is drawn as sRGB, so its colours would jump when the full photo replaces the preview."""
        profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        source = Image.open(io.BytesIO(make_jpeg(seed=9, size=(3000, 2000))))
        buf = io.BytesIO()
        source.save(buf, "JPEG", quality=90, exif=source.getexif(), icc_profile=profile)
        self.upload(self.connect_ftp(), "DSC_0008.JPG", buf.getvalue())
        self.assertTrue(wait_until(lambda: self.library.has("DSC_0008.JPG")))
        for route in ("/previews/", "/thumbs/"):
            with self.subTest(route):
                _, _, body = self.http_get(f"{route}DSC_0008.JPG")
                with Image.open(io.BytesIO(body)) as rendered:
                    self.assertEqual(rendered.info.get("icc_profile"), profile)

    def test_photo_from_the_camera_is_rendered_before_anyone_opens_it(self):
        """The viewer opens the newest shot at once, so its thumb and preview must not wait for the first request."""
        self.upload(self.connect_ftp(), "DSC_0007.JPG", make_jpeg(seed=8, size=(3000, 2000)))
        rendered = [self.rendition_path(kind, "DSC_0007.JPG") for kind in RENDITIONS]
        self.assertTrue(wait_until(lambda: all(p.exists() for p in rendered), timeout=10))

    def test_preview_is_cached_for_a_few_hours_not_for_good(self):
        """Stepping back to a photo must not fetch its preview again, but a long shoot must not pile photos up in the browser for good."""
        self.upload(self.connect_ftp(), "DSC_0006.JPG", make_jpeg(seed=7))
        self.assertTrue(wait_until(lambda: self.library.has("DSC_0006.JPG")))
        conn = http.client.HTTPConnection("127.0.0.1", self.web.port, timeout=10)
        self.addCleanup(conn.close)
        conn.request("GET", "/previews/DSC_0006.JPG?v=1")
        response = conn.getresponse()
        response.read()
        self.assertEqual(response.status, 200)
        cache = response.getheader("Cache-Control")
        self.assertNotIn("immutable", cache)
        self.assertIn("private", cache)
        max_age = int(re.search(r"max-age=(\d+)", cache).group(1))
        self.assertTrue(0 < max_age <= 6 * 3600, cache)


class FtpIntegrityTests(AppCase):
    def add_photo(self, ftp: ftplib.FTP, name: str = "DSC_0001.JPG", seed: int = 1) -> bytes:
        payload = make_jpeg(seed=seed)
        self.upload(ftp, name, payload)
        self.assertTrue(wait_until(lambda: self.library.has(name)))
        return payload

    def test_cache_folders_older_versions_left_cannot_be_written_or_entered(self):
        """Older versions served a thumb or preview from these folders, and they stay for the user to remove, so the camera must not fill them."""
        ftp = self.connect_ftp()
        self.add_photo(ftp)
        for folder in OLD_CACHE_FOLDERS:
            with self.subTest(folder):
                (self.photos_dir / folder).mkdir()
                (self.photos_dir / folder / "DSC_0001.JPG").write_bytes(b"left by an older version")
                targets = [f"{folder}/DSC_0001.JPG", f"/{folder}/DSC_0001.JPG", f"sub/../{folder}/DSC_0001.JPG"]
                if os.name == "nt":
                    targets += [f"{folder.upper()}/DSC_0001.JPG", f"{folder}./DSC_0001.JPG"]
                for target in targets:
                    with self.subTest(target):
                        with self.assertRaises(ftplib.error_perm) as ctx:
                            self.upload(ftp, target, b"planted")
                        self.assertTrue(str(ctx.exception).startswith("550"))
                with self.assertRaises(ftplib.error_perm):
                    ftp.sendcmd(f"STOU {folder}/x")
                with self.assertRaises(ftplib.error_perm):
                    ftp.cwd(folder)
                self.assertEqual(sorted(p.name for p in (self.photos_dir / folder).iterdir()), ["DSC_0001.JPG"])
                self.assertEqual((self.photos_dir / folder / "DSC_0001.JPG").read_bytes(), b"left by an older version")

    def test_cache_folders_older_versions_used_cannot_be_created(self):
        ftp = self.connect_ftp()
        for folder in OLD_CACHE_FOLDERS:
            with self.subTest(folder):
                with self.assertRaises(ftplib.error_perm):
                    ftp.mkd(folder)
                self.assertFalse((self.photos_dir / folder).exists())

    def test_resume_never_rewrites_a_photo_already_in_the_library(self):
        """REST + STOR overwrites bytes in place, which would swap a shot the viewer already shows."""
        ftp = self.connect_ftp()
        original = self.add_photo(ftp)
        for name in ["DSC_0001.JPG", "dsc_0001.jpg", "DSC_0001.JPG::$DATA", "DSC_00~1.JPG", "NEW.TXT"]:
            with self.subTest(name):
                with self.assertRaises(ftplib.error_perm) as ctx:
                    ftp.storbinary(f"STOR {name}", io.BytesIO(b"overwritten"), rest=5)
                self.assertTrue(str(ctx.exception).startswith("550"))
        self.assertEqual((self.photos_dir / "DSC_0001.JPG").read_bytes(), original)

    def test_stream_syntax_cannot_write_into_an_existing_photo(self):
        """On NTFS "x.jpg:s" targets a hidden stream of x.jpg, a path the no-overwrite check never sees."""
        ftp = self.connect_ftp()
        original = self.add_photo(ftp)
        for name in ["DSC_0001.JPG:evil", "DSC_0001.JPG::$DATA"]:
            with self.subTest(name):
                with self.assertRaises(ftplib.error_perm):
                    ftp.storbinary(f"STOR {name}", io.BytesIO(b"overwritten"))
        self.assertEqual((self.photos_dir / "DSC_0001.JPG").read_bytes(), original)
        self.assertEqual(sorted(p.name for p in self.photos_dir.iterdir() if p.is_file()), ["DSC_0001.JPG"])


if __name__ == "__main__":
    unittest.main()
