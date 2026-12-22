from __future__ import annotations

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
from app.library.model import RENDITIONS, Added, Deleted, FolderChanged  # noqa: E402
from app.library.photo_library import PhotoLibrary  # noqa: E402
from app.library.watcher import FolderWatcher  # noqa: E402
from tests.support import AppCase, make_jpeg, setUpModule, temp_cache, wait_until  # noqa: E402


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

    def test_a_photo_with_bytes_after_its_end_is_listed_once_it_has_long_been_still(self):
        """Its picture is whole before the rest has arrived, so listing it at once would show viewers a photo that then leaves and comes back."""
        (self.dir / "DSC_0013.JPG").write_bytes(make_jpeg(seed=7) + b"data behind the picture" * 10)
        self.library.scan()
        watcher = FolderWatcher(self.library)
        for _ in range(4):
            watcher.poll()
        self.assertEqual(self.library.list(), [], "it may still be arriving")
        with mock.patch.object(watcher_module, "STILL_ARRIVING_SECONDS", 0):
            watcher = FolderWatcher(self.library)
            for _ in range(3):
                watcher.poll()
        self.assertEqual([p.name for p in self.library.list()], ["DSC_0013.JPG"])

    def test_a_cut_photo_is_searched_once(self):
        """The search reads far into the file, and a cut photo may lie in the folder for the whole shoot."""
        payload = make_jpeg(seed=7)
        (self.dir / "DSC_0014.JPG").write_bytes(payload[: len(payload) // 2])
        self.enterContext(mock.patch.object(watcher_module, "STILL_ARRIVING_SECONDS", 0))
        watcher = FolderWatcher(self.library)
        with mock.patch.object(watcher_module, "is_whole_jpeg", wraps=watcher_module.is_whole_jpeg) as search:
            for _ in range(6):
                watcher.poll()
        self.assertEqual(search.call_count, 1)
        self.assertEqual(self.library.list(), [])

    def test_a_photo_completed_without_a_new_size_or_time_is_listed(self):
        """Some copy tools set the full size first, and some drives keep times in steps of two seconds."""
        self.enterContext(mock.patch.object(watcher_module, "STILL_ARRIVING_SECONDS", 0))
        payload = make_jpeg(seed=7)
        target = self.dir / "DSC_0015.JPG"
        target.write_bytes(payload[: len(payload) // 2].ljust(len(payload), b"\0"))
        os.utime(target, (1000, 1000))
        watcher = FolderWatcher(self.library)
        for _ in range(5):
            watcher.poll()
        self.assertEqual(self.library.list(), [])
        target.write_bytes(payload)
        os.utime(target, (1000, 1000))
        watcher.poll()
        self.assertEqual([p.name for p in self.library.list()], ["DSC_0015.JPG"])

    def put(self, name: str, seed: int, folder: Path | None = None, age: float = 100) -> Path:
        path = (folder or self.dir) / name
        path.write_bytes(make_jpeg(seed=seed, size=(120, 80)))
        os.utime(path, (time.time() - age,) * 2)
        return path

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

    def test_photo_edited_in_place_is_listed_again_with_its_new_version(self):
        path = self.put("DSC_0001.JPG", seed=31)
        self.library.scan()
        before = self.library.list()[0]
        data = bytearray(path.read_bytes())
        data[len(data) // 2] ^= 0xFF
        path.write_bytes(data)
        sub = self.library.subscribe()
        watcher = FolderWatcher(self.library)

        watcher.poll()
        watcher.poll()

        self.assertIsInstance(sub.get_nowait(), Deleted)
        event = sub.get_nowait()
        self.assertIsInstance(event, Added)
        self.assertEqual((event.photo.index, event.photo.bytes), (before.index, before.bytes))
        self.assertNotEqual(event.photo.version, before.version)
        self.assertEqual(self.library.list(), [event.photo])

    def test_folder_that_vanishes_is_missing_with_nothing_listed_and_is_not_made_again(self):
        self.put("DSC_0001.JPG", seed=31)
        self.library.scan()
        away = self.dir.parent / f"{self.dir.name}-away"
        self.addCleanup(lambda: away.exists() and away.rename(self.dir))
        told = []
        self.library.on_missing = told.append
        sub = self.library.subscribe()
        watcher = FolderWatcher(self.library, interval=0.02)
        watcher.start()
        self.addCleanup(watcher.stop)

        self.dir.rename(away)
        self.assertTrue(wait_until(lambda: self.library.missing))
        self.assertEqual(self.library.list(), [])
        self.assertIsInstance(sub.get(timeout=1), FolderChanged, "open pages list the folder again and find it empty")
        self.assertEqual(told, [True])
        time.sleep(0.1)
        self.assertFalse(self.dir.exists())
        self.assertTrue((away / "DSC_0001.JPG").exists(), "the files are the user's")

    def test_folder_that_comes_back_stays_missing_until_it_is_read_again(self):
        self.put("DSC_0001.JPG", seed=31)
        self.library.scan()
        away = self.dir.parent / f"{self.dir.name}-away"
        self.addCleanup(lambda: away.exists() and away.rename(self.dir))
        told = []
        self.library.on_missing = told.append
        watcher = FolderWatcher(self.library)
        self.dir.rename(away)
        watcher.poll()
        away.rename(self.dir)

        watcher.poll()
        watcher.poll()
        self.assertTrue(self.library.missing)
        self.assertEqual(self.library.list(), [])

        self.library.switch(self.dir)
        self.assertFalse(self.library.missing)
        self.assertEqual([p.name for p in self.library.list()], ["DSC_0001.JPG"])
        self.assertEqual(told, [True, False])

    def test_reading_a_folder_still_missing_again_keeps_it_missing(self):
        away = self.dir.parent / f"{self.dir.name}-away"
        self.addCleanup(lambda: away.exists() and away.rename(self.dir))
        self.dir.rename(away)
        FolderWatcher(self.library).poll()

        with self.assertRaises(OSError):
            self.library.switch(self.dir)
        self.assertTrue(self.library.missing)
        self.assertFalse(self.dir.exists())

    def test_one_entry_that_cannot_be_read_leaves_the_folder_in_use(self):
        self.put("DSC_0001.JPG", seed=31)
        self.library.scan()
        for name in ("notes", "DSC_0002.JPG"):
            (self.dir / name).symlink_to(self.dir / name)
        FolderWatcher(self.library).poll()
        self.assertEqual(([p.name for p in self.library.list()], self.library.missing), (["DSC_0001.JPG"], False))

    def test_folder_left_while_its_poll_stalls_going_missing_leaves_the_new_folder_in_use(self):
        """A stalled drive is when the user picks another folder, and the stalled poll failing then must not stop the camera on the new one."""
        other = tempfile.TemporaryDirectory()
        self.addCleanup(other.cleanup)
        new = Path(other.name)

        def stalled(directory):
            self.library.switch(new)
            raise OSError("timed out")

        with mock.patch.object(watcher_module, "list_jpegs", side_effect=stalled):
            FolderWatcher(self.library).poll()
        self.assertEqual((self.library.directory, self.library.missing), (new, False))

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

    def test_listed_photo_finished_later_by_another_ftp_server_is_announced_again(self):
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
        self.assertIsInstance(sub.get_nowait(), Deleted)
        self.assertEqual(sub.get_nowait().photo, photo)
        self.assertTrue(sub.empty())
        self.assertEqual(photo.bytes, len(payload))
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
