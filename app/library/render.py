from __future__ import annotations

import io
import logging
import os
import time
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path

from PIL import Image, ImageOps

from .exif import decoded
from .model import Abandoned, Rendition

log = logging.getLogger(__name__)

# Below this a detailed photo shows blocks, so it is made smaller instead.
MIN_QUALITY = 60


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
    # A rendition carries its source's mtime; newer-than would keep a stale one after Finder copies an older file over the photo.
    return made.st_mtime_ns == source.stat().st_mtime_ns and made.st_size <= kind.max_bytes


def _rendered(source: Path, kind: Rendition) -> bytes:
    with decoded(source) as image:
        # draft() makes the decoder scale by DCT, about 10x faster on 24 MP files.
        image.draft("RGB", (kind.size, kind.size))
        image = ImageOps.exif_transpose(image)
        image.thumbnail((kind.size, kind.size))
        return _encoded(image.convert("RGB"), kind, image.info.get("icc_profile"))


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
