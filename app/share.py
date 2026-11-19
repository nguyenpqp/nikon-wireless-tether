from __future__ import annotations

import hmac
import json
import logging
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Literal
from urllib.parse import parse_qs, urlsplit

from .system.config import ConfigFile
from .library.files import folder_name, list_jpegs, same_dir
from .library.model import PREVIEW, FolderChanged
from .library.photo_library import PhotoLibrary
from .library.watcher import FolderWatcher
from .camera.station import _listening_on_loopback
from .server.events import EndStream, ShareChanged
from .server.servers import AlbumServer

log = logging.getLogger(__name__)

NAME_MAX = 80
_SECRET = re.compile(r"[A-Za-z0-9_-]{22,64}")
_ID = re.compile(r"[0-9a-f]{8}")
FUNNEL_PORT = 443
WATCH_SECONDS = 1.0
CLI_TIMEOUT = 30
_STOP = object()


@dataclass(frozen=True)
class Album:
    id: str
    name: str
    folder: Path
    secret: str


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
    if not (
        isinstance(album_id, str) and _ID.fullmatch(album_id)
        and isinstance(name, str) and 0 < len(name) <= NAME_MAX
        and isinstance(folder, str) and folder
        and isinstance(secret, str) and _SECRET.fullmatch(secret)
    ):
        return None
    return Album(album_id, name, Path(folder), secret)


def _album_to_config(album: Album) -> dict:
    return {"id": album.id, "name": album.name, "folder": str(album.folder), "secret": album.secret}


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
        albums = [_parse_album(raw) for raw in saved] if isinstance(saved, list) else []
        if None in albums:
            log.warning("skipping unreadable albums in %s", config.path)
        self._albums: dict[str, Album] = {album.id: album for album in albums if album is not None}
        self._own: dict[str, tuple[PhotoLibrary, FolderWatcher]] = {}
        self._unreadable: set[str] = set()
        self._preview_cap = PREVIEW.cap
        # Unbounded, since a bounded queue that filled up would drop this one and it would never hear the camera move again.
        self._events = camera.subscribe_unbounded()
        self._thread = threading.Thread(target=self._follow_camera, name="albums", daemon=True)

    def start(self) -> None:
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

    def set_preview_cap(self, cap_bytes: int) -> None:
        """The camera folder's cap holds for every album folder's own .previews too."""
        with self._lock:
            self._preview_cap = cap_bytes
            own = [library for library, _ in self._own.values()]
        for library in own:
            library.set_cap(PREVIEW, cap_bytes)

    def find(self, secret: str) -> Album | None:
        found = None
        # Every secret is compared in full, so the time taken tells nothing about any of them.
        for album in self.list():
            if hmac.compare_digest(album.secret, secret):
                found = album
        return found

    def library(self, album: Album) -> PhotoLibrary | None:
        built = self._built(album)
        if built is None:
            # A scan of a slow drive must not hold up visitors of the other albums, who need self._lock for every request.
            with self._build_lock:
                built = self._built(album) or self._build(album)
            if built is None:
                return None
        library, watcher = built
        return None if watcher is not None and watcher.missing else library

    def serves(self, album: Album, library: PhotoLibrary) -> bool:
        """Whether the album's link still works and this library still serves it; builds nothing."""
        built = self._built(album)
        return self.find(album.secret) is not None and built is not None and built[0] is library

    def count(self, album: Album) -> int | None:
        """Without building a library, so showing the card starts no folder watcher while nobody can visit."""
        built = self._built(album)
        if built is not None:
            library, watcher = built
            return None if watcher is not None and watcher.missing else len(library.list())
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
        if album.id not in self._albums or not album.folder.is_dir():
            return None
        library = PhotoLibrary(album.folder)
        try:
            library.scan()
        except OSError as err:
            # Such as macOS refusing Desktop or Documents to a program not given access to them; every visit retries.
            if album.id not in self._unreadable:
                log.warning("cannot read album %s: %s", album.folder, err)
                self._unreadable.add(album.id)
            return None
        self._unreadable.discard(album.id)
        with self._lock:
            if album.id not in self._albums:
                return None
            # A camera move after this check retires the library once listed, but one during the scan came too early,
            # and two libraries on one folder would render and trim the same cache folders against each other.
            if same_dir(album.folder, self.camera.directory):
                return self.camera, None
            library.set_cap(PREVIEW, self._preview_cap)
            watcher = FolderWatcher(library, self.watch_seconds)
            watcher.start()
            own = self._own[album.id] = (library, watcher)
        return own

    def add(self, folder: Path) -> Album:
        folder = Path(folder).expanduser().resolve()
        if not folder.is_dir():
            raise Refusal(400, "not_a_folder")
        with self._lock:
            if any(same_dir(a.folder, folder) for a in self._albums.values()):
                raise Refusal(409, "duplicate")
            album = Album(secrets.token_hex(4), folder_name(folder)[:NAME_MAX], folder, new_secret())
            self._save_locked({**self._albums, album.id: album})
        return album

    def rename(self, album_id: object, name: object) -> None:
        name = name.strip() if isinstance(name, str) else ""
        if not 0 < len(name) <= NAME_MAX or not name.isprintable():
            raise Refusal(400, "invalid_name")
        with self._lock:
            album = self._get(album_id)
            self._save_locked({**self._albums, album.id: replace(album, name=name)})

    def change_link(self, album_id: object) -> None:
        with self._lock:
            album = self._get(album_id)
            self._save_locked({**self._albums, album.id: replace(album, secret=new_secret())})
        self._end_streams(album.id)

    def remove(self, album_id: object) -> None:
        with self._lock:
            album = self._get(album_id)
            self._save_locked({k: v for k, v in self._albums.items() if k != album.id})
            own = self._own.pop(album.id, None)
        if own is not None:
            own[1].stop()
        self._end_streams(album.id, own)

    def _get(self, album_id: object) -> Album:
        album = self._albums.get(album_id) if isinstance(album_id, str) else None
        if album is None:
            raise Refusal(404, "no_album")
        return album

    def _save_locked(self, albums: dict[str, Album]) -> None:
        self.config.update(albums=[_album_to_config(a) for a in albums.values()])
        self._albums = albums

    def _end_streams(self, album_id: str, own: tuple[PhotoLibrary, FolderWatcher] | None = None) -> None:
        """Open pages hold an event stream on whichever library served them, and must stop hearing about this album."""
        with self._lock:
            own = own or self._own.get(album_id)
        self.camera.notify(EndStream(album_id))
        if own is not None:
            own[0].notify(EndStream(album_id))

    def _follow_camera(self) -> None:
        while (item := self._events.get()) is not _STOP:
            if isinstance(item, FolderChanged):
                self._camera_moved()

    def _camera_moved(self) -> None:
        directory = self.camera.directory
        with self._lock:
            moved = {k: own for k, own in self._own.items() if same_dir(self._albums[k].folder, directory)}
            for k in moved:
                del self._own[k]
        for album_id, (library, watcher) in moved.items():
            watcher.stop()
            library.notify(EndStream(album_id))
        self.on_change()


