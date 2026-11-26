from __future__ import annotations

import json
import queue
from dataclasses import asdict, dataclass

from ..library.model import Added, FellBehind, FolderChanged, Inserted
from .access import Role


class CameraChanged:
    """Queued to every event stream when the station's camera status may have changed."""


class ShareChanged:
    """Queued to every event stream when the admin page's sharing card may be out of date."""


@dataclass(frozen=True)
class EndStream:
    album: str


@dataclass(frozen=True)
class AlbumRenamed:
    album: str


HEARTBEAT_SECONDS = 15


class EventStream:
    """Mixed into _Handler, which supplies self.server, self.scope and the _send helpers."""

    def _stream_events(self, tail: str):
        scope, station = self.scope, self.server.station
        library, album, admin = scope.library, scope.album, scope.role is Role.ADMIN
        q = library.subscribe()
        if not self.server.open_stream(scope, q):
            library.unsubscribe(q)
            self._send(429, b"too many open event streams", "text/plain")
            return
        self.close_connection = True
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            self.wfile.write(b"retry: 2000\n\n")
            # A stream that subscribed after its album changed library or link came too late to hear FolderChanged or EndStream.
            if album is not None and not self.server.albums.serves(album, library):
                return
            camera = None
            # An album visitor is not on the camera's network, and the album may not be the camera's folder.
            if station is not None and admin:
                camera = station.camera_status()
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
                if isinstance(item, AlbumRenamed):
                    if album is not None and item.album == album.id:
                        self._write_event("album-renamed", {})
                    continue
                if isinstance(item, ShareChanged):
                    if admin:
                        self._write_event("share", {})
                    continue
                if isinstance(item, CameraChanged):
                    # Most changes leave a stream's status as it was.
                    if camera is None or (status := station.camera_status()) == camera:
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
                elif isinstance(item, Inserted):
                    event, data = "photo-inserted", {**item.photo.to_dict(), "epoch": item.epoch, "next_epoch": item.next_epoch, "total": item.total}
                else:
                    event, data = "photos-deleted", asdict(item)
                self._write_event(event, data)
        except OSError:
            pass
        finally:
            library.unsubscribe(q)
            self.server.close_stream(q)

    def _write_event(self, event: str, data: dict):
        self.wfile.write(f"event: {event}\ndata: {json.dumps(data)}\n\n".encode())
