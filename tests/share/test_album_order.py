from __future__ import annotations

import os
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tests.share.case import AlbumCase, setUpModule  # noqa: E402
from tests.support import make_jpeg  # noqa: E402


class AlbumOrderTests(AlbumCase):
    def test_an_album_lists_its_photos_by_when_they_were_taken(self):
        """Visitors and the admin must see one order; by file times, a shoot copied into the album folder would come out shuffled."""
        shot = datetime(2026, 11, 8, 13, 0)
        for minutes, name in enumerate(("C.JPG", "A.JPG", "B.JPG")):
            path = self.a_dir / name
            path.write_bytes(make_jpeg(seed=minutes, size=(400, 300), taken=shot + timedelta(minutes=minutes)))
            copied = (shot + timedelta(days=1, minutes=-minutes)).timestamp()
            os.utime(path, (copied, copied))

        photos = self.get_json(self.link(self.a, "api/photos"))["photos"]
        self.assertEqual([p["name"] for p in photos], ["C.JPG", "A.JPG", "B.JPG", "A_0001.JPG", "A_0002.JPG"])


if __name__ == "__main__":
    unittest.main()
