from __future__ import annotations

import enum
import ipaddress
import json
import logging
import os
import queue
import re
import shutil
import socket
import sys
import threading
import time
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import asdict, dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import parse_qs, unquote, urlsplit

from . import folder_dialog, trash
from .library import PREVIEW, RENDITIONS, THUMB, Abandoned, Added, FellBehind, FolderChanged, PhotoLibrary, Refused, Rendition, folder_name
from .settings import INVALID, Busy, InvalidSettings

if TYPE_CHECKING:
    from .share import Album, Albums, Share
    from .station import Station

log = logging.getLogger(__name__)


class CameraChanged:
    """Queued to every event stream when the station's camera status may have changed."""


class ShareChanged:
    """Queued to every event stream when the admin page's sharing card may be out of date; only the admin's stream passes it on."""


@dataclass(frozen=True)
class EndStream:
    """Queued to end one album's event streams, after its link changed or its folder moved to another library."""

    album: str


class Role(enum.Enum):
    """Who sent a request, decided once by the listener it reached; every gate reads this and nothing else."""

    ADMIN = "admin"
    VIEWER = "viewer"
    VISITOR = "visitor"


EVERYONE = frozenset(Role)
LAN = frozenset({Role.ADMIN, Role.VIEWER})
ADMIN = frozenset({Role.ADMIN})


@dataclass(frozen=True)
class Scope:
    role: Role
    library: PhotoLibrary
    path: str
    album: Album | None = None


@dataclass(frozen=True)
class Reply:
    """A listener's answer to a request it gives no scope."""

    status: int
    body: bytes
    content_type: str = "text/plain"
    location: str | None = None


STATIC = Path(__file__).parent / "static"
INDEX = STATIC / "index.html"
QR_SCRIPT = STATIC / "qrcode.js"
HEARTBEAT_SECONDS = 15
MAX_CONNECTIONS = 256
# Half the connections, so open event streams can never take the slots that images need.
MAX_STREAMS = MAX_CONNECTIONS // 2
IDLE_SECONDS = 60
PAGE_DEFAULT, PAGE_MAX = 200, 1000
BODY_MAX = 65536
# Deleting every photo of a large folder at once lists each index.
DELETE_BODY_MAX = 1 << 20
# Photo names are unique (uploads never overwrite) and the page adds ?v=<received_at>, so caching is safe.
# Long shoots on phones: a browser may keep a photo for a few hours of stepping back and forth, not for good.
# private also keeps a proxy from serving an album's photo after its link changed.
IMAGE_CACHE = "private, max-age=21600"
_LOOPBACK_NAMES = {"localhost", "127.0.0.1", "::1"}
_HOST_HEADER = re.compile(r"(?:\[(?P<v6>[0-9a-fA-F:.]+)\]|(?P<name>[^:\[\]@/\s]+))(?::\d*)?")
_ALBUM_PATH = re.compile(r"/a/([A-Za-z0-9_-]+)(/.*)?", re.DOTALL)
_ALBUM_IN_LOG = re.compile(r"/a/[^/\s]+")
GONE_PAGE = (
    '<!doctype html><html lang="vi"><meta charset="utf-8">'
    '<meta name="viewport" content="width=device-width, initial-scale=1"><title>Link không dùng được</title>'
    '<body style="margin:15vh auto 0;padding:0 16px;max-width:30em;font:16px/1.5 system-ui,sans-serif;color:#e8e8e8;background:#111">'
    '<h1 style="font-size:20px">Link này không dùng được nữa</h1>'
    "<p>Album đã đổi link hoặc không còn được chia sẻ. Hãy xin người gửi một link mới.</p>"
).encode()
# A grid of a few thousand photos asks for a thumbnail per tile while it scrolls.
RATE_PER_SECOND, RATE_BURST = 60.0, 600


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


