from __future__ import annotations

import errno
import logging
import socket
import threading
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from ..library.model import PREVIEW, THUMB, Rendition
from ..library.photo_library import PhotoLibrary
from ..server.events import CameraChanged
from ..server.servers import ViewerServer
from ..system.config import ConfigFile
from .ftp import CameraEvent, Disconnected, FtpService, LoggedIn, LoginFailed, Uploaded
from .settings import (
    CONFLICT,
    FOLDER_MISSING,
    FTP_DOWN,
    HELD,
    IN_USE,
    UNAVAILABLE,
    Busy,
    FtpSettings,
    InvalidSettings,
    Settings,
    config_values,
    parse_settings,
    parse_share_port,
    port_clashes,
    settings_to_json,
)

if TYPE_CHECKING:
    from ..share.sharing import Share
    from ..share.tailscale import Remote

log = logging.getLogger(__name__)
_ADDRESS_IN_USE = {errno.EADDRINUSE, getattr(errno, "WSAEADDRINUSE", errno.EADDRINUSE)}


@dataclass(frozen=True)
class Camera:
    """What the running FTP server has seen of the camera."""

    sessions: frozenset[int] = frozenset()
    login: LoggedIn | None = None
    failed: LoginFailed | None = None
    last_sent: float | None = None


def after(camera: Camera, event: CameraEvent) -> Camera:
    match event:
        case LoggedIn(session=session):
            return replace(camera, sessions=camera.sessions | {session}, login=event, failed=None)
        case LoginFailed():
            return replace(camera, failed=event)
        case Disconnected(session=session):
            return replace(camera, sessions=camera.sessions - {session})
        case Uploaded(at=at):
            return replace(camera, last_sent=at)


