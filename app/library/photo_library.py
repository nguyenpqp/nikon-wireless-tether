from __future__ import annotations

import logging
import os
import queue
import shutil
import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import Callable, Iterable, Iterator
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import replace
from pathlib import Path
from typing import BinaryIO, Literal, TypeVar

from ..system import trash
from .exif import describe
from .cache import RenditionCache
from .files import cut_off_before, folder_name, has_jpeg_end_marker, list_jpegs, same_dir, unused_path
from .model import RENDITIONS, Added, Deleted, Deletion, Details, FellBehind, FolderChanged, IncompleteJpeg, Photo, Refused, Rendition, Unreadable
from .render import _acquired, _is_fresh, _mark_served, _partial, _rendered

log = logging.getLogger(__name__)

STILL_ARRIVING_SECONDS = 60
RENDER_SLOTS_PER_KIND = max(1, (os.cpu_count() or 2) // 2)
DETAILS_KEPT = 1000
EVENTS_KEPT = 1000

T = TypeVar("T")
Read = Literal["header", "pixels"]


class PhotoLibrary:
    def __init__(self, directory: Path, cache: RenditionCache):
        self.directory = Path(directory)
        self.cache = cache
        self.directory.mkdir(parents=True, exist_ok=True)
        self.epoch = ""
        self._device = 0
        self._photos: list[Photo] = []
        self._by_name: dict[str, Photo] = {}
        self._details: OrderedDict[str, Details] = OrderedDict()
        # The (mtime_ns, size) a photo had when Pillow failed on it, so it is not decoded again until the file changes.
        # Keyed by what was read too: a photo whose pixels are broken can still have a readable header.
        self._unreadable: dict[tuple[str, Read], tuple[int, int]] = {}
        self._subscribers: set[queue.Queue] = set()
        self._lock = threading.Lock()
        self._deleting = threading.Lock()
        # Names whose file a running delete moves away, so a new shot that takes the name joins the listing instead of replacing the leaving entry.
        self._leaving: set[str] = set()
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
        device = _device(directory)
        with self._lock:
            self.directory = directory
            self._device = device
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
            # Listed all the same, as a later scan lists it without opening it, and shown as a photo that cannot be drawn.
            details = None
        size = stat.st_size
        with self._lock:
            if not same_dir(path.parent, self.directory):
                if not move_in:
                    return None
                # An FTP session that logged in before a folder switch still writes under the old folder.
                target = unused_path(self.directory / path.name)
                shutil.move(path, target)
                path = target
            existing = None if path.name in self._leaving else self._by_name.get(path.name)
            if existing is not None and existing.bytes == size:
                return existing
            # Another FTP server can resume an upload cut off before this launch, and viewers must keep their place on the photo.
            index = len(self._photos) if existing is None else existing.index
            photo = Photo(index=index, name=path.name, received_at=time.time(), bytes=size)
            if existing is None:
                self._photos.append(photo)
            else:
                self._photos[index] = photo
            self._by_name[photo.name] = photo
            if details is not None:
                self._remember(photo.name, details)
            self._publish_locked(Added(self.epoch, photo))
        log.info("new photo %s", photo.name)
        return photo

    def delete(self, epoch: str, indexes: Iterable[int], permanent: bool) -> Deletion:
        """permanent is what the admin was told: True only when the folder has no Trash."""
        with self._deleting:
            with self._lock:
                if epoch != self.epoch:
                    raise Refused("stale")
                wanted = sorted(set(indexes))
                if wanted and not 0 <= wanted[0] <= wanted[-1] < len(self._photos):
                    raise IndexError("not an index of this listing")
                chosen = [self._photos[i] for i in wanted]
                directory = self.directory
            if trash.available(directory) == permanent:
                raise Refused("trash")
            deleted, failed = [], []
            try:
                for photo in chosen:
                    reason = self._remove_file(directory / photo.name, photo, permanent)
                    if reason:
                        failed.append((photo, reason))
                    else:
                        deleted.append(photo)
            finally:
                # Photos already moved must leave the listing even if a later one raised.
                if deleted:
                    self._unlist(epoch, deleted)
                with self._lock:
                    self._leaving.clear()
        log.info("deleted %d photos, %d failed", len(deleted), len(failed))
        return Deletion(deleted, failed)

    def _remove_file(self, path: Path, photo: Photo, permanent: bool) -> Literal["receiving", "failed"] | None:
        targets = self.cache.targets(path)
        with ExitStack() as held:
            # A render reads the source, which Windows will not move while it is open, and would write its rendition back after it was removed.
            for target in targets:
                held.enter_context(held.enter_context(self.cache.claim(target)).lock)
            try:
                stat = path.stat()
                # A photo edited in place has a new size too, but nothing writes to it any more.
                if stat.st_size != photo.bytes and time.time() - stat.st_mtime < STILL_ARRIVING_SECONDS:
                    return "receiving"
                with self._lock:
                    self._leaving.add(photo.name)
                if permanent:
                    path.unlink()
                else:
                    trash.move(path)
            except FileNotFoundError:
                pass
            except OSError as err:
                log.warning("cannot delete %s: %s", photo.name, err)
                with self._lock:
                    self._leaving.discard(photo.name)
                return "failed"
            _remove_renditions(targets)
        return None

    def _remember(self, name: str, details: Details) -> None:
        self._details[name] = details
        self._details.move_to_end(name)
        if len(self._details) > DETAILS_KEPT:
            self._details.popitem(last=False)

    def _unlist(self, epoch: str, deleted: list[Photo]) -> None:
        with self._lock:
            if self.epoch != epoch:
                return
            # A photo can leave the listing by two ways at once, such as a delete while a viewer finds its file gone.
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
            self.epoch = uuid.uuid4().hex[:12]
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
        # Outside the claim, since unlisting removes this rendition and a delete takes the claims after its own lock.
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
            # Another copy of the program holds none of this one's claims, so its trim may take the empty folder between mkdir and open.
            # macOS may fail that open with EINVAL rather than ENOENT, so any OSError gets the second try.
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
        # Only now, since a partial with the photo's older mtime looks abandoned to another copy's sweep.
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
        """Raises KeyError once it has unlisted a photo whose file is gone, or cut short for good, the way a delete would."""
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
        # A delete moving this file away unlists its whole batch at the end, which a new epoch from here would cancel.
        with self._deleting:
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
        # Taken first, as in _unlist_if_lost, so this new epoch cannot cancel the final unlist of a delete under way.
        with self._deleting:
            with self._lock:
                current, device = self.epoch == epoch, self._device
            if not current:
                return
            try:
                # A share that drops can leave its mount point behind as an empty folder on another disk.
                if _device(directory) != device:
                    return
                # Read again by exact name: a file put back since the poll stays, and one renamed only in case leaves.
                names = {entry.name for entry in list_jpegs(directory)}
                if _device(directory) != device:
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


def _device(directory: Path) -> int:
    return os.stat(directory).st_dev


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


def _scan(directory: Path) -> list[Photo]:
    found = []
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
        found.append((stat.st_mtime, entry.name, stat.st_size))
    found.sort()
    return [Photo(index=i, name=name, received_at=mtime, bytes=size) for i, (mtime, name, size) in enumerate(found)]
