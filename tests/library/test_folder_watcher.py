from __future__ import annotations

import itertools
import os
import shutil
import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.camera.ftp import _TetherHandler  # noqa: E402
from app.library import watcher as watcher_module  # noqa: E402
from app.library.model import RENDITIONS, Added, Deleted  # noqa: E402
from app.library.photo_library import PhotoLibrary  # noqa: E402
from app.library.watcher import FolderWatcher  # noqa: E402
from tests.support import AppCase, make_jpeg, setUpModule, temp_cache, wait_until  # noqa: E402


SAME = (0, 0, 0)
LEFT_MOUNT_POINT = (1, 1, 1)
REMOUNTED = (4, 0, 0)
OTHER_DRIVE = (4, 0, 1)
NO_BIRTH_TIME = (0, 0, None)
OTHER_DRIVE_NO_BIRTH_TIME = (4, 0, None)


class FolderWatcherTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.library = PhotoLibrary(self.dir, temp_cache(self))
        self.library.scan()

    def test_watcher_picks_up_copied_jpeg(self):
        """Fallback path: an external FTP server (IIS) writes into the folder, the viewer only watches."""
        watcher = FolderWatcher(self.library, interval=0.05)
        watcher.start()
        self.addCleanup(watcher.stop)
        sub = self.library.subscribe()
        source = self.dir.parent / f"{self.dir.name}-src.jpg"
        source.write_bytes(make_jpeg(seed=6))
        self.addCleanup(source.unlink)
        shutil.copy(source, self.dir / "DSC_0010.JPG")

        photo = sub.get(timeout=5).photo
        self.assertEqual(photo.name, "DSC_0010.JPG")
        self.assertEqual(self.library.details(photo.name)[1].exif.shutter, "1/250")

    def test_watcher_forgets_files_that_left_before_they_were_whole(self):
        """A copy given up halfway and deleted would otherwise keep its entry for as long as the program runs."""
        watcher = FolderWatcher(self.library)
        half = self.dir / "DSC_0020.JPG"
        half.write_bytes(make_jpeg(seed=7)[:500])
        watcher.poll()
        self.assertIn("DSC_0020.JPG", watcher._last_size)
        half.unlink()
        watcher.poll()
        self.assertEqual(watcher._last_size, {})

    def test_watcher_waits_for_file_to_stop_growing(self):
        """A copy in progress must not be listed half-written."""
        watcher = FolderWatcher(self.library)
        payload = make_jpeg(seed=7)
        target = self.dir / "DSC_0011.JPG"

        target.write_bytes(payload[: len(payload) // 2])
        for _ in range(4):
            watcher.poll()
        self.assertEqual(self.library.list(), [])

        target.write_bytes(payload)
        watcher.poll()
        self.assertEqual(self.library.list(), [], "size changed since the last poll, so not stable yet")
        watcher.poll()
        self.assertEqual([p.name for p in self.library.list()], ["DSC_0011.JPG"])

    def put(self, name: str, seed: int, folder: Path | None = None, age: float = 100) -> Path:
        path = (folder or self.dir) / name
        path.write_bytes(make_jpeg(seed=seed, size=(120, 80)))
        os.utime(path, (time.time() - age,) * 2)
        return path

    def folder_on(self, *offsets_per_stat: tuple[int, int, int]):
        real, offsets = os.stat, itertools.chain(offsets_per_stat, itertools.repeat(offsets_per_stat[-1]))

        def stat(path, *args, **kwargs):
            found = real(path, *args, **kwargs)
            if Path(path) != self.dir:
                return found
            dev, ino, birth = next(offsets)
            return os.stat_result((found.st_mode, found.st_ino + ino, found.st_dev + dev, *tuple(found)[3:]), {"st_birthtime": 0 if birth is None else found.st_birthtime + birth})

        return mock.patch.object(os, "stat", stat)

    def rendered(self, name: str) -> list[Path]:
        source = self.dir / name
        for kind in RENDITIONS:
            with self.library.rendition(source, kind):
                pass
        return self.library.cache.targets(source)

    def test_photos_deleted_from_the_folder_leave_the_listing_in_one_event_with_their_renditions(self):
        """A photo deleted in Finder stayed in every viewer until someone opened it."""
        for i in range(3):
            self.put(f"DSC_000{i}.JPG", seed=30 + i, age=100 - i)
        self.library.scan()
        renditions = self.rendered("DSC_0000.JPG") + self.rendered("DSC_0002.JPG")
        self.assertTrue(all(r.exists() for r in renditions))
        sub = self.library.subscribe()

        (self.dir / "DSC_0000.JPG").unlink()
        (self.dir / "DSC_0002.JPG").unlink()
        FolderWatcher(self.library).poll()

        event = sub.get_nowait()
        self.assertIsInstance(event, Deleted)
        self.assertEqual((event.indexes, event.total), ((0, 2), 1))
        self.assertTrue(sub.empty(), "one batch is one event, so viewers redraw once")
        self.assertEqual([(p.index, p.name) for p in self.library.list()], [(0, "DSC_0001.JPG")])
        self.assertEqual([r for r in renditions if r.exists()], [])

    def test_folder_that_vanishes_keeps_its_listing(self):
        """An unplugged drive comes back, and its photos must still be there when it does."""
        self.put("DSC_0001.JPG", seed=31)
        self.library.scan()
        away = self.dir.parent / f"{self.dir.name}-away"
        self.addCleanup(lambda: away.exists() and away.rename(self.dir))
        watcher = FolderWatcher(self.library, interval=0.02)
        watcher.start()
        self.addCleanup(watcher.stop)

        self.dir.rename(away)
        self.assertTrue(wait_until(lambda: watcher.missing))
        self.assertEqual([p.name for p in self.library.list()], ["DSC_0001.JPG"])

    def test_folder_that_vanishes_after_the_poll_read_it_keeps_its_listing(self):
        self.put("DSC_0001.JPG", seed=31)
        self.library.scan()
        away = self.dir.parent / f"{self.dir.name}-away"
        self.addCleanup(lambda: away.exists() and away.rename(self.dir))

        def unplugged(directory):
            directory.rename(away)
            return []

        with mock.patch.object(watcher_module, "list_jpegs", unplugged):
            FolderWatcher(self.library).poll()
        self.assertEqual([p.name for p in self.library.list()], ["DSC_0001.JPG"])

    def test_mount_point_left_empty_by_a_dropped_share_keeps_the_listing(self):
        """An SMB share that drops leaves its mount point as an empty folder on another disk, and the share comes back."""
        self.put("DSC_0001.JPG", seed=31)
        self.library.scan()
        renditions = self.rendered("DSC_0001.JPG")
        moved = self.dir.parent / f"{self.dir.name}-share"
        moved.mkdir()
        self.addCleanup(shutil.rmtree, moved)
        shutil.move(self.dir / "DSC_0001.JPG", moved / "DSC_0001.JPG")
        watcher = FolderWatcher(self.library)

        with self.folder_on(LEFT_MOUNT_POINT):
            watcher.poll()
        self.assertEqual([p.name for p in self.library.list()], ["DSC_0001.JPG"])
        self.assertTrue(all(r.exists() for r in renditions), "its thumbnail and preview wait for the share too")

        self.put("DSC_0101.JPG", seed=32)
        with self.folder_on(LEFT_MOUNT_POINT):
            watcher.poll()
            watcher.poll()
        self.assertEqual([p.name for p in self.library.list()], ["DSC_0001.JPG", "DSC_0101.JPG"], "the next shot lands in the mount point")

    def test_another_drive_whose_folder_has_the_same_inode_keeps_the_listing(self):
        """Inodes are numbered per drive, so the first folder made on two drives of one kind has the same one."""
        self.put("DSC_0001.JPG", seed=31)
        self.library.scan()
        renditions = self.rendered("DSC_0001.JPG")
        unplugged = self.dir.parent / f"{self.dir.name}-unplugged"
        unplugged.mkdir()
        self.addCleanup(shutil.rmtree, unplugged)
        shutil.move(self.dir / "DSC_0001.JPG", unplugged / "DSC_0001.JPG")

        with self.folder_on(OTHER_DRIVE):
            FolderWatcher(self.library).poll()
        self.assertEqual([p.name for p in self.library.list()], ["DSC_0001.JPG"])
        self.assertTrue(all(r.exists() for r in renditions))

    def test_another_drive_whose_folder_has_no_birth_time_keeps_the_listing(self):
        """An ExFAT or FAT32 root has none, and the root of two such drives has the same inode."""
        self.put("DSC_0001.JPG", seed=31)
        with self.folder_on(NO_BIRTH_TIME):
            self.library.scan()
        (self.dir / "DSC_0001.JPG").unlink()

        with self.folder_on(OTHER_DRIVE_NO_BIRTH_TIME):
            FolderWatcher(self.library).poll()
        self.assertEqual([p.name for p in self.library.list()], ["DSC_0001.JPG"])

    def test_share_that_drops_or_returns_while_the_poll_reads_it_keeps_the_listing(self):
        self.put("DSC_0001.JPG", seed=31)
        self.library.scan()
        (self.dir / "DSC_0001.JPG").unlink()
        for disks in ([SAME, LEFT_MOUNT_POINT], [LEFT_MOUNT_POINT, SAME]):
            with self.subTest(disks=disks), self.folder_on(*disks):
                FolderWatcher(self.library).poll()
            self.assertEqual([p.name for p in self.library.list()], ["DSC_0001.JPG"])

    def test_photo_deleted_after_the_drive_is_plugged_back_in_on_a_new_disk_number_leaves_the_listing(self):
        for i in range(2):
            self.put(f"DSC_000{i}.JPG", seed=31 + i, age=100 - i)
        self.library.scan()
        away = self.dir.parent / f"{self.dir.name}-away"
        self.addCleanup(lambda: away.exists() and away.rename(self.dir))
        watcher = FolderWatcher(self.library)

        self.dir.rename(away)
        with self.assertRaises(OSError):
            watcher.poll()
        self.assertEqual([p.name for p in self.library.list()], ["DSC_0000.JPG", "DSC_0001.JPG"])

        away.rename(self.dir)
        (self.dir / "DSC_0000.JPG").unlink()
        with self.folder_on(REMOUNTED):
            watcher.poll()
        self.assertEqual([p.name for p in self.library.list()], ["DSC_0001.JPG"])

    def test_photo_renamed_only_in_case_is_listed_once_under_its_new_name(self):
        """On a disk that ignores case the old name still opens the file, and the viewer showed the photo twice for good."""
        self.put("DSC_0001.JPG", seed=31)
        if not (self.dir / "dsc_0001.jpg").exists():
            self.skipTest("only a disk that ignores case keeps the old name working")
        self.library.scan()
        (self.dir / "DSC_0001.JPG").rename(self.dir / "dsc_0001.jpg")
        watcher = FolderWatcher(self.library)
        watcher.poll()
        watcher.poll()
        self.assertEqual([p.name for p in self.library.list()], ["dsc_0001.jpg"])

    def test_folder_switch_mid_poll_moves_no_file_and_keeps_the_new_listing(self):
        """The poll read the old folder; a photo copied there stays the user's, and nothing in it speaks for the new folder."""
        self.put("DSC_0001.JPG", seed=31)
        self.library.scan()
        copied = self.put("DSC_0002.JPG", seed=32)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        new_dir = Path(tmp.name)
        self.put("DSC_0001.JPG", seed=33, folder=new_dir)
        watcher = FolderWatcher(self.library)
        watcher.poll()
        (self.dir / "DSC_0001.JPG").unlink()
        sub = self.library.subscribe()

        marker = watcher_module.has_jpeg_end_marker

        def switched_first(path):
            self.library.switch(new_dir)
            return marker(path)

        with mock.patch.object(watcher_module, "has_jpeg_end_marker", switched_first):
            watcher.poll()

        self.assertTrue(copied.exists())
        self.assertFalse((new_dir / "DSC_0002.JPG").exists())
        self.assertEqual([p.name for p in self.library.list()], ["DSC_0001.JPG"])
        events = []
        while not sub.empty():
            events.append(sub.get_nowait())
        self.assertEqual([type(e) for e in events if isinstance(e, (Added, Deleted))], [])

    def test_listed_photo_finished_later_by_another_ftp_server_is_announced_in_its_place(self):
        """With --no-ftp the folder is listed while another server may still be writing a photo it resumes later; viewers must not keep the cut-off copy."""
        payload = make_jpeg(seed=8, taken=datetime(2026, 11, 20, 9, 30))
        target = self.dir / "DSC_0012.JPG"
        target.write_bytes(payload[: len(payload) // 2])
        os.utime(target, (time.time() - 3600,) * 2)
        self.library.scan()
        [cut] = self.library.list()
        sub = self.library.subscribe()
        watcher = FolderWatcher(self.library)
        for _ in range(3):
            watcher.poll()
        self.assertTrue(sub.empty(), "a file that stays cut off is no news")

        target.write_bytes(payload)
        watcher.poll()
        watcher.poll()

        [photo] = self.library.list()
        self.assertEqual(sub.get_nowait().photo, photo)
        self.assertTrue(sub.empty())
        self.assertEqual((photo.index, photo.bytes), (cut.index, len(payload)), "viewers keep their place, so the photo keeps its index")
        self.assertNotEqual(photo.version, cut.version, "image URLs carry the version, and browsers cache them for good")
        self.assertEqual(self.library.details(photo.name)[1].exif.model, "NIKON Z5_2")


class FtpWithWatcherTests(AppCase):
    def test_upload_watched_as_it_arrives_is_announced_once(self):
        """The camera writes under the final name, so the watcher sees every upload grow; viewers must still get one photo."""
        watcher = FolderWatcher(self.library, interval=0.01)
        watcher.start()
        self.addCleanup(watcher.stop)
        sub = self.library.subscribe()
        payload = make_jpeg(seed=9)
        received = _TetherHandler.on_file_received

        def after_the_watcher(handler, file):
            self.assertTrue(wait_until(lambda: self.library.has(Path(file).name)))
            received(handler, file)

        patcher = mock.patch.object(_TetherHandler, "on_file_received", after_the_watcher)
        patcher.start()
        self.addCleanup(patcher.stop)
        ftp = self.connect_ftp()
        ftp.voidcmd("TYPE I")
        with ftp.transfercmd("STOR DSC_0100.JPG") as conn:
            step = len(payload) // 4
            for start in range(0, len(payload), step):
                conn.sendall(payload[start : start + step])
                # Long enough for the watcher to find the half-written file the same size twice.
                time.sleep(0.1)
        ftp.voidresp()

        self.assertTrue(wait_until(lambda: self.library.has("DSC_0100.JPG")))
        time.sleep(0.2)
        added = []
        while not sub.empty():
            event = sub.get_nowait()
            if isinstance(event, Added):
                added.append(event.photo.bytes)
        self.assertEqual(added, [len(payload)])
        self.assertEqual([p.name for p in self.library.list()], ["DSC_0100.JPG"])


if __name__ == "__main__":
    unittest.main()
