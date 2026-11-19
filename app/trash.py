"""Moves files to the OS Trash with the standard library only, since the launchers cannot download a package on the camera's Wi-Fi."""

from __future__ import annotations

import ctypes
import ctypes.util
import os
import stat
import sys
import time
from pathlib import Path
from urllib.parse import quote


def _mount_point(path: Path) -> Path:
    device = path.stat().st_dev
    while path.parent != path and path.parent.stat().st_dev == device:
        path = path.parent
    return path


def _trash_dir(directory: Path) -> tuple[Path, Path | None]:
    """The trash for files in directory, and the top directory its Path keys are relative to (None for absolute)."""
    home = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "Trash"
    existing = next(p for p in (home, *home.parents) if p.exists())
    if existing.stat().st_dev == directory.stat().st_dev:
        trash, top = home, None
    else:
        top = _mount_point(directory)
        shared = top / ".Trash"
        if shared.is_dir() and not shared.is_symlink() and shared.stat().st_mode & stat.S_ISVTX:
            trash = shared / str(os.getuid())
        else:
            trash = top / f".Trash-{os.getuid()}"
    for sub in ("files", "info"):
        (trash / sub).mkdir(mode=0o700, parents=True, exist_ok=True)
    return trash, top


def _freedesktop_available(directory: Path) -> bool:
    try:
        _trash_dir(directory.resolve())
        return True
    except OSError:
        return False


def _freedesktop_move(path: Path) -> None:
    # A symlink goes to the Trash itself, not the file it points at.
    path = path.parent.resolve() / path.name
    trash, top = _trash_dir(path.parent)
    original = path if top is None else path.relative_to(top)
    info = f"[Trash Info]\nPath={quote(os.fsencode(original))}\nDeletionDate={time.strftime('%Y-%m-%dT%H:%M:%S')}\n"
    for n in range(1, 10000):
        name = path.name if n == 1 else f"{path.stem}.{n}{path.suffix}"
        # rename() replaces an existing file, and another program may have left one in files/ without its .trashinfo.
        if (trash / "files" / name).exists():
            continue
        try:
            fd = os.open(trash / "info" / f"{name}.trashinfo", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            continue
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(info)
            os.rename(path, trash / "files" / name)
        except OSError:
            (trash / "info" / f"{name}.trashinfo").unlink(missing_ok=True)
            raise
        return
    raise OSError(f"no free name in {trash} for {path.name}")


if sys.platform == "darwin":
    # NSFileManager writes the Put Back record that a plain move into ~/.Trash leaves out, and needs no Automation permission as asking Finder does.
    _objc = ctypes.CDLL(ctypes.util.find_library("objc"))
    ctypes.CDLL(ctypes.util.find_library("Foundation"))
    _objc.objc_getClass.restype = ctypes.c_void_p
    _objc.objc_getClass.argtypes = [ctypes.c_char_p]
    _objc.sel_registerName.restype = ctypes.c_void_p
    _objc.sel_registerName.argtypes = [ctypes.c_char_p]
    _objc.objc_autoreleasePoolPush.restype = ctypes.c_void_p
    _objc.objc_autoreleasePoolPop.argtypes = [ctypes.c_void_p]
    _id = ctypes.c_void_p
    _out = ctypes.POINTER(_id)
    _NS_TRASH_DIRECTORY, _NS_USER_DOMAIN = 102, 1

    def _sender(restype, *argtypes):
        send = ctypes.CFUNCTYPE(restype, _id, _id, *argtypes)(("objc_msgSend", _objc))
        return lambda receiver, selector, *args: send(receiver, _objc.sel_registerName(selector), *args)

    _send_id = _sender(_id)
    _send_str = _sender(ctypes.c_char_p)
    _string = _sender(_id, ctypes.c_char_p)
    _url = _sender(_id, _id)
    _trash_item = _sender(ctypes.c_bool, _id, _out, _out)
    _directory = _sender(_id, ctypes.c_ulong, ctypes.c_ulong, _id, ctypes.c_bool, _out)

    def _file_url(path: Path):
        text = _string(_objc.objc_getClass(b"NSString"), b"stringWithUTF8String:", os.fsencode(path))
        return _url(_objc.objc_getClass(b"NSURL"), b"fileURLWithPath:", text)

    def _manager():
        return _send_id(_objc.objc_getClass(b"NSFileManager"), b"defaultManager")

    def _error_text(error) -> str:
        if not error.value:
            return "the Trash refused it without saying why"
        return _send_str(_send_id(error, b"localizedDescription"), b"UTF8String").decode("utf-8", "replace")

    def available(directory: Path) -> bool:
        pool = _objc.objc_autoreleasePoolPush()
        try:
            found = _directory(_manager(), b"URLForDirectory:inDomain:appropriateForURL:create:error:",
                               _NS_TRASH_DIRECTORY, _NS_USER_DOMAIN, _file_url(directory), True, None)
            return bool(found)
        finally:
            _objc.objc_autoreleasePoolPop(pool)

    def move(path: Path) -> None:
        pool = _objc.objc_autoreleasePoolPush()
        try:
            error = _id()
            if not _trash_item(_manager(), b"trashItemAtURL:resultingItemURL:error:", _file_url(path), None, ctypes.byref(error)):
                raise OSError(_error_text(error))
        finally:
            _objc.objc_autoreleasePoolPop(pool)

elif sys.platform == "win32":
    from ctypes import wintypes

    _DRIVE_FIXED = 3
    _FO_DELETE = 3
    # FOF_WANTNUKEWARNING asks on the PC before a file too large for the Recycle Bin would be deleted for good.
    _FLAGS = 0x0040 | 0x0010 | 0x0400 | 0x0004 | 0x4000  # ALLOWUNDO, NOCONFIRMATION, NOERRORUI, SILENT, WANTNUKEWARNING

    class _FileOp(ctypes.Structure):
        if ctypes.sizeof(ctypes.c_void_p) == 4:
            _pack_ = 1
        _fields_ = [
            ("hwnd", wintypes.HWND),
            ("wFunc", wintypes.UINT),
            ("pFrom", wintypes.LPCWSTR),
            ("pTo", wintypes.LPCWSTR),
            ("fFlags", wintypes.WORD),
            ("fAnyOperationsAborted", wintypes.BOOL),
            ("hNameMappings", wintypes.LPVOID),
            ("lpszProgressTitle", wintypes.LPCWSTR),
        ]

    def available(directory: Path) -> bool:
        # With FOF_ALLOWUNDO a network share or USB stick deletes for good without a word, so only fixed drives count as having a Recycle Bin.
        root = ctypes.create_unicode_buffer(32768)
        if not ctypes.windll.kernel32.GetVolumePathNameW(str(directory), root, len(root)):
            return False
        return ctypes.windll.kernel32.GetDriveTypeW(root.value) == _DRIVE_FIXED

    def move(path: Path) -> None:
        op = _FileOp(wFunc=_FO_DELETE, pFrom=str(path.parent.resolve() / path.name) + "\0", fFlags=_FLAGS)
        code = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
        if code:
            raise OSError(f"SHFileOperationW failed with code {code:#x}")
        if op.fAnyOperationsAborted:
            raise OSError("cancelled on this computer")

else:
    available, move = _freedesktop_available, _freedesktop_move
