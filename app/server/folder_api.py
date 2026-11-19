from __future__ import annotations

import hashlib
import logging
from contextlib import contextmanager
from pathlib import Path

from ..library.files import folder_name
from ..system import folder_dialog, trash
from .access import Role, Scope

log = logging.getLogger(__name__)


def likes_id(scope: Scope, directory: Path) -> str:
    """What a viewer files its likes under: the album's id, which outlives a rename and a new link, or a hash of the admin's folder."""
    return hashlib.sha256(str(directory).encode()).hexdigest()[:16] if scope.album is None else scope.album.id


class FolderApi:
    """Mixed into _Handler, which supplies self.server, self.scope and the _send helpers."""

    def _send_folder(self, tail: str):
        self._send_json(200, self._folder_info())

    def _send_trash(self, tail: str):
        self._send_json(200, {"trash": trash.available(self.scope.library.directory)})

    def _choose_folder(self, tail: str, body: bytes):
        if not self._can_change_folder():
            self._send(403, b"this server cannot change the folder", "text/plain")
            return
        with self._folder_dialog() as open_:
            if not open_:
                return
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
            try:
                self.server.on_folder_changed(chosen)
                saved = True
            except OSError as err:
                # The switch already happened, so the page must still hear about it, and learn the next launch reopens the old folder.
                log.warning("cannot remember %s for the next launch: %s", chosen, err)
                saved = False
            self._send_json(200, {"changed": True, "saved": saved, **self._folder_info()})

    @contextmanager
    def _folder_dialog(self):
        if not self.server.dialog_lock.acquire(blocking=False):
            self._send(409, b"a folder dialog is already open", "text/plain")
            yield False
            return
        try:
            yield True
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
            "id": likes_id(scope, directory),
        }
