from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.library import files  # noqa: E402
from tests.support import make_jpeg  # noqa: E402

TRAILER = b"data behind the picture" * 10


class WholeJpegTests(unittest.TestCase):
    def whole(self, data: bytes) -> bool:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "X.JPG"
            path.write_bytes(data)
            return files.is_whole_jpeg(path)

    def test_the_answer_does_not_depend_on_where_a_read_ends(self):
        """A marker or a segment's length split between two reads must not turn a whole photo into one to delete."""
        photo = make_jpeg(seed=3, size=(120, 80))
        block = b"Exif\0\0" + make_jpeg(seed=4, size=(40, 30))
        with_thumbnail = photo[:2] + b"\xff\xe1" + (len(block) + 2).to_bytes(2, "big") + block + photo[2:]
        for chunk in (2, 3, 7, 64, 1000):
            with self.subTest(chunk), mock.patch.object(files, "WALK_CHUNK", chunk):
                self.assertTrue(self.whole(photo + TRAILER))
                self.assertFalse(self.whole(photo[:-2]))
                self.assertFalse(self.whole(photo[: len(photo) // 2]))
                self.assertTrue(self.whole(with_thumbnail + TRAILER))
                self.assertFalse(self.whole(with_thumbnail[:-2]), "the thumbnail's end marker is not the photo's")

    def test_a_file_too_long_to_check_is_kept(self):
        """The check runs on the thread every upload shares, so it gives up, and only a photo known to be cut may be deleted."""
        cut = make_jpeg(seed=3, size=(120, 80))[:-2]
        with mock.patch.object(files, "WALK_CHUNK", 100), mock.patch.object(files, "WALK_MAX_BYTES", 500):
            self.assertTrue(self.whole(cut))
        with mock.patch.object(files, "WALK_MAX_MARKERS", 3):
            self.assertTrue(self.whole(cut))


if __name__ == "__main__":
    unittest.main()
