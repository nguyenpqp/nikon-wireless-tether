from __future__ import annotations

import json
import logging
import os
import socket
from contextlib import ExitStack
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from ..library.files import same_dir
from ..library.model import RENDITIONS, Abandoned, Refused, Rendition, Unreadable
from .folder_api import likes_id

log = logging.getLogger(__name__)

PAGE_DEFAULT, PAGE_MAX = 200, 1000
# The viewer asks for its liked photos in pieces this size, which keeps each URL a few KB long for any proxy on the way.
NAMES_MAX = 100
# The page adds ?v=<received_at>, so a photo replaced under the same name gets a new URL and caching is safe.
# Long shoots on phones: a browser may keep a photo for a few hours of stepping back and forth, not for good.
# private also keeps a proxy from serving an album's photo after its link changed.
IMAGE_CACHE = "private, max-age=21600"
MOVING = b"the album is moving to its own library, try again"


class PhotoApi:
    """Mixed into _Handler, which supplies self.server, self.scope and the _send helpers."""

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

    def _album_moved(self) -> bool:
        album = self.scope.album
        return album is not None and not same_dir(self.scope.library.directory, album.folder)

    def _within_album(self, *paths: Path) -> bool:
        if self.scope.album is None:
            return True
        # The album's own folder, not the library's: the camera's library may have just moved to another folder.
        root = self.scope.album.folder
        renditions = {kind.dir for kind in RENDITIONS}

        def inside(path: Path) -> bool:
            # Resolved first, so a file or a .thumbs that links out of the album names where it really is.
            folder = os.path.dirname(os.path.realpath(path))
            if same_dir(folder, root):
                return True
            return os.path.basename(folder) in renditions and same_dir(os.path.dirname(folder), root)

        return all(inside(path) for path in paths)

    def _send_page(self, tail: str):
        query = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
        if "name" in query:
            self._send_named(query["name"])
            return
        try:
            before = int(query["before"][0]) if "before" in query else None
            limit = min(max(int(query.get("limit", [PAGE_DEFAULT])[0]), 1), PAGE_MAX)
        except ValueError:
            self._send(400, b"before and limit must be integers", "text/plain")
            return
        epoch, total, photos = self.scope.library.page(before, limit)
        if self._album_moved():
            self._send(503, MOVING, "text/plain")
            return
        self._send_json(200, {"epoch": epoch, "total": total, "photos": [p.to_dict() for p in photos]})

    def _send_named(self, names: list[str]):
        if len(names) > NAMES_MAX:
            self._send(400, f"at most {NAMES_MAX} names".encode(), "text/plain")
            return
        epoch, total, photos, directory = self.scope.library.find(names)
        if self._album_moved():
            self._send(503, MOVING, "text/plain")
            return
        # The id is read with the listing, so a viewer never drops one folder's likes as missing from another folder.
        self._send_json(200, {"epoch": epoch, "total": total, "id": likes_id(self.scope, directory), "photos": [p.to_dict() for p in photos]})

    def _send_details(self, name: str):
        library = self.scope.library
        try:
            if not self._within_album(library.path(name)):
                raise KeyError(name)
            photo, details = library.details(name)
            if self._album_moved():
                raise KeyError(name)
        except KeyError:
            self._send(404, b"not found", "text/plain")
            return
        self._send_json(200, {**photo.to_dict(), **details.to_dict()})

    def _send_photo(self, name: str, kind: Rendition | None):
        library = self.scope.library
        with ExitStack() as serving:
            try:
                path = library.path(name)
                target = path if kind is None else path.parent / kind.dir / name
                # Checked before rendering too, or a rendition would copy what a symlink points at into the album's folder,
                # or write through a symlinked rendition folder over a file outside it.
                if not self._within_album(path, target):
                    raise KeyError(name)
                if kind is None:
                    file = serving.enter_context(library.open(path))
                else:
                    path = serving.enter_context(library.rendition(name, kind, self._client_gone))
                    if not self._within_album(path):
                        raise KeyError(name)
                    file = serving.enter_context(path.open("rb"))
            except Abandoned:
                self.close_connection = True
                return
            except KeyError:
                self._send(404, b"not found", "text/plain")
                return
            except Unreadable:
                self._send(500, b"cannot read photo", "text/plain")
                return
            except OSError as err:
                log.warning("cannot serve %s: %s", name, err)
                self._send(500, b"cannot read photo", "text/plain")
                return
            self._send_file(file, "image/jpeg", IMAGE_CACHE)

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