class Station:
    """Runs the FTP server and the viewer with the current settings, and swaps them live when the admin page saves new ones."""

    def __init__(
        self,
        library: PhotoLibrary,
        settings: Settings,
        config: ConfigFile,
        addresses: Callable[[], list[str]],
        host: str = "0.0.0.0",
        on_folder_changed: Callable[[Path], bool] | None = None,
        on_applied: Callable[[Settings], None] = lambda settings: None,
        auth_failed_timeout: float = 3,
        share: "Share | None" = None,
    ):
        self.library = library
        self.settings = settings
        self.config = config
        self.addresses = addresses
        self.host = host
        self.on_folder_changed = on_folder_changed
        self.on_applied = on_applied
        self.auth_failed_timeout = auth_failed_timeout
        self.share = share
        self.camera = Camera()
        self.ftp: FtpService | None = None
        self._ftp_down = False
        self.viewer: ViewerServer | None = None
        self._applying = threading.Lock()
        self._dialog_lock = threading.Lock()
        self._unsaved: set[str] = set()

    def start(self) -> None:
        """Raises OSError when a port is taken, with nothing left running."""
        self.library.cache.favour(lambda: self.library.directory)
        self.library.on_missing = self._ftp_follows_folder
        self._set_caps(_cache_mb(self.settings))
        if self.settings.ftp is not None and not self.library.missing:
            self.ftp = self._new_ftp(self.settings.ftp)
        try:
            self.viewer = self._new_viewer(self.settings.http_port)
        except OSError:
            if self.ftp is not None:
                self.ftp.stop()
            raise
        if self.ftp is not None:
            self.ftp.start()
        self.viewer.start()

    def stop(self) -> None:
        self.viewer.stop()
        if self.ftp is not None:
            self.ftp.stop()

    def admin_settings(self) -> dict:
        return {"settings": settings_to_json(self.settings), "addresses": self.addresses(), "saved": not self._unsaved}

    def camera_status(self) -> dict:
        camera = self.camera
        if self.settings.ftp is None:
            state = "ftp_off"
        elif self.library.missing:
            state = "folder_missing"
        elif self._ftp_down:
            state = "ftp_down"
        elif camera.sessions:
            state = "connected"
        elif camera.failed is not None:
            state = "login_failed"
        elif camera.login is not None:
            state = "idle"
        else:
            state = "none"
        status = {"state": state, "last_sent": camera.last_sent}
        if state in ("connected", "idle"):
            status |= {"ip": camera.login.ip, "at": camera.login.at}
        elif state == "login_failed":
            status |= {"ip": camera.failed.ip, "at": camera.failed.at, "wrong": camera.failed.wrong}
        return status

    def apply(self, raw: object) -> ViewerServer | None:
        """Raises InvalidSettings with the old servers still running, unless its errors say FTP_DOWN.

        When the web port moved, returns the viewer the request came in on; the caller stops it once its reply is sent.
        """
        new = parse_settings(raw, ftp_enabled=self.settings.ftp is not None)
        if not self._applying.acquire(blocking=False):
            raise Busy
        try:
            old = self.settings
            restart_ftp = new.ftp != old.ftp or self._ftp_down
            changed = new != old or self._ftp_down
            if not changed and not self._unsaved:
                return None
            _refuse_ports_held_by_the_other_server(old, new)
            if self.share is not None:
                _refuse_the_album_port(old, new, self.share.port)
            if restart_ftp and self.library.missing:
                raise InvalidSettings({"": FOLDER_MISSING})
            viewer = None
            if new.http_port != old.http_port:
                viewer = _bind("http_port", lambda: self._new_viewer(new.http_port))
            try:
                if viewer is not None:
                    viewer.start()
                if restart_ftp:
                    self._swap_ftp(old.ftp, new.ftp)
            except Exception:
                if viewer is not None:
                    viewer.stop()
                raise
            retired = None
            if viewer is not None:
                retired, self.viewer = self.viewer, viewer
            before = _cache_mb(old)
            if caps := {kind: mb for kind, mb in _cache_mb(new).items() if mb != before[kind]}:
                self._set_caps(caps)
            self.settings = new
            self._save(old, new)
            if changed:
                self._announce()
            return retired
        finally:
            self._applying.release()

    def move_album(self, value: object) -> "Remote | None":
        """Raises InvalidSettings or Busy with the old album port still serving, and OSError when the new one cannot be saved."""
        # Under the settings lock, so a web or FTP port saved meanwhile cannot take the same port.
        if not self._applying.acquire(blocking=False):
            raise Busy
        try:
            before = self.share.port
            remote = self.share.move(parse_share_port(value, self.settings))
            # The Terminal's firewall rules name the album port, and Windows blocks a port without one.
            if self.share.port != before:
                self._announce()
            return remote
        finally:
            self._applying.release()

    def _ftp_follows_folder(self, _: bool) -> None:
        with self._applying:
            missing = self.library.missing
            if missing and self.ftp is not None:
                self._stop_ftp()
                self.ftp = None
            elif not missing and self.ftp is None and self.settings.ftp is not None:
                try:
                    self._start_ftp(self._new_ftp(self.settings.ftp))
                except Exception:
                    log.exception("FTP cannot start again")
                    self._ftp_down = True
            self.library.notify(CameraChanged())

    def _announce(self) -> None:
        try:
            self.on_applied(self.settings)
        except Exception:
            log.exception("the new settings run but could not be announced")

    def _set_caps(self, mb: dict[Rendition, int]) -> None:
        caps = {kind: value << 20 for kind, value in mb.items()}
        self.library.cache.set_caps(caps)

    def _save(self, old: Settings, new: Settings) -> None:
        before, values = config_values(old), config_values(new)
        keys = {key for key, value in values.items() if before[key] != value} | self._unsaved
        if not keys:
            return
        try:
            self.config.update(**{key: values[key] for key in keys})
        except OSError:
            log.exception("the new settings run now but could not be saved to %s for the next launch", self.config.path)
            self._unsaved = keys
        else:
            self._unsaved = set()

    def _swap_ftp(self, old: FtpSettings, new: FtpSettings) -> None:
        stopped = self._ftp_down
        if new.port == old.port and not stopped:
            # The same port cannot be bound twice, so the old server goes first and comes back if the new one fails.
            self._stop_ftp()
            stopped = True
        try:
            fresh = _bind("ftp.port", lambda: self._new_ftp(new))
            if not stopped:
                self._stop_ftp()
                stopped = True
            self._start_ftp(fresh)
        except Exception as err:
            if stopped:
                self._restore_ftp(old, err)
            raise

    def _restore_ftp(self, old: FtpSettings, cause: Exception) -> None:
        try:
            self._start_ftp(self._new_ftp(old))
        except Exception:
            log.exception("FTP is down: the old settings could not be restored either")
            self._ftp_down = True
            self.library.notify(CameraChanged())
            errors = cause.errors if isinstance(cause, InvalidSettings) else {}
            raise InvalidSettings({**errors, "": FTP_DOWN}) from cause

    def _stop_ftp(self) -> None:
        self.ftp.stop()
        self.camera = Camera()
        self.library.notify(CameraChanged())

    def _start_ftp(self, ftp: FtpService) -> None:
        try:
            ftp.start()
        except Exception:
            ftp.stop()
            raise
        self.ftp = ftp
        self._ftp_down = False
        self.library.notify(CameraChanged())

    def _record(self, event: CameraEvent) -> None:
        self.camera = after(self.camera, event)
        self.library.notify(CameraChanged())

    def _new_ftp(self, ftp: FtpSettings) -> FtpService:
        return FtpService(
            self.library,
            ftp.user,
            ftp.password,
            host=self.host,
            port=ftp.port,
            passive_ports=ftp.passive_range,
            on_camera=self._record,
            auth_failed_timeout=self.auth_failed_timeout,
        )

    def _new_viewer(self, port: int) -> ViewerServer:
        if _listening_on_loopback(port):
            raise OSError(errno.EADDRINUSE, f"another program listens on localhost:{port}")
        return ViewerServer(
            self.library,
            self.host,
            port,
            on_folder_changed=self.on_folder_changed,
            station=self,
            dialog_lock=self._dialog_lock,
            share=self.share,
        )


