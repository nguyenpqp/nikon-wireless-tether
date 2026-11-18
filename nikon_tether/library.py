from __future__ import annotations

import dataclasses
import itertools
import logging
import os
import queue
import shutil
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from PIL import Image, ImageOps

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


class IncompleteJpeg(ValueError):
    """The file does not end with a JPEG end-of-image marker."""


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
    name: str
    received_at: float
    bytes: int
    width: int | None = None
    height: int | None = None
    exif: Exif = field(default_factory=Exif)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class FolderChanged:
    name: str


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


def list_jpegs(directory: Path) -> list[Path]:
    return [
        p
        for p in directory.iterdir()
        if p.is_file() and not p.name.startswith(".") and is_jpeg_name(p.name)
    ]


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


def describe(path: Path, received_at: float) -> Photo:
    if not has_jpeg_end_marker(path):
        raise IncompleteJpeg(path.name)
    try:
        with Image.open(path) as image:
            width, height = image.size
            if image.getexif().get(_TAG_ORIENTATION) in (5, 6, 7, 8):
                width, height = height, width
            exif = read_exif(image)
    except OSError as err:
        raise ValueError(f"{path.name}: not a readable JPEG ({err})") from err
    return Photo(
        name=path.name,
        received_at=received_at,
        bytes=path.stat().st_size,
        width=width,
        height=height,
        exif=exif,
    )


class PhotoLibrary:
    def __init__(self, directory: Path):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self._photos: list[Photo] = []
        self._by_name: dict[str, Photo] = {}
        self._subscribers: set[queue.Queue] = set()
        self._lock = threading.Lock()
        self._render_locks: dict[Path, threading.Lock] = {}

    def scan(self) -> None:
        found = _scan(self.directory)
        with self._lock:
            self._photos = found
            self._by_name = {p.name: p for p in found}

    def switch(self, directory: Path) -> None:
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        found = _scan(directory)
        with self._lock:
            self.directory = directory
            self._photos = found
            self._by_name = {p.name: p for p in found}
            for q in self._subscribers:
                q.put(FolderChanged(folder_name(directory)))
        log.info("switched folder to %s", directory)

    def add(self, path: Path) -> Photo:
        path = Path(path)
        photo = describe(path, time.time())
        with self._lock:
            if not same_dir(path.parent, self.directory):
                # An FTP session that logged in before a folder switch still writes under the old folder.
                target = unused_path(self.directory / path.name)
                shutil.move(path, target)
                photo = dataclasses.replace(photo, name=target.name)
            existing = self._by_name.get(photo.name)
            if existing is not None:
                return existing
            self._photos.append(photo)
            self._by_name[photo.name] = photo
            for q in self._subscribers:
                q.put(photo)
        log.info("new photo %s", photo.name)
        return photo

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue()
        with self._lock:
            self._subscribers.add(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            self._subscribers.discard(q)

    def list(self) -> list[Photo]:
        with self._lock:
            return list(self._photos)

    def has(self, name: str) -> bool:
        with self._lock:
            return name in self._by_name

    def path(self, name: str) -> Path:
        with self._lock:
            if name not in self._by_name:
                raise KeyError(name)
            return self.directory / name

    def rendition(self, name: str, kind: Rendition) -> Path:
        source = self.path(name)
        target = source.parent / kind.dir / name
        if _is_fresh(target, source):
            return target
        # One lock per file, so a request from the viewer never waits behind the prerenderer's work on another photo.
        with self._lock:
            render_lock = self._render_locks.setdefault(target, threading.Lock())
        with render_lock:
            if _is_fresh(target, source):
                return target
            target.parent.mkdir(exist_ok=True)
            partial = target.with_name(target.name + ".tmp")
            with Image.open(source) as image:
                # draft() makes the decoder scale by DCT, about 10x faster on 24 MP files.
                image.draft("RGB", (kind.size, kind.size))
                image = ImageOps.exif_transpose(image)
                image.thumbnail((kind.size, kind.size))
                image.convert("RGB").save(
                    partial, format="JPEG", quality=kind.quality, icc_profile=image.info.get("icc_profile")
                )
            os.replace(partial, target)
        return target


def _is_fresh(target: Path, source: Path) -> bool:
    return target.exists() and target.stat().st_mtime >= source.stat().st_mtime


def _scan(directory: Path) -> list[Photo]:
    found: list[Photo] = []
    for path in list_jpegs(directory):
        try:
            found.append(describe(path, path.stat().st_mtime))
        except ValueError as err:
            log.warning("skipping %s: %s", path.name, err)
    found.sort(key=lambda p: (p.received_at, p.name))
    return found


class FolderWatcher:
    """Adds JPEGs that appear in the folder without going through the FTP server."""

    def __init__(self, library: PhotoLibrary, interval: float = 1.0):
        self.library = library
        self.interval = interval
        self._last_size: dict[str, int] = {}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def poll(self) -> None:
        for path in list_jpegs(self.library.directory):
            if self.library.has(path.name):
                continue
            try:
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
    """Renders thumbs and previews in the background, newest photo first, so the viewer rarely waits on Pillow.

    One thread, because rendering is CPU-bound and the same PC is receiving the shoot.
    """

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
        # A stack, so a shot that just arrived jumps ahead of a folder's backlog, and every thumb in the
        # backlog comes before any preview: the strip and grid need every thumb, and a preview takes several times as long.
        pending = self._backlog()
        while True:
            try:
                event = self._events.get(block=not pending)
            except queue.Empty:
                self._render(*pending.pop())
                continue
            if event is self._STOP:
                return
            if isinstance(event, FolderChanged):
                pending = self._backlog()
            else:
                pending += [(kind, event.name) for kind in reversed(RENDITIONS)]

    def _backlog(self) -> list[tuple[Rendition, str]]:
        names = [p.name for p in self.library.list()]
        return [(kind, name) for kind in reversed(RENDITIONS) for name in names]

    def _render(self, kind: Rendition, name: str) -> None:
        try:
            self.library.rendition(name, kind)
        except KeyError:
            pass
        except Exception as err:
            log.warning("cannot render %s %s: %s", kind.dir, name, err)
