from __future__ import annotations

import os
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.library.photo_library import PhotoLibrary  # noqa: E402
from app.library.watcher import FolderWatcher  # noqa: E402
from tests.support import AppCase, SSEClient, make_jpeg, setUpModule, wait_until  # noqa: E402

BASE = datetime.now().replace(microsecond=0) - timedelta(hours=1)


def at(seconds: float) -> datetime:
    return BASE + timedelta(seconds=seconds)


class CaptureOrderTests(AppCase):
    def ftp_upload(self, name: str, payload: bytes) -> None:
        self.upload(self.connect_ftp(), name, payload)
        self.assertTrue(wait_until(lambda: any(p.name == name and p.bytes == len(payload) for p in self.library.list())))

    def copy_by_hand(self, name: str, payload: bytes, mtime: datetime) -> None:
        path = self.photos_dir / name
        path.write_bytes(payload)
        os.utime(path, (mtime.timestamp(),) * 2)
        watcher = FolderWatcher(self.library)
        watcher.poll()
        watcher.poll()
        self.assertIn((name, len(payload)), [(p.name, p.bytes) for p in self.library.list()])

    def listing(self, library: PhotoLibrary) -> list[tuple[str, float, str]]:
        return [(p.name, p.taken, p.version) for p in library.list()]

    def test_photos_keep_their_order_after_a_restart_however_they_arrived(self):
        """The order is by when each photo was taken; if arrivals were placed by when they came, a restart would reshuffle the grid under the viewer."""
        self.ftp_upload("DSC_0010.JPG", make_jpeg(seed=1, taken=at(0)))
        self.ftp_upload("DSC_0012.JPG", make_jpeg(seed=2, taken=at(10)))
        self.copy_by_hand("OLD_0001.JPG", make_jpeg(seed=3, taken=at(-86400)), mtime=at(-86400))
        self.ftp_upload("DSC_0021.JPG", make_jpeg(seed=4, taken=at(5)))
        self.ftp_upload("DSC_0020.JPG", make_jpeg(seed=5, taken=at(5)))
        self.ftp_upload("NOEXIF.JPG", make_jpeg(seed=6))
        self.copy_by_hand("DSC_0010.JPG", make_jpeg(seed=7, size=(1000, 700), taken=at(20)), mtime=at(20))

        before = self.listing(self.library)
        self.assertEqual([name for name, _, _ in before], ["OLD_0001.JPG", "DSC_0020.JPG", "DSC_0021.JPG", "DSC_0012.JPG", "DSC_0010.JPG", "NOEXIF.JPG"])
        self.assertEqual(before[0][1], at(-86400).timestamp(), "the date shown is when the photo was taken, not when it was copied")
        self.assertEqual(before[-1][1], (self.photos_dir / "NOEXIF.JPG").stat().st_mtime, "without a capture time, the file's own time stands in")

        for restart in ("first", "second"):
            with self.subTest(restart):
                again = PhotoLibrary(self.photos_dir, self.library.cache)
                again.scan()
                self.assertEqual(self.listing(again), before)

    def scan(self, *shots: tuple[str, float]) -> str:
        for name, seconds in shots:
            (self.photos_dir / name).write_bytes(make_jpeg(seed=int(seconds), size=(120, 80), taken=at(seconds)))
        self.library.scan()
        return self.json_get("/api/photos")["epoch"]

    def test_a_newer_shot_is_appended_under_the_same_listing(self):
        """Pages add it from the event alone; a new epoch here would make every viewer reload its listing for each shot."""
        epoch = self.scan(("DSC_0001.JPG", 0), ("DSC_0002.JPG", 10))
        sse = SSEClient(self.web.port)
        self.addCleanup(sse.close)

        self.ftp_upload("DSC_0003.JPG", make_jpeg(seed=20, size=(120, 80), taken=at(20)))
        name, added, _ = sse.events.get(timeout=5)
        self.assertEqual((name, added["name"], added["index"], added["epoch"]), ("photo-added", "DSC_0003.JPG", 2, epoch))
        self.assertEqual(self.json_get("/api/photos")["epoch"], epoch)

    def test_an_older_hand_copy_is_inserted_where_it_was_taken_under_a_new_listing(self):
        """The photos after it move up one, so a page renumbers what it holds from the event alone and keeps its place."""
        epoch = self.scan(("DSC_0001.JPG", 0), ("DSC_0003.JPG", 30), ("DSC_0004.JPG", 40))
        sse = SSEClient(self.web.port)
        self.addCleanup(sse.close)

        self.copy_by_hand("OLD_0002.JPG", make_jpeg(seed=20, size=(120, 80), taken=at(20)), mtime=datetime.now())
        listed = self.json_get("/api/photos")
        self.assertEqual([p["name"] for p in listed["photos"]], ["DSC_0001.JPG", "OLD_0002.JPG", "DSC_0003.JPG", "DSC_0004.JPG"])
        self.assertEqual([p["index"] for p in listed["photos"]], [0, 1, 2, 3])
        self.assertNotEqual(listed["epoch"], epoch, "indexes from 1 on moved, so pages of the old listing must not be mixed in")
        name, inserted, _ = sse.events.get(timeout=5)
        self.assertEqual(name, "photo-inserted", "a page shows only a photo newer than all as new")
        self.assertEqual((inserted["name"], inserted["index"], inserted["epoch"], inserted["next_epoch"], inserted["total"]), ("OLD_0002.JPG", 1, epoch, listed["epoch"], 4))

    def test_a_photo_saved_again_leaves_and_comes_back_where_its_new_capture_time_puts_it(self):
        """Pages hold photos by index, so a saved-over file is announced as gone and then as a new photo, in capture order."""
        epoch = self.scan(("A.JPG", 0), ("B.JPG", 10), ("C.JPG", 20))
        sse = SSEClient(self.web.port)
        self.addCleanup(sse.close)

        self.copy_by_hand("A.JPG", make_jpeg(seed=11, size=(1000, 700), taken=at(15)), mtime=at(15))
        name, deleted, _ = sse.events.get(timeout=5)
        self.assertEqual((name, deleted["indexes"], deleted["epoch"], deleted["total"]), ("photos-deleted", [0], epoch, 2))
        name, inserted, _ = sse.events.get(timeout=5)
        self.assertEqual((name, inserted["name"], inserted["index"], inserted["epoch"], inserted["total"]),
                         ("photo-inserted", "A.JPG", 1, deleted["next_epoch"], 3))
        self.assertEqual([p["name"] for p in self.json_get("/api/photos")["photos"]], ["B.JPG", "A.JPG", "C.JPG"])

        self.copy_by_hand("C.JPG", make_jpeg(seed=21, size=(1000, 700), taken=at(25)), mtime=at(25))
        self.assertEqual(sse.events.get(timeout=5)[0], "photos-deleted")
        name, added, _ = sse.events.get(timeout=5)
        self.assertEqual((name, added["name"], added["index"]), ("photo-added", "C.JPG", 2))

    def test_shots_of_the_same_second_keep_the_order_they_were_taken_in(self):
        """A burst fills a second with frames, and a file counter that wraps mid-burst names the later frame lower."""
        (self.photos_dir / "DSC_0031.JPG").write_bytes(make_jpeg(seed=31, size=(120, 80), taken=at(5).replace(microsecond=200_000)))
        (self.photos_dir / "DSC_0030.JPG").write_bytes(make_jpeg(seed=30, size=(120, 80), taken=at(5).replace(microsecond=700_000)))
        self.scan(("A.JPG", 0), ("B.JPG", 10))
        self.assertEqual([p.name for p in self.library.list()], ["A.JPG", "DSC_0031.JPG", "DSC_0030.JPG", "B.JPG"])

    def test_a_photo_dated_beyond_what_this_pc_can_place_is_listed_by_its_file_time(self):
        """The camera writes whatever its clock says; one such date stopped the whole folder from listing, and the photo from arriving."""
        (self.photos_dir / "Y0001.JPG").write_bytes(make_jpeg(seed=1, taken=datetime(1, 1, 1)))
        self.library.scan()
        self.ftp_upload("Y0001-FTP.JPG", make_jpeg(seed=9, taken=datetime(1, 1, 1)))
        names = ("Y0001.JPG", "Y0001-FTP.JPG")
        self.assertEqual({p.name: p.taken for p in self.library.list()}, {name: (self.photos_dir / name).stat().st_mtime for name in names})


if __name__ == "__main__":
    unittest.main()
