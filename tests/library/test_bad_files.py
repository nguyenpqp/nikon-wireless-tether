from __future__ import annotations

import io
import logging
import os
import random
import shutil
import struct
import sys
import time
import unittest
import warnings
from pathlib import Path
from unittest import mock

from PIL import Image, ImageOps

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.library import files, photo_library  # noqa: E402
from app.library.model import PREVIEW, THUMB  # noqa: E402
from app.library.watcher import FolderWatcher  # noqa: E402
from tests.support import AppCase, SSEClient, make_jpeg, setUpModule, wait_until  # noqa: E402

LONG_AGO = time.time() - 3600


def too_many_pixels() -> bytes:
    """A whole JPEG whose header claims 200 MP, past what Pillow agrees to decode."""
    data = make_jpeg(seed=9, size=(64, 48))
    sof = data.index(b"\xff\xc0")
    return data[: sof + 5] + struct.pack(">HH", 10000, 20000) + data[sof + 9 :]


def exif_that_breaks_rotation() -> bytes:
    """Camera-written EXIF that Pillow reads but cannot write back when it rotates the photo upright."""
    exif = Image.Exif()
    exif[0x0110] = "NIKON Z5_2"
    exif[0x0112] = 6
    ifd = exif.get_ifd(0x8769)
    ifd[0x829A], ifd[0x829D], ifd[0x8827], ifd[0x920A], ifd[0xA434] = 1 / 250, 2.8, 400, 50.0, "NIKKOR"
    buf = io.BytesIO()
    Image.new("RGB", (300, 200), (200, 80, 40)).save(buf, "JPEG", exif=exif.tobytes())
    base = buf.getvalue()
    start = base.index(b"Exif\x00\x00") + 6
    end = start + len(exif.tobytes())
    rng = random.Random(1)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for _ in range(3000):
            sample = bytearray(base)
            for _ in range(rng.randint(1, 8)):
                sample[rng.randrange(start, end)] = rng.randrange(256)
            try:
                with Image.open(io.BytesIO(sample)) as image:
                    ImageOps.exif_transpose(image)
            except OSError:
                continue
            except Exception:
                return bytes(sample)
    raise AssertionError("no EXIF found that breaks Pillow's rotation; the fuzzing needs a new seed")


