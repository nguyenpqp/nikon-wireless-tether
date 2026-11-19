from __future__ import annotations

import ctypes
import itertools
import logging
import os
import stat
import sys
from pathlib import Path

log = logging.getLogger(__name__)

JPEG_SUFFIXES = {".jpg", ".jpeg"}
_WINDOWS = sys.platform == "win32"
_FILE_ATTRIBUTE_HIDDEN = 0x2
_INVALID_FILE_ATTRIBUTES = 0xFFFFFFFF


def folder_name(directory: Path) -> str:
    return directory.name or str(directory)


def same_dir(a: Path, b: Path) -> bool:
    # macOS keeps the case and Unicode form a folder was typed in, so "CAMERA" and "camera" are told apart only by the disk.
    try:
        sa, sb = os.stat(a), os.stat(b)
    except OSError:
        sa = None
    # Some network and FUSE drives report inode 0 for every folder, which would make any two of them the same.
    if sa is not None and sa.st_ino:
        return (sa.st_dev, sa.st_ino) == (sb.st_dev, sb.st_ino)
    # A folder that is gone, such as on an unplugged drive; realpath folds case, trailing dots and 8.3 short names on Windows.
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def unused_path(path: Path) -> Path:
    if not path.exists():
        return path
    for n in itertools.count(1):
        candidate = path.with_name(f"{path.stem}-{n}{path.suffix}")
        if not candidate.exists():
            return candidate


def is_photo_name(name: str) -> bool:
    # A dot name is hidden, such as the ._ files macOS writes beside photos on non-Mac drives.
    return not name.startswith(".") and Path(name).suffix.lower() in JPEG_SUFFIXES


def list_jpegs(directory: Path) -> list[os.DirEntry]:
    with os.scandir(directory) as entries:
        return [e for e in entries if e.is_file() and is_photo_name(e.name)]


def make_cache_dir(path: Path) -> None:
    path.mkdir(exist_ok=True)
    if not _WINDOWS:
        return
    # Explorer and photo importers ignore the leading dot there; checked each time, so folders made by older versions are hidden too.
    kernel32 = ctypes.windll.kernel32
    # ctypes reads the DWORD as a signed int, so INVALID_FILE_ATTRIBUTES would arrive as -1.
    attributes = kernel32.GetFileAttributesW(str(path)) & 0xFFFFFFFF
    if attributes != _INVALID_FILE_ATTRIBUTES and not attributes & _FILE_ATTRIBUTE_HIDDEN:
        if not kernel32.SetFileAttributesW(str(path), attributes | _FILE_ATTRIBUTE_HIDDEN):
            log.debug("cannot hide %s", path)


def cut_off_before(path: Path, since: float) -> bool:
    """A regular file last written before since that has no JPEG end marker, so no upload still writing it will finish it."""
    found = path.lstat()
    return stat.S_ISREG(found.st_mode) and found.st_mtime < since and not has_jpeg_end_marker(path)


def has_jpeg_end_marker(path: Path) -> bool:
    # A client that closes the data connection early looks like a finished
    # FTP upload, so the JPEG end-of-image marker is the only completeness signal.
    with path.open("rb") as f:
        f.seek(0, os.SEEK_END)
        f.seek(max(0, f.tell() - 64))
        tail = f.read().rstrip(b"\x00")
    return tail.endswith(b"\xff\xd9")
