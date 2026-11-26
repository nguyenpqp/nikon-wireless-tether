from __future__ import annotations

import hmac
import logging
import os
import queue
import re
import secrets
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from pathlib import Path

from ..library.files import folder_name, list_jpegs, same_dir
from ..library.model import FolderChanged
from ..library.photo_library import PhotoLibrary
from ..library.watcher import FolderWatcher
from ..server.events import AlbumRenamed, EndStream
from ..system.config import ConfigFile

log = logging.getLogger(__name__)

NAME_MAX = 80
_SECRET = re.compile(r"[A-Za-z0-9_-]{22,64}")
_ID = re.compile(r"[0-9a-f]{8}")
WATCH_SECONDS = 1.0
_STOP = object()


@dataclass(frozen=True)
class Album:
    id: str
    name: str
    folder: Path
    secret: str
    on: bool = True


class Refusal(Exception):
    def __init__(self, status: int, code: str):
        super().__init__(code)
        self.status = status
        self.code = code


def new_secret() -> str:
    # 144 random bits: the link is the only key to the album.
    return secrets.token_urlsafe(18)


def _parse_album(raw: object) -> Album | None:
    if not isinstance(raw, dict):
        return None
    album_id, name, folder, secret = (raw.get(key) for key in ("id", "name", "folder", "secret"))
    # A value other than true or false, written by hand, keeps the link but shares nothing until the admin turns it on.
    on = raw.get("on", True) is True
    if not (
        isinstance(album_id, str) and _ID.fullmatch(album_id)
        and isinstance(name, str) and 0 < len(name) <= NAME_MAX
        and isinstance(folder, str) and folder
        and isinstance(secret, str) and _SECRET.fullmatch(secret)
    ):
        return None
    return Album(album_id, name, Path(folder), secret, on)


def _album_to_config(album: Album) -> dict:
    return {"id": album.id, "name": album.name, "folder": str(album.folder), "secret": album.secret, "on": album.on}


def _new_album(folder: Path, on: bool = True) -> Album:
    return Album(secrets.token_hex(4), folder_name(folder)[:NAME_MAX], folder, new_secret(), on)


def _a_folder(folder: Path) -> Path:
    folder = Path(folder).expanduser().resolve()
    if not folder.is_dir():
        raise Refusal(400, "not_a_folder")
    return folder


def _listable(folder: Path) -> bool:
    try:
        with os.scandir(folder) as entries:
            next(entries, None)
    except OSError:
        return False
    return True


def _for_folder(albums: Iterable[Album], folder: Path) -> Album | None:
    return next((album for album in albums if same_dir(album.folder, folder)), None)


