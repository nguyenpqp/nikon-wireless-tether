from __future__ import annotations

import queue
import re
import socket
import sys
import threading
import time
from collections.abc import Callable
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import unquote, urlsplit

from ..library.photo_library import PhotoLibrary
from .access import Reply, Role, Scope, host_allowed, is_loopback
from .handler import BODY_MAX, _Handler

if TYPE_CHECKING:
    from ..camera.station import Station
    from ..share.albums import Albums
    from ..share.sharing import Share

MAX_CONNECTIONS = 256
# Half the connections, so open event streams can never take the slots that images need.
MAX_STREAMS = MAX_CONNECTIONS // 2
# A connection answered more recently than this is about to carry the browser's next request, so it is not closed for a new one.
RECLAIM_IDLE_SECONDS = 1
_ALBUM_PATH = re.compile(r"/a/([A-Za-z0-9_-]+)(/.*)?", re.DOTALL)


def _notice_page(title: str, heading: str, text: str, head: str = "") -> bytes:
    return (
        f'<!doctype html><html lang="vi"><meta charset="utf-8">{head}'
        f'<meta name="viewport" content="width=device-width, initial-scale=1"><title>{title}</title>'
        '<body style="margin:15vh auto 0;padding:0 16px;max-width:30em;font:16px/1.5 system-ui,sans-serif;color:#e8e8e8;background:#111">'
        f'<h1 style="font-size:20px">{heading}</h1><p>{text}</p>'
    ).encode()


GONE_PAGE = _notice_page(
    "Link không dùng được", "Link này không dùng được nữa",
    "Album đã đổi link hoặc không còn được chia sẻ. Hãy xin người gửi một link mới.",
)
UNAVAILABLE_PAGE = _notice_page(
    "Album tạm thời chưa mở được", "Album tạm thời chưa mở được",
    "Máy tính chứa album chưa đọc được thư mục ảnh, có thể ổ đĩa đang rút ra. Trang này tự thử lại sau 30 giây.",
    '<meta http-equiv="refresh" content="30">',
)
FOLDER_OFF_PAGE = _notice_page(
    "Thư mục đang chụp đã tắt chia sẻ", "Thư mục đang chụp đã tắt chia sẻ",
    "Người chụp đã tắt chia sẻ thư mục này trong mạng nhà. Trang tự thử lại sau 30 giây, nên khi chia sẻ bật lại thì ảnh tự hiện.",
    '<meta http-equiv="refresh" content="30">',
)
# A flick through a grid of 3000 photos asks for about 200 thumbnails a second for 15 s.
RATE_PER_SECOND, RATE_BURST = 200.0, 2000
# Each open stream holds a server thread; a family's phones behind one address need only a few.
STREAMS_PER_CLIENT = 16


