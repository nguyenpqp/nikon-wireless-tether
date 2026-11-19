from __future__ import annotations

import logging
from contextlib import contextmanager

from ..library.files import folder_name
from ..system import folder_dialog, trash
from .access import Role

log = logging.getLogger(__name__)


class FolderApi:
    """The folder routes of _Handler: which folder, its Trash, choosing another and opening it."""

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
            self.server.on_folder_changed(chosen)
            self._send_json(200, {"changed": True, **self._folder_info()})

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
        }
