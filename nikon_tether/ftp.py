from __future__ import annotations

import logging
import os
import threading
from pathlib import Path

from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.ioloop import IOLoop
from pyftpdlib.servers import FTPServer

from .library import RENDITIONS, IncompleteJpeg, PhotoLibrary, is_jpeg_name, unused_path

log = logging.getLogger(__name__)

# e: cwd, l: list/size, w: store. No delete, rename, append or retrieve.
_PERMISSIONS = "elw"
_CACHE_DIRS = {r.dir for r in RENDITIONS}


class _LibraryAuthorizer(DummyAuthorizer):
    """Each login starts in the library's current folder, so a folder switch reaches the camera's next connection."""

    def __init__(self, library: PhotoLibrary):
        super().__init__()
        self.library = library

    def get_home_dir(self, username):
        return os.path.realpath(self.library.directory)


class _TetherHandler(FTPHandler):
    library: PhotoLibrary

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
            file = str(unused_path(Path(file)))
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
        if not is_jpeg_name(path.name):
            return
        try:
            self.library.add(path)
        except IncompleteJpeg:
            log.warning("deleting truncated upload %s", path.name)
            path.unlink(missing_ok=True)
        except Exception:
            log.exception("could not add %s", path.name)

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
    ):
        authorizer = _LibraryAuthorizer(library)
        authorizer.add_user(user, password, str(library.directory), perm=_PERMISSIONS)
        handler = type("Handler", (_TetherHandler,), {})
        handler.library = library
        handler.authorizer = authorizer
        handler.passive_ports = passive_ports
        # A private loop: pyftpdlib's default is a process-wide singleton.
        self._server = FTPServer((host, port), handler, ioloop=IOLoop())
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="ftp", daemon=True)

    @property
    def port(self) -> int:
        return self._server.address[1]

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=5)

    def _run(self) -> None:
        while not self._stop.is_set():
            self._server.ioloop.loop(0.1, blocking=False)
        self._server.close_all()
