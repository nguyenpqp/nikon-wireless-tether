from __future__ import annotations

import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tests.support import AppCase, not_from_this_viewer, post_from_viewer, setUpModule  # noqa: E402


class CacheOpenTests(AppCase):
    """The admin can look at the thumbnails and previews the program keeps, in the PC's own file manager."""

    def setUp(self):
        super().setUp()
        self.opener = mock.Mock(return_value=subprocess.CompletedProcess([], 0, "", ""))
        self.enterContext(mock.patch("app.system.folder_dialog.subprocess.run", self.opener))
        self.enterContext(mock.patch("app.system.folder_dialog.sys", platform="darwin"))

    def open(self, origin: str | None = "", content_type: str | None = "application/json") -> tuple[int, dict | bytes]:
        return post_from_viewer(self.web.port, "/api/admin/cache/open", origin, content_type)

    def test_opens_the_cache_root_in_finder(self):
        """The path goes as its own argument, so no shell ever reads a folder name."""
        root = self.library.cache.root
        self.assertEqual(self.open()[0], 204)
        self.assertEqual(len(self.opener.call_args_list), 1)
        args, kwargs = self.opener.call_args
        self.assertEqual(args[0], ["open", str(root)])
        self.assertFalse(kwargs.get("shell", False))

    def test_a_removed_cache_folder_is_made_again_before_opening(self):
        """Someone may delete the cache folder while the program runs, and Finder cannot open what is not there."""
        root = self.library.cache.root
        shutil.rmtree(root)
        self.assertEqual(self.open()[0], 204)
        self.assertTrue(root.is_dir())
        self.assertEqual(self.opener.call_args.args[0], ["open", str(root)])

    def test_failure_to_open_is_reported(self):
        self.opener.return_value = subprocess.CompletedProcess([], 1, "", "no application")
        status, body = self.open()
        self.assertEqual(status, 500)
        self.assertIn(b"cannot open", body)

    def test_lan_viewer_cannot_open_the_cache(self):
        """A phone on the shoot's Wi-Fi must not be able to pop windows up on the PC."""
        with mock.patch("app.server.servers.is_loopback", return_value=False):
            self.assertEqual(self.open()[0], 403)
        self.opener.assert_not_called()

    def test_refuses_requests_not_sent_by_this_viewer(self):
        """Any web page open in the PC's browser also connects from loopback."""
        for origin, content_type in not_from_this_viewer(self.web.port):
            with self.subTest(origin=origin, content_type=content_type):
                self.assertEqual(self.open(origin, content_type)[0], 403)
        self.opener.assert_not_called()


if __name__ == "__main__":
    unittest.main()