RemoteState = Literal["missing", "failed", "needs_login", "stopped", "no_https", "no_funnel", "port_blocked", "busy", "stale", "off", "on"]


@dataclass(frozen=True)
class Remote:
    state: RemoteState
    url: str | None = None
    detail: str | None = None


def find_tailscale() -> list[str] | None:
    candidates = [shutil.which("tailscale")]
    if sys.platform == "darwin":
        # The Mac app does not put its CLI on PATH unless the user asks it to.
        candidates.append("/Applications/Tailscale.app/Contents/MacOS/Tailscale")
    elif sys.platform == "win32":
        candidates.append(os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Tailscale", "tailscale.exe"))
    return next(([c] for c in candidates if c and os.path.isfile(c)), None)


class Tailscale:
    def __init__(self, find: Callable[[], list[str] | None] = find_tailscale, timeout: float = CLI_TIMEOUT):
        self.find = find
        self.timeout = timeout

    def check(self, port: int, old_port: int | None = None) -> Remote:
        """old_port is where this program last pointed Funnel, which a Funnel still pointing there is left over from."""
        command = self.find()
        if command is None:
            return Remote("missing")
        try:
            status = self._json(command, "status", "--json", "--peers=false")
        except _Failed as failed:
            return Remote("failed", detail=str(failed))
        backend = status.get("BackendState")
        if backend in ("NeedsLogin", "NeedsMachineAuth"):
            return Remote("needs_login")
        if backend != "Running":
            return Remote("stopped")
        node = status.get("Self") or {}
        caps = node.get("CapMap") or {}
        # The same two checks tailscale makes before it turns Funnel on, which would otherwise wait for a browser.
        if "https" not in caps:
            return Remote("no_https")
        if "funnel" not in caps:
            return Remote("no_funnel")
        if not _funnel_port_allowed(caps):
            return Remote("port_blocked")
        host = str(node.get("DNSName") or "").rstrip(".")
        if not host:
            return Remote("failed", detail="tailscale status has no DNSName")
        try:
            serve = self._json(command, "funnel", "status", "--json")
        except _Failed as failed:
            return Remote("failed", detail=str(failed))
        return Remote(_serving(serve, host, port, old_port), url=f"https://{host}")

    def enable(self, port: int, old_port: int | None = None) -> Remote:
        remote = self.check(port, old_port)
        if remote.state == "stale":
            remote = self._switch(port, old_port, _OFF)
        if remote.state != "off":
            return remote
        return self._switch(port, old_port, ("funnel", "--bg", "--yes", f"--https={FUNNEL_PORT}", str(port)))

    def disable(self, port: int, old_port: int | None = None) -> Remote:
        remote = self.check(port, old_port)
        if remote.state not in ("on", "stale"):
            return remote
        return self._switch(port, old_port, _OFF)

    def _switch(self, port: int, old_port: int | None, args: tuple[str, ...]) -> Remote:
        try:
            self._run(self.find(), *args)
        except _Failed as failed:
            return Remote("failed", detail=str(failed))
        return self.check(port, old_port)

    def _json(self, command: list[str], *args: str) -> dict:
        out = self._run(command, *args)
        try:
            data = json.loads(out or "{}")
        except ValueError:
            raise _Failed(f"tailscale {' '.join(args)}: not JSON")
        if not isinstance(data, dict):
            raise _Failed(f"tailscale {' '.join(args)}: not a JSON object")
        return data

    def _run(self, command: list[str] | None, *args: str) -> str:
        if command is None:
            raise _Failed("tailscale is gone")
        try:
            result = subprocess.run(
                [*command, *args], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=self.timeout,
            )
        except (OSError, subprocess.TimeoutExpired) as err:
            raise _Failed(f"tailscale {' '.join(args)}: {err}")
        if result.returncode != 0:
            message = (result.stderr or result.stdout).strip().splitlines()
            raise _Failed(message[0] if message else f"tailscale {' '.join(args)} exited with {result.returncode}")
        return result.stdout


_OFF = ("funnel", f"--https={FUNNEL_PORT}", "--yes", "off")


class _Failed(Exception):
    pass


def _funnel_port_allowed(caps: dict) -> bool:
    for cap in caps:
        if cap.startswith("https://tailscale.com/cap/funnel-ports"):
            ports = parse_qs(urlsplit(cap).query).get("ports", [""])[0]
            for part in ports.split(","):
                low, _, high = part.partition("-")
                if low.isdigit() and int(low) <= FUNNEL_PORT <= int(high or low):
                    return True
            return False
    # tailscale itself decides when the control server names no ports.
    return True


def _on_443(config: dict, hostport: str) -> tuple[dict, dict]:
    handlers = ((config.get("Web") or {}).get(hostport) or {}).get("Handlers") or {}
    return handlers, (config.get("TCP") or {}).get(str(FUNNEL_PORT)) or {}


def _serving(serve: dict, host: str, port: int, old_port: int | None) -> RemoteState:
    hostport = f"{host}:{FUNNEL_PORT}"
    handlers, tcp = _on_443(serve, hostport)
    # A `tailscale funnel` left running in a terminal keeps its config apart from the --bg one.
    if any(any(_on_443(c, hostport)) for c in (serve.get("Foreground") or {}).values() if isinstance(c, dict)):
        return "busy"
    proxy = handlers.get("/", {}).get("Proxy") if len(handlers) == 1 else None
    if proxy == f"http://127.0.0.1:{port}" and (serve.get("AllowFunnel") or {}).get(hostport):
        return "on"
    if old_port is not None and old_port != port and proxy == f"http://127.0.0.1:{old_port}":
        return "stale"
    return "busy" if handlers or tcp else "off"


class Share:
    def __init__(self, config: ConfigFile, albums: Albums, port: int, addresses: Callable[[], list[str]],
                 tailscale: Tailscale, host: str = "0.0.0.0"):
        self.config = config
        self.albums = albums
        self.port = port
        self.addresses = addresses
        self.tailscale = tailscale
        self.host = host
        self.on = config.get("share_on") is True
        self.folder_on = config.get("share_folder") is not False
        self.server: AlbumServer | None = None
        self.error: str | None = None
        self._lock = threading.Lock()
        # Funnel changes run outside self._lock, since tailscale can take seconds, but never two at once.
        self._funnel_lock = threading.Lock()

    def start(self) -> None:
        self.albums.start()
        if self.on:
            with self._lock:
                self._listen_locked()
        funnel = self._funnel()
        # Funnel keeps pointing at this program across launches, so a launch changes it only when it was left behind:
        # turning off failed while Tailscale was down, --share-port moved the listener, or another program holds the port.
        if (self.on and self.server is None) or (funnel is not None and (self.server is None or funnel != self.port)):
            threading.Thread(target=self._follow, name="funnel", daemon=True).start()

    def stop(self) -> None:
        """Funnel stays on, so the links work again as soon as the program runs."""
        with self._lock:
            if self.server is not None:
                self.server.stop()
                self.server = None
        self.albums.stop()

    def state(self, remote: Remote | None = None) -> dict:
        albums = [
            {"id": album.id, "name": album.name, "path": str(album.folder), "secret": album.secret, "count": self.albums.count(album)}
            for album in self.albums.list()
        ]
        return {
            "on": self.on,
            "listening": self.server is not None,
            "error": self.error,
            "port": self.port,
            "addresses": self.addresses(),
            "remote": asdict(remote or self.tailscale.check(self.port, self._funnel())) if self.on else None,
            "platform": sys.platform,
            "albums": albums,
            "folder": {"path": str(self.albums.camera.directory), "count": len(self.albums.camera.list()), "on": self.folder_on},
        }

    def act(self, action: str, raw: dict) -> tuple[int, dict]:
        remote = None
        try:
            if action == "on":
                remote = self._turn_on()
            elif action == "off":
                self._turn_off()
            elif action in ("folder/on", "folder/off"):
                self._share_folder(action == "folder/on")
            elif action == "albums/add":
                self.albums.add(Path(raw.get("folder") or ""))
            elif action == "albums/rename":
                self.albums.rename(raw.get("id"), raw.get("name"))
            elif action == "albums/link":
                self.albums.change_link(raw.get("id"))
            elif action == "albums/remove":
                self.albums.remove(raw.get("id"))
            else:
                return 404, {"error": "no_action"}
        except Refusal as refusal:
            return refusal.status, {"error": refusal.code}
        except OSError:
            log.exception("cannot save sharing to %s", self.config.path)
            return 500, {"error": "unsaved"}
        self.albums.on_change()
        return 200, self.state(remote)

    def _turn_on(self) -> Remote:
        with self._lock:
            self._listen_locked()
            # Kiểm tra lại turns on what is already on, and must still reach Funnel when the settings file is read-only.
            if self.server is not None and not (self.on and self.config.get("share_port") == self.port):
                try:
                    self.config.update(share_on=True, share_port=self.port)
                except OSError:
                    # The card still says off, so nothing may answer on the album port.
                    if not self.on:
                        self.server.stop()
                        self.server = None
                    raise
            if self.server is not None:
                self.on = True
        # The LAN links work without Tailscale; the page explains what Funnel still needs.
        return self._follow()

    def _turn_off(self) -> None:
        unsaved = None
        with self._lock:
            self.on = False
            if self.server is not None:
                self.server.stop()
                self.server = None
            self.error = None
            # Saved under the lock, so a turn on that follows is not undone by this save arriving after it.
            try:
                self.config.update(share_on=False)
            except OSError as err:
                unsaved = err
        self._follow()
        if unsaved is not None:
            raise unsaved

    def _share_folder(self, on: bool) -> None:
        with self._lock:
            self.folder_on = on
            try:
                self.config.update(share_folder=on)
            except OSError:
                log.exception("cannot save sharing to %s", self.config.path)
                self.albums.on_change()
                raise Refusal(500, "unsaved_for_run")

    def _follow(self) -> Remote:
        """Funnel publishes the album port only while this program answers there, or it would publish whatever else does."""
        with self._funnel_lock:
            serving = self.on and self.server is not None
            switch = self.tailscale.enable if serving else self.tailscale.disable
            return self._remember(switch(self.port, self._funnel()))

    def _funnel(self) -> int | None:
        port = self.config.get("share_funnel")
        return port if type(port) is int else None

    def _remember(self, remote: Remote) -> Remote:
        saved = self._funnel()
        funnel = self.port if remote.state == "on" else None if remote.state == "off" else saved
        if funnel != saved:
            try:
                self.config.update(share_funnel=funnel)
            except OSError as err:
                log.warning("cannot save which port Funnel points at: %s", err)
        return remote

    def _listen_locked(self) -> None:
        if self.server is not None:
            return
        try:
            # Funnel sends visitors to 127.0.0.1, where another program could otherwise answer beside this one.
            if _listening_on_loopback(self.port):
                raise OSError(f"another program listens on localhost:{self.port}")
            self.server = AlbumServer(self.albums, self.host, self.port)
        except OSError as err:
            log.warning("cannot listen for albums on port %s: %s", self.port, err)
            self.error = "port_in_use"
            return
        self.error = None
        self.server.start()
