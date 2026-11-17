from __future__ import annotations

import logging
import os
import queue
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from PIL import Image, ImageOps

log = logging.getLogger(__name__)

THUMBS_DIR = ".thumbs"
THUMB_SIZE = 320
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
        # Photos already in the folder at startup stay out of the live view; the viewer offers them separately.
        self._archive: list[Photo] = []
        self._session: list[Photo] = []
        self._by_name: dict[str, Photo] = {}
        self._subscribers: set[queue.Queue] = set()
        self._lock = threading.Lock()
        self._thumb_lock = threading.Lock()

    def scan(self) -> None:
        found: list[Photo] = []
        for path in list_jpegs(self.directory):
            try:
                found.append(describe(path, path.stat().st_mtime))
            except ValueError as err:
                log.warning("skipping %s: %s", path.name, err)
        found.sort(key=lambda p: (p.received_at, p.name))
        with self._lock:
            self._archive = found
            self._session = []
            self._by_name = {p.name: p for p in found}

    def add(self, path: Path) -> Photo:
        path = Path(path)
        photo = describe(path, time.time())
        with self._lock:
            existing = self._by_name.get(photo.name)
            if existing is not None:
                return existing
            self._session.append(photo)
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
            return self._archive + self._session

    def session(self) -> list[Photo]:
        """Photos received since startup, oldest first."""
        with self._lock:
            return list(self._session)

    def archive(self) -> list[Photo]:
        """Photos that were already in the folder at startup, newest first."""
        with self._lock:
            return self._archive[::-1]

    def has(self, name: str) -> bool:
        with self._lock:
            return name in self._by_name

    def path(self, name: str) -> Path:
        if not self.has(name):
            raise KeyError(name)
        return self.directory / name

    def thumbnail(self, name: str) -> Path:
        source = self.path(name)
        thumb = self.directory / THUMBS_DIR / name
        with self._thumb_lock:
            if thumb.exists() and thumb.stat().st_mtime >= source.stat().st_mtime:
                return thumb
            thumb.parent.mkdir(exist_ok=True)
            partial = thumb.with_name(thumb.name + ".tmp")
            with Image.open(source) as image:
                # draft() makes the decoder scale by DCT, about 10x faster on 24 MP files.
                image.draft("RGB", (THUMB_SIZE, THUMB_SIZE))
                image = ImageOps.exif_transpose(image)
                image.thumbnail((THUMB_SIZE, THUMB_SIZE))
                image.convert("RGB").save(partial, format="JPEG", quality=82)
            os.replace(partial, thumb)
        return thumb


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
