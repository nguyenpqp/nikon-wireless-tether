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

    def test_a_photo_that_cannot_move_leaves_no_info_behind(self):
        with self.assertRaises(FileNotFoundError):
            trash._freedesktop_move(self.photos / "gone.JPG")
        self.assertEqual(list((self.home_trash / "info").iterdir()), [])


if __name__ == "__main__":
    unittest.main()
