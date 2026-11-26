from __future__ import annotations

import hashlib
import logging
import os
import re
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

from .model import RENDITIONS, Rendition
from .render import _PARTIAL

log = logging.getLogger(__name__)

TRIM_TO_FRACTION = 0.9
# The camera folder's most recently served renditions, up to this share of each cap, go last,
# so a large album browsed by visitors cannot push out the shoot that is coming in, nor the shoot every album.
CAMERA_FOLDER_SHARE = 0.5
_KEY = re.compile(r"[0-9a-f]{16}")
# A render writes its .tmp in well under this; another copy of the program sharing the folder holds no claim here to protect it.
PARTIAL_STALE_SECONDS = 60


@dataclass
class _Claim:
    lock: threading.Lock = field(default_factory=threading.Lock)
    users: int = 0


@dataclass(frozen=True)
class _Cached:
    served_ns: int
    path: Path
    size: int
    folder: Path


class Usage(NamedTuple):
    files: int
    bytes: int


def _key(directory: Path) -> str:
    # The folder's own path, so the same folder finds its renditions again after a restart; macOS keeps the case it was typed in.
    return hashlib.sha256(os.path.normcase(os.path.realpath(directory)).encode()).hexdigest()[:16]


class RenditionCache:
    """Every library's thumbnails and previews, kept in one folder the program owns, under one cap per kind."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._caps = {kind: kind.cap for kind in RENDITIONS}
        self._known: dict[Rendition, int | None] = dict.fromkeys(RENDITIONS)
        self._landed_during_count: dict[Rendition, int | None] = dict.fromkeys(RENDITIONS)
        self._trimming = False
        self._trim_again = False
        self._camera: Callable[[], Path] | None = None
        self._claims: dict[str, _Claim] = {}
        self._claims_lock = threading.Lock()
        self._sweeping = threading.Lock()

    def favour(self, camera: Callable[[], Path]) -> None:
        """The folder whose renditions the trim removes last: the one the camera uploads into."""
        self._camera = camera

    def target(self, kind: Rendition, source: Path) -> Path:
        return self.root / kind.dir / _key(source.parent) / source.name

    def targets(self, source: Path) -> list[Path]:
        key = _key(source.parent)
        return [self.root / kind.dir / key / source.name for kind in RENDITIONS]

    @contextmanager
    def claim(self, target: Path) -> Iterator[_Claim]:
        """Trimming and clearing skip the file until the block ends; its lock lets one thread make it while others wait."""
        key = _claim_key(target)
        with self._claims_lock:
            claim = self._claims.setdefault(key, _Claim())
            claim.users += 1
        try:
            yield claim
        finally:
            with self._claims_lock:
                claim.users -= 1
                if not claim.users:
                    del self._claims[key]

    def added(self, kind: Rendition, size: int) -> None:
        with self._lock:
            if self._landed_during_count[kind] is not None:
                self._landed_during_count[kind] += size
                return
            known = self._known[kind]
            if known is None:
                if not self._trimming:
                    self._trim_soon_locked()
                return
            self._known[kind] = known + size
            if known + size > self._caps[kind]:
                self._trim_soon_locked()

    def set_caps(self, caps: dict[Rendition, int]) -> None:
        with self._lock:
            self._caps |= caps
            self._trim_soon_locked()

    def usage(self) -> dict[Rendition, Usage]:
        listed = {kind: self._listed(kind)[0] for kind in RENDITIONS}
        return {kind: Usage(len(found), sum(f.size for f in found)) for kind, found in listed.items()}

    def clear(self) -> dict[Rendition, Usage]:
        """Removes every rendition no request is making or sending, and returns what is left."""
        with self._sweeping:
            left = {kind: self._trim_kind(kind, 0, None) for kind in RENDITIONS}
            with self._lock:
                # Renders that finished during the sweep are in neither count, so the next one recounts.
                self._known = dict.fromkeys(RENDITIONS)
        log.info("cleared the cached renditions")
        return left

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
        camera = self._camera
        favoured = _key(camera()) if camera is not None else None
        with self._sweeping:
            for kind in RENDITIONS:
                with self._lock:
                    cap = self._caps[kind]
                    self._landed_during_count[kind] = 0
                try:
                    total = self._trim_kind(kind, cap, favoured).bytes
                except BaseException:
                    with self._lock:
                        landed, self._landed_during_count[kind] = self._landed_during_count[kind], None
                        known = self._known[kind]
                        if known is not None:
                            known = self._known[kind] = known + landed
                        if landed and (known is None or known > self._caps[kind]):
                            self._trim_soon_locked()
                    raise
                with self._lock:
                    landed, self._landed_during_count[kind] = self._landed_during_count[kind], None
                    self._known[kind] = total + landed
                    if landed and total + landed > self._caps[kind]:
                        self._trim_soon_locked()

    def _trim_kind(self, kind: Rendition, cap: float, favoured: str | None) -> Usage:
        """The files and bytes of this kind left after removing the least recently served down to TRIM_TO_FRACTION of cap."""
        found, partials = self._listed(kind)
        for path in partials:
            self._evict(path, path.with_name(path.name.removesuffix(_PARTIAL)))
        total = sum(f.size for f in found)
        left = Counter(f.folder for f in found)
        if total > cap:
            for cached in _eviction_order(found, favoured, cap * CAMERA_FOLDER_SHARE):
                if total <= cap * TRIM_TO_FRACTION:
                    break
                if self._evict(cached.path):
                    total -= cached.size
                    left[cached.folder] -= 1
        for folder in _key_folders(self.root / kind.dir):
            if not left[folder]:
                self._remove_if_empty_and_unclaimed(folder)
        return Usage(left.total(), total)

    def _listed(self, kind: Rendition) -> tuple[list[_Cached], list[Path]]:
        found, partials = [], []
        for folder in _key_folders(self.root / kind.dir):
            try:
                with os.scandir(folder) as entries:
                    for entry in entries:
                        if not entry.is_file(follow_symlinks=False):
                            continue
                        path = folder / entry.name
                        try:
                            stat = entry.stat(follow_symlinks=False)
                        except OSError:
                            continue
                        if entry.name.endswith(_PARTIAL):
                            if stat.st_mtime < time.time() - PARTIAL_STALE_SECONDS:
                                partials.append(path)
                            continue
                        found.append(_Cached(stat.st_atime_ns, path, stat.st_size, folder))
            except FileNotFoundError:
                pass
            except OSError as err:
                log.warning("cannot list %s: %s", folder, err)
        return found, partials

    def _remove_if_empty_and_unclaimed(self, folder: Path) -> None:
        inside = _claim_key(folder) + os.sep
        with self._claims_lock:
            if any(key.startswith(inside) for key in self._claims):
                return
            with suppress(OSError):
                folder.rmdir()

    def _evict(self, path: Path, partial_of: Path | None = None) -> bool:
        with self._claims_lock:
            if _claim_key(partial_of or path) in self._claims:
                return False
            try:
                path.unlink(missing_ok=True)
            except OSError as err:
                log.warning("cannot remove %s: %s", path, err)
                return False
        return True


def _claim_key(target: Path) -> str:
    # The cache's disk may ignore case where the photos' does not, and then IMG.JPG and img.jpg share one file, so they share one claim too.
    return str(target).casefold()


def _key_folders(kind_dir: Path) -> list[Path]:
    # Only folders this cache made, and never through a link: everything listed may be deleted.
    if kind_dir.is_symlink():
        return []
    try:
        with os.scandir(kind_dir) as entries:
            return [kind_dir / e.name for e in entries if _KEY.fullmatch(e.name) and e.is_dir(follow_symlinks=False)]
    except FileNotFoundError:
        return []
    except OSError as err:
        log.warning("cannot list %s: %s", kind_dir, err)
        return []


def _eviction_order(found: list[_Cached], favoured: str | None, reserve: float) -> list[_Cached]:
    """Least recently served first, except the camera folder's newest, up to reserve bytes, which go last."""
    kept, kept_bytes = set(), 0
    for cached in sorted((f for f in found if f.path.parent.name == favoured), key=lambda f: f.served_ns, reverse=True):
        if kept_bytes + cached.size > reserve:
            break
        kept.add(cached.path)
        kept_bytes += cached.size
    return sorted(found, key=lambda f: (f.path in kept, f.served_ns))
