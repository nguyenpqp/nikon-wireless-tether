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
from urllib.parse import parse_qs, urlsplit

from .config import ConfigFile
from .library import FolderChanged, FolderWatcher, PhotoLibrary, folder_name, same_dir
from .station import _listening_on_loopback
from .web import AlbumServer, EndStream, ShareChanged

log = logging.getLogger(__name__)

NAME_MAX = 80
_SECRET = re.compile(r"[A-Za-z0-9_-]{22,64}")
_ID = re.compile(r"[0-9a-f]{8}")
# Funnel serves https on 443, so a link needs no port.
FUNNEL_PORT = 443
# A file copied in by hand shows up after two polls that see the same size.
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
    """The folders the admin shares, each behind its own secret link.

    One folder has one live library: an album on the camera's folder uses the camera's, so an FTP upload or an
    admin delete reaches its visitors at once; any other album gets its own library, polled for files added by hand.
    """

    def __init__(self, config: ConfigFile, camera: PhotoLibrary, on_change: Callable[[], None] = lambda: None,
                 watch_seconds: float = WATCH_SECONDS):
        self.config = config
        self.camera = camera
        self.on_change = on_change
        self.watch_seconds = watch_seconds
        self._lock = threading.Lock()
        saved = config.get("albums")
        albums = [_parse_album(raw) for raw in saved] if isinstance(saved, list) else []
        if None in albums:
            log.warning("skipping unreadable albums in %s", config.path)
        self._albums: dict[str, Album] = {album.id: album for album in albums if album is not None}
        self._own: dict[str, tuple[PhotoLibrary, FolderWatcher]] = {}
        self._events = camera.subscribe()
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

    def find(self, secret: str) -> Album | None:
        found = None
        # Every secret is compared in full, so the time taken tells nothing about any of them.
        for album in self.list():
            if hmac.compare_digest(album.secret, secret):
                found = album
        return found

    def library(self, album: Album) -> PhotoLibrary | None:
        """None while the album's folder is missing, such as on an unplugged drive."""
        if same_dir(album.folder, self.camera.directory):
            return self.camera
        with self._lock:
            if album.id not in self._albums:
                return None
            own = self._own.get(album.id)
            if own is None:
                if not album.folder.is_dir():
                    return None
                library = PhotoLibrary(album.folder)
                library.scan()
                watcher = FolderWatcher(library, self.watch_seconds)
                watcher.start()
                own = self._own[album.id] = (library, watcher)
        return own[0]

    def add(self, folder: Path) -> Album:
        folder = Path(folder).expanduser().resolve()
        if not folder.is_dir():
            raise Refusal(400, "not_a_folder")
        with self._lock:
            if any(same_dir(a.folder, folder) for a in self._albums.values()):
                raise Refusal(409, "duplicate")
            album = Album(secrets.token_hex(4), folder_name(folder)[:NAME_MAX], folder, new_secret())
            self._save({**self._albums, album.id: album})
        return album

    def rename(self, album_id: object, name: object) -> None:
        name = name.strip() if isinstance(name, str) else ""
        if not 0 < len(name) <= NAME_MAX or not name.isprintable():
            raise Refusal(400, "invalid_name")
        with self._lock:
            album = self._get(album_id)
            self._save({**self._albums, album.id: replace(album, name=name)})

    def change_link(self, album_id: object) -> None:
        with self._lock:
            album = self._get(album_id)
            self._save({**self._albums, album.id: replace(album, secret=new_secret())})
        self._end_streams(album.id)

    def remove(self, album_id: object) -> None:
        with self._lock:
            album = self._get(album_id)
            self._save({k: v for k, v in self._albums.items() if k != album.id})
            own = self._own.pop(album.id, None)
        if own is not None:
            own[1].stop()
        self._end_streams(album.id, own)

    def _get(self, album_id: object) -> Album:
        album = self._albums.get(album_id) if isinstance(album_id, str) else None
        if album is None:
            raise Refusal(404, "no_album")
        return album

    def _save(self, albums: dict[str, Album]) -> None:
        """Called with self._lock held; the change stands only once it is in the settings file."""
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
        """An album on the camera's new folder drops its own library; its pages reconnect and get the camera's."""
        directory = self.camera.directory
        with self._lock:
            moved = {k: own for k, own in self._own.items() if same_dir(self._albums[k].folder, directory)}
            for k in moved:
                del self._own[k]
        for album_id, (library, watcher) in moved.items():
            watcher.stop()
            library.notify(EndStream(album_id))
        self.on_change()


@dataclass(frozen=True)
class Remote:
    """What Tailscale Funnel does for the album port; state is one of the codes the admin page explains."""

    state: str
    url: str | None = None
    detail: str | None = None


