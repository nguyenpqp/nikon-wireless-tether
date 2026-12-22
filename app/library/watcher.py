from __future__ import annotations

import logging
import threading
from pathlib import Path

from .files import is_whole_jpeg, list_jpegs
from .photo_library import PhotoLibrary, _version

log = logging.getLogger(__name__)


class FolderWatcher:
    """Lists JPEGs that appear in the folder, and unlists those that leave it, without going through this program."""

    def __init__(self, library: PhotoLibrary, interval: float = 1.0):
        self.library = library
        self.interval = interval
        self._directory: Path | None = None
        self._last_size: dict[str, int] = {}
        self._cut: dict[str, str] = {}
        self._warned: set[str] = set()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def poll(self) -> None:
        if self.library.missing:
            return
        # Taken together, so a folder switch mid-poll cannot pair one folder's files with the other's listing.
        directory, photos = self.library.snapshot()
        if directory != self._directory:
            self._directory = directory
            self._last_size, self._cut, self._warned = {}, {}, set()
        try:
            entries = list_jpegs(directory)
        except OSError as err:
            log.warning("cannot read %s: %s", directory, err)
            self.library.mark_missing(directory)
            return
        listed = {p.name: p.version for p in photos}
        present = {entry.name for entry in entries}
        self._last_size = {name: size for name, size in self._last_size.items() if name in present}
        self._cut = {name: version for name, version in self._cut.items() if name in present}
        self._warned &= present
        for entry in entries:
            path = Path(entry.path)
            try:
                # The listing's stat is free on Windows but can lag behind a file still open for writing there.
                if listed.get(entry.name) == _version(entry.stat()):
                    continue
                stat = path.stat()
                size = stat.st_size
                stable = size > 0 and self._last_size.get(path.name) == size
                self._last_size[path.name] = size
                # The check reads far into a cut file, so it runs once per version of it, not once a poll.
                if not stable or self._cut.get(path.name) == _version(stat):
                    continue
                if not is_whole_jpeg(path):
                    self._cut[path.name] = _version(stat)
                else:
                    self.library.add(path, move_in=False)
                    del self._last_size[path.name]
                    self._warned.discard(path.name)
            except (OSError, ValueError) as err:
                # Polled every second, so a file that stays unreadable is reported once, not once a poll.
                if path.name not in self._warned:
                    log.warning("cannot read %s yet: %s", path.name, err)
                    self._warned.add(path.name)
        self.library.unlist(directory, [p for p in photos if p.name not in present])

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="folder-watcher", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def _run(self) -> None:
        failing = False
        while not self._stop.wait(self.interval):
            try:
                self.poll()
            except Exception:
                # A thread that died here would stop listing new photos for the rest of the run, without a word to the viewer.
                if not failing:
                    log.exception("cannot look for new photos in %s", self.library.directory)
                failing = True
            else:
                failing = False
