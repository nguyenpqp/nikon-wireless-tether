from __future__ import annotations

import bisect
import logging
import os
import queue
import shutil
import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import BinaryIO, Literal, TypeVar

from .exif import capture_time, describe
from .cache import RenditionCache
from .files import cut_off_before, folder_name, has_jpeg_end_marker, list_jpegs, same_dir, unused_path
from .model import RENDITIONS, Added, Deleted, Details, FellBehind, FolderChanged, IncompleteJpeg, Inserted, Photo, Rendition, Unreadable
from .render import _acquired, _is_fresh, _mark_served, _partial, _rendered

log = logging.getLogger(__name__)

STILL_ARRIVING_SECONDS = 60
RENDER_SLOTS_PER_KIND = max(1, (os.cpu_count() or 2) // 2)
DETAILS_KEPT = 1000
EVENTS_KEPT = 1000
CAPTURE_READERS = 8

T = TypeVar("T")
Read = Literal["header", "pixels"]


class PhotoLibrary:
    def __init__(self, directory: Path, cache: RenditionCache):
        self.directory = Path(directory)
        self.cache = cache
        self.directory.mkdir(parents=True, exist_ok=True)
        self.epoch = ""
        self._folder = os.stat(self.directory)
        self._photos: list[Photo] = []
        self._by_name: dict[str, Photo] = {}
        self._details: OrderedDict[str, Details] = OrderedDict()
        # The (mtime_ns, size) a photo had when Pillow failed on it, so it is not decoded again until the file changes.
        # Keyed by what was read too: a photo whose pixels are broken can still have a readable header.
        self._unreadable: dict[tuple[str, Read], tuple[int, int]] = {}
        self._subscribers: set[queue.Queue] = set()
        self._lock = threading.Lock()
        # Two unlisters that read the same epoch would otherwise leave the second one's photos listed, since the first renumbers them.
        self._unlisting = threading.Lock()
        self._render_slots = {kind: threading.BoundedSemaphore(RENDER_SLOTS_PER_KIND) for kind in RENDITIONS}

    def scan(self) -> None:
        self._replace(self.directory, announce=False)

    def switch(self, directory: Path) -> None:
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        self._replace(directory, announce=True)
        log.info("switched folder to %s", directory)

    def _replace(self, directory: Path, announce: bool) -> None:
        found = _scan(directory)
        # After the scan, which is what mounts an automounted folder.
        folder = os.stat(directory)
        with self._lock:
            self.directory = directory
            self._folder = folder
            self.epoch = uuid.uuid4().hex[:12]
            self._photos = found
            self._by_name = {p.name: p for p in found}
            self._details = OrderedDict()
            self._unreadable = {}
            if announce:
                self._publish_locked(FolderChanged(folder_name(directory), self.epoch))

    def add(self, path: Path, move_in: bool = True) -> Photo | None:
        """None when move_in is False and the folder was switched away from the photo's."""
        path = Path(path)
        if not has_jpeg_end_marker(path):
            raise IncompleteJpeg(path.name)
        stat = path.stat()
        try:
            details = self._decode(path.name, "header", _signature(stat), lambda: describe(path))
        except Unreadable:
            # Listed all the same, as a later scan lists it without decoding it, and shown as a photo that cannot be drawn.
            details = None
        taken, version, size = _taken(capture_time(path), stat), _version(stat), stat.st_size
        with self._lock:
            if not same_dir(path.parent, self.directory):
                if not move_in:
                    return None
                # An FTP session that logged in before a folder switch still writes under the old folder.
                target = unused_path(self.directory / path.name)
                shutil.move(path, target)
                path = target
            existing = self._by_name.get(path.name)
            if existing is not None and existing.bytes == size:
                return existing
            key = (taken, path.name)
            # Another FTP server can resume an upload cut off before this launch, and viewers must keep their place on the photo.
            in_place = existing is not None and self._fits(existing.index, key)
            if existing is not None and not in_place:
                self._unlist_locked([existing])
            index = existing.index if in_place else bisect.bisect(self._photos, key, key=_order)
            photo = Photo(index=index, name=path.name, taken=taken, version=version, bytes=size)
            if in_place:
                self._photos[index] = photo
            else:
                self._photos.insert(index, photo)
            self._by_name[photo.name] = photo
            if details is not None:
                self._remember(photo.name, details)
            if in_place or index == len(self._photos) - 1:
                self._publish_locked(Added(self.epoch, photo))
            else:
                for i in range(index + 1, len(self._photos)):
                    moved = self._photos[i] = replace(self._photos[i], index=i)
                    self._by_name[moved.name] = moved
                epoch, self.epoch = self.epoch, uuid.uuid4().hex[:12]
                self._publish_locked(Inserted(epoch, self.epoch, photo, len(self._photos)))
        log.info("new photo %s", photo.name)
        return photo

    def _remember(self, name: str, details: Details) -> None:
        self._details[name] = details
        self._details.move_to_end(name)
        if len(self._details) > DETAILS_KEPT:
            self._details.popitem(last=False)

    def _fits(self, index: int, key: tuple[float, str]) -> bool:
        before = index == 0 or _order(self._photos[index - 1]) < key
        after = index == len(self._photos) - 1 or key < _order(self._photos[index + 1])
        return before and after

    def _unlist(self, epoch: str, deleted: list[Photo]) -> None:
        with self._lock:
            if self.epoch == epoch:
                self._unlist_locked(deleted)

    def _unlist_locked(self, deleted: list[Photo]) -> None:
        # A photo can leave the listing by two ways at once, such as a poll and a viewer both finding its file gone.
        listed = {id(p) for p in self._photos}
        deleted = [p for p in deleted if id(p) in listed]
        if not deleted:
            return
        gone = {id(p) for p in deleted}
        self._photos = [replace(p, index=i) for i, p in enumerate(p for p in self._photos if id(p) not in gone)]
        self._by_name = {p.name: p for p in self._photos}
        for p in deleted:
            if p.name not in self._by_name:
                self._details.pop(p.name, None)
                for read in ("header", "pixels"):
                    self._unreadable.pop((p.name, read), None)
        epoch, self.epoch = self.epoch, uuid.uuid4().hex[:12]
        event = Deleted(epoch, self.epoch, tuple(p.index for p in deleted), len(self._photos))
        self._publish_locked(event)

    def _publish_locked(self, event: object) -> None:
        for q in list(self._subscribers):
            if q.maxsize and q.qsize() >= q.maxsize - 1:
                self._subscribers.discard(q)
                q.put(FellBehind())
            else:
                q.put(event)

    def end(self, q: queue.Queue) -> None:
        """Ends a subscriber's stream the way falling behind does; under the lock, so nothing else can fill the slot FellBehind needs."""
        with self._lock:
            if q in self._subscribers:
                self._subscribers.discard(q)
                q.put_nowait(FellBehind())

    def subscribe(self) -> queue.Queue:
        return self._subscribe(queue.Queue(EVENTS_KEPT + 1))

    def subscribe_unbounded(self) -> queue.Queue:
        return self._subscribe(queue.Queue())

    def _subscribe(self, q: queue.Queue) -> queue.Queue:
        with self._lock:
            self._subscribers.add(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            self._subscribers.discard(q)

    def notify(self, item: object) -> None:
        """For news that the event streams carry beside the photos'."""
        with self._lock:
            self._publish_locked(item)

    def list(self) -> list[Photo]:
        with self._lock:
            return list(self._photos)

    def snapshot(self) -> tuple[str, Path, list[Photo]]:
        with self._lock:
            return self.epoch, self.directory, list(self._photos)

    def page(self, before: int | None, limit: int) -> tuple[str, int, list[Photo]]:
        with self._lock:
            total = len(self._photos)
            end = total if before is None else min(max(before, 0), total)
            return self.epoch, total, self._photos[max(0, end - limit) : end]

    def find(self, names: Iterable[str]) -> tuple[str, int, list[Photo], Path]:
        """The listed photos of these names, oldest first, and the folder they are listed in; a name not listed is left out."""
        with self._lock:
            found = [self._by_name[name] for name in set(names) if name in self._by_name]
            return self.epoch, len(self._photos), sorted(found, key=lambda p: p.index), self.directory

    def details(self, name: str) -> tuple[Photo, Details]:
        with self._lock:
            photo = self._by_name[name]
            known = self._details.get(name)
            if known is not None:
                self._details.move_to_end(name)
            directory = self.directory
        if known is None:
            path = directory / name
            try:
                known = self._decode(name, "header", _signature(path.stat()), lambda: describe(path))
            except (FileNotFoundError, Unreadable) as err:
                self._unlist_if_lost(name, path, err)
                return photo, Details()
            except OSError as err:
                log.warning("cannot read %s: %s", name, err)
                return photo, Details()
            with self._lock:
                if self._by_name.get(name) is photo:
                    self._remember(name, known)
        return photo, known

    def has(self, name: str) -> bool:
        with self._lock:
            return name in self._by_name

    def path(self, name: str) -> Path:
        with self._lock:
            if name not in self._by_name:
                raise KeyError(name)
            return self.directory / name

    def open(self, path: Path) -> BinaryIO:
        """The file of a photo found by path(), open for reading; KeyError if it is gone, which also unlists it."""
        try:
            return path.open("rb")
        except FileNotFoundError as err:
            self._unlist_if_lost(path.name, path, err)
            raise

    @contextmanager
    def rendition(self, source: Path, kind: Rendition, abandoned: Callable[[], bool] | None = None) -> Iterator[Path]:
        """Yields the rendition of a photo found by path(), made if missing or stale; trimming skips it until the block ends.

        KeyError if the photo has just been unlisted, Unreadable if Pillow cannot draw it."""
        name = source.name
        target = self.cache.target(kind, source)
        with self.cache.claim(target) as claim:
            try:
                if not _is_fresh(target, source, kind):
                    # One lock per file, so a request from the viewer never waits behind the prerenderer's work on another photo.
                    with _acquired(claim.lock, abandoned):
                        if not _is_fresh(target, source, kind):
                            self._render(name, source, target, kind, abandoned)
                else:
                    _mark_served(target)
            except (FileNotFoundError, Unreadable) as err:
                failure = err
            else:
                yield target
                return
        # Outside the claim, since unlisting removes this rendition.
        self._unlist_if_lost(name, source, failure)
        raise failure

    def _render(self, name: str, source: Path, target: Path, kind: Rendition, abandoned: Callable[[], bool] | None) -> None:
        signature = _signature(source.stat())

        def render() -> bytes:
            with _acquired(self._render_slots[kind], abandoned):
                return _rendered(source, kind)

        data = self._decode(name, "pixels", signature, render)
        partial = _partial(target)
        try:
            out = _created(partial)
        except OSError:
            # Any error, since macOS may report the folder removed under this open as EINVAL, and another thread may have made it again before a check.
            out = _created(partial)
        try:
            with out:
                out.write(data)
            os.replace(partial, target)
        except OSError:
            with suppress(OSError):
                partial.unlink(missing_ok=True)
            raise
        self.cache.added(kind, len(data))
        os.utime(target, ns=(time.time_ns(), signature[0]))

    def _decode(self, name: str, what: Read, signature: tuple[int, int], read: Callable[[], T]) -> T:
        """A file that failed once fails at once, before waiting for a render slot, until its signature changes."""
        with self._lock:
            if self._unreadable.get((name, what)) == signature:
                raise Unreadable(f"{name}: failed before")
        try:
            return read()
        except Unreadable as err:
            log.warning("cannot read %s: %s", name, err)
            with self._lock:
                self._unreadable[(name, what)] = signature
            raise

    def _unlist_if_lost(self, name: str, path: Path, failure: OSError | Unreadable) -> None:
        """Raises KeyError once it has unlisted a photo whose file is gone, or cut short for good, the way a hand delete does."""
        try:
            if isinstance(failure, FileNotFoundError):
                # A whole folder gone is more likely an unplugged drive that comes back than photos deleted.
                lost = path.parent.is_dir() and not path.exists()
            else:
                lost = cut_off_before(path, time.time() - STILL_ARRIVING_SECONDS)
        except OSError:
            return
        if not lost:
            return
        with self._unlisting:
            with self._lock:
                photo, epoch = self._by_name.get(name), self.epoch
                moved = not same_dir(path.parent, self.directory)
            if moved:
                return
            if photo is not None:
                log.info("unlisting %s: %s", name, "its file is gone" if isinstance(failure, FileNotFoundError) else "not a whole JPEG")
                self._unlist(epoch, [photo])
                _remove_renditions(self.cache.targets(path))
        raise KeyError(name)

    def unlist_gone(self, epoch: str, directory: Path, photos: list[Photo]) -> None:
        if not photos:
            return
        with self._unlisting:
            with self._lock:
                current, folder = self.epoch == epoch, self._folder
            if not current:
                return
            try:
                # A share that drops can leave its mount point behind as an empty folder on another disk.
                if not _same_folder(directory, folder):
                    return
                # Read again by exact name: a file put back since the poll stays, and one renamed only in case leaves.
                names = {entry.name for entry in list_jpegs(directory)}
                if not _same_folder(directory, folder):
                    return
            except OSError:
                # A whole folder gone is more likely an unplugged drive that comes back than photos deleted.
                return
            gone = [p for p in photos if p.name not in names]
            if not gone:
                return
            log.info("unlisting %d photos whose files are gone", len(gone))
            self._unlist(epoch, gone)
        for p in gone:
            _remove_renditions(self.cache.targets(directory / p.name))


def _same_folder(directory: Path, listed: os.stat_result) -> bool:
    found = os.stat(directory)
    born = _born(found)
    # A drive attached again after another disk keeps its folders under a new st_dev, and inodes are numbered per drive.
    return found.st_dev == listed.st_dev or 0 not in born and born == _born(listed)


def _born(found: os.stat_result) -> tuple[int, float]:
    # 0 where it is unknown: an ExFAT or FAT32 root has no birth time, some network drives report inode 0, and Windows before Python 3.12 has no birth time.
    return found.st_ino, getattr(found, "st_birthtime", 0)


def _signature(stat: os.stat_result) -> tuple[int, int]:
    return stat.st_mtime_ns, stat.st_size


def _created(partial: Path) -> BinaryIO:
    partial.parent.mkdir(parents=True, exist_ok=True)
    # A new file, never one already there: a symlink in its place would be written through, onto a file elsewhere.
    partial.unlink(missing_ok=True)
    return partial.open("xb")


def _remove_renditions(targets: list[Path]) -> None:
    for target in targets:
        for leftover in (target, _partial(target)):
            try:
                leftover.unlink(missing_ok=True)
            except OSError as err:
                log.warning("cannot remove %s: %s", leftover, err)


def _order(photo: Photo) -> tuple[float, str]:
    return photo.taken, photo.name


def _taken(captured: datetime | None, stat: os.stat_result) -> float:
    if captured is not None:
        try:
            # The camera's clock has no zone, so it is read as this PC's local time.
            return captured.timestamp()
        except (OverflowError, OSError, ValueError):
            # Out of the local clock's range, as before 1970 on Windows, or at the very edges of years 1 and 9999.
            pass
    return stat.st_mtime


def _version(stat: os.stat_result) -> str:
    return "%d-%d" % _signature(stat)


def _scan(directory: Path) -> list[Photo]:
    found: dict[str, os.stat_result] = {}
    now = time.time()
    for entry in list_jpegs(directory):
        try:
            stat = entry.stat()
            # Nothing at all to show, such as an upload cut off by a crash before its first byte reached the disk.
            if not stat.st_size:
                continue
            # Listed now, a photo still arriving would never be announced once whole; the upload or the watcher adds it then.
            if now - stat.st_mtime < STILL_ARRIVING_SECONDS and not has_jpeg_end_marker(Path(entry.path)):
                continue
        except OSError as err:
            log.warning("skipping %s: %s", entry.name, err)
            continue
        found[entry.name] = stat
    with ThreadPoolExecutor(CAPTURE_READERS) as pool:
        reads = {name: pool.submit(capture_time, directory / name) for name in found}
    captured = {}
    for name, read in reads.items():
        try:
            captured[name] = read.result()
        except OSError as err:
            log.warning("cannot read when %s was taken: %s", name, err)
    photos = (Photo(index=0, name=name, taken=_taken(captured.get(name), stat), version=_version(stat), bytes=stat.st_size) for name, stat in found.items())
    return [replace(p, index=i) for i, p in enumerate(sorted(photos, key=_order))]
