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
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import BinaryIO, Literal, TypeVar

from ..system import trash
from .exif import describe
from .files import cut_off_before, folder_name, has_jpeg_end_marker, list_jpegs, make_cache_dir, same_dir, unused_path
from .model import RENDITIONS, Added, Deleted, Deletion, Details, FellBehind, FolderChanged, IncompleteJpeg, Photo, Refused, Rendition, Unreadable
from .render import _PARTIAL, _acquired, _is_fresh, _mark_served, _partial, _rendered

log = logging.getLogger(__name__)

STILL_ARRIVING_SECONDS = 60
RENDER_SLOTS_PER_KIND = max(1, (os.cpu_count() or 2) // 2)
DETAILS_KEPT = 1000
EVENTS_KEPT = 1000
TRIM_TO_FRACTION = 0.9
# A folder the library moves off keeps this share of each cap, enough for a grid's worth of thumbs when it comes back.
LEFT_FOLDER_SHARE = 0.1

T = TypeVar("T")
Read = Literal["header", "pixels"]


@dataclass
class _Claim:
    lock: threading.Lock = field(default_factory=threading.Lock)
    users: int = 0


class PhotoLibrary:
    def __init__(self, directory: Path):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.epoch = ""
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
        self._claims: dict[Path, _Claim] = {}
        self._claims_lock = threading.Lock()
        self._render_slots = {kind: threading.BoundedSemaphore(RENDER_SLOTS_PER_KIND) for kind in RENDITIONS}
        self._caps = {kind: kind.cap for kind in RENDITIONS}
        self._known_bytes: dict[Rendition, int | None] = dict.fromkeys(RENDITIONS)
        self._trimming = False
        self._trim_again = False
        self._left: list[Path] = []

    def scan(self) -> None:
        self._replace(self.directory, _scan(self.directory), announce=False)

    def switch(self, directory: Path) -> None:
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        with self._lock:
            # The trim that _replace starts for the new folder takes this one too, and skips it when it is the same folder.
            self._left.append(self.directory)
        self._replace(directory, _scan(directory), announce=True)
        log.info("switched folder to %s", directory)

    def leave(self, directory: Path) -> None:
        """Trims a folder that nothing serves any more, unless this library serves it."""
        with self._lock:
            self._left.append(directory)
            self._trim_soon_locked()

    def _replace(self, directory: Path, found: list[Photo], announce: bool) -> None:
        with self._lock:
            self.directory = directory
            self.epoch = uuid.uuid4().hex[:12]
            self._photos = found
            self._by_name = {p.name: p for p in found}
            self._details = OrderedDict()
            self._unreadable = {}
            self._known_bytes = dict.fromkeys(RENDITIONS)
            if announce:
                self._trim_soon_locked()
                self._publish_locked(FolderChanged(folder_name(directory), self.epoch))

    def add(self, path: Path) -> Photo:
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
        targets = _rendition_paths(path)
        with ExitStack() as held:
            # A render reads the source, which Windows will not move while it is open, and would write its rendition back after it was removed.
            for target in targets:
                held.enter_context(held.enter_context(self._claim(target)).lock)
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

    @contextmanager
    def _claim(self, target: Path) -> Iterator[_Claim]:
        with self._claims_lock:
            claim = self._claims.setdefault(target, _Claim())
            claim.users += 1
        try:
            yield claim
        finally:
            with self._claims_lock:
                claim.users -= 1
                if not claim.users:
                    del self._claims[target]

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
    def rendition(self, name: str, kind: Rendition, abandoned: Callable[[], bool] | None = None) -> Iterator[Path]:
        """Yields the rendition's file, made if missing or stale; trimming skips it until the block ends.

        KeyError if the photo is not listed or has just been unlisted, Unreadable if Pillow cannot draw it."""
        source = self.path(name)
        target = source.parent / kind.dir / name
        with self._claim(target) as claim:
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
        make_cache_dir(target.parent)
        partial = _partial(target)
        # A new file, never one already there: a symlink in its place would be written through, onto a file elsewhere.
        partial.unlink(missing_ok=True)
        with partial.open("xb") as out:
            out.write(data)
        os.utime(partial, ns=(time.time_ns(), signature[0]))
        os.replace(partial, target)
        size = target.stat().st_size
        with self._lock:
            known = self._known_bytes[kind]
            if known is not None and source.parent == self.directory:
                self._known_bytes[kind] = known = known + size
            if known is None:
                if not self._trimming:
                    self._trim_soon_locked()
            elif known > self._caps[kind]:
                self._trim_soon_locked()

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
                _remove_renditions(_rendition_paths(path))
        raise KeyError(name)

    def set_caps(self, caps: dict[Rendition, int]) -> None:
        """Caps changed together share one trim pass, which scans every cache folder."""
        with self._lock:
            self._caps |= caps
            self._trim_soon_locked()

    def _trim_soon_locked(self) -> None:
        if self._trimming:
            self._trim_again = True
            return
        self._trimming = True
        threading.Thread(target=self._trim_in_background, name="rendition-trim", daemon=True).start()

    def _trim_in_background(self) -> None:
        while True:
            try:
                self.trim()
            except Exception:
                log.exception("cannot trim the cached renditions")
            with self._lock:
                if not self._trim_again:
                    self._trimming = False
                    return
                self._trim_again = False

    def trim(self) -> None:
        with self._lock:
            left, self._left, current = self._left, [], self.directory
        for directory in left:
            if same_dir(directory, current):
                continue
            for kind in RENDITIONS:
                self._trim_folder(directory / kind.dir, self._caps[kind] * LEFT_FOLDER_SHARE)
        for kind in RENDITIONS:
            with self._lock:
                directory, cap = self.directory, self._caps[kind]
            total = self._trim_folder(directory / kind.dir, cap)
            with self._lock:
                if self.directory == directory:
                    self._known_bytes[kind] = total

    def _trim_folder(self, folder: Path, cap: float) -> int:
        """The bytes left in one cache folder after removing its least recently served files down to TRIM_TO_FRACTION of cap."""
        if folder.is_symlink():
            # Trimming deletes the oldest files it lists, so it never follows a link out to some other folder.
            return 0
        found = []
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    if entry.name.endswith(_PARTIAL):
                        self._evict(folder / entry.name, folder / entry.name.removesuffix(_PARTIAL))
                        continue
                    try:
                        stat = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    found.append((stat.st_atime_ns, entry.name, stat.st_size))
        except FileNotFoundError:
            pass
        except OSError as err:
            log.warning("cannot list %s to trim it: %s", folder, err)
        total = sum(size for _, _, size in found)
        if total > cap:
            found.sort()
            for _, name, size in found:
                if total <= cap * TRIM_TO_FRACTION:
                    break
                if self._evict(folder / name):
                    total -= size
        return total

    def _evict(self, path: Path, partial_of: Path | None = None) -> bool:
        with self._claims_lock:
            if (partial_of or path) in self._claims:
                return False
            try:
                path.unlink(missing_ok=True)
            except OSError as err:
                log.warning("cannot remove %s: %s", path, err)
                return False
        return True


def _signature(stat: os.stat_result) -> tuple[int, int]:
    return stat.st_mtime_ns, stat.st_size


def _rendition_paths(path: Path) -> list[Path]:
    return [path.parent / kind.dir / path.name for kind in RENDITIONS]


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
