from __future__ import annotations

import logging
import os
import stat
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.ioloop import IOLoop
from pyftpdlib.servers import FTPServer

from ..library.files import is_photo_name, unused_path
from ..library.model import IncompleteJpeg
from ..library.photo_library import PhotoLibrary

log = logging.getLogger(__name__)

# e: cwd, l: list/size, w: store. No delete, rename, append or retrieve.
_PERMISSIONS = "elw"
# Older versions cached renditions in these folders beside the photos, and they are left there for the user to remove.
_CACHE_DIRS = {".thumbs", ".previews"}
FTP_CONNECTIONS = 64
FTP_CONNECTIONS_PER_IP = 8
# The password may be as short as 4 digits, since the camera's keypad makes long ones slow to type.
# At 10 guesses per 10 minutes a 4-digit password holds out for about a week, and a camera that kept a typo is back in 10 minutes later.
FAILED_LOGINS = 10
LOCKOUT_SECONDS = 600
# A guesser who cycles through more addresses than this loses the oldest counts first.
LOCKOUT_ADDRESSES = 4096
# The camera logs in right after it connects; a session that has not is only holding one of the connections.
LOGIN_SECONDS = 30


@dataclass(frozen=True)
class LoggedIn:
    ip: str
    at: float
    session: int


@dataclass(frozen=True)
class LoginFailed:
    ip: str
    at: float
    wrong: str  # "user" or "password"


@dataclass(frozen=True)
class Disconnected:
    session: int


@dataclass(frozen=True)
class Uploaded:
    at: float


CameraEvent = LoggedIn | LoginFailed | Disconnected | Uploaded


class _LibraryAuthorizer(DummyAuthorizer):
    """Each login starts in the library's current folder, so a folder switch reaches the camera's next connection."""

    def __init__(self, library: PhotoLibrary):
        super().__init__()
        self.library = library

    def get_home_dir(self, username):
        return os.path.realpath(self.library.directory)


def _removed_empty_leftover(path: Path, since: float) -> bool:
    """Removes an empty file last written before since, which a crash mid-upload leaves and no upload of this run still holds.

    Only an empty one: a file whose tail lacks the end marker may be a whole photo with data written after it."""
    try:
        found = path.lstat()
        if stat.S_ISREG(found.st_mode) and not found.st_size and found.st_mtime < since:
            path.unlink()
            return True
    except OSError as err:
        if not isinstance(err, FileNotFoundError):
            log.warning("cannot replace %s: %s", path.name, err)
    return False


class _Lockout:
    """Failed logins per IP. Only evaluated guesses count, so a lock ends LOCKOUT_SECONDS after the guess that set it, however often the camera retries."""

    def __init__(self):
        # Ordered by last failure, so expired entries are always at the front.
        self._failures: dict[str, tuple[int, float]] = {}

    def locked(self, ip: str) -> bool:
        count, last = self._failures.get(ip, (0, 0.0))
        return count >= FAILED_LOGINS and time.monotonic() - last < LOCKOUT_SECONDS

    def failed(self, ip: str) -> bool:
        """True for the failure that locks the IP."""
        now = time.monotonic()
        count, last = self._failures.pop(ip, (0, now))
        if now - last >= LOCKOUT_SECONDS:
            count = 0
        self._failures[ip] = (count + 1, now)
        while len(self._failures) > LOCKOUT_ADDRESSES or now - next(iter(self._failures.values()))[1] >= LOCKOUT_SECONDS:
            del self._failures[next(iter(self._failures))]
        return count + 1 == FAILED_LOGINS

    def succeeded(self, ip: str) -> None:
        self._failures.pop(ip, None)