def find_tailscale() -> list[str] | None:
    """Looked up on every check, so installing Tailscale needs no restart of this program."""
    candidates = [shutil.which("tailscale")]
    if sys.platform == "darwin":
        # The Mac app does not put its CLI on PATH unless the user asks it to.
        candidates.append("/Applications/Tailscale.app/Contents/MacOS/Tailscale")
    elif sys.platform == "win32":
        candidates.append(os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Tailscale", "tailscale.exe"))
    return next(([c] for c in candidates if c and os.path.isfile(c)), None)


class Tailscale:
    """Drives the tailscale CLI, touching only this node's Funnel on port 443 and only when it points at the album port."""

    def __init__(self, find: Callable[[], list[str] | None] = find_tailscale, timeout: float = CLI_TIMEOUT):
        self.find = find
        self.timeout = timeout

    def check(self, port: int) -> Remote:
        command = self.find()
        if command is None:
            return Remote("missing")
        try:
            status = self._json(command, "status", "--json")
        except _Failed as failed:
            return Remote("failed", detail=failed.detail)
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
            return Remote("failed", detail=failed.detail)
        return Remote(_serving(serve, host, port), url=f"https://{host}")

    def enable(self, port: int) -> Remote:
        remote = self.check(port)
        if remote.state != "off":
            return remote
        try:
            self._run(self.find(), "funnel", "--bg", "--yes", f"--https={FUNNEL_PORT}", str(port))
        except _Failed as failed:
            return Remote("failed", url=remote.url, detail=failed.detail)
        return self.check(port)

    def disable(self, port: int) -> Remote:
        remote = self.check(port)
        if remote.state != "on":
            return remote
        try:
            self._run(self.find(), "funnel", f"--https={FUNNEL_PORT}", "--yes", "off")
        except _Failed as failed:
            return Remote("failed", url=remote.url, detail=failed.detail)
        return self.check(port)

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


class _Failed(Exception):
    def __init__(self, detail: str):
        super().__init__(detail)
        self.detail = detail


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


def _serving(serve: dict, host: str, port: int) -> str:
    """on when Funnel sends https://host/ to the album port; busy when 443 already serves something else."""
    hostport = f"{host}:{FUNNEL_PORT}"
    handlers = ((serve.get("Web") or {}).get(hostport) or {}).get("Handlers") or {}
    tcp = (serve.get("TCP") or {}).get(str(FUNNEL_PORT)) or {}
    ours = handlers.get("/", {}).get("Proxy") == f"http://127.0.0.1:{port}" and len(handlers) == 1
    if ours and (serve.get("AllowFunnel") or {}).get(hostport):
        return "on"
    return "busy" if handlers or tcp else "off"


class Share:
    """Album sharing: the album listener on the LAN and on loopback for Funnel, and Funnel itself.

    Turning it on persists across launches; Funnel keeps its own setting in tailscaled, which survives a reboot.
    """

    def __init__(self, config: ConfigFile, albums: Albums, port: int, addresses: Callable[[], list[str]],
                 tailscale: Tailscale, host: str = "0.0.0.0", on_change: Callable[[], None] = lambda: None):
        self.config = config
        self.albums = albums
        self.port = port
        self.addresses = addresses
        self.tailscale = tailscale
        self.host = host
        self.on_change = on_change
        self.on = config.get("share_on") is True
        self.server: AlbumServer | None = None
        self.error: str | None = None
        self._lock = threading.Lock()

    def start(self) -> None:
        self.albums.start()
        if self.on:
            with self._lock:
                self._listen()

    def stop(self) -> None:
        """Funnel stays on, so the links work again as soon as the program runs."""
        with self._lock:
            if self.server is not None:
                self.server.stop()
                self.server = None
        self.albums.stop()

    def state(self) -> dict:
        albums = []
        for album in self.albums.list():
            library = self.albums.library(album)
            albums.append({
                "id": album.id, "name": album.name, "path": str(album.folder), "secret": album.secret,
                "count": None if library is None else len(library.list()),
            })
        return {
            "on": self.on,
            "listening": self.server is not None,
            "error": self.error,
            "port": self.port,
            "addresses": self.addresses(),
            "remote": asdict(self.tailscale.check(self.port)) if self.on else None,
            "platform": sys.platform,
            "albums": albums,
        }

    def act(self, action: str, raw: dict) -> tuple[int, dict]:
        """The admin page's changes; the status and the body to send back."""
        try:
            if action == "on":
                self._turn_on()
            elif action == "off":
                self._turn_off()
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
            log.exception("cannot save the albums to %s", self.config.path)
            return 500, {"error": "unsaved"}
        self.on_change()
        return 200, self.state()

    def _turn_on(self) -> None:
        with self._lock:
            self._listen()
            if self.server is None:
                return
            self.config.update(share_on=True, share_port=self.port)
            self.on = True
        # The LAN links work without Tailscale; the page explains what Funnel still needs.
        self.tailscale.enable(self.port)

    def _turn_off(self) -> None:
        with self._lock:
            self.config.update(share_on=False)
            self.on = False
            if self.server is not None:
                self.server.stop()
                self.server = None
            self.error = None
        self.tailscale.disable(self.port)

    def _listen(self) -> None:
        """Called with self._lock held."""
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
