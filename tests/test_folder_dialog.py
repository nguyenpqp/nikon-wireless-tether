from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nikon_tether import folder_dialog  # noqa: E402


def completed(returncode=0, stdout="", stderr=""):
    return subprocess.CompletedProcess([], returncode, stdout, stderr)


class MacDialogTests(unittest.TestCase):
    def test_path_is_passed_as_an_argument_not_spliced_into_the_script(self):
        """A folder named with quotes must not be able to inject AppleScript."""
        hostile = Path('/Users/me/My "Shots" \\ do shell script "evil"')
        command = folder_dialog._osascript_command(hostile)

        self.assertEqual(command[-1], str(hostile))
        self.assertNotIn("evil", command[command.index("-e") + 1])

    def test_chosen_folder_is_returned(self):
        with mock.patch("subprocess.run", return_value=completed(stdout="/Users/me/Shoot/\n")):
            self.assertEqual(folder_dialog._choose_macos(Path("/")), Path("/Users/me/Shoot"))

    def test_cancel_means_no_choice_and_no_warning(self):
        """Cancel is a normal answer; only a real osascript failure deserves a warning."""
        cancelled = completed(1, stderr="execution error: User canceled. (-128)")
        with mock.patch("subprocess.run", return_value=cancelled), self.assertNoLogs(folder_dialog.log, "WARNING"):
            self.assertIsNone(folder_dialog._choose_macos(Path("/")))

    def test_osascript_failure_is_warned_about(self):
        with mock.patch("subprocess.run", return_value=completed(1, stderr="boom")), self.assertLogs(
            folder_dialog.log, "WARNING"
        ):
            self.assertIsNone(folder_dialog._choose_macos(Path("/")))


class TkDialogTests(unittest.TestCase):
    def fake_tk(self, answer: str):
        tk = mock.MagicMock()
        tk.filedialog.askdirectory.return_value = answer
        return tk, mock.patch.dict(sys.modules, {"tkinter": tk, "tkinter.filedialog": tk.filedialog})

    def test_dialog_is_topmost_and_returns_the_choice(self):
        """Without topmost the dialog can open behind the console the user launched from."""
        tk, patched = self.fake_tk("D:/Shots")
        with patched:
            self.assertEqual(folder_dialog._choose_tk(Path("C:/")), Path("D:/Shots"))
        tk.Tk.return_value.attributes.assert_called_with("-topmost", True)
        self.assertFalse(tk.filedialog.askdirectory.call_args.kwargs["mustexist"])
        tk.Tk.return_value.destroy.assert_called_once()

    def test_empty_answer_is_a_cancel(self):
        tk, patched = self.fake_tk("")
        with patched:
            self.assertIsNone(folder_dialog._choose_tk(Path("C:/")))

    def test_missing_tkinter_means_no_choice(self):
        with mock.patch.dict(sys.modules, {"tkinter": None}), self.assertLogs(folder_dialog.log, "WARNING"):
            self.assertIsNone(folder_dialog._choose_tk(Path("C:/")))


class ChooseFolderTests(unittest.TestCase):
    def test_never_raises_so_startup_survives_a_broken_dialog(self):
        with mock.patch.object(folder_dialog, "_choose_tk", side_effect=RuntimeError("no display")), mock.patch.object(
            folder_dialog.sys, "platform", "linux"
        ), self.assertLogs(folder_dialog.log, "WARNING"):
            self.assertIsNone(folder_dialog.choose_folder(Path("/")))

    def test_macos_uses_osascript_and_others_use_tk(self):
        with mock.patch.object(folder_dialog, "_choose_macos", return_value=Path("/mac")) as mac, mock.patch.object(
            folder_dialog, "_choose_tk", return_value=Path("/tk")
        ) as tk:
            with mock.patch.object(folder_dialog.sys, "platform", "darwin"):
                self.assertEqual(folder_dialog.choose_folder(Path("/")), Path("/mac"))
            with mock.patch.object(folder_dialog.sys, "platform", "win32"):
                self.assertEqual(folder_dialog.choose_folder(Path("/")), Path("/tk"))
        mac.assert_called_once()
        tk.assert_called_once()

    def test_start_folder_that_does_not_exist_yet_is_walked_up_to_one_that_does(self):
        """First run points at ~/Pictures/NikonTether before it exists; osascript rejects such a default location."""
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            folder_dialog, "_choose_tk", return_value=None
        ) as tk:
            folder_dialog.choose_folder(Path(tmp) / "a" / "b")
        tk.assert_called_once_with(Path(tmp))


if __name__ == "__main__":
    unittest.main(verbosity=2)
