from __future__ import annotations

import io
import os
import socket
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.library.photo_library import RENDER_SLOTS_PER_KIND  # noqa: E402
from tests.support import AppCase, SSEClient, make_jpeg, setUpModule, wait_until  # noqa: E402


class LargeFolderTests(AppCase):
    def seed(self, count: int, size=(60, 40)) -> None:
        payload = make_jpeg(seed=1, size=size)
        now = time.time()
        for i in range(count):
            path = self.photos_dir / f"DSC_{i:04d}.JPG"
            path.write_bytes(payload)
            os.utime(path, (now - 1000 + i, now - 1000 + i))
        self.library.scan()

    def page(self, query: str = "") -> dict:
        return self.json_get(f"/api/photos{query}")

    def test_pages_cover_the_folder_once_each_without_reading_exif(self):
        """The viewer fetches only the part of a large folder it shows, so walking the pages must yield every photo once, in order."""
        self.seed(25)
        newest = self.page("?limit=10")
        self.assertEqual((newest["total"], [p["index"] for p in newest["photos"]]), (25, list(range(15, 25))))
        self.assertEqual(set(newest["photos"][0]), {"index", "name", "received_at", "bytes"})
        seen: list[dict] = []
        before = 25
        while before > 0:
            photos = self.page(f"?before={before}&limit=10")["photos"]
            seen = photos + seen
            before = photos[0]["index"]
        self.assertEqual([p["name"] for p in seen], [f"DSC_{i:04d}.JPG" for i in range(25)])
        self.assertEqual([p["index"] for p in seen], list(range(25)))

    def test_bad_page_arguments_are_refused_and_limits_are_capped(self):
        self.seed(3)
        for query in ("?before=x", "?limit=", "?limit=2.5"):
            with self.subTest(query):
                self.assertEqual(self.http_get(f"/api/photos{query}")[0], 400)
        self.assertEqual(len(self.page("?limit=0")["photos"]), 1)
        self.assertEqual(self.page("?before=99&limit=2")["photos"], self.page("?limit=2")["photos"])
        self.assertEqual(self.page("?before=-4")["photos"], [])

    def test_a_new_photo_takes_the_next_index_and_older_pages_stay_put(self):
        """A page fetched before a shot arrives must still line up with the event that announces it."""
        self.seed(5)
        older = self.page("?before=3&limit=2")
        sse = SSEClient(self.web.port)
        self.addCleanup(sse.close)
        self.upload(self.connect_ftp(), "DSC_9999.JPG", make_jpeg(seed=2))

        name, added, _ = sse.events.get(timeout=5)
        self.assertEqual((name, added["index"], added["name"]), ("photo-added", 5, "DSC_9999.JPG"))
        self.assertEqual(self.page("?before=3&limit=2"), {**older, "total": 6})
        newest = self.page("?limit=1")
        self.assertEqual([{**p, "epoch": newest["epoch"]} for p in newest["photos"]], [added])

    def test_unreadable_file_already_in_the_folder_is_listed_and_fails_alone(self):
        """Listing no longer opens files, so a JPEG cut short by a crash is listed; it must fail by itself, not break the list or the server."""
        self.seed(2)
        whole = make_jpeg(seed=3)
        cut = self.photos_dir / "DSC_CUT.JPG"
        cut.write_bytes(whole[: len(whole) // 2])
        os.utime(cut, (time.time() - 3600,) * 2)
        self.library.scan()

        self.assertIn("DSC_CUT.JPG", [p["name"] for p in self.page()["photos"]])
        details = self.json_get("/api/photos/DSC_CUT.JPG")
        self.assertEqual((details["width"], details["height"]), (1200, 800), "size and EXIF sit at the start of the file, which a cut file keeps")
        self.assertEqual(self.http_get("/thumbs/DSC_CUT.JPG")[0], 500)
        self.assertEqual(self.http_get("/thumbs/DSC_0001.JPG")[0], 200)

    def test_listed_photo_with_data_after_its_end_marker_shows_its_details(self):
        """Listing and drawing a photo never look at its tail, so its details must not either: size and EXIF sit at the start of the file."""
        self.seed(1)
        trailer = self.photos_dir / "DSC_TAIL.JPG"
        trailer.write_bytes(make_jpeg(seed=6) + b"trailer written after the image" * 4)
        os.utime(trailer, (time.time() - 3600,) * 2)
        self.library.scan()

        details = self.json_get("/api/photos/DSC_TAIL.JPG")
        self.assertEqual((details["width"], details["height"], details["exif"]["model"]), (1200, 800, "NIKON Z5_2"))
        self.assertEqual(self.http_get("/thumbs/DSC_TAIL.JPG")[0], 200)

    def test_details_that_cannot_be_read_yet_are_read_again_when_asked_again(self):
        """A read can fail for a moment (a file still being copied, a scanner holding it); remembering that failure would hide the EXIF until a restart."""
        self.seed(1)
        whole = make_jpeg(seed=5)
        late = self.photos_dir / "DSC_LATE.JPG"
        late.write_bytes(b"")
        os.utime(late, (time.time() - 3600,) * 2)
        self.library.scan()
        self.assertIsNone(self.json_get("/api/photos/DSC_LATE.JPG")["exif"]["model"])

        late.write_bytes(whole)
        self.assertEqual(self.json_get("/api/photos/DSC_LATE.JPG")["exif"]["model"], "NIKON Z5_2")

    def test_photo_still_arriving_when_the_folder_is_listed_is_announced_once_whole(self):
        """A folder can be re-listed while the camera is sending; listing the half file would leave it broken with no event when it completes."""
        self.seed(2)
        whole = make_jpeg(seed=4)
        arriving = self.photos_dir / "DSC_0500.JPG"
        arriving.write_bytes(whole[: len(whole) // 2])
        self.library.scan()
        self.assertEqual([p["name"] for p in self.page()["photos"]], ["DSC_0000.JPG", "DSC_0001.JPG"])

        sse = SSEClient(self.web.port)
        self.addCleanup(sse.close)
        arriving.write_bytes(whole)
        self.library.add(arriving)

        name, added, _ = sse.events.get(timeout=5)
        self.assertEqual((name, added["index"], added["bytes"]), ("photo-added", 2, len(whole)))
        self.assertEqual(self.json_get("/api/photos/DSC_0500.JPG")["exif"]["model"], "NIKON Z5_2")

    def test_many_viewers_asking_for_the_same_thumbs_at_once_all_get_whole_images(self):
        """Thumbs are rendered when asked for, so parallel requests for one photo must never see a half-written file."""
        self.seed(4, size=(2400, 1600))
        results: list[tuple[int, int]] = []

        def fetch(name: str) -> None:
            status, _, body = self.http_get(f"/thumbs/{name}")
            with Image.open(io.BytesIO(body)) as thumb:
                thumb.load()
                results.append((status, max(thumb.size)))

        threads = [threading.Thread(target=fetch, args=(f"DSC_{i % 4:04d}.JPG",)) for i in range(16)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        self.assertEqual(results, [(200, 320)] * 16)

    def test_previews_a_viewer_skipped_past_are_not_rendered_ahead_of_a_new_shot(self):
        """Holding an arrow key asks for a preview of every photo passed and cancels each; rendering those would hold up the photo the user stops on and the next shot."""
        self.seed(RENDER_SLOTS_PER_KIND + 6)
        names = [p.name for p in self.library.list()]
        busy, skipped = names[:RENDER_SLOTS_PER_KIND], names[RENDER_SLOTS_PER_KIND:]
        gate = threading.Event()
        self.addCleanup(gate.set)
        rendering: list[str] = []
        real_open = Image.open

        def held_open(path, *args, **kwargs):
            if Path(path).name in busy:
                rendering.append(Path(path).name)
                gate.wait(10)
            return real_open(path, *args, **kwargs)

        with mock.patch("app.library.photo_library.Image.open", held_open), self.released_connections() as let_go:
            for name in busy:
                threading.Thread(target=self.http_get, args=(f"/previews/{name}",), daemon=True).start()
            self.assertTrue(wait_until(lambda: len(rendering) == len(busy)))
            for name in skipped:
                with socket.create_connection(("127.0.0.1", self.web.port), timeout=10) as sock:
                    sock.sendall(f"GET /previews/{name} HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n".encode())
            self.assertTrue(wait_until(lambda: len(let_go) == len(skipped)), "a cancelled request must give up while every render slot is taken")

            self.upload(self.connect_ftp(), "DSC_NEW.JPG", make_jpeg(seed=8))
            self.assertTrue(wait_until(lambda: (self.photos_dir / ".thumbs" / "DSC_NEW.JPG").exists()))
            time.sleep(0.2)  # the prerenderer has moved on to the preview and waits for a slot
            gate.set()
            previews = self.photos_dir / ".previews"
            self.assertTrue(wait_until(lambda: (previews / "DSC_NEW.JPG").exists()))
        self.assertEqual(sorted(p.name for p in previews.glob("*.JPG")), sorted(busy + ["DSC_NEW.JPG"]))


if __name__ == "__main__":
    unittest.main()
