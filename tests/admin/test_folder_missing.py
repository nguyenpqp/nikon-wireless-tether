from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.library.photo_library import PhotoLibrary  # noqa: E402
from app.library.watcher import FolderWatcher  # noqa: E402
from tests.admin.case import AdminCase  # noqa: E402
from tests.share.case import write_photos  # noqa: E402
from tests.support import USER, SSEClient, free_port, get_json, next_camera, post_from_viewer, refused, setUpModule  # noqa: E402


class ReceiveFolderMissingTests(AdminCase):

    def setUp(self):
        super().setUp()
        self.photos = self.root / "photos"
        write_photos(self.photos, ["DSC_0001.JPG"], seed=1)
        self.library.scan()
        self.away = self.root / "unplugged"
        self.addCleanup(lambda: self.away.exists() and not self.photos.exists() and self.away.rename(self.photos))
        self.ftp_port = self.raw["ftp"]["port"]

    def unplug(self) -> None:
        self.photos.rename(self.away)
        FolderWatcher(self.library).poll()

    def retry(self) -> int:
        return post_from_viewer(self.http_port, "/api/folder/retry")[0]

    def folder(self) -> dict:
        return get_json(self.http_port, "/api/folder")[1]

    def test_folder_gone_stops_ftp_shows_no_photos_and_is_not_made_again(self):
        sse = SSEClient(self.http_port)
        self.addCleanup(sse.close)
        self.assertEqual(next_camera(sse)["state"], "none")

        self.unplug()

        self.assertEqual(next_camera(sse)["state"], "folder_missing")
        self.assertTrue(refused(self.ftp_port), "the camera has nowhere to send photos")
        self.assertEqual((self.folder()["missing"], get_json(self.http_port, "/api/photos")[1]["total"]), (True, 0))
        self.assertFalse(self.photos.exists())

    def test_the_hook_for_a_loss_that_runs_after_thu_lai_leaves_ftp_running(self):
        """Both hooks run outside the library's lock, so the one for the loss can come second."""
        self.library.on_missing(True)
        self.assertFalse(refused(self.ftp_port))

    def test_folder_back_stays_missing_until_thu_lai(self):
        self.unplug()
        self.assertEqual(self.retry(), 409, "still gone")
        self.assertFalse(self.photos.exists())

        self.away.rename(self.photos)
        FolderWatcher(self.library).poll()
        self.assertTrue(self.folder()["missing"], "no auto-resume")
        self.assertTrue(refused(self.ftp_port))

        self.assertEqual(self.retry(), 200)
        self.assertFalse(self.folder()["missing"])
        self.assertEqual([p.name for p in self.library.list()], ["DSC_0001.JPG"])
        self.assertEqual(self.station.camera_status()["state"], "none")
        self.login(self.ftp_port).voidcmd("NOOP")

    def test_another_folder_brings_ftp_back_there(self):
        self.unplug()
        other = self.root / "card2"
        write_photos(other, ["DSC_0100.JPG"], seed=2)
        with mock.patch("app.system.folder_dialog.choose_folder", return_value=other):
            status, body = post_from_viewer(self.http_port, "/api/folder/choose")

        self.assertEqual((status, body["missing"], body["path"]), (200, False, str(other.resolve())))
        self.login(self.ftp_port).voidcmd("NOOP")
        self.assertEqual([p.name for p in self.library.list()], ["DSC_0100.JPG"])

    def save_during_thu_lai(self, ftp_change: dict) -> tuple[int, dict]:
        """Thử lại clears the loss before its hook brings FTP back, so a save from the page can land in between."""
        self.unplug()
        self.away.rename(self.photos)
        bring_back = self.library.on_missing
        saved = []

        def hook(missing: bool) -> None:
            saved.append(self.save({}, ftp_change))
            bring_back(missing)

        self.library.on_missing = hook
        self.assertEqual(self.retry(), 200)
        return saved[0]

    def test_new_ftp_settings_saved_during_thu_lai_run_on_the_same_port(self):
        self.assertEqual(self.save_during_thu_lai({"password": "other-pw"})[0], 200)
        self.login(self.ftp_port, USER, "other-pw").voidcmd("NOOP")

    def test_new_ftp_settings_saved_during_thu_lai_run_on_a_new_port(self):
        new_port = free_port()
        self.assertEqual(self.save_during_thu_lai({"password": "other-pw", "port": new_port})[0], 200)
        self.login(new_port, USER, "other-pw").voidcmd("NOOP")
        self.assertTrue(refused(self.ftp_port))

    def test_ftp_settings_wait_for_the_folder_and_other_settings_do_not(self):
        """pyftpdlib needs the folder to start, so new FTP settings would only fail."""
        self.unplug()
        self.assertEqual(self.save({}, {"password": "other-pw"}), (400, {"errors": {"": "folder_missing"}}))
        self.assertEqual(self.save({"thumb_cache_mb": 64})[0], 200)
        self.assertTrue(refused(self.ftp_port))
        self.assertEqual(self.station.camera_status()["state"], "folder_missing")


class LaunchOnMissingFolderTests(AdminCase):
    def setUp(self):
        with mock.patch.object(PhotoLibrary, "scan", lambda library: library.mark_missing(library.directory)):
            super().setUp()

    def test_launch_on_a_missing_folder_runs_without_ftp_until_thu_lai(self):
        self.assertTrue(self.library.missing)
        self.assertTrue(refused(self.raw["ftp"]["port"]))
        self.assertEqual(self.station.camera_status()["state"], "folder_missing")
        self.assertTrue(get_json(self.http_port, "/api/folder")[1]["missing"])

        self.assertEqual(post_from_viewer(self.http_port, "/api/folder/retry")[0], 200)
        self.login(self.raw["ftp"]["port"]).voidcmd("NOOP")


if __name__ == "__main__":
    unittest.main()
