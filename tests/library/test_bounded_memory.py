from __future__ import annotations

import io
import os
import random
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.library.model import PREVIEW, THUMB, Abandoned, Rendition  # noqa: E402
from tests.support import AppCase, make_jpeg, setUpModule, wait_until  # noqa: E402


class BoundedMemoryTests(AppCase):
    """A long shoot keeps adding photos, so nothing the server keeps per photo may grow with the folder."""

    def seed(self, count: int) -> list[str]:
        now = time.time()
        names = [f"DSC_{i:04d}.JPG" for i in range(count)]
        for i, name in enumerate(names):
            path = self.photos_dir / name
            path.write_bytes(make_jpeg(seed=60 + i, size=(300, 200)))
            os.utime(path, (now - 1000 + i, now - 1000 + i))
        self.library.scan()
        return names

    def on_disk(self, kind: Rendition = PREVIEW) -> dict[str, int]:
        folder = self.rendition_path(kind, "any").parent
        return {p.name: p.stat().st_size for p in folder.iterdir()} if folder.exists() else {}

    def test_details_of_photos_viewed_long_ago_are_read_again_not_kept(self):
        """Stepping through a whole shoot would otherwise keep every photo's EXIF in memory until the folder changes."""
        names = self.seed(5)
        with mock.patch("app.library.photo_library.DETAILS_KEPT", 3):
            for name in names:
                self.json_get(f"/api/photos/{name}")
            self.assertLessEqual(len(self.library._details), 3)
            self.assertEqual(self.json_get(f"/api/photos/{names[0]}")["width"], 300, "a photo dropped from memory is read from its file again")

    def test_nothing_is_kept_per_file_once_its_requests_end(self):
        """A lock kept for every rendition ever served grows with the folder; renders that gave up must let theirs go too."""
        names = self.seed(3)
        for name in names:
            for route in ("thumbs", "previews"):
                self.assertEqual(self.http_get(f"/{route}/{name}")[0], 200)
        target = self.rendition_path(PREVIEW, "DSC_0009.JPG")
        with self.library.cache.claim(target) as busy, busy.lock:
            (self.photos_dir / "DSC_0009.JPG").write_bytes(make_jpeg(seed=9))
            self.library.scan()
            with self.assertRaises(Abandoned):
                with self.library.rendition(self.library.path("DSC_0009.JPG"), PREVIEW, abandoned=lambda: True):
                    pass
        self.assertTrue(wait_until(lambda: not self.library.cache._claims), self.library.cache._claims)

    def test_renditions_over_their_cap_go_least_recently_served_first_and_photos_never_do(self):
        """A long shoot fills the disk with renditions nobody looks at again; the ones seen lately stay, and the photos are the user's own."""
        for kind, route, other in ((PREVIEW, "previews", THUMB), (THUMB, "thumbs", PREVIEW)):
            with self.subTest(kind.dir):
                names = self.seed(6)
                for name in names:
                    self.assertEqual(self.http_get(f"/thumbs/{name}")[0], 200)
                    self.assertEqual(self.http_get(f"/previews/{name}")[0], 200)
                served = [names[i] for i in (3, 0, 5, 1, 4, 2)]
                for name in served:
                    time.sleep(0.01)
                    self.assertEqual(self.http_get(f"/{route}/{name}")[0], 200)
                sizes = self.on_disk(kind)
                originals = {name: (self.photos_dir / name).read_bytes() for name in names}
                cap = sum(sizes[name] for name in served[-3:])

                self.library.cache.set_caps({kind: cap})

                self.assertTrue(wait_until(lambda: sum(self.on_disk(kind).values()) <= cap))
                kept = self.on_disk(kind)
                self.assertTrue(0 < len(kept) < len(names), kept)
                self.assertEqual(served[-len(kept):], [name for name in served if name in kept], "only the least recently served go")
                self.assertEqual({name: (self.photos_dir / name).read_bytes() for name in names}, originals)
                self.assertEqual(sorted(self.on_disk(other)), names, "each kind has its own cap")
                self.assertEqual(self.http_get(f"/{route}/{served[0]}")[0], 200, "a trimmed rendition is made again when asked")
                self.library.cache.set_caps({kind: kind.cap})

    @unittest.skipIf(sys.platform == "win32" or os.geteuid() == 0, "needs a folder the server cannot list")
    def test_a_cache_folder_that_cannot_be_listed_leaves_the_other_one_capped(self):
        """A thumbnail folder left unreadable, say by a permission change, must not let the previews fill the disk."""
        names = self.seed(4)
        for name in names:
            self.assertEqual(self.http_get(f"/previews/{name}")[0], 200)
        # A file inside, since a trim removes a key folder left empty.
        self.assertEqual(self.http_get(f"/thumbs/{names[0]}")[0], 200)
        thumbs = self.rendition_path(THUMB, names[0]).parent
        thumbs.chmod(0)
        self.addCleanup(thumbs.chmod, 0o755)
        cap = min(self.on_disk(PREVIEW).values())
        with self.assertLogs("app.library", "WARNING"):
            self.library.cache.set_caps({PREVIEW: cap})
            self.assertTrue(wait_until(lambda: sum(self.on_disk(PREVIEW).values()) <= cap), self.on_disk(PREVIEW))

    def test_every_rendition_fits_its_byte_cap_even_for_the_busiest_photo(self):
        """Visitors on a slow home uplink wait on these files, so their size is a promise, not an average."""
        rng = random.Random(7)
        noise = Image.frombytes("RGB", (3000, 2000), rng.randbytes(3000 * 2000 * 3))
        buf = io.BytesIO()
        noise.save(buf, "JPEG", quality=95)
        (self.photos_dir / "DSC_BUSY.JPG").write_bytes(buf.getvalue())
        calm = Image.frombytes("RGB", (12, 8), rng.randbytes(12 * 8 * 3)).resize((3000, 2000), Image.BICUBIC)
        calm.save(self.photos_dir / "DSC_CALM.JPG", "JPEG", quality=95)
        self.library.scan()
        for kind, route in ((THUMB, "thumbs"), (PREVIEW, "previews")):
            for name in ("DSC_BUSY.JPG", "DSC_CALM.JPG"):
                with self.subTest(kind=kind.dir, name=name):
                    status, _, body = self.http_get(f"/{route}/{name}")
                    self.assertEqual(status, 200)
                    self.assertLessEqual(len(body), kind.max_bytes)
                    with Image.open(io.BytesIO(body)) as made:
                        made.load()
                        if name == "DSC_CALM.JPG":
                            self.assertEqual(max(made.size), kind.size, "a photo that fits keeps the full size")

    def test_a_rendition_made_before_the_cap_is_made_again(self):
        """Folders keep renditions from older versions, and those may be over the cap."""
        names = self.seed(1)
        self.assertEqual(self.http_get(f"/previews/{names[0]}")[0], 200)
        target = self.rendition_path(PREVIEW, names[0])
        target.write_bytes(target.read_bytes() + b"\0" * PREVIEW.max_bytes)
        status, _, body = self.http_get(f"/previews/{names[0]}")
        self.assertEqual(status, 200)
        self.assertLessEqual(len(body), PREVIEW.max_bytes)
        self.assertLessEqual(target.stat().st_size, PREVIEW.max_bytes)

    def test_partial_renders_left_behind_are_removed_but_not_one_being_written(self):
        """A crash or a full disk mid-render leaves a .tmp file that nothing would ever delete."""
        names = self.seed(2)
        self.assertEqual(self.http_get(f"/thumbs/{names[0]}")[0], 200)
        folder = self.rendition_path(THUMB, "any").parent
        leftover, writing, elsewhere = (folder / f"{name}.tmp" for name in (names[0], names[1], "OTHER.JPG"))
        for partial in (leftover, writing, elsewhere):
            partial.write_bytes(b"half")
        long_ago = time.time() - 3600
        for partial in (leftover, writing):
            os.utime(partial, (long_ago, long_ago))
        with self.library.cache.claim(folder / names[1]):
            self.library.cache.trim()
        self.assertEqual((leftover.exists(), writing.exists()), (False, True))
        self.assertTrue(elsewhere.exists(), "another copy of the program sharing the folder may be writing it right now")
        self.assertTrue((folder / names[0]).exists())

    @unittest.skipIf(sys.platform == "win32", "making a symlink needs extra rights on Windows")
    def test_trim_never_deletes_through_a_linked_cache_folder(self):
        """Trimming deletes what it lists, so a folder linked into the cache by hand must not lose its files."""
        self.seed(1)
        elsewhere = self.root / "documents"
        elsewhere.mkdir()
        (elsewhere / "letter.pdf").write_bytes(b"x" * 1000)
        linked = self.rendition_path(PREVIEW, "any").parent
        linked.parent.mkdir(parents=True, exist_ok=True)
        linked.symlink_to(elsewhere, target_is_directory=True)
        self.library.cache.set_caps({PREVIEW: 1})
        self.library.cache.trim()
        self.assertTrue((elsewhere / "letter.pdf").exists())

    def test_preview_in_use_is_left_until_its_reply_ends(self):
        """The trim runs while phones fetch previews, so it must never remove one between finding it and sending it."""
        names = self.seed(2)
        with self.library.rendition(self.library.path(names[0]), PREVIEW) as path:
            self.library.cache.set_caps({PREVIEW: 1})
            self.library.cache.trim()
            self.assertTrue(path.exists())
        self.library.cache.trim()
        self.assertEqual(self.on_disk(), {})

        self.library.cache.set_caps({PREVIEW: 1})
        replies, stop = [], threading.Event()

        def trim():
            while not stop.is_set():
                self.library.cache.trim()

        trimmer = threading.Thread(target=trim)
        trimmer.start()
        self.addCleanup(trimmer.join)
        self.addCleanup(stop.set)
        for _ in range(15):
            for name in names:
                status, _, body = self.http_get(f"/previews/{name}")
                replies.append((status, body.endswith(b"\xff\xd9")))
        self.assertEqual(replies, [(200, True)] * len(replies))

    def test_trim_starts_by_itself_when_previews_grow_past_the_cap(self):
        """Nobody presses a button during a shoot; rendering new previews is what must keep the folder under the cap."""
        names = self.seed(8)
        self.assertEqual(self.http_get(f"/previews/{names[0]}")[0], 200)
        cap = 3 * self.on_disk()[names[0]]
        self.library.cache.set_caps({PREVIEW: cap})
        for name in names[1:]:
            self.assertEqual(self.http_get(f"/previews/{name}")[0], 200)
        self.assertTrue(wait_until(lambda: sum(self.on_disk().values()) <= cap), self.on_disk())
        self.assertIn(names[-1], self.on_disk())


if __name__ == "__main__":
    unittest.main()
