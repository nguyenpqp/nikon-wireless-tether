from __future__ import annotations

import errno
import logging
import socket
import threading
from collections.abc import Callable
from pathlib import Path

from .config import ConfigFile
from .ftp import CameraEvent, FtpService, LoggedIn
from .library import PhotoLibrary
from .settings import (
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
    settings_to_json,
)
from .web import ViewerServer

log = logging.getLogger(__name__)
_ADDRESS_IN_USE = {errno.EADDRINUSE, getattr(errno, "WSAEADDRINUSE", errno.EADDRINUSE)}


class Station:
    """Runs the FTP server and the viewer with the current settings, and swaps them live when the admin page saves new ones."""

    def __init__(
        self,
        library: PhotoLibrary,
        settings: Settings,
        config: ConfigFile,
        addresses: Callable[[], list[str]],
        host: str = "0.0.0.0",
        on_folder_changed: Callable[[Path], None] | None = None,
        on_applied: Callable[[Settings], None] = lambda settings: None,
        auth_failed_timeout: float = 3,
    ):
        self.library = library
        self.settings = settings
        self.config = config
        self.addresses = addresses
        self.host = host
        self.on_folder_changed = on_folder_changed
        self.on_applied = on_applied
        self.auth_failed_timeout = auth_failed_timeout
        self.camera: CameraEvent | None = None
        self.ftp: FtpService | None = None
        # Set only when a failed save left no FTP server running, not during a swap.
        self._ftp_down = False
        self.viewer: ViewerServer | None = None
        self._applying = threading.Lock()
        self._dialog_lock = threading.Lock()
        self._unsaved: set[str] = set()

    def start(self) -> None:
        """Raises OSError when a port is taken, with nothing left running."""
        if self.settings.ftp is not None:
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
        if self._ftp_down:
            return {"camera": {"state": "ftp_down"}}
        event = self.camera
        if event is None:
            return {"camera": {"state": "none"}}
        if isinstance(event, LoggedIn):
            return {"camera": {"state": "logged_in", "ip": event.ip, "at": event.at}}
        return {"camera": {"state": "login_failed", "ip": event.ip, "at": event.at, "wrong": event.wrong}}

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
            # Checked before anything stops, because the old FTP server cannot come back without the folder either.
            if restart_ftp and not self.library.directory.is_dir():
                raise InvalidSettings({"": FOLDER_MISSING})
            viewer = None
            if new.http_port != old.http_port:
                viewer = _bind("http_port", lambda: self._new_viewer(new.http_port))
            try:
                # Started before FTP changes, so a viewer that cannot start leaves FTP as it was.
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
            self.settings = new
            self._save(old, new)
            if changed:
                try:
                    self.on_applied(new)
                except Exception:
                    # The servers already switched, so the reply must still go out and the retired viewer still stop.
                    log.exception("the new settings run but could not be announced")
            return retired
        finally:
            self._applying.release()

    def _save(self, old: Settings, new: Settings) -> None:
        before, values = config_values(old), config_values(new)
        # Only what the admin changed, so a value given by a command-line flag for this launch is not saved by an unrelated edit.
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
            errors = cause.errors if isinstance(cause, InvalidSettings) else {}
            raise InvalidSettings({**errors, "": FTP_DOWN}) from cause

    def _stop_ftp(self) -> None:
        self.ftp.stop()
        # Stopping logged the camera out, so its login no longer says anything about the settings that run next.
        self.camera = None

    def _start_ftp(self, ftp: FtpService) -> None:
        try:
            ftp.start()
        except Exception:
            ftp.stop()
            self._ftp_down = True
            raise
        self.ftp = ftp
        self._ftp_down = False

    def _record(self, event: CameraEvent) -> None:
        self.camera = event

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
            self.library, self.host, port, on_folder_changed=self.on_folder_changed, station=self, dialog_lock=self._dialog_lock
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


def _listening_on_loopback(port: int) -> bool:
    """SO_REUSEADDR lets the viewer bind 0.0.0.0 beside a program on 127.0.0.1, and IPv4 never clashes with [::1].

    Either one would then answer http://localhost:<port> in place of this viewer, for the admin page and for --open.
    """
    for host in ("127.0.0.1", "::1"):
        try:
            socket.create_connection((host, port), timeout=1).close()
            return True
        except OSError:
            pass
    return False


def _bind(field: str, make):
    try:
        return make()
    except OSError as err:
        log.warning("cannot bind %s: %s", field, err)
        # pyftpdlib wraps the bind error in a bare OSError that has no errno of its own.
        cause = err.args[0] if err.errno is None and err.args and isinstance(err.args[0], OSError) else err
        raise InvalidSettings({field: IN_USE if cause.errno in _ADDRESS_IN_USE else UNAVAILABLE}) from err
