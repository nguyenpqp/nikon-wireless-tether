from __future__ import annotations

import json
import logging

from ..camera.settings import INVALID, Busy, InvalidSettings
from ..system import folder_dialog

log = logging.getLogger(__name__)


class AdminApi:
    """Mixed into _Handler, which supplies self.server, self.scope and the _send helpers, and FolderApi's _folder_dialog."""

    def _send_settings(self, tail: str):
        self._send_json(200, self.server.station.admin_settings())

    def _send_camera(self, tail: str):
        self._send_json(200, {"camera": self.server.station.camera_status(detail=True)})

    def _send_share(self, tail: str):
        self._send_share_with_viewer_port(200, self.server.share.state())

    def _send_share_with_viewer_port(self, status: int, data: dict):
        self._send_json(status, {**data, "viewer_port": self.server.port} if status == 200 else data)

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
            with self._folder_dialog() as open_:
                if not open_:
                    return
                chosen = folder_dialog.choose_folder(self.scope.library.directory)
            if chosen is None:
                self._send_share_with_viewer_port(200, self.server.share.state())
                return
            raw = {"folder": str(chosen)}
        self._send_share_with_viewer_port(*self.server.share.act(action, raw))
