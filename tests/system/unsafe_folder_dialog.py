from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.system import folder_dialog  # noqa: E402


# Kept out of discovery by its file name: on macOS choose_folder reaches the real osascript dialog here.
class ChooseFolderTests(unittest.TestCase):
    def test_start_folder_that_does_not_exist_yet_is_walked_up_to_one_that_does(self):
        """First run points at ~/Pictures/NikonTether before it exists; osascript rejects such a default location."""
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            folder_dialog, "_choose_tk", return_value=None
        ) as tk:
            folder_dialog.choose_folder(Path(tmp) / "a" / "b")
        tk.assert_called_once_with(Path(tmp))


if __name__ == "__main__":
    unittest.main(verbosity=2)
