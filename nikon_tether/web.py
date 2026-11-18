from __future__ import annotations

import ipaddress
import json
import logging
import queue
import re
import shutil
import socket
import sys
import threading
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import parse_qs, unquote, urlsplit

from . import folder_dialog, trash
from .library import PREVIEW, THUMB, Abandoned, Added, FellBehind, FolderChanged, PhotoLibrary, Refused, Rendition, folder_name
from .settings import INVALID, Busy, InvalidSettings

if TYPE_CHECKING:
    from .station import Station

log = logging.getLogger(__name__)


class CameraChanged:
    """Queued to every event stream when the station's camera status may have changed."""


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
IMAGE_CACHE = "private, max-age=21600"
_LOOPBACK_NAMES = {"localhost", "127.0.0.1", "::1"}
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


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = IDLE_SECONDS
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
        url = urlsplit(self.path)
        path = unquote(url.path)
        if path == "/":
            self._send_file(INDEX, "text/html; charset=utf-8", "no-cache")
        elif path == "/qrcode.js":
            self._send_file(QR_SCRIPT, "text/javascript; charset=utf-8", "no-cache")
        elif path == "/api/folder":
            self._send_json(200, self._folder_info())
        elif path == "/api/folder/trash":
            self._send_trash()
        elif path in ("/api/admin/settings", "/api/admin/status"):
            self._send_admin(path)
        elif path == "/api/photos":
            self._send_page(parse_qs(url.query, keep_blank_values=True))
        elif path.startswith("/api/photos/"):
            self._send_details(path.removeprefix("/api/photos/"))
        elif path == "/events":
            self._stream_events()
        elif path.startswith("/photos/"):
            self._send_photo(path.removeprefix("/photos/"), None)
        elif path.startswith("/thumbs/"):
            self._send_photo(path.removeprefix("/thumbs/"), THUMB)
        elif path.startswith("/previews/"):
            self._send_photo(path.removeprefix("/previews/"), PREVIEW)
        else:
            self._send(404, b"not found", "text/plain")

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
        routes = ["/api/folder/choose", "/api/folder/open", "/api/photos/delete"]
        routes += ["/api/admin/settings"] if self.server.station else []
        if not host_allowed(self.headers.get("Host")):
            self._send(403, b"forbidden host", "text/plain")
        elif path not in routes:
            self._send(404, b"not found", "text/plain")
        elif not self._sent_by_this_viewer():
            self._send(403, b"only the viewer on this computer can do this", "text/plain")
        elif path == "/api/admin/settings":
            self._apply_settings(body)
        elif path == "/api/folder/open":
            self._open_folder()
        elif path == "/api/photos/delete":
            self._delete_photos(body)
        elif not self._can_change_folder():
            self._send(403, b"this server cannot change the folder", "text/plain")
        elif not self.server.dialog_lock.acquire(blocking=False):
            self._send(409, b"a folder dialog is already open", "text/plain")
        else:
            try:
                self._choose_folder()
            finally:
                self.server.dialog_lock.release()

    def _send_trash(self):
        if self._is_local():
            self._send_json(200, {"trash": trash.available(self.server.library.directory)})
        else:
            self._send(403, b"only the viewer on this computer can see this", "text/plain")

    def _send_admin(self, path: str):
        station = self.server.station
        if station is None:
            self._send(404, b"not found", "text/plain")
        elif not self._is_local():
            self._send(403, b"only the viewer on this computer can see this", "text/plain")
        elif path == "/api/admin/settings":
            self._send_json(200, station.admin_settings())
        else:
            self._send_json(200, {"camera": station.camera_status(detail=True)})

    def _apply_settings(self, body: bytes):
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

    def _delete_photos(self, body: bytes):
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
            result = self.server.library.delete(epoch, indexes, permanent)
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

    def _choose_folder(self):
        library = self.server.library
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

    def _open_folder(self):
        directory = self.server.library.directory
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
            self._is_local()
            and same_machine_origin(self.headers.get("Origin"), self.server.port)
            and self.headers.get_content_type() == "application/json"
        )

    def _is_local(self) -> bool:
        return is_loopback(self.client_address[0])

    def _can_change_folder(self) -> bool:
        return self.server.on_folder_changed is not None and self._is_local()

    def _folder_info(self) -> dict:
        directory = self.server.library.directory
        return {
            "name": folder_name(directory),
            "path": str(directory) if self._is_local() else None,
            "can_change": self._can_change_folder(),
            "local": self._is_local(),
        }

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

    def _send_page(self, query: dict[str, list[str]]):
        try:
            before = int(query["before"][0]) if "before" in query else None
            limit = min(max(int(query.get("limit", [PAGE_DEFAULT])[0]), 1), PAGE_MAX)
        except ValueError:
            self._send(400, b"before and limit must be integers", "text/plain")
            return
        epoch, total, photos = self.server.library.page(before, limit)
        self._send_json(200, {"epoch": epoch, "total": total, "photos": [p.to_dict() for p in photos]})

    def _send_details(self, name: str):
        try:
            photo, details = self.server.library.details(name)
        except KeyError:
            self._send(404, b"not found", "text/plain")
            return
        self._send_json(200, {**photo.to_dict(), **details.to_dict()})

    def _send_photo(self, name: str, kind: Rendition | None):
        library = self.server.library
        with ExitStack() as serving:
            try:
                path = library.path(name) if kind is None else serving.enter_context(library.rendition(name, kind, self._client_gone))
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

    def _stream_events(self):
        library, station = self.server.library, self.server.station
        local = self._is_local()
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
            if station is not None:
                camera = station.camera_status(detail=local)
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
                if isinstance(item, CameraChanged):
                    # Most changes leave a stream's status as it was, such as a failed login for a viewer.
                    if (status := station.camera_status(detail=local)) == camera:
                        continue
                    event, data = "camera", status
                    camera = status
                elif isinstance(item, FolderChanged):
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


class ViewerServer(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows SO_REUSEADDR lets a second server bind a port that is already listening, so a taken port would go unnoticed.
    # Elsewhere it lets a relaunch rebind while the streams it closed sit in TIME_WAIT.
    allow_reuse_address = sys.platform != "win32"

    def __init__(
        self,
        library: PhotoLibrary,
        host: str = "0.0.0.0",
        port: int = 8080,
        on_folder_changed: Callable[[Path], None] | None = None,
        station: "Station | None" = None,
        dialog_lock: threading.Lock | None = None,
    ):
        """on_folder_changed=None turns off changing the folder from the viewer; station=None turns off the admin API."""
        super().__init__((host, port), _Handler)
        self.library = library
        self.on_folder_changed = on_folder_changed
        self.station = station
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
