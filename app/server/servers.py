from __future__ import annotations

import enum
import queue
import re
import socket
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import unquote, urlsplit

from ..library.photo_library import PhotoLibrary
from .access import Reply, Role, Scope, host_allowed, is_loopback, visitor_address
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
# A browser sends a request line and headers in one packet, so one still coming after this is a slot held on purpose.
HEAD_SECONDS = 10
RECLAIM_HEAD_SECONDS = 2
# A phone keeps six connections; a device on the Wi-Fi holding many more is keeping others out, however fast it finishes each request.
CONNECTIONS_PER_ADDRESS = 32
# The relay behind Funnel moved an original at about 150 KB/s; a reply slower than a tenth of that holds its thread for nobody.
SEND_GRACE_SECONDS = 10
SEND_MIN_BYTES_PER_SECOND = 16 * 1024
# Closing with the request unread would send a reset, which a browser may report in place of the 503, so a refused connection waits this long for it.
REFUSED_LINGER_SECONDS = 0.05
REFUSED_KEPT = 64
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
# A turned-off album keeps its link, so an open page waits here and comes back once the album is turned on.
OFF_PAGE = _notice_page(
    "Album đang tạm tắt", "Album đang tạm tắt",
    "Người gửi link đã tạm tắt album này. Link vẫn giữ nguyên, và trang này tự mở lại album khi album được bật lại.",
    '<meta http-equiv="refresh" content="10">',
)
LAN_PAGE = _notice_page(
    "Xem ảnh qua link album", "Trang này chỉ mở trên máy tính nhận ảnh",
    "Điện thoại, iPad và các máy khác xem ảnh qua link album. Hãy xin người chụp link album. Họ chép link hoặc cho bạn quét mã QR ở phần Chia sẻ trên máy tính.",
)
# A flick through a grid of 3000 photos asks for about 200 thumbnails a second for 15 s.
RATE_PER_SECOND, RATE_BURST = 200.0, 2000
# Each open stream holds a server thread; a family's phones behind one address need only a few.
STREAMS_PER_CLIENT = 16
# Each phone keeps about ten requests going (four thumbnails, the photo and its neighbours, details, the stream), and a family may share one address.
REQUESTS_PER_CLIENT = 32


class Phase(enum.Enum):
    HEAD = enum.auto()
    WORKING = enum.auto()
    IDLE = enum.auto()
    # Hung up by the server; still counted for its visitor until its thread lets go of the slot.
    CLOSING = enum.auto()


@dataclass
class _Connection:
    phase: Phase
    since: float
    # When the request head, or a reply of known length, must be done.
    deadline: float | None
    # The album visitor whose request this connection carries; Funnel's proxy carries any visitor's request on any connection.
    client: str | None = None
    peer: str = ""

    @classmethod
    def opened(cls, now: float, peer: str) -> _Connection:
        return cls(Phase.HEAD, now, now + HEAD_SECONDS, peer=peer)

    def begin_head(self, now: float) -> None:
        self.phase, self.since, self.deadline = Phase.HEAD, now, now + HEAD_SECONDS


