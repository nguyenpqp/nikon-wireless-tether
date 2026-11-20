from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Literal


@dataclass(frozen=True)
class Rendition:
    """A smaller copy of each photo, cached in the program's own folder; dir names its folder there."""

    dir: str
    size: int
    quality: int
    cap: int
    max_bytes: int


THUMB = Rendition("thumbs", 320, 82, 128 << 20, 15_000)
PREVIEW = Rendition("previews", 1500, 85, 256 << 20, 200_000)
RENDITIONS = (THUMB, PREVIEW)


class IncompleteJpeg(ValueError):
    """The file does not end with a JPEG end-of-image marker."""


class Unreadable(ValueError):
    """Pillow cannot decode the file, whatever it raised; the file itself is still there."""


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
class FellBehind:
    pass


@dataclass(frozen=True)
class Deletion:
    deleted: list[Photo]
    failed: list[tuple[Photo, Literal["receiving", "failed"]]]
