from __future__ import annotations

import logging
import threading
from pathlib import Path

from .files import has_jpeg_end_marker, list_jpegs
from .photo_library import PhotoLibrary

log = logging.getLogger(__name__)


class FolderWatcher:
    """Lists JPEGs that appear in the folder, and unlists those that leave it, without going through this program."""

    def __init__(self, library: PhotoLibrary, interval: float = 1.0):
        self.library = library
        self.interval = interval
        self._directory: Path | None = None
        self._last_size: dict[str, int] = {}
        self._warned: set[str] = set()
        self.missing = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def poll(self) -> None:
        # Taken together, so a folder switch mid-poll cannot pair one folder's files with the other's listing.
        epoch, directory, photos = self.library.snapshot()
        if directory != self._directory:
            self._directory = directory
            self._last_size, self._warned = {}, set()
        listed = {p.name: p.bytes for p in photos}
        entries = list_jpegs(directory)
        present = {entry.name for entry in entries}
        self._last_size = {name: size for name, size in self._last_size.items() if name in present}
        self._warned &= present
        for entry in entries:
            path = Path(entry.path)
            try:
                # The size from the listing is free on Windows but can lag behind a file still open for writing there.
                if listed.get(entry.name) == entry.stat().st_size:
                    continue
                size = path.stat().st_size
                stable = size > 0 and self._last_size.get(path.name) == size
                self._last_size[path.name] = size
                if stable and has_jpeg_end_marker(path):
                    self.library.add(path, move_in=False)
                    del self._last_size[path.name]
                    self._warned.discard(path.name)
            except (OSError, ValueError) as err:
                # Polled every second, so a file that stays unreadable is reported once, not once a poll.
                if path.name not in self._warned:
                    log.warning("cannot read %s yet: %s", path.name, err)
                    self._warned.add(path.name)
        self.library.unlist_gone(epoch, directory, [p for p in photos if p.name not in present])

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
                self.missing = False
            except OSError as err:
                # An unplugged drive comes back, and the photos copied onto it then must still show up.
                if not self.missing:
                    log.warning("cannot read %s: %s", self.library.directory, err)
                self.missing = True
            except Exception:
                # A thread that died here would stop listing new photos for the rest of the run, without a word to the viewer.
                if not failing:
                    log.exception("cannot look for new photos in %s", self.library.directory)
                failing = True
            else:
                failing = False
