from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tests.support import AppCase, not_from_this_viewer, post_from_viewer, setUpModule  # noqa: E402


class FolderOpenTests(AppCase):
    """Like --no-ftp, this viewer has no on_folder_changed, and opening must still work because it changes nothing."""

    def setUp(self):
        super().setUp()
        self.opener = mock.Mock(return_value=None)
        patcher = mock.patch("app.system.folder_dialog.open_folder", self.opener)
        patcher.start()
        self.addCleanup(patcher.stop)

    def open(self, origin: str | None = "", content_type: str | None = "application/json", **kw) -> tuple[int, dict | bytes]:
        return post_from_viewer(self.web.port, "/api/folder/open", origin, content_type, **kw)

    def test_viewer_on_this_computer_opens_the_current_folder(self):
        for origin in (f"http://localhost:{self.web.port}", f"http://127.0.0.1:{self.web.port}", f"http://[::1]:{self.web.port}"):
            with self.subTest(origin=origin):
                self.assertEqual(self.open(origin)[0], 204)
        self.assertEqual(self.opener.call_args_list, [mock.call(self.photos_dir)] * 3)

    def test_opens_the_folder_in_use_after_a_switch(self):
        other = self.root / "shoot2"
        other.mkdir()
        self.library.switch(other)
        self.assertEqual(self.open()[0], 204)
        self.opener.assert_called_once_with(other)

    def test_page_cannot_choose_which_folder_opens(self):
        """Opening an arbitrary path would let a page launch any file on the PC."""
        elsewhere = str(self.root)
        self.assertEqual(self.open(body=json.dumps({"path": elsewhere, "dir": elsewhere}).encode())[0], 204)
        status, _ = post_from_viewer(self.web.port, f"/api/folder/open?path={elsewhere}")
        self.assertEqual(status, 204)
        self.assertEqual(self.opener.call_args_list, [mock.call(self.photos_dir)] * 2)

    def test_lan_viewer_cannot_open_the_folder(self):
        """A phone on the shoot's Wi-Fi must not be able to pop windows up on the PC."""
        with mock.patch("app.server.servers.is_loopback", return_value=False):
            self.assertEqual(self.open()[0], 403)
        self.opener.assert_not_called()

    def test_open_refuses_requests_not_sent_by_this_viewer(self):
        """Any web page open in the PC's browser also connects from loopback."""
        for origin, content_type in not_from_this_viewer(self.web.port):
            with self.subTest(origin=origin, content_type=content_type):
                self.assertEqual(self.open(origin, content_type)[0], 403)
        self.opener.assert_not_called()

    def test_failure_to_open_is_reported(self):
        self.opener.side_effect = FileNotFoundError(2, "No such file or directory")
        status, body = self.open()
        self.assertEqual(status, 500)
        self.assertIn(b"cannot open", body)


if __name__ == "__main__":
    unittest.main()
