from __future__ import annotations

import errno
import json
import logging
import os
import sys
import threading
from pathlib import Path

if sys.platform == "darwin":
    import fcntl

log = logging.getLogger(__name__)


class ConfigFile:
    """The only writer of the config file, so a folder switch and a settings save from the web cannot drop each other's keys."""

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()
        self._data = _read(path)

    def get(self, key: str):
        with self._lock:
            return self._data.get(key)

    def update(self, drop: tuple[str, ...] = (), **values) -> None:
        """drop names keys to delete in the same write."""
        with self._lock:
            # Re-read so a hand edit made while the program runs survives; an unreadable file keeps what was loaded at launch.
            try:
                current = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                current = None
            if isinstance(current, dict):
                self._data = current
            self._data.update(values)
            for key in drop:
                self._data.pop(key, None)
            partial = self.path.with_name(self.path.name + ".tmp")
            fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(self._data, f, indent=2)
                    f.flush()
                    # Without it a power cut can keep the rename but not the contents, leaving an empty file.
                    _flush_to_disk(f.fileno())
                os.replace(partial, self.path)
            except BaseException:
                partial.unlink(missing_ok=True)
                raise
        _sync_folder(self.path.parent)


def _full_fsync(fd: int) -> None:
    fcntl.fcntl(fd, fcntl.F_FULLFSYNC)


# macOS fsync stops at the drive's own cache, which a power cut also loses.
_FLUSHES = (_full_fsync, os.fsync) if sys.platform == "darwin" else (os.fsync,)
# What a volume that cannot flush says, such as some network shares; it saved without a flush before, and still does.
_UNSUPPORTED = {errno.EINVAL, errno.ENOTSUP, errno.ENOTTY}


def _flush_to_disk(fd: int) -> None:
    for flush in _FLUSHES:
        try:
            flush(fd)
            return
        except OSError as err:
            if err.errno not in _UNSUPPORTED:
                raise


def _sync_folder(folder: Path) -> None:
    """Makes the rename itself survive a power cut; the save already happened, so a failure here is only logged."""
    if os.name == "nt":
        return
    try:
        fd = os.open(folder, os.O_RDONLY)
        try:
            _flush_to_disk(fd)
        finally:
            os.close(fd)
    except OSError as err:
        log.warning("cannot flush %s to disk: %s", folder, err)


def _read(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        text = path.read_text(encoding="utf-8")
        if not text.replace("\0", "").strip():
            # What a power cut during a save can leave behind, sometimes as zero bytes; there is nothing in it to keep.
            log.warning("%s is empty, so this launch starts from the defaults", path)
            return {}
        config = json.loads(text)
    except ValueError as err:
        sys.exit(f"Không đọc được {path}: {err}. Sửa hoặc xóa file đó.")
    if not isinstance(config, dict):
        sys.exit(f"{path} phải là một đối tượng JSON. Sửa hoặc xóa file đó.")
    return config
