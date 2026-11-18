from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import unquote

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nikon_tether import trash  # noqa: E402


class FreedesktopTrashTests(unittest.TestCase):
    """The Linux backend is plain file operations, so it runs anywhere against a scratch XDG_DATA_HOME."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.photos = self.root / "photos"
        self.photos.mkdir()
        self.home_trash = self.root / "data" / "Trash"
        patcher = mock.patch.dict(os.environ, {"XDG_DATA_HOME": str(self.root / "data")})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_trashed_photo_has_the_info_a_file_manager_restores_it_from(self):
        photo = self.photos / "DSC 0001.JPG"
        photo.write_bytes(b"jpeg")
        self.assertTrue(trash._freedesktop_available(self.photos))

        trash._freedesktop_move(photo)

        self.assertFalse(photo.exists())
        self.assertEqual((self.home_trash / "files" / "DSC 0001.JPG").read_bytes(), b"jpeg")
        header, path, date = (self.home_trash / "info" / "DSC 0001.JPG.trashinfo").read_text().splitlines()
        self.assertEqual(header, "[Trash Info]")
        self.assertEqual(path, f"Path={str(photo).replace(' ', '%20')}")
        self.assertEqual(unquote(path.removeprefix("Path=")), str(photo))
        time.strptime(date.removeprefix("DeletionDate="), "%Y-%m-%dT%H:%M:%S")

    def test_a_second_photo_with_the_same_name_does_not_replace_the_first_in_the_trash(self):
        """Camera counters restart after a card format, so two shots with one name can both end up in the Trash."""
        for payload in (b"first", b"second"):
            photo = self.photos / "DSC_0001.JPG"
            photo.write_bytes(payload)
            trash._freedesktop_move(photo)
        files = self.home_trash / "files"
        self.assertEqual({p.name: p.read_bytes() for p in files.iterdir()}, {"DSC_0001.JPG": b"first", "DSC_0001.2.JPG": b"second"})
        self.assertEqual(sorted(p.name for p in (self.home_trash / "info").iterdir()), ["DSC_0001.2.JPG.trashinfo", "DSC_0001.JPG.trashinfo"])

    def test_a_file_left_in_the_trash_without_its_info_is_not_replaced(self):
        files = self.home_trash / "files"
        files.mkdir(parents=True)
        (files / "DSC_0001.JPG").write_bytes(b"earlier")
        photo = self.photos / "DSC_0001.JPG"
        photo.write_bytes(b"today")
        trash._freedesktop_move(photo)
        self.assertEqual({p.name: p.read_bytes() for p in files.iterdir()}, {"DSC_0001.JPG": b"earlier", "DSC_0001.2.JPG": b"today"})

    def test_a_symlinked_photo_sends_the_link_to_the_trash_and_keeps_the_original(self):
        original = self.root / "originals" / "KEEP.JPG"
        original.parent.mkdir()
        original.write_bytes(b"original")
        link = self.photos / "KEEP.JPG"
        link.symlink_to(original)
        trash._freedesktop_move(link)
        self.assertEqual(original.read_bytes(), b"original")
        self.assertTrue((self.home_trash / "files" / "KEEP.JPG").is_symlink())
        self.assertIn(f"Path={link}", (self.home_trash / "info" / "KEEP.JPG.trashinfo").read_text())

    def test_a_photo_that_cannot_move_leaves_no_info_behind(self):
        with self.assertRaises(FileNotFoundError):
            trash._freedesktop_move(self.photos / "gone.JPG")
        self.assertEqual(list((self.home_trash / "info").iterdir()), [])

    def test_a_full_disk_while_writing_the_info_leaves_no_info_behind(self):
        """A file manager would list a Trash entry with no file behind it."""
        photo = self.photos / "DSC_0001.JPG"
        photo.write_bytes(b"jpeg")

        def full(fd, *args, **kwargs):
            os.close(fd)
            raise OSError(28, "No space left on device")

        with mock.patch.object(trash.os, "fdopen", full), self.assertRaises(OSError):
            trash._freedesktop_move(photo)
        self.assertEqual(list((self.home_trash / "info").iterdir()), [])
        self.assertTrue(photo.exists())


if __name__ == "__main__":
    unittest.main()
