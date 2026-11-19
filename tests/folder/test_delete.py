from __future__ import annotations

import json
import os
import shutil
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from PIL import ImageOps

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.library.model import RENDITIONS  # noqa: E402
from tests.support import AppCase, SSEClient, make_jpeg, not_from_this_viewer, patch_trash, post_from_viewer, setUpModule, wait_until  # noqa: E402


class DeleteTests(AppCase):
    def setUp(self):
        super().setUp()
        self.trash_dir = self.root / "Trash"
        self.trash_dir.mkdir()
        self.has_trash = True
        self.trash_move = mock.Mock(side_effect=lambda path: shutil.move(path, self.trash_dir / path.name))
        patch_trash(self.trash_move, lambda directory: self.has_trash, self.addCleanup)
        self.originals = {}
        now = time.time()
        for i in range(4):
            path = self.photos_dir / f"DSC_000{i}.JPG"
            path.write_bytes(make_jpeg(seed=40 + i, size=(120, 80)))
            os.utime(path, (now - 100 + i, now - 100 + i))
            self.originals[path.name] = path.read_bytes()
        self.library.scan()

    def delete(self, indexes: list[int], epoch: str | None = None, permanent: bool = False, origin: str | None = "",
               content_type: str | None = "application/json") -> tuple[int, dict | bytes]:
        body = json.dumps({"epoch": epoch or self.epoch(), "indexes": indexes, "permanent": permanent}).encode()
        return post_from_viewer(self.web.port, "/api/photos/delete", origin, content_type, body)

    def epoch(self) -> str:
        return self.json_get("/api/photos")["epoch"]

    def listed(self) -> list[tuple[int, str]]:
        return [(p["index"], p["name"]) for p in self.json_get("/api/photos")["photos"]]

    def on_disk(self) -> list[str]:
        return sorted(p.name for p in self.photos_dir.glob("*.JPG"))

    def renditions(self, name: str) -> list[bool]:
        return [(self.photos_dir / kind.dir / name).exists() for kind in RENDITIONS]

    def test_delete_waits_for_a_render_of_the_photo_so_it_leaves_no_rendition(self):
        """A render still reading the photo would block the move on Windows and write its preview back after the delete removed it."""
        rendering, finish = threading.Event(), threading.Event()
        transpose = ImageOps.exif_transpose

        def slow_transpose(image):
            rendering.set()
            finish.wait(5)
            return transpose(image)

        with mock.patch("app.library.render.ImageOps.exif_transpose", side_effect=slow_transpose):
            render = threading.Thread(target=lambda: self.http_get("/previews/DSC_0000.JPG"))
            render.start()
            self.addCleanup(render.join)
            self.assertTrue(rendering.wait(5))
            results = []
            deleting = threading.Thread(target=lambda: results.append(self.delete([0])))
            deleting.start()
            time.sleep(0.3)
            self.assertEqual(results, [], "the delete must wait for the render")
            finish.set()
            deleting.join(10)
        self.assertEqual(results[0][0], 200)
        self.assertEqual(self.renditions("DSC_0000.JPG"), [False, False])
        self.assertNotIn("DSC_0000.JPG", self.on_disk())

    def test_lan_viewer_cannot_delete(self):
        """Anyone on the shoot's Wi-Fi can open the viewer; only the PC's own browser may throw photos away."""
        epoch = self.epoch()
        with mock.patch("app.server.servers.is_loopback", return_value=False):
            self.assertEqual(self.delete([0], epoch)[0], 403)
            self.assertEqual(self.http_get("/api/folder/trash")[0], 403)
        self.assertEqual(len(self.on_disk()), 4)
        self.trash_move.assert_not_called()

    def test_delete_refuses_requests_not_sent_by_this_viewer(self):
        """Any web page open in the PC's browser also connects from loopback, and must not be able to empty the folder."""
        epoch = self.epoch()
        for origin, content_type in not_from_this_viewer(self.web.port):
            with self.subTest(origin=origin, content_type=content_type):
                self.assertEqual(self.delete([0, 1, 2, 3], epoch, origin=origin, content_type=content_type)[0], 403)
        self.assertEqual(len(self.on_disk()), 4)
        self.trash_move.assert_not_called()

    def test_deleted_photo_goes_to_the_trash_without_its_renditions_and_open_pages_hear_of_it(self):
        """The admin culls a shot: it must be restorable from the Trash, its cached copies must not linger, and every viewer must drop it."""
        for name in self.originals:
            for route in ("/thumbs/", "/previews/"):
                self.assertEqual(self.http_get(route + name)[0], 200)
        before = self.epoch()
        sse = SSEClient(self.web.port)
        self.addCleanup(sse.close)

        self.assertEqual(self.delete([1], before), (200, {"deleted": ["DSC_0001.JPG"], "failed": []}))

        self.assertEqual((self.trash_dir / "DSC_0001.JPG").read_bytes(), self.originals["DSC_0001.JPG"])
        self.assertEqual(self.on_disk(), ["DSC_0000.JPG", "DSC_0002.JPG", "DSC_0003.JPG"])
        self.assertEqual(self.renditions("DSC_0001.JPG"), [False, False])
        self.assertEqual(self.renditions("DSC_0002.JPG"), [True, True])
        name, event, _ = sse.events.get(timeout=5)
        after = self.epoch()
        self.assertNotEqual(after, before, "indexes moved, so a page still asking by the old ones must be able to tell")
        self.assertEqual((name, event), ("photos-deleted", {"epoch": before, "next_epoch": after, "indexes": [1], "total": 3}))
        self.assertEqual(self.listed(), [(0, "DSC_0000.JPG"), (1, "DSC_0002.JPG"), (2, "DSC_0003.JPG")])
        self.assertEqual(self.http_get("/photos/DSC_0001.JPG")[0], 404)

    def test_many_photos_go_at_once_and_the_next_shot_takes_the_next_index(self):
        """Pages append a new shot at index total, so the listing left after a delete must be dense again."""
        self.assertEqual(self.delete([3, 0, 2]), (200, {"deleted": ["DSC_0000.JPG", "DSC_0002.JPG", "DSC_0003.JPG"], "failed": []}))
        self.assertEqual(self.listed(), [(0, "DSC_0001.JPG")])
        sse = SSEClient(self.web.port)
        self.addCleanup(sse.close)
        self.upload(self.connect_ftp(), "DSC_0004.JPG", make_jpeg(seed=50))
        name, added, _ = sse.events.get(timeout=5)
        self.assertEqual((name, added["index"], added["epoch"]), ("photo-added", 1, self.epoch()))

    def test_delete_asked_from_a_listing_that_changed_is_refused(self):
        """Indexes only mean something within one listing: after a folder switch they point at other photos with possibly the same names."""
        before = self.epoch()
        other = self.root / "shoot2"
        other.mkdir()
        (other / "DSC_0000.JPG").write_bytes(make_jpeg(seed=60))
        self.library.switch(other)
        self.assertEqual(self.delete([0], before), (409, {"error": "stale"}))
        self.assertTrue((other / "DSC_0000.JPG").exists())

        self.library.switch(self.photos_dir)
        first = self.epoch()
        self.assertEqual(self.delete([0], first)[0], 200)
        self.assertEqual(self.delete([0], first), (409, {"error": "stale"}), "the photo at index 0 is now another one")
        self.assertEqual(self.on_disk(), ["DSC_0001.JPG", "DSC_0002.JPG", "DSC_0003.JPG"])

    def test_delete_happens_only_the_way_the_popup_said(self):
        """The popup tells the admin whether photos go to the Trash or are gone for good, and the server must not do the other."""
        self.assertEqual(self.json_get("/api/folder/trash"), {"trash": True})
        self.assertEqual(self.delete([0], permanent=True), (409, {"error": "trash"}))

        self.has_trash = False
        self.assertEqual(self.json_get("/api/folder/trash"), {"trash": False})
        self.assertEqual(self.delete([0], permanent=False), (409, {"error": "trash"}))
        self.assertEqual(len(self.on_disk()), 4)

        self.assertEqual(self.delete([0], permanent=True), (200, {"deleted": ["DSC_0000.JPG"], "failed": []}))
        self.assertEqual(self.on_disk(), ["DSC_0001.JPG", "DSC_0002.JPG", "DSC_0003.JPG"])
        self.trash_move.assert_not_called()

    def test_photo_still_being_received_stays_and_the_others_still_go(self):
        """With --no-ftp another server may still be writing a listed photo; moving it mid-write would split the shot."""
        with (self.photos_dir / "DSC_0001.JPG").open("ab") as f:
            f.write(b"more")
        self.assertEqual(self.delete([0, 1]), (200, {"deleted": ["DSC_0000.JPG"], "failed": [{"name": "DSC_0001.JPG", "reason": "receiving"}]}))
        self.assertEqual(self.listed()[0], (0, "DSC_0001.JPG"))

    def test_photo_edited_in_place_long_ago_can_still_be_deleted(self):
        """Its size no longer matches the listing, but nothing is writing to it, so refusing it as still arriving would refuse it forever."""
        path = self.photos_dir / "DSC_0001.JPG"
        with path.open("ab") as f:
            f.write(b"edited")
        os.utime(path, (time.time() - 3600,) * 2)
        self.assertEqual(self.delete([1]), (200, {"deleted": ["DSC_0001.JPG"], "failed": []}))

    def test_photo_the_trash_refuses_is_reported_and_the_others_still_go(self):
        def refuse_one(path):
            if path.name == "DSC_0002.JPG":
                raise PermissionError(13, "Permission denied")
            shutil.move(path, self.trash_dir / path.name)

        self.trash_move.side_effect = refuse_one
        self.assertEqual(self.delete([1, 2]), (200, {"deleted": ["DSC_0001.JPG"], "failed": [{"name": "DSC_0002.JPG", "reason": "failed"}]}))
        self.assertEqual(self.listed(), [(0, "DSC_0000.JPG"), (1, "DSC_0002.JPG"), (2, "DSC_0003.JPG")])
        self.assertIn("DSC_0002.JPG", self.on_disk())

    def test_new_shot_that_takes_a_deleted_photos_name_mid_delete_stays_listed(self):
        """Once the file has moved to the Trash its name is free, and the camera's next shot may take it before the delete finishes."""
        shot = make_jpeg(seed=70)

        def move_then_shoot(path):
            shutil.move(path, self.trash_dir / path.name)
            if path.name == "DSC_0001.JPG":
                path.write_bytes(shot)
                self.library.add(path)

        self.trash_move.side_effect = move_then_shoot
        self.assertEqual(self.delete([1, 2])[0], 200)
        self.assertEqual(self.listed(), [(0, "DSC_0000.JPG"), (1, "DSC_0003.JPG"), (2, "DSC_0001.JPG")])
        self.assertEqual(self.http_get("/photos/DSC_0001.JPG")[2], shot)

    def test_photo_that_cannot_even_be_looked_at_is_reported_and_the_others_still_go(self):
        real_stat = Path.stat

        def stat(path, *args, **kwargs):
            if path.name == "DSC_0002.JPG":
                raise PermissionError(13, "Permission denied")
            return real_stat(path, *args, **kwargs)

        with mock.patch.object(Path, "stat", stat):
            status, body = self.delete([1, 2])
        self.assertEqual((status, body), (200, {"deleted": ["DSC_0001.JPG"], "failed": [{"name": "DSC_0002.JPG", "reason": "failed"}]}))

    def test_photos_already_in_the_trash_leave_the_listing_when_a_later_one_breaks(self):
        """Left listed, they would show as broken tiles on every page until a restart."""
        def break_on_second(path):
            if path.name == "DSC_0002.JPG":
                raise RuntimeError("unexpected")
            shutil.move(path, self.trash_dir / path.name)

        self.trash_move.side_effect = break_on_second
        with self.assertRaises(RuntimeError):
            self.library.delete(self.epoch(), [1, 2], permanent=False)
        self.assertEqual(self.listed(), [(0, "DSC_0000.JPG"), (1, "DSC_0002.JPG"), (2, "DSC_0003.JPG")])

    def test_a_viewer_asking_for_a_photo_mid_delete_does_not_keep_the_rest_listed(self):
        """A viewer that asks for a photo the delete has just moved finds its file gone; that must not stop the delete unlisting its batch."""
        moved, release = threading.Event(), threading.Event()

        def slow_move(path):
            shutil.move(path, self.trash_dir / path.name)
            moved.set()
            release.wait(5)

        self.trash_move.side_effect = slow_move
        deleting = threading.Thread(target=lambda: self.delete([0, 1]))
        deleting.start()
        self.addCleanup(deleting.join)
        self.assertTrue(moved.wait(5))
        statuses = []
        asking = threading.Thread(target=lambda: statuses.append(self.http_get("/photos/DSC_0000.JPG")[0]))
        asking.start()
        time.sleep(0.3)
        release.set()
        deleting.join(10)
        asking.join(10)
        self.assertEqual(statuses, [404])
        self.assertEqual([name for _, name in self.listed()], ["DSC_0002.JPG", "DSC_0003.JPG"])

    def test_photo_already_removed_by_hand_leaves_the_listing(self):
        (self.photos_dir / "DSC_0000.JPG").unlink()
        self.assertEqual(self.delete([0]), (200, {"deleted": ["DSC_0000.JPG"], "failed": []}))
        self.assertEqual(len(self.listed()), 3)
        # The macOS Trash reports a missing file as a plain error, which would keep it listed as a failure.
        self.trash_move.assert_not_called()

    def test_malformed_requests_delete_nothing(self):
        epoch = self.epoch()
        bodies = [b"not json", b"[]", b"{}"] + [
            json.dumps({"epoch": epoch, "indexes": [0], "permanent": False, **change}).encode()
            for change in ({"indexes": "0"}, {"indexes": [True]}, {"indexes": [0.0]}, {"indexes": [4]}, {"indexes": [-1]},
                           {"permanent": "no"}, {"epoch": 1})
        ] + [json.dumps({"epoch": epoch, "indexes": [0]}).encode()]
        for body in bodies:
            with self.subTest(body):
                self.assertEqual(post_from_viewer(self.web.port, "/api/photos/delete", body=body)[0], 400)
        self.assertEqual(len(self.on_disk()), 4)

    def test_selection_larger_than_the_old_body_limit_still_goes_in_one_request(self):
        """Selecting a whole large folder sends one index per photo, well past the 64 KB the other routes need."""
        body = json.dumps({"epoch": self.epoch(), "indexes": [0] * 40000, "permanent": False}).encode()
        self.assertGreater(len(body), 65536)
        self.assertEqual(post_from_viewer(self.web.port, "/api/photos/delete", body=body), (200, {"deleted": ["DSC_0000.JPG"], "failed": []}))

    def test_new_shots_are_still_rendered_after_a_delete(self):
        """The prerenderer listens to the same events, and a delete must not stop it."""
        self.assertEqual(self.delete([0])[0], 200)
        self.upload(self.connect_ftp(), "DSC_0009.JPG", make_jpeg(seed=9, size=(3000, 2000)))
        rendered = [self.photos_dir / kind.dir / "DSC_0009.JPG" for kind in RENDITIONS]
        self.assertTrue(wait_until(lambda: all(p.exists() for p in rendered), timeout=10))


if __name__ == "__main__":
    unittest.main()
