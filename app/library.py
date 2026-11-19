from __future__ import annotations

import io
import itertools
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
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Literal

from PIL import Image, ImageOps

from .system import trash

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
    cap: int
    max_bytes: int


THUMB = Rendition(".thumbs", 320, 82, 256 << 20, 15_000)
PREVIEW = Rendition(".previews", 1500, 85, 1 << 30, 200_000)
# Below this a detailed photo shows blocks, so it is made smaller instead.
MIN_QUALITY = 60
RENDITIONS = (THUMB, PREVIEW)
STILL_ARRIVING_SECONDS = 60
RENDER_SLOTS_PER_KIND = max(1, (os.cpu_count() or 2) // 2)
DETAILS_KEPT = 1000
EVENTS_KEPT = 1000
PRERENDER_KEPT_PHOTOS = 500
TRIM_TO_FRACTION = 0.9


class IncompleteJpeg(ValueError):
    """The file does not end with a JPEG end-of-image marker."""


class Abandoned(Exception):
    """Nobody waits for the rendition any more."""


class Refused(Exception):
    def __init__(self, reason: Literal["stale", "trash"]):
        super().__init__(reason)
        self.reason = reason


@dataclass
class _Claim:
    lock: threading.Lock = field(default_factory=threading.Lock)
    users: int = 0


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
class FellBehind:
    pass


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
        self._details: OrderedDict[str, Details] = OrderedDict()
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
            self._details = OrderedDict()
            self._known_bytes = dict.fromkeys(RENDITIONS)
            if announce:
                self._trim_soon_locked()
                self._publish_locked(FolderChanged(folder_name(directory), self.epoch))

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
        targets = [path.parent / kind.dir / path.name for kind in RENDITIONS]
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
            for target in targets:
                for leftover in (target, _partial(target)):
                    try:
                        leftover.unlink(missing_ok=True)
                    except OSError as err:
                        log.warning("cannot remove %s: %s", leftover, err)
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
            gone = {id(p) for p in deleted}
            self._photos = [replace(p, index=i) for i, p in enumerate(p for p in self._photos if id(p) not in gone)]
            self._by_name = {p.name: p for p in self._photos}
            for p in deleted:
                if p.name not in self._by_name:
                    self._details.pop(p.name, None)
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

    def details(self, name: str) -> tuple[Photo, Details]:
        with self._lock:
            photo = self._by_name[name]
            known = self._details.get(name)
            if known is not None:
                self._details.move_to_end(name)
            directory = self.directory
        if known is None:
            try:
                known = describe(directory / name)
            except (OSError, ValueError) as err:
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

    @contextmanager
    def rendition(self, name: str, kind: Rendition, abandoned: Callable[[], bool] | None = None) -> Iterator[Path]:
        """Yields the rendition's file, made if missing or stale; trimming skips it until the block ends."""
        source = self.path(name)
        target = source.parent / kind.dir / name
        with self._claim(target) as claim:
            if not _is_fresh(target, source, kind):
                # One lock per file, so a request from the viewer never waits behind the prerenderer's work on another photo.
                with _acquired(claim.lock, abandoned):
                    if not _is_fresh(target, source, kind):
                        self._render(source, target, kind, abandoned)
            else:
                _mark_served(target)
            yield target

    def _render(self, source: Path, target: Path, kind: Rendition, abandoned: Callable[[], bool] | None) -> None:
        target.parent.mkdir(exist_ok=True)
        partial = _partial(target)
        # A new file, never one already there: a symlink in its place would be written through, onto a file elsewhere.
        partial.unlink(missing_ok=True)
        with _acquired(self._render_slots[kind], abandoned), Image.open(source) as image, partial.open("xb") as out:
            # draft() makes the decoder scale by DCT, about 10x faster on 24 MP files.
            image.draft("RGB", (kind.size, kind.size))
            image = ImageOps.exif_transpose(image)
            image.thumbnail((kind.size, kind.size))
            out.write(_encoded(image.convert("RGB"), kind, image.info.get("icc_profile")))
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

    def set_cap(self, kind: Rendition, cap_bytes: int) -> None:
        with self._lock:
            self._caps[kind] = cap_bytes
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
        for kind in RENDITIONS:
            with self._lock:
                directory, cap = self.directory, self._caps[kind]
            folder = directory / kind.dir
            if folder.is_symlink():
                # Trimming deletes the oldest files it lists, so it never follows a link out to some other folder.
                continue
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
            with self._lock:
                if self.directory == directory:
                    self._known_bytes[kind] = total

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


def _mark_served(target: Path) -> None:
    try:
        os.utime(target, ns=(time.time_ns(), target.stat().st_mtime_ns))
    except OSError as err:
        log.debug("cannot mark %s as used: %s", target, err)


_PARTIAL = ".tmp"


def _partial(target: Path) -> Path:
    return target.with_name(target.name + _PARTIAL)


def _is_fresh(target: Path, source: Path, kind: Rendition) -> bool:
    if not target.exists():
        return False
    made = target.stat()
    return made.st_mtime >= source.stat().st_mtime and made.st_size <= kind.max_bytes


def _encoded(image: Image.Image, kind: Rendition, icc: bytes | None) -> bytes:
    side = max(image.size)
    while True:
        sized = image if side == max(image.size) else image.resize(_fit(image.size, side), Image.LANCZOS)
        for quality in range(kind.quality, MIN_QUALITY - 1, -5):
            buf = io.BytesIO()
            sized.save(buf, format="JPEG", quality=quality, icc_profile=icc)
            if buf.tell() <= kind.max_bytes:
                return buf.getvalue()
        if side <= 64:
            # A colour profile can be larger than the whole cap.
            icc = None
        side = max(1, side * 4 // 5)


def _fit(size: tuple[int, int], side: int) -> tuple[int, int]:
    scale = side / max(size)
    return max(1, round(size[0] * scale)), max(1, round(size[1] * scale))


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
        self.missing = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def poll(self) -> None:
        listed = {p.name: p.bytes for p in self.library.list()}
        entries = list_jpegs(self.library.directory)
        present = {entry.name for entry in entries}
        self._last_size = {name: size for name, size in self._last_size.items() if name in present}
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
            try:
                self.poll()
                self.missing = False
            except OSError as err:
                # An unplugged drive comes back, and the photos copied onto it then must still show up.
                if not self.missing:
                    log.warning("cannot read %s: %s", self.library.directory, err)
                self.missing = True


class Prerenderer:
    _STOP = object()

    def __init__(self, library: PhotoLibrary):
        self.library = library
        self._events = library.subscribe_unbounded()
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
                del pending[:-PRERENDER_KEPT_PHOTOS * len(RENDITIONS)]

    def _render(self, kind: Rendition, name: str) -> None:
        try:
            with self.library.rendition(name, kind):
                pass
        except KeyError:
            pass
        except Exception as err:
            log.warning("cannot render %s %s: %s", kind.dir, name, err)