class ViewerServer(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows SO_REUSEADDR lets a second server bind a port that is already listening, so a taken port would go unnoticed.
    # Elsewhere it lets a relaunch rebind while the streams it closed sit in TIME_WAIT.
    allow_reuse_address = sys.platform != "win32"
    extra_headers: tuple[tuple[str, str], ...] = ()
    streams_per_client: int | None = None

    def __init__(
        self,
        library: PhotoLibrary,
        host: str = "0.0.0.0",
        port: int = 8080,
        on_folder_changed: Callable[[Path], None] | None = None,
        station: "Station | None" = None,
        dialog_lock: threading.Lock | None = None,
        share: "Share | None" = None,
    ):
        """on_folder_changed=None turns off changing the folder from the viewer; station=None and share=None turn off their admin API."""
        super().__init__((host, port), _Handler)
        self.library = library
        self.on_folder_changed = on_folder_changed
        self.station = station
        self.share = share
        self.dialog_lock = dialog_lock or threading.Lock()
        self._connections: set[socket.socket] = set()
        # Connections waiting for their next request and since when, the longest waiting first.
        self._idle: dict[socket.socket, float] = {}
        self._connections_lock = threading.Lock()
        self._slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        # Oldest first; the scope names the library each stream listens to, which differs per album.
        self._streams: dict[queue.Queue, Scope] = {}
        self._streams_lock = threading.Lock()
        self._thread = threading.Thread(target=self.serve_forever, name="http", daemon=True)

    def open_stream(self, scope: Scope, q: queue.Queue) -> bool:
        """Refuses a client holding streams_per_client streams, and ends the oldest stream over MAX_STREAMS, since a tab left open somewhere keeps its stream for good."""
        with self._streams_lock:
            per_client = self.streams_per_client
            if per_client is not None and sum(held.client == scope.client for held in self._streams.values()) >= per_client:
                return False
            self._streams[q] = scope
            oldest = next(iter(self._streams.items())) if len(self._streams) > MAX_STREAMS else None
        if oldest is not None:
            old_q, old_scope = oldest
            self.close_stream(old_q)
            old_scope.library.end(old_q)
        return True

    def close_stream(self, q: queue.Queue) -> None:
        with self._streams_lock:
            self._streams.pop(q, None)

    @property
    def port(self) -> int:
        return self.server_address[1]

    def scope(self, handler: _Handler) -> Scope | Reply:
        if not host_allowed(handler.headers.get("Host")):
            return Reply(403, b"forbidden host")
        # Tailscale Funnel connects from loopback too, and adds X-Forwarded-For.
        local = is_loopback(handler.client_address[0]) and "X-Forwarded-For" not in handler.headers
        if not local and not self.folder_shared():
            return Reply(403, FOLDER_OFF_PAGE, "text/html; charset=utf-8")
        role = Role.ADMIN if local else Role.VIEWER
        return Scope(role, self.library, unquote(urlsplit(handler.path).path))

    def folder_shared(self) -> bool:
        return self.share is None or self.share.folder_on

    def start(self) -> None:
        self._thread.start()

    def handle_error(self, request, client_address):
        # Browsers drop connections whenever the viewer moves on from a photo, which is no error of ours.
        if not isinstance(sys.exc_info()[1], ConnectionError):
            super().handle_error(request, client_address)

    def waiting(self, connection: socket.socket) -> None:
        with self._connections_lock:
            self._idle[connection] = time.monotonic()

    def working(self, connection: socket.socket) -> None:
        with self._connections_lock:
            self._idle.pop(connection, None)

    def _close_idle(self) -> bool:
        """A browser keeps up to six connections open between requests, so a phone that joins late is not turned away while others idle."""
        with self._connections_lock:
            oldest = next(iter(self._idle), None)
            if oldest is None or time.monotonic() - self._idle[oldest] < RECLAIM_IDLE_SECONDS:
                return False
            del self._idle[oldest]
        try:
            oldest.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        return True

    def _take_slot(self) -> bool:
        if self._slots.acquire(blocking=False):
            return True
        return self._close_idle() and self._slots.acquire(timeout=1)

    def process_request(self, request, client_address):
        if not self._take_slot():
            try:
                request.settimeout(1)
                request.sendall(b"HTTP/1.1 503 Service Unavailable\r\nRetry-After: 2\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                # Closing with the request unread would send a reset, which a browser may report in place of the 503.
                request.shutdown(socket.SHUT_WR)
                request.settimeout(0.05)
                request.recv(BODY_MAX)
            except OSError:
                pass
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()

    def finish_request(self, request, client_address):
        with self._connections_lock:
            self._connections.add(request)
        try:
            super().finish_request(request, client_address)
        finally:
            with self._connections_lock:
                self._connections.discard(request)
                self._idle.pop(request, None)

    def stop(self) -> None:
        """Also ends open event streams and kept-alive connections, which closing the listening socket alone leaves running."""
        if self._thread.ident is not None:
            self.shutdown()
        self.server_close()
        with self._connections_lock:
            connections = list(self._connections)
        for connection in connections:
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


class AlbumServer(ViewerServer):
    extra_headers = (("Referrer-Policy", "no-referrer"),)
    streams_per_client = STREAMS_PER_CLIENT

    def __init__(self, albums: "Albums", host: str = "0.0.0.0", port: int = 8090):
        super().__init__(None, host, port)
        self.albums = albums
        self.rate = RateLimit(RATE_PER_SECOND, RATE_BURST)

    def scope(self, handler: _Handler) -> Scope | Reply:
        peer = handler.client_address[0]
        # Funnel connects from loopback and names the visitor in X-Forwarded-For, which it sets itself.
        client = (handler.headers.get("X-Forwarded-For") or peer) if is_loopback(peer) else peer
        if not self.rate.allow(client):
            return Reply(429, b"too many requests", headers=(("Retry-After", "1"),))
        match = _ALBUM_PATH.fullmatch(urlsplit(handler.path).path)
        album = self.albums.find(match[1]) if match else None
        if album is None:
            return Reply(403, GONE_PAGE, "text/html; charset=utf-8")
        library = self.albums.library(album)
        if library is None:
            # An unplugged drive comes back, so open pages keep their photos and retry instead of showing the link as gone.
            return Reply(503, UNAVAILABLE_PAGE, "text/html; charset=utf-8")
        if match[2] is None:
            return Reply(308, b"", headers=(("Location", f"/a/{match[1]}/"),))
        return Scope(Role.VISITOR, library, unquote(match[2]), album, client)


class RateLimit:
    def __init__(self, per_second: float, burst: int, clients: int = 1024, clock: Callable[[], float] = time.monotonic):
        self.per_second, self.burst, self.clients, self.clock = per_second, burst, clients, clock
        self._buckets: dict[str, tuple[float, float]] = {}
        self._lock = threading.Lock()

    def allow(self, client: str) -> bool:
        with self._lock:
            now = self.clock()
            if client not in self._buckets and len(self._buckets) >= self.clients:
                # A full bucket is the same as a forgotten one.
                self._buckets = {k: v for k, v in self._buckets.items() if self._tokens(v, now) < self.burst}
                if len(self._buckets) >= self.clients:
                    self._buckets.clear()
            tokens = self._tokens(self._buckets.get(client, (self.burst, now)), now)
            if tokens < 1:
                self._buckets[client] = (tokens, now)
                return False
            self._buckets[client] = (tokens - 1, now)
            return True

    def _tokens(self, bucket: tuple[float, float], now: float) -> float:
        tokens, at = bucket
        return min(self.burst, tokens + (now - at) * self.per_second)
