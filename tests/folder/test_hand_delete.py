from __future__ import annotations

import os
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.library.model import RENDITIONS  # noqa: E402
from app.library.watcher import FolderWatcher  # noqa: E402
from tests.support import AppCase, SSEClient, make_jpeg, setUpModule, wait_until  # noqa: E402


class HandDeleteTests(AppCase):
    def setUp(self):
        super().setUp()
        now = time.time()
        for i in range(4):
            path = self.photos_dir / f"DSC_000{i}.JPG"
            path.write_bytes(make_jpeg(seed=40 + i, size=(120, 80)))
            os.utime(path, (now - 100 + i, now - 100 + i))
        self.library.scan()

    def remove_by_hand(self, *names: str) -> None:
        for name in names:
            (self.photos_dir / name).unlink()
        FolderWatcher(self.library).poll()

    def test_many_photos_go_at_once_and_the_next_shot_takes_the_next_index(self):
        """Pages append a new shot at index total, so the listing left after photos leave must be dense again."""
        self.remove_by_hand("DSC_0000.JPG", "DSC_0002.JPG", "DSC_0003.JPG")
        listing = self.json_get("/api/photos")
        self.assertEqual([(p["index"], p["name"]) for p in listing["photos"]], [(0, "DSC_0001.JPG")])
        sse = SSEClient(self.web.port)
        self.addCleanup(sse.close)
        self.upload(self.connect_ftp(), "DSC_0004.JPG", make_jpeg(seed=50))
        name, added, _ = sse.events.get(timeout=5)
        self.assertEqual((name, added["index"], added["epoch"]), ("photo-added", 1, listing["epoch"]))

    def test_new_shots_are_still_rendered_after_photos_leave(self):
        """The prerenderer listens to the same events, and photos leaving must not stop it."""
        self.remove_by_hand("DSC_0000.JPG")
        self.upload(self.connect_ftp(), "DSC_0009.JPG", make_jpeg(seed=9, size=(3000, 2000)))
        rendered = [self.rendition_path(kind, "DSC_0009.JPG") for kind in RENDITIONS]
        self.assertTrue(wait_until(lambda: all(p.exists() for p in rendered), timeout=10))

    def test_two_viewers_finding_two_files_gone_at_once_unlist_both(self):
        """Both read the same listing, and the second must not miss its photo because the first renumbered it."""
        (self.photos_dir / "DSC_0000.JPG").unlink()
        (self.photos_dir / "DSC_0001.JPG").unlink()
        unlist = self.library._unlist
        outcome = []

        def second_viewer():
            try:
                self.library.details("DSC_0001.JPG")
            except KeyError:
                outcome.append("404")

        second = threading.Thread(target=second_viewer)

        def first_waits_for_the_second(epoch, photos):
            if not second.is_alive():
                second.start()
                time.sleep(0.3)
            unlist(epoch, photos)

        with mock.patch.object(self.library, "_unlist", first_waits_for_the_second):
            with self.assertRaises(KeyError):
                self.library.details("DSC_0000.JPG")
            second.join(5)
        self.assertEqual(outcome, ["404"])
        self.assertEqual([p.name for p in self.library.list()], ["DSC_0002.JPG", "DSC_0003.JPG"])


if __name__ == "__main__":
    unittest.main()