class ViewerServer(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows SO_REUSEADDR lets a second server bind a port that is already listening, so a taken port would go unnoticed.
    # Elsewhere it lets a relaunch rebind while the streams it closed sit in TIME_WAIT.
    allow_reuse_address = sys.platform != "win32"
    extra_headers: tuple[tuple[str, str], ...] = (("X-Frame-Options", "DENY"),)
    streams_per_client: int | None = None

    def __init__(
        self,
        library: PhotoLibrary,
        host: str = "0.0.0.0",
        port: int = 8080,
        on_folder_changed: Callable[[Path], bool] | None = None,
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
        self._connections: dict[socket.socket, _Connection] = {}
        self._connections_lock = threading.Lock()
        self._slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        # Oldest first; only the accepting thread touches it.
        self._refused: deque[tuple[float, socket.socket]] = deque()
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
        if not is_loopback(handler.client_address[0]) or "X-Forwarded-For" in handler.headers:
            return Reply(403, LAN_PAGE, "text/html; charset=utf-8")
        return Scope(Role.ADMIN, self.library, unquote(_url_path(handler.path)))

    def start(self) -> None:
        self._thread.start()

    def handle_error(self, request, client_address):
        # Browsers drop connections whenever the viewer moves on from a photo, which is no error of ours.
        if not isinstance(sys.exc_info()[1], ConnectionError):
            super().handle_error(request, client_address)

    def heading(self, connection: socket.socket) -> None:
        """The next request has begun; a new connection's head is timed from its accept."""
        with self._connections_lock:
            state = self._connections.get(connection)
            if state is not None and state.phase is Phase.IDLE:
                state.begin_head(time.monotonic())

    def working(self, connection: socket.socket) -> bool:
        """False for a connection closed while its head was coming, whose request must not run on half its headers."""
        with self._connections_lock:
            state = self._connections.get(connection)
            if state is None or state.phase is Phase.CLOSING:
                return False
            state.phase, state.deadline = Phase.WORKING, None
            return True

    def sending(self, connection: socket.socket, length: int) -> None:
        with self._connections_lock:
            state = self._connections.get(connection)
            if state is not None and state.phase is not Phase.CLOSING:
                state.deadline = time.monotonic() + SEND_GRACE_SECONDS + length / SEND_MIN_BYTES_PER_SECOND

    def waiting(self, connection: socket.socket) -> None:
        with self._connections_lock:
            state = self._connections.get(connection)
            if state is not None and state.phase is not Phase.CLOSING:
                state.phase, state.since, state.deadline, state.client = Phase.IDLE, time.monotonic(), None, None

    def hold(self, connection: socket.socket, client: str, limit: int) -> bool:
        """Counts requests, not connections, since Funnel's proxy sends every visitor over the same few connections."""
        with self._connections_lock:
            if sum(state.client == client for state in self._connections.values()) >= limit:
                return False
            state = self._connections.get(connection)
            if state is not None:
                state.client = client
            return True

    def service_actions(self):
        """Ends connections past their deadline, so a head or a reply trickled byte by byte gives its thread back."""
        now = time.monotonic()
        with self._connections_lock:
            late = [c for c, state in self._connections.items() if state.deadline is not None and state.deadline < now]
            for connection in late:
                self._closing(connection)
        for connection in late:
            _hang_up(connection)
        while self._refused and now - self._refused[0][0] >= REFUSED_LINGER_SECONDS:
            self._close_oldest_refused()

    def _refuse(self, request: socket.socket) -> None:
        """Never waits, since the one thread that accepts connections runs it."""
        try:
            request.setblocking(False)
            request.sendall(b"HTTP/1.1 503 Service Unavailable\r\nRetry-After: 2\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            request.shutdown(socket.SHUT_WR)
        except OSError:
            pass
        self._refused.append((time.monotonic(), request))
        if len(self._refused) > REFUSED_KEPT:
            self._close_oldest_refused()

    def _close_oldest_refused(self) -> None:
        _, request = self._refused.popleft()
        try:
            request.recv(BODY_MAX)
        except OSError:
            pass
        self.shutdown_request(request)

    def _reclaim(self) -> bool:
        """A browser keeps up to six connections open between requests, so a phone that joins late is not turned away while others idle.
        Failing that, a head that has been coming for a while is closed, or connections that never finish one would keep every newcomer out."""
        now = time.monotonic()
        with self._connections_lock:
            oldest = self._oldest(Phase.IDLE, RECLAIM_IDLE_SECONDS, now) or self._oldest(Phase.HEAD, RECLAIM_HEAD_SECONDS, now)
            if oldest is None:
                return False
            self._closing(oldest)
        _hang_up(oldest)
        return True

    def _closing(self, connection: socket.socket) -> None:
        state = self._connections[connection]
        state.phase, state.deadline = Phase.CLOSING, None

    def _oldest(self, phase: Phase, wait: float, now: float) -> socket.socket | None:
        waited = [(state.since, c) for c, state in self._connections.items() if state.phase is phase and now - state.since >= wait]
        return min(waited, key=lambda pair: pair[0])[1] if waited else None

    def _take_slot(self) -> bool:
        if self._slots.acquire(blocking=False):
            return True
        return self._reclaim() and self._slots.acquire(timeout=1)

    def _admit(self, request: socket.socket, peer: str) -> bool:
        """Only this thread adds connections, so the count per address cannot be raced past."""
        # The PC's own browser and Funnel's proxy, which carries every album visitor, connect from loopback.
        if not is_loopback(peer):
            with self._connections_lock:
                if sum(state.peer == peer for state in self._connections.values()) >= CONNECTIONS_PER_ADDRESS:
                    return False
        if not self._take_slot():
            return False
        with self._connections_lock:
            self._connections[request] = _Connection.opened(time.monotonic(), peer)
        return True

    def process_request(self, request, client_address):
        if not self._admit(request, client_address[0]):
            self._refuse(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            with self._connections_lock:
                self._connections.pop(request, None)
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()

    def finish_request(self, request, client_address):
        try:
            super().finish_request(request, client_address)
        finally:
            with self._connections_lock:
                self._connections.pop(request, None)

    def stop(self) -> None:
        """Also ends open event streams and kept-alive connections, which closing the listening socket alone leaves running."""
        if self._thread.ident is not None:
            self.shutdown()
        self.server_close()
        while self._refused:
            self._close_oldest_refused()
        with self._connections_lock:
            connections = list(self._connections)
        for connection in connections:
            _hang_up(connection)


def _url_path(url: str) -> str:
    """Empty, which no route or album has, for a URL that cannot be parsed."""
    try:
        return urlsplit(url).path
    except ValueError:
        return ""


def _hang_up(connection: socket.socket) -> None:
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
        # Funnel connects from loopback and names the visitor in X-Forwarded-For.
        client = visitor_address(peer, handler.headers.get_all("X-Forwarded-For") if is_loopback(peer) else None)
        if not self.rate.allow(client) or not self.hold(handler.request, client, REQUESTS_PER_CLIENT):
            return Reply(429, b"too many requests", headers=(("Retry-After", "1"),))
        match = _ALBUM_PATH.fullmatch(_url_path(handler.path))
        album = self.albums.find_any(match[1]) if match else None
        if album is None:
            return Reply(403, GONE_PAGE, "text/html; charset=utf-8")
        library = self.albums.library(album) if album.on else None
        if library is None:
            return Reply(403, OFF_PAGE, "text/html; charset=utf-8")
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
