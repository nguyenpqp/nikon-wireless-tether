from __future__ import annotations

import errno
import logging
import sys
import threading
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path

from ..camera.station import _bind, _listening_on_loopback
from ..server.servers import AlbumServer
from ..system.config import ConfigFile
from .albums import Albums, Refusal
from .tailscale import Remote, Tailscale

log = logging.getLogger(__name__)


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
        shooting = self.albums.shooting()
        shooting_id = shooting.id if shooting is not None else None
        albums = [
            {
                "id": album.id, "name": album.name, "path": str(album.folder), "secret": album.secret, "on": album.on,
                "shooting": album.id == shooting_id, "count": self.albums.count(album), "missing": self.albums.missing(album),
            }
            # The shooting folder's album comes first, the rest in the order they were added.
            for album in sorted(self.albums.list(), key=lambda album: album.id != shooting_id)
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
        }

    def act(self, action: str, raw: dict) -> tuple[int, dict]:
        remote = None
        try:
            if action == "on":
                remote = self._turn_on()
            elif action == "off":
                self._turn_off()
            elif action == "albums/add":
                self.albums.add(Path(raw.get("folder") or ""))
            elif action == "albums/rename":
                self.albums.rename(raw.get("id"), raw.get("name"))
            elif action in ("albums/on", "albums/off"):
                self.albums.switch(raw.get("id"), action == "albums/on")
            elif action == "albums/link":
                self.albums.change_link(raw.get("id"))
            elif action == "albums/remove":
                self.albums.remove(raw.get("id"))
            elif action == "albums/retry":
                self.albums.retry(raw.get("id"))
            elif action == "albums/relocate":
                self.albums.relocate(raw.get("id"), Path(raw.get("folder") or ""))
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

    def move(self, port: int) -> Remote | None:
        """Raises InvalidSettings when the new port cannot be opened and OSError when it cannot be saved, with the old port still serving."""
        with self._lock:
            if port == self.port and (self.server is not None or not self.on):
                return None
            fresh = _bind("share_port", lambda: self._new_server(port)) if self.on else None
            try:
                self.config.update(share_port=port)
            except OSError:
                if fresh is not None:
                    fresh.stop()
                raise
            old, self.port, self.error = self.server, port, None
            if fresh is not None:
                self.server = fresh
                fresh.start()
        # Funnel moves over before the old port closes, so a remote visitor never meets a closed port.
        remote = self._follow() if fresh is not None else None
        if old is not None:
            old.stop()
        self.albums.on_change()
        return remote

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
            self.server = self._new_server(self.port)
        except OSError as err:
            log.warning("cannot listen for albums on port %s: %s", self.port, err)
            self.error = "port_in_use"
            return
        self.error = None
        self.server.start()

    def _new_server(self, port: int) -> AlbumServer:
        # Funnel sends visitors to 127.0.0.1, where another program could otherwise answer beside this one.
        if _listening_on_loopback(port):
            raise OSError(errno.EADDRINUSE, f"another program listens on localhost:{port}")
        return AlbumServer(self.albums, self.host, port)