class _TetherHandler(FTPHandler):
    library: PhotoLibrary
    user: str
    started_at: float
    on_camera: Callable[[CameraEvent], None]
    lockout: _Lockout

    def handle(self):
        if self._refuse_locked():
            return
        super().handle()
        self.call_later(LOGIN_SECONDS, self._end_unauthenticated)

    def _end_unauthenticated(self):
        if not self.authenticated:
            self.respond("421 Login timed out.")
            # Not close_when_done: a client that never reads would keep its queued replies, and the session, for good.
            self.close()

    def add_channel(self, map=None, events=None):
        # pyftpdlib parks a session while it delays a wrong password's reply, then puts it back without checking it is still open.
        # A closed session's descriptor may already belong to the next connection.
        if not self._closed:
            super().add_channel(map, events)

    def _refuse_locked(self) -> bool:
        if not self.lockout.locked(self.remote_ip):
            return False
        # 421 and not 530: the password is not checked at all, so the reply says nothing about it.
        self.respond("421 Too many failed logins, try again later.")
        self.close_when_done()
        return True

    def ftp_PASS(self, line):
        # Sessions opened before the lock could otherwise go on guessing.
        if not self.authenticated and self._refuse_locked():
            return
        return super().ftp_PASS(line)

    def handle_auth_failed(self, msg, password):
        # Counted now, not in pyftpdlib's delayed reply, or sessions guessing side by side would all slip past the limit.
        if self.lockout.failed(self.remote_ip):
            log.warning("refusing FTP logins from %s for %d minutes after %d failed logins", self.remote_ip, LOCKOUT_SECONDS // 60, FAILED_LOGINS)
        return super().handle_auth_failed(msg, password)

    def on_login(self, username):
        self.lockout.succeeded(self.remote_ip)
        self.on_camera(LoggedIn(self.remote_ip, time.time(), id(self)))

    def on_login_failed(self, username, password):
        self.on_camera(LoginFailed(self.remote_ip, time.time(), "password" if username == self.user else "user"))

    def on_disconnect(self):
        self.on_camera(Disconnected(id(self)))

    def handle_max_cons_per_ip(self):
        # A camera whose Wi-Fi dropped leaves sessions that look open until they time out, so the newest one is the camera.
        same_ip = [
            other for other in self.ioloop.socket_map.values()
            if isinstance(other, FTPHandler) and other is not self and other.remote_ip == self.remote_ip
        ]
        if not same_ip:
            return super().handle_max_cons_per_ip()
        min(same_ip, key=lambda other: other.started).close()
        try:
            self.handle()
        except Exception:
            self.handle_error()

    def _in_cache(self, path) -> bool:
        # Relative to the session's own root, not the library's current folder: a camera still logged in from
        # before a folder switch could otherwise plant thumbnails or previews in the old folder, served again on switching back.
        # realpath expands short names; Windows also ignores case and trailing dots or spaces, macOS ignores case.
        try:
            relative = os.path.relpath(os.path.realpath(path), os.path.realpath(self.fs.root))
        except ValueError:
            return False
        return any(part.lower().rstrip(". ") in _CACHE_DIRS for part in relative.split(os.sep))

    def _refuse_cache(self, path) -> bool:
        if not self._in_cache(path):
            return False
        self._restart_position = 0
        self.respond("550 Cache folder is read-only.")
        return True

    def ftp_STOR(self, file, mode="w"):
        if self._refuse_cache(file):
            return None
        if self._restart_position:
            # A dropped upload is deleted, so there is never a partial to resume, and REST would rewrite a served photo in place.
            self._restart_position = 0
            self.respond("550 Resume is not supported.")
            return None
        if ":" in Path(file).name:
            # NTFS alternate data streams ("x.jpg:evil") would write into an existing photo behind the viewer's back.
            self.respond("550 Invalid file name.")
            return None
        if mode == "w":
            path = Path(file)
            if not (is_photo_name(path.name) and _removed_empty_leftover(path, self.started_at)):
                file = str(unused_path(path))
        return super().ftp_STOR(file, mode)

    def ftp_STOU(self, line):
        target = self.fs.ftp2fs(line or self.fs.cwd)
        if self._refuse_cache(target):
            return None
        return super().ftp_STOU(line)

    def ftp_MKD(self, path):
        if self._refuse_cache(path):
            return None
        return super().ftp_MKD(path)

    def ftp_CWD(self, path):
        if self._refuse_cache(path):
            return None
        return super().ftp_CWD(path)

    def on_file_received(self, file):
        path = Path(file)
        if not is_photo_name(path.name):
            return
        try:
            self.library.add(path)
        except IncompleteJpeg:
            log.warning("deleting truncated upload %s", path.name)
            path.unlink(missing_ok=True)
        except Exception:
            log.exception("could not add %s", path.name)
        else:
            self.on_camera(Uploaded(time.time()))

    def on_incomplete_file_received(self, file):
        Path(file).unlink(missing_ok=True)


class FtpService:
    def __init__(
        self,
        library: PhotoLibrary,
        user: str,
        password: str,
        host: str = "0.0.0.0",
        port: int = 2121,
        passive_ports: range | None = None,
        on_camera: Callable[[CameraEvent], None] = lambda event: None,
        auth_failed_timeout: float = 3,
    ):
        """Binds the port at once, so a port in use raises OSError here, before anything is stopped."""
        authorizer = _LibraryAuthorizer(library)
        authorizer.add_user(user, password, str(library.directory), perm=_PERMISSIONS)
        handler = type("Handler", (_TetherHandler,), {})
        handler.library = library
        handler.started_at = time.time()
        handler.user = user
        handler.on_camera = staticmethod(on_camera)
        handler.authorizer = authorizer
        handler.passive_ports = passive_ports
        handler.auth_failed_timeout = auth_failed_timeout
        handler.lockout = _Lockout()
        # A private loop: pyftpdlib's default is a process-wide singleton.
        self._server = FTPServer((host, port), handler, ioloop=IOLoop())
        self._server.max_cons = FTP_CONNECTIONS
        self._server.max_cons_per_ip = FTP_CONNECTIONS_PER_IP
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="ftp", daemon=True)

    @property
    def port(self) -> int:
        return self._server.address[1]

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        if self._thread.ident is None:
            self._server.close_all()
            return
        self._stop.set()
        self._thread.join(timeout=5)

    def _run(self) -> None:
        while not self._stop.is_set():
            self._server.ioloop.loop(0.1, blocking=False)
        self._server.close_all()
