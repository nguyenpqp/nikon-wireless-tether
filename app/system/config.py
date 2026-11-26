from __future__ import annotations

import json
import logging
import os
import sys
import threading
from pathlib import Path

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

    def update(self, **values) -> None:
        with self._lock:
            data = {**self._data, **values}
            partial = self.path.with_name(self.path.name + ".tmp")
            fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=2)
                    f.flush()
                    # Without it a power cut can keep the rename but not the contents, leaving an empty file.
                    os.fsync(f.fileno())
                os.replace(partial, self.path)
            except BaseException:
                partial.unlink(missing_ok=True)
                raise
            self._data = data


def save_or_warn(config: ConfigFile, **values) -> bool:
    """Lets a launch, a folder switch or a settings save go on from a read-only home folder, using the values for this run only."""
    try:
        config.update(**values)
    except OSError as err:
        log.warning("cannot save %s to %s, so the next launch will not remember it: %s", ", ".join(values), config.path, err)
        return False
    return True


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
