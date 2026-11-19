from __future__ import annotations

import errno
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from PIL import Image

from .model import Details, Exif, Unreadable

log = logging.getLogger(__name__)

_TAG_MODEL = 0x0110
_TAG_ORIENTATION = 0x0112
_IFD_EXIF = 0x8769
_TAG_EXPOSURE_TIME = 0x829A
_TAG_F_NUMBER = 0x829D
_TAG_ISO = 0x8827
_TAG_ISO_SPEED = 0x8833
_TAG_FOCAL_LENGTH = 0x920A
_TAG_LENS_MODEL = 0xA434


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


@contextmanager
def decoded(path: Path) -> Iterator[Image.Image]:
    """Opens a photo with Pillow; whatever Pillow raises over the file's content becomes Unreadable."""
    try:
        with Image.open(path) as image:
            yield image
    except OSError as err:
        # An errno means the disk failed, not the file, and the next read may work.
        if err.errno is not None:
            raise
        raise Unreadable(f"{path.name}: {err}") from err
    except MemoryError as err:
        # Too many large renders at once, which a later try may not hit; an errno marks it as worth retrying.
        raise OSError(errno.ENOMEM, f"{path.name}: out of memory") from err
    except Exception as err:
        # Such as DecompressionBombError for a header that claims too many pixels, or struct.error from broken EXIF.
        raise Unreadable(f"{path.name}: {type(err).__name__}: {err}") from err


def describe(path: Path) -> Details:
    with decoded(path) as image:
        width, height = image.size
        if image.getexif().get(_TAG_ORIENTATION) in (5, 6, 7, 8):
            width, height = height, width
        return Details(width=width, height=height, exif=read_exif(image))
