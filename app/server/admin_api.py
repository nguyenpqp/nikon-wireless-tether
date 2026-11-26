from __future__ import annotations

import json
import logging

from ..camera.settings import INVALID, Busy, InvalidSettings
from ..library.cache import Usage
from ..library.model import Rendition
from ..system import folder_dialog

log = logging.getLogger(__name__)


class AdminApi:
    """Mixed into _Handler, which supplies self.server, self.scope and the _send helpers, and FolderApi's _folder_dialog and _reveal."""

    def _send_settings(self, tail: str):
        self._send_json(200, self.server.station.admin_settings())

    def _send_camera(self, tail: str):
        self._send_json(200, {"camera": self.server.station.camera_status()})

    def _send_cache(self, tail: str):
        self._send_json(200, _by_kind(self.scope.library.cache.usage()))

    def _clear_cache(self, tail: str, body: bytes):
        self._send_json(200, _by_kind(self.scope.library.cache.clear()))

    def _open_cache(self, tail: str, body: bytes):
        self._reveal(self.scope.library.cache.root, make=True)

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
            retired, saved = station.apply(raw)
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
            self._send_json(200, {**station.admin_settings(), "saved": saved})
        finally:
            if retired is not None:
                # The page goes to the new port, and nothing else holds this server any more, so it must stop even if the reply failed.
                retired.stop()

    def _move_album(self, port: object):
        try:
            remote = self.server.station.move_album(port)
        except InvalidSettings as err:
            self._send_json(400, {"errors": err.errors})
            return
        except Busy:
            self._send(409, b"other settings are still being applied", "text/plain")
            return
        except OSError:
            log.exception("cannot save the album port")
            self._send_json(500, {"error": "unsaved"})
            return
        self._send_json(200, self.server.share.state(remote))

    def _act_on_share(self, action: str, body: bytes):
        try:
            raw = json.loads(body)
        except ValueError:
            raw = None
        if not isinstance(raw, dict):
            self._send(400, b"body must be a JSON object", "text/plain")
            return
        if action == "port" and self.server.station is not None:
            self._move_album(raw.get("port"))
            return
        if action in ("albums/add", "albums/relocate"):
            with self._folder_dialog() as open_:
                if not open_:
                    return
                chosen = folder_dialog.choose_folder(self.scope.library.directory)
            if chosen is None:
                self._send_json(200, self.server.share.state())
                return
            raw = {**raw, "folder": str(chosen)}
        self._send_json(*self.server.share.act(action, raw))


def _by_kind(found: dict[Rendition, Usage]) -> dict[str, dict[str, int]]:
    return {kind.dir: used._asdict() for kind, used in found.items()}