def is_loopback(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address.partition("%")[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_loopback


def same_machine_origin(origin: str | None, port: int) -> bool:
    """A web page in the PC's own browser also connects from loopback, so its Origin must be this viewer's."""
    try:
        parts = urlsplit(origin or "")
        return parts.scheme == "http" and parts.hostname in _LOOPBACK_NAMES and (parts.port or 80) == port
    except ValueError:
        return False


@dataclass(frozen=True)
class Route:
    path: str
    roles: frozenset[Role]
    send: Callable
    # A route ending in "/" also takes every path below it, which reaches send as its argument.
    # needs names the server attribute without which the route does not exist.
    needs: str | None = None

    def match(self, path: str) -> str | None:
        if path == self.path:
            return ""
        if self.path.endswith("/") and self.path != "/" and path.startswith(self.path):
            return path.removeprefix(self.path)
        return None


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = IDLE_SECONDS
    server: "ViewerServer"
    scope: Scope

    def setup(self):
        super().setup()
        # Nagle plus delayed ACK adds tens of milliseconds to a small SSE event.
        self.request.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

    def log_message(self, format, *args):
        # An album's secret is the access to it.
        log.debug("%s %s", self.address_string(), _ALBUM_IN_LOG.sub("/a/…", format % args))

    def end_headers(self):
        for name, value in self.server.extra_headers:
            self.send_header(name, value)
        super().end_headers()

    def do_GET(self):
        if self._begin():
            self._dispatch(_GET_ROUTES)

    def do_POST(self):
        # Closing a socket with unread request bytes makes Windows send a reset, which can
        # destroy the response before the client reads it.
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        path = urlsplit(self.path).path
        body = self.rfile.read(min(max(length, 0), DELETE_BODY_MAX if path == "/api/photos/delete" else BODY_MAX))
        self.close_connection = True
        if self._begin():
            self._dispatch(_POST_ROUTES, body)

    def _begin(self) -> bool:
        scope = self.server.scope(self)
        if isinstance(scope, Reply):
            self.send_response(scope.status)
            if scope.location is not None:
                self.send_header("Location", scope.location)
            self.send_header("Content-Type", scope.content_type)
            self.send_header("Content-Length", str(len(scope.body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(scope.body)
            return False
        self.scope = scope
        return True

    def _dispatch(self, routes: tuple[Route, ...], *body: bytes):
        for route in routes:
            tail = route.match(self.scope.path)
            if tail is not None and (route.needs is None or getattr(self.server, route.needs) is not None):
                break
        else:
            self._send(404, b"not found", "text/plain")
            return
        if self.scope.role not in route.roles:
            # An album visitor is not told what else this program serves.
            if self.scope.role is Role.VISITOR:
                self._send(404, b"not found", "text/plain")
            else:
                self._send(403, b"only the viewer on this computer can do this", "text/plain")
        elif body and not self._sent_by_this_viewer():
            self._send(403, b"only the viewer on this computer can do this", "text/plain")
        else:
            route.send(self, tail, *body)

    def _send_index(self, tail: str):
        self._send_file(INDEX, "text/html; charset=utf-8", "no-cache")

    def _send_qr_script(self, tail: str):
        self._send_file(QR_SCRIPT, "text/javascript; charset=utf-8", "no-cache")

    def _send_folder(self, tail: str):
        self._send_json(200, self._folder_info())

    def _send_trash(self, tail: str):
        self._send_json(200, {"trash": trash.available(self.scope.library.directory)})

    def _send_settings(self, tail: str):
        self._send_json(200, self.server.station.admin_settings())

    def _send_camera(self, tail: str):
        self._send_json(200, {"camera": self.server.station.camera_status(detail=True)})

    def _send_share(self, tail: str):
        self._send_json(200, self.server.share.state())

    def _apply_settings(self, tail: str, body: bytes):
        station = self.server.station
        try:
            raw = json.loads(body)
        except ValueError:
            self._send_json(400, {"errors": {"": INVALID}})
            return
        try:
            retired = station.apply(raw)
        except InvalidSettings as err:
            self._send_json(400, {"errors": err.errors})
            return
        except Busy:
            self._send(409, b"other settings are still being applied", "text/plain")
            return
        except Exception:
            log.exception("cannot apply the new settings")
            self._send(500, b"cannot apply the new settings, see the terminal", "text/plain")
            return
        try:
            self._send_json(200, station.admin_settings())
        finally:
            if retired is not None:
                # The page goes to the new port, and nothing else holds this server any more, so it must stop even if the reply failed.
                retired.stop()

    def _act_on_share(self, action: str, body: bytes):
        try:
            raw = json.loads(body)
        except ValueError:
            raw = None
        if not isinstance(raw, dict):
            self._send(400, b"body must be a JSON object", "text/plain")
            return
        if action == "albums/add":
            if not self.server.dialog_lock.acquire(blocking=False):
                self._send(409, b"a folder dialog is already open", "text/plain")
                return
            try:
                chosen = folder_dialog.choose_folder(self.scope.library.directory)
            finally:
                self.server.dialog_lock.release()
            if chosen is None:
                self._send_json(200, self.server.share.state())
                return
            raw = {"folder": str(chosen)}
        self._send_json(*self.server.share.act(action, raw))

    def _delete_photos(self, tail: str, body: bytes):
        try:
            raw = json.loads(body)
            epoch, indexes, permanent = raw["epoch"], raw["indexes"], raw["permanent"]
            valid = isinstance(epoch, str) and isinstance(indexes, list) and all(type(i) is int for i in indexes) and type(permanent) is bool
        except (ValueError, TypeError, KeyError):
            valid = False
        if not valid:
            self._send(400, b'body must be {"epoch": string, "indexes": [integer], "permanent": boolean}', "text/plain")
            return
        try:
            result = self.scope.library.delete(epoch, indexes, permanent)
        except Refused as refused:
            self._send_json(409, {"error": refused.reason})
            return
        except IndexError:
            self._send(400, b"an index is not in the listing", "text/plain")
            return
        self._send_json(200, {
            "deleted": [p.name for p in result.deleted],
            "failed": [{"name": p.name, "reason": reason} for p, reason in result.failed],
        })

    def _choose_folder(self, tail: str, body: bytes):
        if not self._can_change_folder():
            self._send(403, b"this server cannot change the folder", "text/plain")
            return
        if not self.server.dialog_lock.acquire(blocking=False):
            self._send(409, b"a folder dialog is already open", "text/plain")
            return
        try:
            library = self.scope.library
            chosen = folder_dialog.choose_folder(library.directory)
            if chosen is None:
                self._send_json(200, {"changed": False})
                return
            chosen = chosen.expanduser().resolve()
            try:
                library.switch(chosen)
            except OSError as err:
                log.warning("cannot switch to %s: %s", chosen, err)
                self._send(500, f"cannot use {chosen}: {err}".encode(), "text/plain; charset=utf-8")
                return
            self.server.on_folder_changed(chosen)
            self._send_json(200, {"changed": True, **self._folder_info()})
        finally:
            self.server.dialog_lock.release()

    def _open_folder(self, tail: str, body: bytes):
        directory = self.scope.library.directory
        try:
            folder_dialog.open_folder(directory)
        except OSError as err:
            log.warning("cannot open %s: %s", directory, err)
            self._send(500, f"cannot open {directory}: {err}".encode(), "text/plain; charset=utf-8")
            return
        self._send(204, b"", "text/plain")

    def _sent_by_this_viewer(self) -> bool:
        """Any web page open in the PC's browser also connects from loopback, so Origin and a JSON body tell this viewer apart."""
        return (
            self.scope.role is Role.ADMIN
            and same_machine_origin(self.headers.get("Origin"), self.server.port)
            and self.headers.get_content_type() == "application/json"
        )

    def _can_change_folder(self) -> bool:
        return self.server.on_folder_changed is not None and self.scope.role is Role.ADMIN

    def _folder_info(self) -> dict:
        scope = self.scope
        directory = scope.library.directory
        admin = scope.role is Role.ADMIN
        return {
            "name": folder_name(directory) if scope.album is None else scope.album.name,
            "path": str(directory) if admin else None,
            "can_change": self._can_change_folder(),
            "local": admin,
            "album": scope.album is not None,
        }

    def _inside(self, path: Path) -> bool:
        """An album link reaches only the files of its folder and their renditions, wherever a symlink there points."""
        if self.scope.album is None:
            return True
        root = os.path.normcase(os.path.realpath(self.scope.library.directory))
        allowed = {root, *(os.path.join(root, kind.dir) for kind in RENDITIONS)}
        return os.path.dirname(os.path.normcase(os.path.realpath(path))) in allowed

    def _send_json(self, status: int, data: dict):
        self._send(status, json.dumps(data).encode(), "application/json")

    def _send(self, status: int, body: bytes, content_type: str, cache: str = "no-store"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, path: Path, content_type: str, cache: str):
        with path.open("rb") as f:
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(path.stat().st_size))
            self.send_header("Cache-Control", cache)
            self.end_headers()
            shutil.copyfileobj(f, self.wfile)

    def _send_page(self, tail: str):
        query = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
        try:
            before = int(query["before"][0]) if "before" in query else None
            limit = min(max(int(query.get("limit", [PAGE_DEFAULT])[0]), 1), PAGE_MAX)
        except ValueError:
            self._send(400, b"before and limit must be integers", "text/plain")
            return
        epoch, total, photos = self.scope.library.page(before, limit)
        self._send_json(200, {"epoch": epoch, "total": total, "photos": [p.to_dict() for p in photos]})

    def _send_details(self, name: str):
        library = self.scope.library
        try:
            if not self._inside(library.path(name)):
                raise KeyError(name)
            photo, details = library.details(name)
        except KeyError:
            self._send(404, b"not found", "text/plain")
            return
        self._send_json(200, {**photo.to_dict(), **details.to_dict()})

    def _send_photo(self, name: str, kind: Rendition | None):
        library = self.scope.library
        with ExitStack() as serving:
            try:
                # Checked before rendering too, or a rendition would copy what a symlink points at into the album's folder.
                if not self._inside(library.path(name)):
                    raise KeyError(name)
                path = library.path(name) if kind is None else serving.enter_context(library.rendition(name, kind, self._client_gone))
                if not self._inside(path):
                    raise KeyError(name)
            except Abandoned:
                self.close_connection = True
                return
            except KeyError:
                self._send(404, b"not found", "text/plain")
                return
            except OSError as err:
                log.warning("cannot serve %s: %s", name, err)
                self._send(500, b"cannot read photo", "text/plain")
                return
            self._send_file(path, "image/jpeg", IMAGE_CACHE)

    def _client_gone(self) -> bool:
        # A browser cancels an image it no longer shows by closing the connection, so the socket reads as ended.
        timeout = self.connection.gettimeout()
        try:
            self.connection.settimeout(0)
            return not self.connection.recv(1, socket.MSG_PEEK)
        except BlockingIOError:
            return False
        except OSError:
            return True
        finally:
            self.connection.settimeout(timeout)

    def _stream_events(self, tail: str):
        scope, station = self.scope, self.server.station
        library, album, admin = scope.library, scope.album, scope.role is Role.ADMIN
        q = library.subscribe()
        self.server.add_stream(q)
        self.close_connection = True
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            self.wfile.write(b"retry: 2000\n\n")
            camera = None
            # An album visitor is not on the camera's network, and the album may not be the camera's folder.
            if station is not None and scope.role is not Role.VISITOR:
                camera = station.camera_status(detail=admin)
                self._write_event("camera", camera)
            while True:
                try:
                    item = q.get(timeout=HEARTBEAT_SECONDS)
                except queue.Empty:
                    # A write to a vanished client eventually fails, which frees this thread.
                    self.wfile.write(b": heartbeat\n\n")
                    continue
                if isinstance(item, FellBehind):
                    return
                if isinstance(item, EndStream):
                    if album is not None and item.album == album.id:
                        return
                    continue
                if isinstance(item, ShareChanged):
                    if admin:
                        self._write_event("share", {})
                    continue
                if isinstance(item, CameraChanged):
                    # Most changes leave a stream's status as it was, such as a failed login for a viewer.
                    if camera is None or (status := station.camera_status(detail=admin)) == camera:
                        continue
                    event, data = "camera", status
                    camera = status
                elif isinstance(item, FolderChanged):
                    # The camera's library moved off this album's folder; the page reconnects and gets the album's own library.
                    if album is not None:
                        return
                    event, data = "folder-changed", {"name": item.name, "epoch": item.epoch}
                elif isinstance(item, Added):
                    event, data = "photo-added", {**item.photo.to_dict(), "epoch": item.epoch}
                else:
                    event, data = "photos-deleted", asdict(item)
                self._write_event(event, data)
        except OSError:
            pass
        finally:
            library.unsubscribe(q)
            self.server.remove_stream(q)

    def _write_event(self, event: str, data: dict):
        self.wfile.write(f"event: {event}\ndata: {json.dumps(data)}\n\n".encode())


_GET_ROUTES = (
    Route("/", EVERYONE, _Handler._send_index),
    Route("/qrcode.js", LAN, _Handler._send_qr_script),
    Route("/api/folder", EVERYONE, _Handler._send_folder),
    Route("/api/folder/trash", ADMIN, _Handler._send_trash),
    Route("/api/admin/settings", ADMIN, _Handler._send_settings, needs="station"),
    Route("/api/admin/status", ADMIN, _Handler._send_camera, needs="station"),
    Route("/api/admin/share", ADMIN, _Handler._send_share, needs="share"),
    Route("/api/photos", EVERYONE, _Handler._send_page),
    Route("/api/photos/", EVERYONE, _Handler._send_details),
    Route("/events", EVERYONE, _Handler._stream_events),
    Route("/photos/", EVERYONE, lambda handler, name: handler._send_photo(name, None)),
    Route("/thumbs/", EVERYONE, lambda handler, name: handler._send_photo(name, THUMB)),
    Route("/previews/", EVERYONE, lambda handler, name: handler._send_photo(name, PREVIEW)),
)
# Every change is the admin's, from the page that tether serves to this computer.
_POST_ROUTES = (
    Route("/api/folder/choose", ADMIN, _Handler._choose_folder),
    Route("/api/folder/open", ADMIN, _Handler._open_folder),
    Route("/api/photos/delete", ADMIN, _Handler._delete_photos),
    Route("/api/admin/settings", ADMIN, _Handler._apply_settings, needs="station"),
    Route("/api/admin/share/", ADMIN, _Handler._act_on_share, needs="share"),
)


class ViewerServer(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows SO_REUSEADDR lets a second server bind a port that is already listening, so a taken port would go unnoticed.
    # Elsewhere it lets a relaunch rebind while the streams it closed sit in TIME_WAIT.
    allow_reuse_address = sys.platform != "win32"
    extra_headers: tuple[tuple[str, str], ...] = ()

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
        self._connections_lock = threading.Lock()
        self._slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        self._streams: dict[queue.Queue, None] = {}
        self._streams_lock = threading.Lock()
        self._thread = threading.Thread(target=self.serve_forever, name="http", daemon=True)

    def add_stream(self, q: queue.Queue) -> None:
        """Ends the oldest stream over MAX_STREAMS, since a tab left open somewhere keeps its stream for good."""
        with self._streams_lock:
            self._streams[q] = None
            oldest = next(iter(self._streams)) if len(self._streams) > MAX_STREAMS else None
        if oldest is not None:
            self.remove_stream(oldest)
            self.library.end(oldest)

    def remove_stream(self, q: queue.Queue) -> None:
        with self._streams_lock:
            self._streams.pop(q, None)

    @property
    def port(self) -> int:
        return self.server_address[1]

    def scope(self, handler: _Handler) -> Scope | Reply:
        if not host_allowed(handler.headers.get("Host")):
            return Reply(403, b"forbidden host")
        role = Role.ADMIN if is_loopback(handler.client_address[0]) else Role.VIEWER
        return Scope(role, self.library, unquote(urlsplit(handler.path).path))

    def start(self) -> None:
        self._thread.start()

    def handle_error(self, request, client_address):
        # Browsers drop connections whenever the viewer moves on from a photo, which is no error of ours.
        if not isinstance(sys.exc_info()[1], ConnectionError):
            super().handle_error(request, client_address)

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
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
    """Serves album links, to the LAN and to Tailscale Funnel's loopback connections alike.

    Every request here is an album visitor's, whatever its address or Host, and reaches only the album its link names.
    """

    extra_headers = (("Referrer-Policy", "no-referrer"),)

    def __init__(self, albums: "Albums", host: str = "0.0.0.0", port: int = 8090):
        super().__init__(None, host, port)
        self.albums = albums
        self.rate = RateLimit(RATE_PER_SECOND, RATE_BURST)

    def scope(self, handler: _Handler) -> Scope | Reply:
        peer = handler.client_address[0]
        # Funnel connects from loopback and names the visitor in X-Forwarded-For, which it sets itself.
        client = (handler.headers.get("X-Forwarded-For") or peer) if is_loopback(peer) else peer
        if not self.rate.allow(client):
            return Reply(429, b"too many requests")
        match = _ALBUM_PATH.fullmatch(urlsplit(handler.path).path)
        album = self.albums.find(match[1]) if match else None
        library = None if album is None else self.albums.library(album)
        if library is None:
            return Reply(403, GONE_PAGE, "text/html; charset=utf-8")
        if match[2] is None:
            return Reply(308, b"", location=f"/a/{match[1]}/")
        return Scope(Role.VISITOR, library, unquote(match[2]), album)


class RateLimit:
    """A token bucket per client, so a leaked link cannot keep the PC busy."""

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
