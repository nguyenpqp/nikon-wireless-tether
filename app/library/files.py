from __future__ import annotations

import itertools
import mmap
import os
import re
from pathlib import Path

JPEG_SUFFIXES = {".jpg", ".jpeg"}
# Inside picture data FF is followed by 00 or a restart marker (D0 to D7), and any marker may be padded with more FF.
_MARKER = re.compile(rb"\xff[^\x00\xd0-\xd7\xff]")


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
        return [e for e in entries if is_photo_name(e.name) and _is_file(e)]


def _is_file(entry: os.DirEntry) -> bool:
    try:
        return entry.is_file()
    except OSError:
        return False


def has_jpeg_end_marker(path: Path) -> bool:
    # A client that closes the data connection early looks like a finished
    # FTP upload, so the JPEG end-of-image marker is the only completeness signal.
    with path.open("rb") as f:
        f.seek(0, os.SEEK_END)
        f.seek(max(0, f.tell() - 64))
        tail = f.read().rstrip(b"\x00")
    return tail.endswith(b"\xff\xd9")


def is_whole_jpeg(path: Path) -> bool:
    """Reads the whole file when it does not end with the marker, so not for a check that repeats."""
    return has_jpeg_end_marker(path) or _picture_ends(path)


def _picture_ends(path: Path) -> bool:
    if not path.stat().st_size:
        return False
    with path.open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
        if data[:2] != b"\xff\xd8":
            return False
        at = 2
        while marker := _MARKER.search(data, at):
            if marker[0] == b"\xff\xd9":
                return True
            # Skipping the segment by its length steps over a thumbnail's own end marker.
            at = marker.end() + int.from_bytes(data[marker.end() : marker.end() + 2], "big")
    return False
