from __future__ import annotations

import json
import logging
import os
import re
import socket
from collections.abc import Callable
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler
from typing import TYPE_CHECKING, BinaryIO

from ..library.model import PREVIEW, THUMB
from .access import ADMIN, EVERYONE, Reply, Role, Scope, same_machine_origin
from . import page
from .admin_api import AdminApi
from .events import EventStream
from .folder_api import FolderApi
from .photo_api import PhotoApi

if TYPE_CHECKING:
    from .servers import ViewerServer

log = logging.getLogger(__name__)

QR_SCRIPT = page.STATIC / "qrcode.js"
IDLE_SECONDS = 60
BODY_MAX = 65536
FILE_CHUNK = 1 << 18
_ALBUM_IN_LOG = re.compile(r"/a/[^/\s]+")


@dataclass(frozen=True)
class Route:
    path: str
    roles: frozenset[Role]
    send: Callable
    server_attr: str | None = None

    def match(self, path: str) -> str | None:
        if path == self.path:
            return ""
        if self.path.endswith("/") and self.path != "/" and path.startswith(self.path):
            return path.removeprefix(self.path)
        return None


class _Handler(AdminApi, FolderApi, PhotoApi, EventStream, BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = IDLE_SECONDS
    server: "ViewerServer"
    scope: Scope

    def setup(self):
        super().setup()
        # Nagle plus delayed ACK adds tens of milliseconds to a small SSE event.
        self.request.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

    def handle_one_request(self):
        try:
            # The first byte of a request, left unread, marks the connection busy before it is all in.
            self.rfile.peek(1)
        except TimeoutError:
            self.close_connection = True
            return
        self.server.heading(self.request)
        super().handle_one_request()
        self.server.waiting(self.request)

    def parse_request(self):
        parsed = super().parse_request()
        if not self.server.working(self.request):
            self.close_connection = True
            return False
        return parsed

    def send_header(self, keyword, value):
        super().send_header(keyword, value)
        if keyword == "Content-Length":
            self.server.sending(self.request, int(value))

    def log_message(self, format, *args):
        # An album's secret is the access to it.
        log.debug("%s %s", self.address_string(), _ALBUM_IN_LOG.sub("/a/…", format % args))

    def end_headers(self):
        for name, value in self.server.extra_headers:
            self.send_header(name, value)
        super().end_headers()

    def do_GET(self):
        # Left unread, a body would run as the connection's next requests, which no proxy vouched for.
        if "Content-Length" in self.headers or "Transfer-Encoding" in self.headers:
            self.close_connection = True
        if self._begin():
            self._dispatch(_GET_ROUTES)

    def do_POST(self):
        self.close_connection = True
        if not self._begin():
            return
        body = b""
        # An album visitor may post nothing, and a body promised but never sent would hold this thread.
        if self.scope.role is not Role.VISITOR:
            # Closing a socket with unread request bytes makes Windows send a reset, which can
            # destroy the response before the client reads it.
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            body = self.rfile.read(min(max(length, 0), BODY_MAX))
        self._dispatch(_POST_ROUTES, body)

    def _begin(self) -> bool:
        scope = self.server.scope(self)
        if isinstance(scope, Reply):
            self._send(scope.status, scope.body, scope.content_type, headers=scope.headers)
            return False
        self.scope = scope
        return True

    def _dispatch(self, routes: tuple[Route, ...], *body: bytes):
        for route in routes:
            tail = route.match(self.scope.path)
            if tail is not None and (route.server_attr is None or getattr(self.server, route.server_attr) is not None):
                break
        else:
            self._send(404, b"not found", "text/plain")
            return
        if self.scope.role not in route.roles:
            # An album visitor is not told what else this program serves.
            self._send(404, b"not found", "text/plain")
        elif body and not self._sent_by_this_viewer():
            self._send(403, b"only the viewer on this computer can do this", "text/plain")
        else:
            route.send(self, tail, *body)

    def _send_index(self, tail: str):
        shown = page.ADMIN if self.scope.role is Role.ADMIN else page.VIEWER
        status, body, headers = shown.reply(self.headers.get("Accept-Encoding"), self.headers.get("If-None-Match"))
        self._send(status, body, "text/html; charset=utf-8", "no-cache", headers)

    def _send_qr_script(self, tail: str):
        with QR_SCRIPT.open("rb") as f:
            self._send_file(f, "text/javascript; charset=utf-8", "no-cache")

    def _sent_by_this_viewer(self) -> bool:
        """Any web page open in the PC's browser also connects from loopback, so Origin and a JSON body tell this viewer apart."""
        return (
            self.scope.role is Role.ADMIN
            and same_machine_origin(self.headers.get("Origin"), self.server.port)
            and self.headers.get_content_type() == "application/json"
        )

    def _send_json(self, status: int, data: dict):
        self._send(status, json.dumps(data).encode(), "application/json")

    def _send(self, status: int, body: bytes, content_type: str, cache: str = "no-store", headers: tuple[tuple[str, str], ...] = ()):
        self.send_response(status)
        for name, value in headers:
            self.send_header(name, value)
        # A 304 has no body, and its Content-Length would have to be the full page's.
        if status != 304:
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, f: BinaryIO, content_type: str, cache: str):
        """Takes the file already open, so one found missing is answered before a 200 starts."""
        left = os.fstat(f.fileno()).st_size
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(left))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        # An editor may rewrite the file meanwhile, and the next reply starts where the declared length ends.
        while left and (chunk := f.read(min(left, FILE_CHUNK))):
            self.wfile.write(chunk)
            left -= len(chunk)
        if left:
            self.close_connection = True


_GET_ROUTES = (
    Route("/", EVERYONE, _Handler._send_index),
    Route("/qrcode.js", ADMIN, _Handler._send_qr_script),
    Route("/api/folder", EVERYONE, _Handler._send_folder),
    Route("/api/admin/settings", ADMIN, _Handler._send_settings, server_attr="station"),
    Route("/api/admin/status", ADMIN, _Handler._send_camera, server_attr="station"),
    Route("/api/admin/share", ADMIN, _Handler._send_share, server_attr="share"),
    Route("/api/admin/cache", ADMIN, _Handler._send_cache),
    Route("/api/photos", EVERYONE, _Handler._send_page),
    Route("/api/photos/", EVERYONE, _Handler._send_details),
    Route("/events", EVERYONE, _Handler._stream_events),
    Route("/photos/", EVERYONE, lambda handler, name: handler._send_photo(name, None)),
    Route("/thumbs/", EVERYONE, lambda handler, name: handler._send_photo(name, THUMB)),
    Route("/previews/", EVERYONE, lambda handler, name: handler._send_photo(name, PREVIEW)),
)
_POST_ROUTES = (
    Route("/api/folder/choose", ADMIN, _Handler._choose_folder),
    Route("/api/folder/open", ADMIN, _Handler._open_folder),
    Route("/api/folder/retry", ADMIN, _Handler._retry_folder),
    Route("/api/admin/settings", ADMIN, _Handler._apply_settings, server_attr="station"),
    Route("/api/admin/share/", ADMIN, _Handler._act_on_share, server_attr="share"),
    Route("/api/admin/cache/clear", ADMIN, _Handler._clear_cache),
    Route("/api/admin/cache/open", ADMIN, _Handler._open_cache),
)