class Albums:
    def __init__(self, config: ConfigFile, camera: PhotoLibrary, on_change: Callable[[], None] = lambda: None,
                 watch_seconds: float = WATCH_SECONDS):
        self.config = config
        self.camera = camera
        self.on_change = on_change
        self.watch_seconds = watch_seconds
        self._lock = threading.Lock()
        self._build_lock = threading.Lock()
        saved = config.get("albums")
        saved = saved if isinstance(saved, list) else []
        albums = [_parse_album(raw) for raw in saved]
        if None in albums:
            log.warning("skipping unreadable albums in %s", config.path)
        # Written back on every save, so a hand edit with a typo can still be fixed.
        self._unparsed = [raw for raw, album in zip(saved, albums) if album is None]
        self._albums: dict[str, Album] = {}
        self._merged = False
        for album in albums:
            # Albums are saved in the order they were added, so the first one on a folder holds its oldest link.
            if album is None:
                continue
            if (first := _for_folder(self._albums.values(), album.folder)) is not None:
                log.warning("dropping album %s on %s, which repeats album %s on the same folder", album.id, album.folder, first.id)
                self._merged = True
            else:
                self._albums[album.id] = album
        self._own: dict[str, tuple[PhotoLibrary, FolderWatcher]] = {}
        # Unbounded, since a bounded queue that filled up would drop this one and it would never hear the camera move again.
        self._events = camera.subscribe_unbounded()
        self._thread = threading.Thread(target=self._follow_camera, name="albums", daemon=True)

    def start(self) -> None:
        # Older versions gave the shooting folder its own LAN switch instead of an album; off there means its new album starts off.
        legacy = self.config.get("share_folder")
        with self._lock:
            self._keep_shooting_locked(on=legacy is not False, save=self._merged or legacy is not None, drop=("share_folder",))
        self._thread.start()

    def stop(self) -> None:
        self._events.put(_STOP)
        self._thread.join(timeout=5)
        self.camera.unsubscribe(self._events)
        with self._lock:
            own, self._own = list(self._own.values()), {}
        for _, watcher in own:
            watcher.stop()

    def list(self) -> list[Album]:
        with self._lock:
            return list(self._albums.values())

    def find(self, secret: str) -> Album | None:
        """The album this link opens; an album turned off opens nothing until it is turned on again."""
        album = self.find_any(secret)
        return album if album is not None and album.on else None

    def find_any(self, secret: str) -> Album | None:
        found = None
        # Every secret is compared in full, so the time taken tells nothing about any of them.
        for album in self.list():
            if hmac.compare_digest(album.secret, secret):
                found = album
        return found

    def shooting(self) -> Album | None:
        """The album on the folder the camera uploads into."""
        # Outside the lock, which every visitor's request takes, since a folder on a stalled drive can take seconds to resolve.
        return _for_folder(self.list(), self.camera.directory)

    def missing(self, album: Album) -> bool:
        built = self._built(album)
        return built is not None and built[0].missing

    def library(self, album: Album) -> PhotoLibrary | None:
        built = self._built(album)
        if built is None:
            # A scan of a slow drive must not hold up visitors of the other albums, who need self._lock for every request.
            with self._build_lock:
                built = self._built(album) or self._build(album)
            if built is None:
                return None
        library = built[0]
        return None if library.missing else library

    def serves(self, album: Album, library: PhotoLibrary) -> bool:
        """Whether the album's link still works and this library still serves it; builds nothing."""
        built = self._built(album)
        return self.find(album.secret) is not None and built is not None and built[0] is library and not library.missing

    def count(self, album: Album) -> int | None:
        """Without building a library, so showing the card starts no folder watcher while nobody can visit."""
        built = self._built(album)
        if built is not None:
            return None if built[0].missing else len(built[0].list())
        try:
            return len(list_jpegs(album.folder))
        except OSError:
            return None

    def _built(self, album: Album) -> tuple[PhotoLibrary, FolderWatcher | None] | None:
        if same_dir(album.folder, self.camera.directory):
            return self.camera, None
        with self._lock:
            return self._own.get(album.id)

    def _build(self, album: Album) -> tuple[PhotoLibrary, FolderWatcher | None] | None:
        if album.id not in self._albums:
            return None
        library = PhotoLibrary(album.folder, self.camera.cache)
        library.on_missing = lambda missing: self._album_follows_folder(album, missing)
        library.scan()
        with self._lock:
            if album.id not in self._albums or self._albums[album.id].folder != album.folder:
                return None
            # A camera move after this check retires the library once listed, but one during the scan came too early,
            # and two libraries on one folder would each list, announce and delete the same photos.
            if same_dir(album.folder, self.camera.directory):
                return self.camera, None
            watcher = FolderWatcher(library, self.watch_seconds)
            watcher.start()
            own = self._own[album.id] = (library, watcher)
        return own

    def add(self, folder: Path) -> Album:
        folder = _a_folder(folder)
        with self._lock:
            if _for_folder(self._albums.values(), folder) is not None:
                raise Refusal(409, "duplicate")
            album = _new_album(folder)
            self._save_locked({**self._albums, album.id: album})
        return album

    def rename(self, album_id: object, name: object) -> None:
        name = name.strip() if isinstance(name, str) else ""
        if not 0 < len(name) <= NAME_MAX or not name.isprintable():
            raise Refusal(400, "invalid_name")
        with self._lock:
            album = self._get(album_id)
            self._save_locked({**self._albums, album.id: replace(album, name=name)})
        self._tell(album.id, AlbumRenamed(album.id))

    def switch(self, album_id: object, on: bool) -> None:
        with self._lock:
            album = self._get(album_id)
            self._save_locked({**self._albums, album.id: replace(album, on=on)})
        if not on:
            self._tell(album.id, EndStream(album.id))

    def retry(self, album_id: object) -> None:
        with self._lock:
            album = self._get(album_id)
        built = self._built(album)
        if built is None:
            return
        try:
            built[0].switch(built[0].directory)
        except OSError:
            raise Refusal(409, "missing")

    def relocate(self, album_id: object, folder: Path) -> None:
        folder = _a_folder(folder)
        with self._lock:
            album = self._get(album_id)
            if same_dir(album.folder, self.camera.directory):
                raise Refusal(409, "shooting")
            if _for_folder((a for a in self._albums.values() if a.id != album.id), folder) is not None:
                raise Refusal(409, "duplicate")
            self._save_locked({**self._albums, album.id: replace(album, folder=folder)})
            own = self._own.pop(album.id, None)
        if own is not None:
            own[1].stop()
        self._tell(album.id, EndStream(album.id), own)

    def change_link(self, album_id: object) -> None:
        with self._lock:
            album = self._get(album_id)
            self._save_locked({**self._albums, album.id: replace(album, secret=new_secret())})
        self._tell(album.id, EndStream(album.id))

    def remove(self, album_id: object) -> None:
        with self._lock:
            album = self._get(album_id)
            # The camera keeps uploading into this folder, which would only get a new album with a new link.
            if same_dir(album.folder, self.camera.directory):
                raise Refusal(409, "shooting")
            self._save_locked({k: v for k, v in self._albums.items() if k != album.id})
            own = self._own.pop(album.id, None)
        if own is not None:
            own[1].stop()
        self._tell(album.id, EndStream(album.id), own)

    def _get(self, album_id: object) -> Album:
        album = self._albums.get(album_id) if isinstance(album_id, str) else None
        if album is None:
            raise Refusal(404, "no_album")
        return album

    def _save_locked(self, albums: dict[str, Album], drop: tuple[str, ...] = ()) -> None:
        self.config.update(albums=[_album_to_config(a) for a in albums.values()] + self._unparsed, drop=drop)
        self._albums = albums

    def _keep_shooting_locked(self, on: bool = True, save: bool = False, drop: tuple[str, ...] = ()) -> None:
        """The folder the camera uploads into always has an album, and never a second one."""
        albums = self._albums
        folder = self.camera.directory
        if _for_folder(albums.values(), folder) is None:
            album = _new_album(folder, on)
            albums = {**albums, album.id: album}
        elif not save:
            return
        try:
            self._save_locked(albums, drop)
        except OSError as err:
            # A launch or a camera move must go on when the settings file is read-only; the next run adds the album again.
            log.warning("cannot save albums to %s: %s", self.config.path, err)
            self._albums = albums

    def _tell(self, album_id: str, item: object, own: tuple[PhotoLibrary, FolderWatcher] | None = None) -> None:
        """Open pages hold an event stream on whichever library served them, so news of this album goes to both."""
        with self._lock:
            own = own or self._own.get(album_id)
        self.camera.notify(item)
        if own is not None:
            own[0].notify(item)

    def _follow_camera(self) -> None:
        check_at = time.monotonic() + self.watch_seconds
        while True:
            try:
                item = self._events.get(timeout=self.watch_seconds)
            except queue.Empty:
                item = None
            if item is _STOP:
                return
            if isinstance(item, FolderChanged):
                self._camera_moved()
            if time.monotonic() >= check_at:
                self._check_unopened_folders()
                check_at = time.monotonic() + self.watch_seconds

    def _check_unopened_folders(self) -> None:
        for album in self.list():
            if album.on and self._built(album) is None and not _listable(album.folder):
                self.library(album)

    def _album_follows_folder(self, album: Album, missing: bool) -> None:
        if missing:
            log.warning("album %s: folder %s is missing", album.id, album.folder)
            self._tell(album.id, EndStream(album.id))
        self.on_change()

    def _camera_moved(self) -> None:
        directory = self.camera.directory
        with self._lock:
            moved = {k: own for k, own in self._own.items() if same_dir(self._albums[k].folder, directory)}
            for k in moved:
                del self._own[k]
        for album_id, (library, watcher) in moved.items():
            watcher.stop()
            library.notify(EndStream(album_id))
        with self._lock:
            self._keep_shooting_locked()
        self.on_change()
