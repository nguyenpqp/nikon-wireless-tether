from __future__ import annotations

import ipaddress
import json
import logging
import queue
import re
import shutil
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .library import PhotoLibrary

log = logging.getLogger(__name__)

INDEX = Path(__file__).parent / "static" / "index.html"
HEARTBEAT_SECONDS = 15
# Photo names are unique (uploads never overwrite) and the page adds ?v=<received_at>, so caching is safe.
IMMUTABLE = "public, max-age=31536000, immutable"
_HOST_HEADER = re.compile(r"(?:\[(?P<v6>[0-9a-fA-F:.]+)\]|(?P<name>[^:\[\]@/\s]+))(?::\d*)?")


def host_allowed(header: str | None) -> bool:
    """A DNS rebinding page reaches this server under its own domain name, so only localhost and IP literals pass."""
    match = _HOST_HEADER.fullmatch(header or "")
    if not match:
        return False
    try:
        if match["v6"]:
            ipaddress.IPv6Address(match["v6"])
        elif match["name"].lower() != "localhost":
            ipaddress.IPv4Address(match["name"])
    except ValueError:
        return False
    return True


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: "ViewerServer"

    def setup(self):
        super().setup()
        # Nagle plus delayed ACK adds tens of milliseconds to a small SSE event.
        self.request.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

    def log_message(self, format, *args):
        log.debug("%s %s", self.address_string(), format % args)

    def do_GET(self):
        if not host_allowed(self.headers.get("Host")):
            self._send(403, b"forbidden host", "text/plain")
            return
        path = unquote(urlsplit(self.path).path)
        try:
            if path == "/":
                self._send_file(INDEX, "text/html; charset=utf-8", "no-cache")
            elif path == "/api/photos":
                self._send_photos(self.server.library.session())
            elif path == "/api/archive":
                self._send_photos(self.server.library.archive())
            elif path == "/events":
                self._stream_events()
            elif path.startswith("/photos/"):
                self._send_photo(path.removeprefix("/photos/"), thumbnail=False)
            elif path.startswith("/thumbs/"):
                self._send_photo(path.removeprefix("/thumbs/"), thumbnail=True)
            else:
                self._send(404, b"not found", "text/plain")
        except ConnectionError:
            self.close_connection = True

    def _send(self, status: int, body: bytes, content_type: str, cache: str = "no-store"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        self.wfile.write(body)

    def _send_photos(self, photos):
        body = json.dumps([p.to_dict() for p in photos]).encode()
        self._send(200, body, "application/json", "no-store")

    def _send_file(self, path: Path, content_type: str, cache: str):
        with path.open("rb") as f:
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(path.stat().st_size))
            self.send_header("Cache-Control", cache)
            self.end_headers()
            shutil.copyfileobj(f, self.wfile)

    def _send_photo(self, name: str, thumbnail: bool):
        library = self.server.library
        try:
            path = library.thumbnail(name) if thumbnail else library.path(name)
        except KeyError:
            self._send(404, b"not found", "text/plain")
            return
        except OSError:
            log.exception("cannot serve %s", name)
            self._send(500, b"cannot read photo", "text/plain")
            return
        self._send_file(path, "image/jpeg", IMMUTABLE)

    def _stream_events(self):
        library = self.server.library
        q = library.subscribe()
        self.close_connection = True
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            self.wfile.write(b"retry: 2000\n\n")
            while True:
                try:
                    photo = q.get(timeout=HEARTBEAT_SECONDS)
                except queue.Empty:
                    # A write to a vanished client eventually fails, which frees this thread.
                    self.wfile.write(b": heartbeat\n\n")
                    continue
                data = json.dumps(photo.to_dict())
                self.wfile.write(f"event: photo-added\ndata: {data}\n\n".encode())
        except OSError:
            pass
        finally:
            library.unsubscribe(q)


class ViewerServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, library: PhotoLibrary, host: str = "0.0.0.0", port: int = 8080):
        super().__init__((host, port), _Handler)
        self.library = library
        self._thread = threading.Thread(target=self.serve_forever, name="http", daemon=True)

    @property
    def port(self) -> int:
        return self.server_address[1]

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self.shutdown()
        self.server_close()
