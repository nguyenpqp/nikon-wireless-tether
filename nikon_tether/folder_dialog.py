from __future__ import annotations

import logging
import os
import subprocess
import sys
from pathlib import Path

log = logging.getLogger(__name__)

TITLE = "Chọn thư mục lưu ảnh"

# The path arrives through argv, never spliced into the script text, so a quote or
# backslash in a folder name cannot break out of the AppleScript string.
_MACOS_SCRIPT = (
    "on run argv\n"
    f'return POSIX path of (choose folder with prompt "{TITLE}" default location (POSIX file (item 1 of argv)))\n'
    "end run"
)


def _existing_ancestor(path: Path) -> Path:
    # Both dialogs reject or ignore a start folder that does not exist yet (first run).
    for candidate in (path, *path.parents):
        if candidate.is_dir():
            return candidate
    return Path.home()


def _osascript_command(initial: Path) -> list[str]:
    return ["osascript", "-e", _MACOS_SCRIPT, str(initial)]


def _choose_macos(initial: Path) -> Path | None:
    # Homebrew Python often ships without Tk, so use the native dialog through osascript.
    result = subprocess.run(_osascript_command(initial), capture_output=True, text=True, encoding="utf-8")
    if result.returncode != 0:
        if "User canceled" not in result.stderr:
            log.warning("osascript lỗi (mã %s): %s", result.returncode, result.stderr.strip())
        return None
    chosen = result.stdout.strip()
    return Path(chosen) if chosen else None


def _choose_tk(initial: Path) -> Path | None:
    try:
        import tkinter
        from tkinter import filedialog
    except ImportError:
        log.warning("Không có tkinter, bỏ qua hộp thoại chọn thư mục.")
        return None
    root = tkinter.Tk()
    try:
        root.withdraw()
        # Without a visible, topmost parent the dialog can open behind the console window.
        root.attributes("-topmost", True)
        chosen = filedialog.askdirectory(parent=root, initialdir=str(initial), title=TITLE, mustexist=False)
    finally:
        root.destroy()
    return Path(chosen) if chosen else None


def open_folder(path: Path) -> None:
    """Show the folder in the OS file manager. Raises OSError when it cannot."""
    if sys.platform == "win32":
        os.startfile(path)
        return
    command = ["open" if sys.platform == "darwin" else "xdg-open", str(path)]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0:
        raise OSError(f"{command[0]} exited with {result.returncode}: {result.stderr.strip()}")


def choose_folder(initial: Path) -> Path | None:
    """Ask the user for a folder. None means cancelled or no dialog available; never raises."""
    initial = _existing_ancestor(initial)
    try:
        if sys.platform == "darwin":
            return _choose_macos(initial)
        return _choose_tk(initial)
    except Exception as err:
        log.warning("Không mở được hộp thoại chọn thư mục: %s", err)
        return None
