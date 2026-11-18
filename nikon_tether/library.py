from __future__ import annotations

import itertools
import logging
import os
import queue
import shutil
import threading
import time
import uuid
from collections.abc import Callable, Iterable
from contextlib import ExitStack, contextmanager
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Literal

from PIL import Image, ImageOps

from . import trash

log = logging.getLogger(__name__)

JPEG_SUFFIXES = {".jpg", ".jpeg"}

_TAG_MODEL = 0x0110
_TAG_ORIENTATION = 0x0112
_IFD_EXIF = 0x8769
_TAG_EXPOSURE_TIME = 0x829A
_TAG_F_NUMBER = 0x829D
_TAG_ISO = 0x8827
_TAG_ISO_SPEED = 0x8833
_TAG_FOCAL_LENGTH = 0x920A
_TAG_LENS_MODEL = 0xA434


@dataclass(frozen=True)
class Rendition:
    """A smaller copy of each photo, cached in a hidden folder next to it."""

    dir: str
    size: int
    quality: int


THUMB = Rendition(".thumbs", 320, 82)
PREVIEW = Rendition(".previews", 1500, 85)
RENDITIONS = (THUMB, PREVIEW)
STILL_ARRIVING_SECONDS = 60
RENDER_SLOTS_PER_KIND = max(1, (os.cpu_count() or 2) // 2)


class IncompleteJpeg(ValueError):
    """The file does not end with a JPEG end-of-image marker."""


class Abandoned(Exception):
    """Nobody waits for the rendition any more."""


class Refused(Exception):
    def __init__(self, reason: Literal["stale", "trash"]):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Exif:
    model: str | None = None
    lens: str | None = None
    shutter: str | None = None
    aperture: str | None = None
    iso: int | None = None
    focal_length: str | None = None


@dataclass(frozen=True)
class Photo:
    index: int
    name: str
    received_at: float
    bytes: int

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class Details:
    width: int | None = None
    height: int | None = None
    exif: Exif = field(default_factory=Exif)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class Added:
    epoch: str
    photo: Photo


@dataclass(frozen=True)
class FolderChanged:
    name: str
    epoch: str


@dataclass(frozen=True)
class Deleted:
    epoch: str
    next_epoch: str
    indexes: tuple[int, ...]
    total: int


@dataclass(frozen=True)
class Deletion:
    deleted: list[Photo]
    failed: list[tuple[Photo, Literal["receiving", "failed"]]]


def folder_name(directory: Path) -> str:
    return directory.name or str(directory)


def same_dir(a: Path, b: Path) -> bool:
    # realpath folds case, trailing dots and 8.3 short names on Windows, so "PROGRA~1" matches "Program Files".
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def unused_path(path: Path) -> Path:
    if not path.exists():
        return path
    for n in itertools.count(1):
        candidate = path.with_name(f"{path.stem}-{n}{path.suffix}")
        if not candidate.exists():
            return candidate


def is_jpeg_name(name: str) -> bool:
    return Path(name).suffix.lower() in JPEG_SUFFIXES


def list_jpegs(directory: Path) -> list[os.DirEntry]:
    with os.scandir(directory) as entries:
        return [e for e in entries if e.is_file() and not e.name.startswith(".") and is_jpeg_name(e.name)]


def has_jpeg_end_marker(path: Path) -> bool:
    # A client that closes the data connection early looks like a finished
    # FTP upload, so the JPEG end-of-image marker is the only completeness signal.
    with path.open("rb") as f:
        f.seek(0, os.SEEK_END)
        f.seek(max(0, f.tell() - 64))
        tail = f.read().rstrip(b"\x00")
    return tail.endswith(b"\xff\xd9")


def _text(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, bytes):
        value = value.decode("utf-8", "replace")
    value = str(value).strip("\x00 ").strip()
    return value or None


def _format_shutter(seconds: float) -> str | None:
    if seconds <= 0:
        return None
    if seconds < 1:
        return f"1/{round(1 / seconds)}"
    return f"{seconds:g}s"


def read_exif(image: Image.Image) -> Exif:
    try:
        raw = image.getexif()
        ifd = raw.get_ifd(_IFD_EXIF)
        iso = ifd.get(_TAG_ISO, ifd.get(_TAG_ISO_SPEED))
        if isinstance(iso, (tuple, list)):
            iso = iso[0] if iso else None
        exposure = ifd.get(_TAG_EXPOSURE_TIME)
        f_number = ifd.get(_TAG_F_NUMBER)
        focal = ifd.get(_TAG_FOCAL_LENGTH)
        return Exif(
            model=_text(raw.get(_TAG_MODEL)),
            lens=_text(ifd.get(_TAG_LENS_MODEL)),
            shutter=_format_shutter(float(exposure)) if exposure else None,
            aperture=f"f/{float(f_number):g}" if f_number else None,
            iso=int(iso) if iso else None,
            focal_length=f"{float(focal):g}mm" if focal else None,
        )
    except Exception:
        # Maker-written EXIF is untrusted; a malformed tag must not block listing the photo.
        log.warning("unreadable EXIF", exc_info=True)
        return Exif()


def describe(path: Path) -> Details:
    try:
        with Image.open(path) as image:
            width, height = image.size
            if image.getexif().get(_TAG_ORIENTATION) in (5, 6, 7, 8):
                width, height = height, width
            return Details(width=width, height=height, exif=read_exif(image))
    except OSError as err:
        raise ValueError(f"{path.name}: not a readable JPEG ({err})") from err


class PhotoLibrary:
    def __init__(self, directory: Path):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.epoch = ""
        self._photos: list[Photo] = []
        self._by_name: dict[str, Photo] = {}
        self._details: dict[str, Details] = {}
        self._subscribers: set[queue.Queue] = set()
        self._lock = threading.Lock()
        self._deleting = threading.Lock()
        # Names whose file a running delete moves away, so a new shot that takes the name joins the listing instead of replacing the leaving entry.
        self._leaving: set[str] = set()
        self._render_locks: dict[Path, threading.Lock] = {}
        self._render_slots = {kind: threading.BoundedSemaphore(RENDER_SLOTS_PER_KIND) for kind in RENDITIONS}

    def scan(self) -> None:
        self._replace(self.directory, _scan(self.directory), announce=False)

    def switch(self, directory: Path) -> None:
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        self._replace(directory, _scan(directory), announce=True)
        log.info("switched folder to %s", directory)

    def _replace(self, directory: Path, found: list[Photo], announce: bool) -> None:
        with self._lock:
            self.directory = directory
            self.epoch = uuid.uuid4().hex[:12]
            self._photos = found
            self._by_name = {p.name: p for p in found}
            self._details = {}
            if announce:
                for q in self._subscribers:
                    q.put(FolderChanged(folder_name(directory), self.epoch))

    def add(self, path: Path) -> Photo:
        path = Path(path)
        if not has_jpeg_end_marker(path):
            raise IncompleteJpeg(path.name)
        details = describe(path)
        size = path.stat().st_size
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
            self._details[photo.name] = details
            for q in self._subscribers:
                q.put(Added(self.epoch, photo))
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
        targets = [path.parent / kind.dir / path.name for kind in RENDITIONS]
        with ExitStack() as held:
            # A render reads the source, which Windows will not move while it is open, and would write its rendition back after it was removed.
            for target in targets:
                held.enter_context(self._render_lock(target))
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
            for target in targets:
                for leftover in (target, _partial(target)):
                    try:
                        leftover.unlink(missing_ok=True)
                    except OSError as err:
                        log.warning("cannot remove %s: %s", leftover, err)
        return None

    def _render_lock(self, target: Path) -> threading.Lock:
        with self._lock:
            return self._render_locks.setdefault(target, threading.Lock())

    def _unlist(self, epoch: str, deleted: list[Photo]) -> None:
        with self._lock:
            if self.epoch != epoch:
                return
            gone = {id(p) for p in deleted}
            self._photos = [replace(p, index=i) for i, p in enumerate(p for p in self._photos if id(p) not in gone)]
            self._by_name = {p.name: p for p in self._photos}
            for p in deleted:
                if p.name not in self._by_name:
                    self._details.pop(p.name, None)
            self.epoch = uuid.uuid4().hex[:12]
            event = Deleted(epoch, self.epoch, tuple(p.index for p in deleted), len(self._photos))
            for q in self._subscribers:
                q.put(event)

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue()
        with self._lock:
            self._subscribers.add(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            self._subscribers.discard(q)

    def notify(self, item: object) -> None:
        """For news that the event streams carry beside the photos'."""
        with self._lock:
            for q in self._subscribers:
                q.put(item)

    def list(self) -> list[Photo]:
        with self._lock:
            return list(self._photos)

    def page(self, before: int | None, limit: int) -> tuple[str, int, list[Photo]]:
        with self._lock:
            total = len(self._photos)
            end = total if before is None else min(max(before, 0), total)
            return self.epoch, total, self._photos[max(0, end - limit) : end]

    def details(self, name: str) -> tuple[Photo, Details]:
        with self._lock:
            photo = self._by_name[name]
            known = self._details.get(name)
            directory = self.directory
        if known is None:
            try:
                known = describe(directory / name)
            except (OSError, ValueError) as err:
                log.warning("cannot read %s: %s", name, err)
                return photo, Details()
            with self._lock:
                if self._by_name.get(name) is photo:
                    self._details[name] = known
        return photo, known

    def has(self, name: str) -> bool:
        with self._lock:
            return name in self._by_name

    def path(self, name: str) -> Path:
        with self._lock:
            if name not in self._by_name:
                raise KeyError(name)
            return self.directory / name

    def rendition(self, name: str, kind: Rendition, abandoned: Callable[[], bool] | None = None) -> Path:
        source = self.path(name)
        target = source.parent / kind.dir / name
        if _is_fresh(target, source):
            return target
        # One lock per file, so a request from the viewer never waits behind the prerenderer's work on another photo.
        with _acquired(self._render_lock(target), abandoned):
            if _is_fresh(target, source):
                return target
            target.parent.mkdir(exist_ok=True)
            partial = _partial(target)
            with _acquired(self._render_slots[kind], abandoned), Image.open(source) as image:
                # draft() makes the decoder scale by DCT, about 10x faster on 24 MP files.
                image.draft("RGB", (kind.size, kind.size))
                image = ImageOps.exif_transpose(image)
                image.thumbnail((kind.size, kind.size))
                image.convert("RGB").save(
                    partial, format="JPEG", quality=kind.quality, icc_profile=image.info.get("icc_profile")
                )
            os.replace(partial, target)
        return target


@contextmanager
def _acquired(lock, abandoned: Callable[[], bool] | None):
    if abandoned is None:
        lock.acquire()
    else:
        while not lock.acquire(timeout=0.05):
            if abandoned():
                raise Abandoned
    try:
        yield
    finally:
        lock.release()


def _partial(target: Path) -> Path:
    return target.with_name(target.name + ".tmp")


def _is_fresh(target: Path, source: Path) -> bool:
    return target.exists() and target.stat().st_mtime >= source.stat().st_mtime


def _scan(directory: Path) -> list[Photo]:
    found = []
    now = time.time()
    for entry in list_jpegs(directory):
        try:
            stat = entry.stat()
            # Listed now, a photo still arriving would never be announced once whole; the upload or the watcher adds it then.
            if now - stat.st_mtime < STILL_ARRIVING_SECONDS and not has_jpeg_end_marker(Path(entry.path)):
                continue
        except OSError as err:
            log.warning("skipping %s: %s", entry.name, err)
            continue
        found.append((stat.st_mtime, entry.name, stat.st_size))
    found.sort()
    return [Photo(index=i, name=name, received_at=mtime, bytes=size) for i, (mtime, name, size) in enumerate(found)]


class FolderWatcher:
    """Adds JPEGs that appear in the folder without going through the FTP server."""

    def __init__(self, library: PhotoLibrary, interval: float = 1.0):
        self.library = library
        self.interval = interval
        self._last_size: dict[str, int] = {}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def poll(self) -> None:
        listed = {p.name: p.bytes for p in self.library.list()}
        for entry in list_jpegs(self.library.directory):
            path = Path(entry.path)
            try:
                # The size from the listing is free on Windows but can lag behind a file still open for writing there.
                if listed.get(entry.name) == entry.stat().st_size:
                    continue
                size = path.stat().st_size
                stable = size > 0 and self._last_size.get(path.name) == size
                self._last_size[path.name] = size
                if stable and has_jpeg_end_marker(path):
                    self.library.add(path)
                    del self._last_size[path.name]
            except (OSError, ValueError) as err:
                log.warning("cannot read %s yet: %s", path.name, err)

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="folder-watcher", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            self.poll()


class Prerenderer:
    _STOP = object()

    def __init__(self, library: PhotoLibrary):
        self.library = library
        self._events = library.subscribe()
        self._thread = threading.Thread(target=self._run, name="prerender", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._events.put(self._STOP)
        self._thread.join(timeout=5)
        self.library.unsubscribe(self._events)

    def _run(self) -> None:
        pending: list[tuple[Rendition, str]] = []
        while True:
            try:
                event = self._events.get(block=not pending)
            except queue.Empty:
                self._render(*pending.pop())
                continue
            if event is self._STOP:
                return
            if isinstance(event, FolderChanged):
                pending = []
            elif isinstance(event, Added):
                pending += [(kind, event.photo.name) for kind in reversed(RENDITIONS)]

    def _render(self, kind: Rendition, name: str) -> None:
        try:
            self.library.rendition(name, kind)
        except KeyError:
            pass
        except Exception as err:
            log.warning("cannot render %s %s: %s", kind.dir, name, err)