def _refuse_ports_held_by_the_other_server(old: Settings, new: Settings) -> None:
    """Each new port is bound while the old servers still run, so one cannot take over a port the other is leaving."""
    if old.ftp is None:
        return
    held = {}
    if new.http_port != old.http_port and new.http_port == old.ftp.port:
        held["http_port"] = HELD
    if new.ftp.port != old.ftp.port and new.ftp.port == old.http_port:
        held["ftp.port"] = HELD
    if held:
        raise InvalidSettings(held)


def _refuse_the_album_port(old: Settings, new: Settings, share_port: int) -> None:
    """Sharing off still keeps its port for Bật chia sẻ, and a clash already there at launch shows on the sharing card instead."""
    before = port_clashes(old.http_port, old.ftp, share_port)
    taken = port_clashes(new.http_port, new.ftp, share_port).keys() - before.keys() - {"share_port"}
    if taken:
        raise InvalidSettings(dict.fromkeys(taken, CONFLICT))


def _listening_on_loopback(port: int) -> bool:
    """SO_REUSEADDR lets the viewer bind 0.0.0.0 beside a program on 127.0.0.1, and IPv4 never clashes with [::1].

    Either one would then answer http://localhost:<port> in place of this program.
    """
    for host in ("127.0.0.1", "::1"):
        try:
            socket.create_connection((host, port), timeout=1).close()
            return True
        except OSError:
            pass
    return False


def _cache_mb(settings: Settings) -> dict[Rendition, int]:
    return {THUMB: settings.thumb_cache_mb, PREVIEW: settings.preview_cache_mb}


def _bind(field: str, make):
    try:
        return make()
    except OSError as err:
        log.warning("cannot bind %s: %s", field, err)
        # pyftpdlib wraps the bind error in a bare OSError that has no errno of its own.
        cause = err.args[0] if err.errno is None and err.args and isinstance(err.args[0], OSError) else err
        raise InvalidSettings({field: IN_USE if cause.errno in _ADDRESS_IN_USE else UNAVAILABLE}) from err