class BadFileTests(AppCase):
    def put(self, name: str, data: bytes, mtime: float = LONG_AGO) -> Path:
        path = self.photos_dir / name
        path.write_bytes(data)
        os.utime(path, (mtime, mtime))
        return path

    def listed(self) -> list[str]:
        return [p.name for p in self.library.list()]

    def test_photo_too_large_to_decode_is_listed_and_fails_alone(self):
        """A photo Pillow refuses as a decompression bomb used to drop the viewer's connection with a traceback on every view."""
        self.put("DSC_0001.JPG", make_jpeg(seed=1, size=(60, 40)))
        self.put("DSC_HUGE.JPG", too_many_pixels(), LONG_AGO + 1)
        self.library.scan()

        self.assertEqual(self.listed(), ["DSC_0001.JPG", "DSC_HUGE.JPG"])
        details = self.json_get("/api/photos/DSC_HUGE.JPG")
        self.assertEqual((details["width"], details["exif"]["model"]), (None, None))
        self.assertEqual(self.http_get("/thumbs/DSC_HUGE.JPG")[0], 500)
        self.assertEqual(self.http_get("/previews/DSC_HUGE.JPG")[0], 500)
        self.assertEqual(self.http_get("/photos/DSC_HUGE.JPG")[0], 200, "the camera's file itself is still there to download")
        self.assertEqual(self.http_get("/thumbs/DSC_0001.JPG")[0], 200)

    def test_photo_with_broken_exif_fails_once_and_leaves_no_partial_render(self):
        """Every view decoded such a photo again and left a .tmp behind; one failure is enough until the file changes."""
        path = self.put("DSC_0002.JPG", exif_that_breaks_rotation())
        self.library.scan()

        with self.assertLogs("app", logging.WARNING) as logs:
            statuses = [self.http_get(f"/{kind}/DSC_0002.JPG")[0] for kind in ("thumbs", "previews", "thumbs", "previews")]
            self.json_get("/api/photos/DSC_0002.JPG")
        self.assertEqual(statuses, [500] * 4)
        self.assertEqual(len(logs.records), 1, [r.getMessage() for r in logs.records])
        leftovers = [p.name for kind in (THUMB, PREVIEW) if (self.photos_dir / kind.dir).exists() for p in (self.photos_dir / kind.dir).iterdir()]
        self.assertEqual(leftovers, [])

        path.write_bytes(make_jpeg(seed=2, size=(60, 40)))
        self.assertEqual(self.http_get("/thumbs/DSC_0002.JPG")[0], 200, "a photo fixed in place is read again")

    def test_photo_whose_pixels_are_broken_still_shows_its_details(self):
        """Size and EXIF sit before the image data, so a failed thumbnail must not blank the details panel too."""
        whole = make_jpeg(seed=5, size=(600, 400))
        scan = whole.index(b"\xff\xda")
        self.put("DSC_0003.JPG", whole[: scan + 200] + b"\xff\xd8" * 50 + whole[scan + 400 :])
        self.library.scan()

        self.assertEqual(self.http_get("/thumbs/DSC_0003.JPG")[0], 500)
        details = self.json_get("/api/photos/DSC_0003.JPG")
        self.assertEqual((details["width"], details["exif"]["model"]), (600, "NIKON Z5_2"))

    def test_photo_removed_outside_the_app_leaves_every_open_page(self):
        """FTP mode has no folder watcher, so a photo deleted in Finder stayed listed and its original dropped the connection."""
        self.put("DSC_0001.JPG", make_jpeg(seed=1, size=(60, 40)))
        self.put("DSC_0002.JPG", make_jpeg(seed=2, size=(60, 40)), LONG_AGO + 1)
        self.library.scan()
        self.assertEqual(self.http_get("/thumbs/DSC_0001.JPG")[0], 200)
        sse = SSEClient(self.web.port)
        self.addCleanup(sse.close)

        (self.photos_dir / "DSC_0001.JPG").unlink()
        self.assertEqual(self.http_get("/photos/DSC_0001.JPG")[0], 404)
        name, deleted, _ = sse.events.get(timeout=5)
        self.assertEqual((name, deleted["indexes"], deleted["total"]), ("photos-deleted", [0], 1))
        self.assertEqual(self.listed(), ["DSC_0002.JPG"])
        self.assertFalse((self.photos_dir / THUMB.dir / "DSC_0001.JPG").exists(), "its thumbnail goes with it")

        (self.photos_dir / "DSC_0002.JPG").rename(self.photos_dir / "RENAMED.JPG")
        self.assertEqual(self.http_get("/thumbs/DSC_0002.JPG")[0], 404)
        self.assertEqual(sse.events.get(timeout=5)[0], "photos-deleted")
        self.assertEqual(self.listed(), [])

    def test_details_and_previews_of_a_removed_photo_answer_404(self):
        for route in ("/api/photos/", "/previews/"):
            with self.subTest(route):
                self.put("DSC_0001.JPG", make_jpeg(seed=1, size=(60, 40)))
                self.library.scan()
                (self.photos_dir / "DSC_0001.JPG").unlink()
                self.assertEqual(self.http_get(route + "DSC_0001.JPG")[0], 404)
                self.assertEqual(self.listed(), [])

    def test_photos_on_a_folder_that_went_away_stay_listed(self):
        """An unplugged drive makes every file look gone, and FTP mode never lists the folder again when it comes back."""
        self.put("DSC_0001.JPG", make_jpeg(seed=1, size=(60, 40)))
        self.library.scan()
        moved = self.root / "unplugged"
        self.photos_dir.rename(moved)
        self.assertNotEqual(self.http_get("/thumbs/DSC_0001.JPG")[0], 200)
        self.assertEqual(self.json_get("/api/photos/DSC_0001.JPG")["name"], "DSC_0001.JPG")
        moved.rename(self.photos_dir)
        self.assertEqual(self.listed(), ["DSC_0001.JPG"])
        self.assertEqual(self.http_get("/thumbs/DSC_0001.JPG")[0], 200)

    def test_upload_cut_off_before_this_launch_is_not_kept_as_a_broken_photo(self):
        """A crash or power cut mid-upload leaves a file that can never be shown; it used to be listed as broken for good."""
        whole = make_jpeg(seed=3, size=(600, 400))
        self.put("DSC_0001.JPG", make_jpeg(seed=1, size=(60, 40)))
        self.put("DSC_ZERO.JPG", b"", LONG_AGO + 1)
        self.put("DSC_HALF.JPG", whole[: len(whole) // 2], LONG_AGO + 2)
        self.library.scan()
        self.assertNotIn("DSC_ZERO.JPG", self.listed())

        sse = SSEClient(self.web.port)
        self.addCleanup(sse.close)
        self.assertEqual(self.http_get("/thumbs/DSC_HALF.JPG")[0], 404, "the first look finds no end marker")
        self.assertEqual(sse.events.get(timeout=5)[0], "photos-deleted")
        self.assertEqual(self.listed(), ["DSC_0001.JPG"])
        self.assertTrue((self.photos_dir / "DSC_HALF.JPG").exists(), "the file is the user's, so it is only unlisted")

    def test_camera_sending_an_empty_leftover_again_takes_its_name_back(self):
        """A crash before the first byte reached the disk leaves an empty file; the camera's next try should keep the name, not become DSC_0001-1.JPG."""
        whole = make_jpeg(seed=3, size=(600, 400))
        self.put("DSC_0001.JPG", b"")
        self.upload(self.connect_ftp(), "DSC_0001.JPG", whole)
        self.assertTrue(wait_until(lambda: self.listed() == ["DSC_0001.JPG"]))
        self.assertEqual((self.photos_dir / "DSC_0001.JPG").read_bytes(), whole)

    def test_a_leftover_with_any_bytes_in_it_is_never_replaced(self):
        """A file with no end marker in its tail may still be a whole photo with data after it, and deleting it would lose it."""
        whole = make_jpeg(seed=3, size=(600, 400))
        kept = {"DSC_0001.JPG": whole[: len(whole) // 2], "DSC_0002.JPG": whole + b"trailer"}
        for name, data in kept.items():
            self.put(name, data)
        self.put("DSC_0003.JPG", b"", time.time())
        ftp = self.connect_ftp()
        for name in (*kept, "DSC_0003.JPG"):
            self.upload(ftp, name, whole)
        self.assertTrue(wait_until(lambda: sorted(self.listed()) == ["DSC_0001-1.JPG", "DSC_0002-1.JPG", "DSC_0003-1.JPG"]))
        for name, data in kept.items():
            self.assertEqual((self.photos_dir / name).read_bytes(), data)
        self.assertTrue((self.photos_dir / "DSC_0003.JPG").exists(), "an empty file written during this run may belong to an open upload")

    def test_hidden_upload_is_not_listed_live_either(self):
        """A restart never lists a dot-name file, so the upload must not show it now and lose it then."""
        ftp = self.connect_ftp()
        self.upload(ftp, ".hidden.JPG", make_jpeg(seed=4, size=(60, 40)))
        self.upload(ftp, "DSC_0003.JPG", make_jpeg(seed=4, size=(60, 40)))
        self.assertTrue(wait_until(lambda: self.listed() == ["DSC_0003.JPG"]))
        self.library.scan()
        self.assertEqual(self.listed(), ["DSC_0003.JPG"])

    def test_photo_replaced_by_an_older_copy_gets_a_new_thumbnail(self):
        """Finder keeps a copied file's mtime, so a replacement can be older than the thumbnail made from the photo it replaced."""
        red = Image.new("RGB", (60, 40), (255, 0, 0))
        blue = Image.new("RGB", (60, 40), (0, 0, 255))

        def jpeg(image) -> bytes:
            buf = io.BytesIO()
            image.save(buf, "JPEG")
            return buf.getvalue()

        path = self.put("DSC_0001.JPG", jpeg(red), time.time())
        self.library.scan()
        self.assertEqual(self.http_get("/thumbs/DSC_0001.JPG")[0], 200)
        copy = self.root / "copy.jpg"
        copy.write_bytes(jpeg(blue))
        os.utime(copy, (LONG_AGO, LONG_AGO))
        shutil.copy2(copy, path)

        status, _, body = self.http_get("/thumbs/DSC_0001.JPG")
        self.assertEqual(status, 200)
        self.assertEqual(Image.open(io.BytesIO(body)).convert("RGB").getpixel((5, 5))[2] > 200, True, "the thumb shows the blue copy")


class WatcherBadFileTests(AppCase):
    def test_watcher_keeps_listing_after_a_photo_pillow_refuses(self):
        """The watcher thread died on a decompression bomb, and nothing copied in afterwards was ever listed."""
        watcher = FolderWatcher(self.library, interval=0.05)
        watcher.start()
        self.addCleanup(watcher.stop)
        huge = self.root / "huge.jpg"
        huge.write_bytes(too_many_pixels())
        shutil.copy(huge, self.photos_dir / "DSC_HUGE.JPG")
        self.assertTrue(wait_until(lambda: [p.name for p in self.library.list()] == ["DSC_HUGE.JPG"]))
        (self.photos_dir / "DSC_0001.JPG").write_bytes(make_jpeg(seed=1, size=(60, 40)))
        self.assertTrue(wait_until(lambda: len(self.library.list()) == 2))

    @unittest.skipIf(sys.platform == "win32" or os.geteuid() == 0, "needs a file the user cannot open")
    def test_watcher_warns_once_about_a_file_it_cannot_read(self):
        """It polls every second, so a warning per poll fills the log for as long as the file sits there."""
        locked = self.photos_dir / "DSC_LOCK.JPG"
        locked.write_bytes(make_jpeg(seed=1, size=(60, 40)))
        locked.chmod(0)
        self.addCleanup(locked.chmod, 0o644)
        watcher = FolderWatcher(self.library)
        with self.assertLogs("app.library.watcher", logging.WARNING) as logs:
            for _ in range(5):
                watcher.poll()
        self.assertEqual(len(logs.records), 1)
        self.assertEqual(self.library.list(), [])


class CacheFolderTests(AppCase):
    def test_cache_folders_are_marked_hidden_on_windows(self):
        """Explorer and photo importers ignore the leading dot on Windows, so they would show and import every thumbnail."""
        (self.photos_dir / "DSC_0001.JPG").write_bytes(make_jpeg(seed=1, size=(60, 40)))
        (self.photos_dir / "DSC_0002.JPG").write_bytes(make_jpeg(seed=2, size=(60, 40)))
        self.library.scan()
        (self.photos_dir / THUMB.dir).mkdir()
        attributes = {}
        fake_ctypes = mock.Mock()
        kernel32 = fake_ctypes.windll.kernel32
        kernel32.GetFileAttributesW.side_effect = lambda path: attributes.get(path, 0x10 | 0x1)
        kernel32.SetFileAttributesW.side_effect = lambda path, value: attributes.__setitem__(path, value) or 1
        with mock.patch.object(files, "_WINDOWS", True), mock.patch.object(files, "ctypes", fake_ctypes):
            for name in ("DSC_0001.JPG", "DSC_0002.JPG"):
                for kind in ("thumbs", "previews"):
                    self.assertEqual(self.http_get(f"/{kind}/{name}")[0], 200)
        self.assertEqual({Path(path).name: value for path, value in attributes.items()}, {PREVIEW.dir: 0x13, THUMB.dir: 0x13},
                         "a folder made by an older version is hidden too, and keeps the attributes it had")
        self.assertEqual(kernel32.SetFileAttributesW.call_count, 2, "a folder already hidden is left alone")

    def test_folder_left_behind_keeps_only_a_small_cache(self):
        """Every folder ever opened kept its full thumbnail and preview caps until it was opened again."""
        for i in range(6):
            (self.photos_dir / f"DSC_{i:04d}.JPG").write_bytes(make_jpeg(seed=i))
        self.library.scan()
        for i in range(6):
            self.assertEqual(self.http_get(f"/previews/DSC_{i:04d}.JPG")[0], 200)
        previews = self.photos_dir / PREVIEW.dir
        one = (previews / "DSC_0000.JPG").stat().st_size
        self.library.set_caps({PREVIEW: 10 * one})
        self.assertTrue(wait_until(lambda: len(list(previews.iterdir())) == 6))

        self.library.switch(self.root / "elsewhere")
        self.assertTrue(wait_until(lambda: sum(p.stat().st_size for p in previews.iterdir()) <= 10 * one * photo_library.LEFT_FOLDER_SHARE))
        self.assertLess(len(list(previews.iterdir())), 6)


if __name__ == "__main__":
    unittest.main()
