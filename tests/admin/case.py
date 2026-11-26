from __future__ import annotations

import ftplib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.camera.settings import parse_settings  # noqa: E402
from app.camera.station import Station  # noqa: E402
from app.library.photo_library import PhotoLibrary  # noqa: E402
from app.system.config import ConfigFile  # noqa: E402
from tests.support import PASSWORD, USER, AppCase, free_ports, ftp_login, post_from_viewer, temp_cache  # noqa: E402


class AdminCase(unittest.TestCase):
    """The admin page on the PC changes the FTP and web settings of the running servers."""

    ftp_enabled = True
    host = "127.0.0.1"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.config_path = self.root / "config.json"
        self.config_path.write_text(json.dumps({"password": PASSWORD, "last_dir": "/kept"}))
        (self.root / "photos").mkdir()
        self.library = PhotoLibrary(self.root / "photos", temp_cache(self))
        self.library.scan()
        ftp_port, http_port, low = free_ports(3)
        self.raw = {"http_port": http_port, "preview_cache_mb": 256, "thumb_cache_mb": 128, "ftp": None}
        if self.ftp_enabled:
            self.raw["ftp"] = {"user": USER, "password": PASSWORD, "port": ftp_port, "passive_ports": [low, low]}
        self.applied = mock.Mock()
        self.station = Station(
            self.library,
            parse_settings(self.raw, self.ftp_enabled),
            ConfigFile(self.config_path),
            lambda: ["192.168.1.20"],
            host=self.host,
            on_folder_changed=mock.Mock(return_value=True),
            on_applied=self.applied,
            auth_failed_timeout=0.05,
        )
        self.station.start()
        self.addCleanup(lambda: self.station.stop())

    @property
    def http_port(self) -> int:
        return self.station.viewer.port

    def save(self, change: dict, ftp_change: dict | None = None, origin: str | None = "",
             content_type: str | None = "application/json") -> tuple[int, dict | bytes]:
        raw = {**self.raw, **change}
        if ftp_change is not None:
            raw["ftp"] = {**raw["ftp"], **ftp_change}
        port = self.http_port
        return post_from_viewer(port, "/api/admin/settings", origin, content_type, json.dumps(raw).encode())

    def login(self, port: int, user: str = USER, password: str = PASSWORD) -> ftplib.FTP:
        ftp = ftp_login(port, user, password)
        self.addCleanup(AppCase._quit, ftp)
        return ftp

    def saved(self) -> dict:
        return json.loads(self.config_path.read_text())
