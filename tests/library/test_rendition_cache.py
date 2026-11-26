from __future__ import annotations

import errno
import os
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.library.cache import RenditionCache  # noqa: E402
from app.library.model import PREVIEW, RENDITIONS, THUMB  # noqa: E402
from app.library.photo_library import PhotoLibrary  # noqa: E402
from tests.support import AppCase, make_jpeg, post_from_viewer, setUpModule, wait_until  # noqa: E402


class RenditionCacheTests(AppCase):
    """Thumbnails and previews live in one folder the program owns, so emptying it is the whole cleanup."""

    def seed(self, folder: Path, names: list[str], seed: int = 0) -> list[str]:
        folder.mkdir(parents=True, exist_ok=True)
        now = time.time()
        for i, name in enumerate(names):
            (folder / name).write_bytes(make_jpeg(seed=seed + i, size=(600, 400)))
            os.utime(folder / name, (now - 1000 + i, now - 1000 + i))
        return names

    def render_all(self, names: list[str], prefix: str = "") -> None:
        for name in names:
            for route in ("thumbs", "previews"):
                self.assertEqual(self.http_get(f"{prefix}/{route}/{name}")[0], 200, (route, name))

    def cached_files(self) -> list[Path]:
        return [p for p in self.library.cache.root.rglob("*") if p.is_file()]

    def other_library(self, folder: Path) -> PhotoLibrary:
        library = PhotoLibrary(folder, self.library.cache)
        library.scan()
        return library

    def test_renditions_go_to_the_cache_and_the_photo_folder_keeps_only_the_photos(self):
        """The user's folder is what they copy, import and back up, so nothing of the program's may appear in it."""
        names = self.seed(self.photos_dir, ["DSC_0001.JPG", "DSC_0002.JPG"])
        self.library.scan()
        self.render_all(names)
        self.assertEqual(sorted(os.listdir(self.photos_dir)), names)
        self.assertEqual(sorted(self.cached_files()), sorted(self.rendition_path(kind, name) for kind in RENDITIONS for name in names))
        layout = {path.relative_to(self.library.cache.root).parts[::2] for path in self.cached_files()}
        self.assertEqual(layout, {(kind.dir, name) for kind in RENDITIONS for name in names}, "<kind>/<folder>/<photo name>")

    def test_renditions_an_older_version_left_beside_the_photos_are_neither_read_nor_touched(self):
        """Those folders stay for the user to delete by hand, and a stale thumb there must never stand in for the photo."""
        names = self.seed(self.photos_dir, ["DSC_0001.JPG"])
        self.library.scan()
        photo = self.photos_dir / names[0]
        old = {}
        for folder in (".thumbs", ".previews"):
            (self.photos_dir / folder).mkdir()
            planted = self.photos_dir / folder / names[0]
            planted.write_bytes(make_jpeg(seed=77, size=(60, 40)))
            # The mtime an older version gave a fresh rendition, so only not looking there keeps it out.
            os.utime(planted, ns=(photo.stat().st_atime_ns, photo.stat().st_mtime_ns))
            old[planted] = (planted.read_bytes(), planted.stat().st_mtime_ns)
        for route in ("thumbs", "previews"):
            status, _, body = self.http_get(f"/{route}/{names[0]}")
            self.assertEqual(status, 200)
            self.assertNotIn(body, [data for data, _ in old.values()])
        self.assertEqual({p: (p.read_bytes(), p.stat().st_mtime_ns) for p in old}, old)

    def test_the_same_name_in_two_folders_keeps_two_renditions(self):
        """Every Nikon names its files DSC_0001.JPG, so two shoots hold the same names."""
        self.seed(self.photos_dir, ["DSC_0001.JPG"], seed=1)
        self.library.scan()
        other = self.root / "other"
        self.seed(other, ["DSC_0001.JPG"], seed=50)
        # Two cameras' shots of the same second, which a shared file would mistake for one another.
        os.utime(other / "DSC_0001.JPG", ns=(0, (self.photos_dir / "DSC_0001.JPG").stat().st_mtime_ns))
        other_library = self.other_library(other)
        status, _, mine = self.http_get("/thumbs/DSC_0001.JPG")
        self.assertEqual(status, 200)
        with other_library.rendition(other_library.path("DSC_0001.JPG"), THUMB) as path:
            theirs = path.read_bytes()
        self.assertNotEqual(mine, theirs)
        self.assertEqual(self.http_get("/thumbs/DSC_0001.JPG")[2], mine, "the other folder's render did not replace this one")

    def test_one_cap_holds_across_every_folder(self):
        """Each folder ever opened kept its own full cap, so the disk use grew with the number of folders."""
        names = self.seed(self.photos_dir, [f"DSC_{i:04d}.JPG" for i in range(4)])
        self.library.scan()
        other = self.root / "other"
        other_names = self.seed(other, [f"OTH_{i:04d}.JPG" for i in range(4)], seed=20)
        other_library = self.other_library(other)
        for name in names:
            self.assertEqual(self.http_get(f"/previews/{name}")[0], 200)
        time.sleep(0.01)
        for name in other_names:
            with other_library.rendition(other_library.path(name), PREVIEW):
                pass
        previews = lambda: [p for p in self.cached_files() if p.parts[-3] == PREVIEW.dir]
        self.assertEqual(len(previews()), 8)
        cap = sum(p.stat().st_size for p in previews()) // 2
        self.library.cache.set_caps({PREVIEW: cap})
        self.assertTrue(wait_until(lambda: self.library.cache.usage()[PREVIEW].bytes <= cap), previews())
        kept = previews()
        self.assertTrue(kept)
        self.assertEqual({p.parent for p in kept}, {self.rendition_path(PREVIEW, other_names[0], other).parent},
                         "the folder served longest ago went first though it is another library's")

    def test_the_camera_folder_keeps_its_newest_renditions_while_albums_go_first(self):
        """Visitors browsing an old album must not push out the shoot coming in, which every phone at the event is looking at."""
        names = self.seed(self.photos_dir, [f"DSC_{i:04d}.JPG" for i in range(2)])
        self.library.scan()
        self.library.cache.favour(lambda: self.library.directory)
        other = self.root / "album"
        other_names = self.seed(other, [f"ALB_{i:04d}.JPG" for i in range(4)], seed=30)
        other_library = self.other_library(other)
        for name in names:
            self.assertEqual(self.http_get(f"/previews/{name}")[0], 200)
        time.sleep(0.01)
        for name in other_names:
            with other_library.rendition(other_library.path(name), PREVIEW):
                pass
        shoot = [self.rendition_path(PREVIEW, name) for name in names]
        album = [self.rendition_path(PREVIEW, name, other) for name in other_names]
        # Room for a little over half the album once the shoot's two previews, under its reserved share, are kept.
        cap = sum(p.stat().st_size for p in shoot + album) * 8 // 10
        self.library.cache.set_caps({PREVIEW: cap})
        self.assertTrue(wait_until(lambda: not album[0].exists()))
        self.assertTrue(all(p.exists() for p in shoot), "the shoot's renditions stay though served before the album's")
        self.assertTrue(album[-1].exists(), "within the albums the one served last stays")

    def usage_on_disk(self) -> dict[str, dict[str, int]]:
        found = {kind.dir: [p for p in (self.library.cache.root / kind.dir).rglob("*") if p.is_file()] for kind in RENDITIONS}
        return {kind: {"files": len(files), "bytes": sum(p.stat().st_size for p in files)} for kind, files in found.items()}

    def test_usage_counts_every_rendition_and_clear_empties_the_cache(self):
        """The admin sees how many renditions the cache holds and how much they take, and gets it back with one button, while the photos stay."""
        names = self.seed(self.photos_dir, ["DSC_0001.JPG", "DSC_0002.JPG", "DSC_0003.JPG"])
        self.library.scan()
        self.render_all(names)
        self.assertEqual(self.http_get(f"/thumbs/{names[0]}")[0], 200)
        expected = self.usage_on_disk()
        self.assertEqual({kind: used["files"] for kind, used in expected.items()}, {THUMB.dir: 3, PREVIEW.dir: 3}, "one file per photo, however often it is served")
        self.assertTrue(all(used["bytes"] for used in expected.values()))
        self.assertEqual(self.json_get("/api/admin/cache"), expected)
        originals = {name: (self.photos_dir / name).read_bytes() for name in names}

        empty = {kind.dir: {"files": 0, "bytes": 0} for kind in RENDITIONS}
        self.assertEqual(post_from_viewer(self.web.port, "/api/admin/cache/clear"), (200, empty))
        self.assertEqual(self.json_get("/api/admin/cache"), empty)
        self.assertEqual(self.cached_files(), [])
        self.assertEqual({name: (self.photos_dir / name).read_bytes() for name in names}, originals)
        self.render_all(names[:2])
        self.assertEqual(self.json_get("/api/admin/cache"), self.usage_on_disk(), "renditions are made again when asked")
        self.assertEqual(self.json_get("/api/admin/cache")[THUMB.dir]["files"], 2)

    def test_only_this_viewer_can_clear_the_cache(self):
        """Any web page open in the PC's browser reaches loopback too, and must not empty the cache behind the admin's back."""
        names = self.seed(self.photos_dir, ["DSC_0001.JPG"])
        self.library.scan()
        self.render_all(names)
        for origin in ("http://evil.example", None):
            self.assertEqual(post_from_viewer(self.web.port, "/api/admin/cache/clear", origin)[0], 403)
        self.assertEqual(len(self.cached_files()), 2)

    def test_clearing_while_photos_are_served_never_sends_a_broken_one(self):
        """The admin may press the button mid-shoot, while phones fetch thumbs and previews and new ones are rendered."""
        names = self.seed(self.photos_dir, [f"DSC_{i:04d}.JPG" for i in range(4)])
        self.library.scan()
        replies, stop = [], threading.Event()

        def fetch():
            while not stop.is_set():
                for name in names:
                    for route in ("thumbs", "previews"):
                        status, _, body = self.http_get(f"/{route}/{name}")
                        replies.append((status, body.startswith(b"\xff\xd8") and body.endswith(b"\xff\xd9")))

        fetchers = [threading.Thread(target=fetch) for _ in range(3)]
        for fetcher in fetchers:
            fetcher.start()
        self.addCleanup(lambda: [f.join() for f in fetchers])
        self.addCleanup(stop.set)
        left = []
        for _ in range(20):
            status, data = post_from_viewer(self.web.port, "/api/admin/cache/clear")
            self.assertEqual(status, 200)
            left.append(data)
            time.sleep(0.02)
        stop.set()
        for fetcher in fetchers:
            fetcher.join()
        self.assertTrue(replies)
        self.assertEqual(set(replies), {(200, True)})
        self.assertEqual([p for p in self.cached_files() if p.name.endswith(".tmp")], [])
        busiest = max(PREVIEW.max_bytes, THUMB.max_bytes) * 3
        self.assertTrue(all(sum(used["bytes"] for used in d.values()) <= busiest for d in left), "only what a request held stayed")
        self.assertEqual(post_from_viewer(self.web.port, "/api/admin/cache/clear"), (200, {kind.dir: {"files": 0, "bytes": 0} for kind in RENDITIONS}))

    def test_names_that_differ_only_in_case_share_one_claim(self):
        """The cache's disk may ignore case where the photos' does not, and two renders into one file must not swap halves."""
        cache = self.library.cache
        upper, lower = cache.target(THUMB, self.photos_dir / "IMG.JPG"), cache.target(THUMB, self.photos_dir / "img.jpg")
        with cache.claim(upper) as held, cache.claim(lower) as other:
            self.assertIs(held.lock, other.lock)
            lower.parent.mkdir(parents=True, exist_ok=True)
            lower.write_bytes(b"being sent")
            cache.clear()
            self.assertTrue(lower.exists(), "a clear skips the file while either name holds it")

    @unittest.skipIf(sys.platform == "win32", "making a symlink needs extra rights on Windows")
    def test_clear_never_deletes_through_a_linked_kind_folder(self):
        """Clearing deletes what it lists, so a thumbs folder linked elsewhere by hand must not lose that folder's files."""
        elsewhere = self.root / "elsewhere" / ("a" * 16)
        elsewhere.mkdir(parents=True)
        (elsewhere / "keep.jpg").write_bytes(b"x")
        (self.library.cache.root / THUMB.dir).symlink_to(elsewhere.parent, target_is_directory=True)
        self.library.cache.clear()
        self.assertTrue((elsewhere / "keep.jpg").exists())

    def test_renditions_made_while_a_trim_counts_still_count_toward_the_cap(self):
        """The trim's count is the total until the next trim, so a shoot rendered during it must not vanish from it and outgrow the cap."""
        other = self.root / "other"
        names = self.seed(other, [f"OTH_{i:04d}.JPG" for i in range(6)], seed=40)
        library = self.other_library(other)
        cache = library.cache

        def render_all():
            for name in names:
                with library.rendition(library.path(name), THUMB):
                    pass

        render_all()
        cap = cache.usage()[THUMB].bytes - 1
        cache.clear()
        self.assertTrue(wait_until(lambda: not cache._trimming), "the trims those renders started are still running")
        listed, rendered = cache._listed, []

        def rendering_while_listed(kind):
            found = listed(kind)
            if kind is THUMB and threading.current_thread().name == "rendition-trim" and not rendered:
                render_all()
                rendered.append(True)
            return found

        with mock.patch.object(cache, "_listed", rendering_while_listed):
            cache.set_caps({THUMB: cap})
            self.assertTrue(wait_until(lambda: rendered and cache.usage()[THUMB].bytes <= cap), cache.usage())

    def test_a_rendition_made_during_a_trim_is_in_the_total_the_next_render_adds_to(self):
        """A render outside any trim adds to the total the last trim stored, so that total must already hold what landed while it counted."""
        other = self.root / "other"
        names = self.seed(other, [f"OTH_{i:04d}.JPG" for i in range(5)], seed=40)
        library = self.other_library(other)
        cache = library.cache

        def render(name):
            with library.rendition(library.path(name), THUMB) as path:
                return path.stat().st_size

        sizes = [render(name) for name in names]
        late_sizes = sizes[3:]
        for name in names[3:]:
            self.rendition_path(THUMB, name, other).unlink()
        cap = sum(sizes[:3]) + max(late_sizes) + min(late_sizes) // 2
        cache.set_caps({THUMB: cap})
        self.assertTrue(wait_until(lambda: not cache._trimming))
        listed, armed = cache._listed, threading.Event()

        def rendering_once_listed(kind):
            found = listed(kind)
            if kind is THUMB and threading.current_thread().name == "rendition-trim" and armed.is_set():
                armed.clear()
                render(names[3])
            return found

        with mock.patch.object(cache, "_listed", rendering_once_listed):
            armed.set()
            cache.set_caps({THUMB: cap})
            self.assertTrue(wait_until(lambda: not armed.is_set() and not cache._trimming))
        render(names[4])
        self.assertTrue(wait_until(lambda: cache.usage()[THUMB].bytes <= cap, timeout=2), (cache.usage()[THUMB].bytes, cap))


    def test_renditions_made_while_a_trim_counts_a_known_total_still_count_toward_the_cap(self):
        """A pass that has already listed a kind overwrites its total, so a rendition finished then must still count, or the next ones outgrow the cap unseen."""
        other = self.root / "other"
        names = self.seed(other, [f"OTH_{i:04d}.JPG" for i in range(5)], seed=40)
        library = self.other_library(other)
        cache = library.cache

        def render(name):
            with library.rendition(library.path(name), THUMB) as path:
                return path.stat().st_size

        sizes = [render(name) for name in names]
        late_sizes = sizes[3:]
        for name in names[3:]:
            self.rendition_path(THUMB, name, other).unlink()
        # Either late rendition fits, and both only overflow if both are counted.
        cap = sum(sizes[:3]) + max(late_sizes) + min(late_sizes) // 2
        cache.set_caps({THUMB: cap})
        self.assertTrue(wait_until(lambda: not cache._trimming), "the trims those renders started are still running")
        listed, late, armed = cache._listed, names[3:], threading.Event()

        def rendering_once_listed(kind):
            found = listed(kind)
            if kind is THUMB and threading.current_thread().name == "rendition-trim" and armed.is_set():
                armed.clear()
                render(late.pop(0))
            return found

        with mock.patch.object(cache, "_listed", rendering_once_listed):
            for _ in range(2):
                armed.set()
                cache.set_caps({THUMB: cap})
                self.assertTrue(wait_until(lambda: not armed.is_set() and not cache._trimming))
        self.assertLessEqual(cache.usage()[THUMB].bytes, cap)

    def test_a_shoot_rendered_during_a_trim_under_the_cap_starts_no_second_one(self):
        """A pass after every pass would trim back to back for the whole shoot and slow the renders it competes with."""
        other = self.root / "other"
        names = self.seed(other, [f"OTH_{i:04d}.JPG" for i in range(6)], seed=40)
        library = self.other_library(other)
        cache = library.cache
        cache.set_caps({THUMB: 10**9})
        self.assertTrue(wait_until(lambda: not cache._trimming), "the trim set_caps started is still running")
        listed, rendered = cache._listed, []

        def rendering_while_listed(kind):
            found = listed(kind)
            if kind is THUMB and not rendered:
                rendered.append(True)
                for name in names:
                    with library.rendition(library.path(name), THUMB):
                        pass
            return found

        with mock.patch.object(cache, "_listed", rendering_while_listed), mock.patch.object(cache, "trim", wraps=cache.trim) as trim:
            cache.set_caps({THUMB: 10**9})
            self.assertTrue(wait_until(lambda: rendered and not cache._trimming))
        self.assertEqual(trim.call_count, 1)

    def test_renditions_made_during_a_trim_that_fails_are_counted_by_another(self):
        """A failed pass stores no total, so the renders it saw land must start the count that sees them, or they sit over the cap until the next render."""
        other = self.root / "other"
        names = self.seed(other, [f"OTH_{i:04d}.JPG" for i in range(6)], seed=40)
        library = self.other_library(other)
        cache = library.cache
        for name in names[:3]:
            with library.rendition(library.path(name), THUMB):
                pass
        cap = cache.usage()[THUMB].bytes * 3 // 2
        cache.set_caps({THUMB: cap})
        self.assertTrue(wait_until(lambda: not cache._trimming), "the trim set_caps started is still running")
        listed, failed = cache._listed, []

        def failing_after_renders(kind):
            found = listed(kind)
            if kind is THUMB and not failed:
                failed.append(True)
                for name in names[3:]:
                    with library.rendition(library.path(name), THUMB):
                        pass
                raise OSError("the disk went away")
            return found

        with mock.patch.object(cache, "_listed", failing_after_renders), self.assertLogs("app.library.cache", "ERROR"):
            cache.set_caps({THUMB: cap})
            self.assertTrue(wait_until(lambda: failed and not cache._trimming))
        self.assertLessEqual(cache.usage()[THUMB].bytes, cap)

    def test_a_render_that_cannot_be_written_leaves_no_partial_file(self):
        """A full disk fails a write halfway, and a partial file is in no count, so it would hold space past the cap."""
        other = self.root / "other"
        names = self.seed(other, ["OTH_0001.JPG"])
        library = self.other_library(other)
        full = OSError(errno.ENOSPC, "No space left on device")
        with mock.patch("app.library.photo_library.os.replace", side_effect=full), self.assertRaises(OSError):
            with library.rendition(library.path(names[0]), THUMB):
                pass
        self.assertEqual([p for p in self.cached_files() if p.name.endswith(".tmp")], [])

    def test_clearing_leaves_no_empty_folders_behind(self):
        """Every folder ever opened gets its own folder in the cache, and those must go with their files or the cache never empties."""
        other = self.root / "other"
        names = self.seed(other, ["OTH_0001.JPG"])
        library = self.other_library(other)
        cache = library.cache
        for kind in RENDITIONS:
            with library.rendition(library.path(names[0]), kind):
                pass
        cache.clear()
        self.assertEqual([p for p in cache.root.rglob("*") if p.parent != cache.root], [])

    def test_a_render_makes_its_folder_again_when_another_copy_removes_it(self):
        """Another copy of the program sharing the cache holds none of this one's claims, so its trim may take a folder a render has just made."""
        other = self.root / "other"
        names = self.seed(other, ["OTH_0001.JPG"])
        library = self.other_library(other)
        real_unlink, swept = Path.unlink, []

        def swept_before_written(path, missing_ok=False):
            if path.name.endswith(".tmp") and not swept:
                swept.append(path)
                path.parent.rmdir()
            return real_unlink(path, missing_ok=missing_ok)

        with mock.patch.object(Path, "unlink", swept_before_written):
            with library.rendition(library.path(names[0]), THUMB) as path:
                self.assertTrue(path.exists())
        self.assertTrue(swept)

    def test_a_second_copy_of_the_program_never_deletes_a_render_being_written(self):
        """Two copies may share the cache with no claims between them, and a sweep there must not take a file this one is still writing."""
        other = self.root / "other"
        names = self.seed(other, ["OTH_0001.JPG"])
        library = self.other_library(other)
        second = RenditionCache(library.cache.root)
        real_replace = os.replace

        def swept_then_replaced(src, dst):
            second.clear()
            return real_replace(src, dst)

        with mock.patch("app.library.photo_library.os.replace", swept_then_replaced):
            with library.rendition(library.path(names[0]), THUMB) as path:
                self.assertTrue(path.exists())

    def test_renditions_are_found_again_after_a_restart(self):
        """A restart must not render a whole shoot again, which keeps a core busy for minutes."""
        names = self.seed(self.photos_dir, ["DSC_0001.JPG", "DSC_0002.JPG"])
        self.library.scan()
        self.render_all(names)
        before = {p: p.read_bytes() for p in self.cached_files()}
        restarted = PhotoLibrary(self.photos_dir, RenditionCache(self.library.cache.root))
        restarted.scan()
        with mock.patch("app.library.photo_library._rendered", side_effect=AssertionError("rendered again")):
            for name in names:
                for kind in RENDITIONS:
                    with restarted.rendition(restarted.path(name), kind) as path:
                        self.assertEqual(path.read_bytes(), before[path])
        self.assertEqual({kind: used.bytes for kind, used in restarted.cache.usage().items()}, {kind: sum(len(b) for p, b in before.items() if p.parts[-3] == kind.dir) for kind in RENDITIONS})

    def test_a_photo_replaced_under_its_name_is_rendered_again(self):
        """A rendition is fresh only for the very file it was made from, wherever the cache now keeps it."""
        names = self.seed(self.photos_dir, ["DSC_0001.JPG"])
        self.library.scan()
        first = self.http_get("/thumbs/DSC_0001.JPG")[2]
        photo = self.photos_dir / names[0]
        photo.write_bytes(make_jpeg(seed=90, size=(600, 400)))
        os.utime(photo, (time.time() - 5000, time.time() - 5000))
        self.library.scan()
        self.assertNotEqual(self.http_get("/thumbs/DSC_0001.JPG")[2], first)


if __name__ == "__main__":
    unittest.main()
