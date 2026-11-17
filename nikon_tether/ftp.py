from __future__ import annotations

import itertools
import logging
import threading
from pathlib import Path

from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.ioloop import IOLoop
from pyftpdlib.servers import FTPServer

from .library import IncompleteJpeg, PhotoLibrary, is_jpeg_name

log = logging.getLogger(__name__)

# e: cwd, l: list/size, w: store. No delete, rename, append or retrieve.
_PERMISSIONS = "elw"


def unused_path(path: Path) -> Path:
    if not path.exists():
        return path
    for n in itertools.count(1):
        candidate = path.with_name(f"{path.stem}-{n}{path.suffix}")
        if not candidate.exists():
            return candidate


class _TetherHandler(FTPHandler):
    library: PhotoLibrary

    def ftp_STOR(self, file, mode="w"):
        # STOR with a REST offset resumes into the existing file, so only a fresh store is redirected.
        if mode == "w" and not self._restart_position:
            file = str(unused_path(Path(file)))
        return super().ftp_STOR(file, mode)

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
        authorizer = DummyAuthorizer()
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
