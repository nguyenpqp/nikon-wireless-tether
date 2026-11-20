from __future__ import annotations

import errno
import ftplib
import io
import json
import os
import shutil
import socket
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.camera.ftp import FtpService  # noqa: E402
from app.camera.settings import parse_settings  # noqa: E402
from app.library.model import PREVIEW, THUMB  # noqa: E402
from app.server.servers import ViewerServer  # noqa: E402
from app.system.config import ConfigFile  # noqa: E402
from tests.admin.case import AdminCase  # noqa: E402
from tests.support import PASSWORD, USER, SSEClient, free_port, free_ports, get_json, make_jpeg, next_camera, refused, setUpModule, wait_until  # noqa: E402


class AdminFtpSettingsTests(AdminCase):
    def test_camera_logs_in_with_the_new_settings_and_the_old_ones_fail(self):
        """The admin types new values on the page, the camera is re-entered with them, and nothing is restarted by hand."""
        old_port = self.raw["ftp"]["port"]
        new_port = free_port()
        status, body = self.save({}, {"user": "z5ii", "password": "n3w_Pass!", "port": new_port})

        self.assertEqual(status, 200)
        self.assertEqual(body["settings"]["ftp"], {"user": "z5ii", "password": "n3w_Pass!", "port": new_port,
                                                   "passive_ports": self.raw["ftp"]["passive_ports"]})
        camera = self.login(new_port, "z5ii", "n3w_Pass!")
        camera.storbinary("STOR DSC_0001.JPG", io.BytesIO(make_jpeg(seed=1)))
        self.assertTrue(wait_until(lambda: self.library.has("DSC_0001.JPG")))
        self.assertTrue(refused(old_port), "the old FTP port must be released")
        for user, password in ((USER, PASSWORD), ("z5ii", PASSWORD), (USER, "n3w_Pass!")):
            with self.subTest(user=user, password=password):
                with self.assertRaises(ftplib.error_perm) as ctx:
                    self.login(new_port, user, password)
                self.assertTrue(str(ctx.exception).startswith("530"))

    def test_new_password_on_the_same_port_logs_the_camera_out(self):
        """A session kept open from before would hide a wrong password in the camera until its next reconnect."""
        port = self.raw["ftp"]["port"]
        session = self.login(port)

        self.assertEqual(self.save({}, {"password": "other-pw"})[0], 200)

        with self.assertRaises((EOFError, OSError, ftplib.Error)):
            session.voidcmd("NOOP")
        with self.assertRaises(ftplib.error_perm):
            self.login(port)
        self.login(port, USER, "other-pw").voidcmd("NOOP")

    def test_saving_unchanged_values_keeps_the_camera_connected(self):
        """Pressing Save by habit in the middle of a shoot must not cut an upload or log the camera out."""
        session = self.login(self.raw["ftp"]["port"])
        self.assertEqual(self.save({})[0], 200)
        session.voidcmd("NOOP")
        self.applied.assert_not_called()

    def test_cache_caps_are_checked_applied_and_saved_without_logging_the_camera_out(self):
        """The admin may shrink the thumbnails' or previews' disk use mid-shoot, which must not cut the camera's upload."""
        session = self.login(self.raw["ftp"]["port"])
        for kind, key, low, high in ((PREVIEW, "preview_cache_mb", 100, 1024), (THUMB, "thumb_cache_mb", 32, 512)):
            with self.subTest(key):
                with mock.patch.object(self.library.cache, "set_caps", wraps=self.library.cache.set_caps) as applied:
                    status, body = self.save({key: low})
                self.assertEqual((status, body["settings"][key]), (200, low))
                applied.assert_called_once_with({kind: low << 20})
                self.assertEqual(self.saved()[key], low)
                self.assertEqual(self.save({key: high})[0], 200)
                for value in (low - 1, high + 1, 0, -1, True, str(high), float(high), None):
                    with self.subTest(value):
                        self.assertEqual(self.save({key: value}), (400, {"errors": {key: "invalid"}}))
                self.assertEqual(self.saved()[key], high)
                self.raw[key] = high
        session.voidcmd("NOOP")

    def test_a_smaller_thumb_cap_trims_the_thumbs_at_once(self):
        """A full disk is why the admin lowers the cap, so the space must come back without waiting for the next photo."""
        thumbs = self.library.cache.target(THUMB, self.library.directory / "T0.JPG").parent
        thumbs.mkdir(parents=True)
        for i in range(4):
            # Sparse, so 20 MB each takes no time to write; the oldest atime goes first.
            with open(thumbs / f"T{i}.JPG", "wb") as f:
                f.truncate(20 << 20)
            os.utime(thumbs / f"T{i}.JPG", (1000 + i, 1000 + i))
        on_disk = lambda: sum(p.stat().st_size for p in thumbs.iterdir())
        self.assertEqual(self.save({"thumb_cache_mb": 32})[0], 200)
        self.assertTrue(wait_until(lambda: on_disk() <= 32 << 20), on_disk())
        self.assertEqual(sorted(p.name for p in thumbs.iterdir()), ["T3.JPG"], "the most recently served one stays")

    def test_passive_range_is_the_one_saved(self):
        """The firewall is opened for exactly this range, so a data port outside it would block every upload."""
        low = next(p for p in free_ports(20) if p + 2 <= 65535 and all(refused(q) for q in (p + 1, p + 2)))
        self.assertEqual(self.save({}, {"passive_ports": [low, low + 2]})[0], 200)

        camera = self.login(self.raw["ftp"]["port"])
        for _ in range(3):
            _, data_port = camera.makepasv()
            self.assertIn(data_port, range(low, low + 3))
        camera.storbinary("STOR DSC_0002.JPG", io.BytesIO(make_jpeg(seed=2)))
        self.assertTrue(wait_until(lambda: self.library.has("DSC_0002.JPG")))

    def test_invalid_values_are_refused_field_by_field_and_nothing_changes(self):
        """The page puts each error under its own field, and the camera keeps working on the old values meanwhile."""
        before = self.saved()
        status, body = self.save(
            {"http_port": "8080"},
            {"user": "has space", "password": "abc", "port": 70000, "passive_ports": [61000, 60000]},
        )

        self.assertEqual(status, 400)
        self.assertEqual(body, {"errors": {
            "http_port": "invalid", "ftp.user": "invalid", "ftp.password": "invalid",
            "ftp.port": "invalid", "ftp.passive_ports": "invalid",
        }})
        self.login(self.raw["ftp"]["port"]).voidcmd("NOOP")
        self.assertEqual(self.saved(), before)
        self.assertEqual(get_json(self.http_port, "/api/admin/settings")[1]["settings"], self.raw)
        self.applied.assert_not_called()

    def test_rules_shown_on_the_page_accept_what_cameras_need(self):
        """Eight digits are what a first run generates; the edges of each rule must hold."""
        accepted = [
            ({}, {"password": "12345678"}),
            ({}, {"password": "!#$%&'()*+,-./:;<=>?@[]^_`{|}~" + "ab"}),
            ({}, {"user": "a"}),
            ({}, {"user": "A" * 32, "password": "p" * 32}),
            ({}, {"passive_ports": [1024, 1024]}),
        ]
        for change, ftp_change in accepted:
            with self.subTest(ftp_change):
                self.assertEqual(self.save(change, ftp_change)[0], 200)
        refused_values = [
            {"user": ""}, {"user": "A" * 33}, {"user": "tên"}, {"password": "abc"}, {"password": "p" * 33},
            {"password": "has space"}, {"password": "mật-khẩu"}, {"port": 0}, {"port": True}, {"port": 21.0},
            {"passive_ports": [1023, 2000]}, {"passive_ports": [60000]}, {"passive_ports": "60000-60100"},
        ]
        for ftp_change in refused_values:
            with self.subTest(ftp_change):
                status, body = self.save({}, ftp_change)
                self.assertEqual(status, 400)
                self.assertEqual(list(body["errors"]), ["ftp." + next(iter(ftp_change))])

    def test_anonymous_user_is_refused_because_it_would_let_anyone_upload(self):
        """pyftpdlib skips the password check for "anonymous", so anyone on the Wi-Fi could write into the shoot."""
        for user in ("anonymous", "Anonymous"):
            with self.subTest(user):
                self.assertEqual(self.save({}, {"user": user}), (400, {"errors": {"ftp.user": "reserved"}}))
        with self.assertRaises(ftplib.error_perm):
            self.login(self.raw["ftp"]["port"], "anonymous", "any-password")
        self.login(self.raw["ftp"]["port"]).voidcmd("NOOP")
        self.assertNotIn("user", self.saved())

    def test_ports_that_clash_with_each_other_are_refused(self):
        """FTP, its data ports and the viewer cannot share a port, and only one of them would get it."""
        http_port = self.http_port
        low = self.raw["ftp"]["passive_ports"][0]
        cases = [
            ({}, {"port": http_port}, {"ftp.port": "conflict", "http_port": "conflict"}),
            ({}, {"passive_ports": [low, low + 10], "port": low + 5}, {"ftp.passive_ports": "conflict"}),
            # Cài đặt khác holds the web port and Cài máy ảnh the data ports, so each dialog must see its own field marked.
            ({"http_port": low}, {}, {"ftp.passive_ports": "conflict", "http_port": "conflict"}),
        ]
        for change, ftp_change, errors in cases:
            with self.subTest(change=change, ftp_change=ftp_change):
                self.assertEqual(self.save(change, ftp_change), (400, {"errors": errors}))

    def test_taken_ftp_port_keeps_the_old_server_and_says_so(self):
        """Another program on the chosen port must not leave the camera with no server at all."""
        with socket.socket() as blocker:
            blocker.bind(("127.0.0.1", 0))
            blocker.listen()
            taken = blocker.getsockname()[1]

            status, body = self.save({}, {"port": taken, "password": "other-pw"})

        self.assertEqual((status, body), (400, {"errors": {"ftp.port": "in_use"}}))
        self.login(self.raw["ftp"]["port"]).voidcmd("NOOP")
        self.assertEqual(self.saved()["password"], PASSWORD)

    def test_vanished_photo_folder_keeps_the_running_servers_and_says_so(self):
        """pyftpdlib needs the folder to start, so a restart would leave the camera with no server and the page blaming the input."""
        ftp_port = self.raw["ftp"]["port"]
        shutil.rmtree(self.root / "photos")
        new_http = free_port()
        for change in ({}, {"http_port": new_http}):
            with self.subTest(change):
                self.assertEqual(self.save(change, {"password": "other-pw"}), (400, {"errors": {"": "folder_missing"}}))
                self.login(ftp_port).voidcmd("NOOP")
        self.assertTrue(refused(new_http), "the new web port must not stay bound")

        (self.root / "photos").mkdir()
        self.assertEqual(self.save({"http_port": new_http}, {"password": "other-pw"})[0], 200)
        self.login(ftp_port, USER, "other-pw").voidcmd("NOOP")

    def test_ftp_that_cannot_be_brought_back_is_reported_and_a_resave_restarts_it(self):
        """Saving the same values again is how the admin retries, so it must not be skipped while the camera has no server."""
        ftp_port = self.raw["ftp"]["port"]
        sse = SSEClient(self.http_port)
        self.addCleanup(sse.close)
        self.assertEqual(next_camera(sse)["state"], "none")
        taken = OSError(errno.EADDRINUSE, "Address already in use")
        with mock.patch.object(self.station, "_new_ftp", side_effect=taken):
            status, body = self.save({}, {"password": "other-pw"})
        self.assertEqual((status, body["errors"].get("")), (400, "ftp_down"))
        self.assertTrue(refused(ftp_port))
        self.assertEqual(get_json(self.http_port, "/api/admin/status")[1]["camera"], {"state": "ftp_down", "last_sent": None})
        self.assertEqual(next_camera(sse)["state"], "ftp_down", "every open page shows that the camera cannot send")

        self.assertEqual(self.save({})[0], 200)
        self.assertEqual(next_camera(sse)["state"], "none")
        self.login(ftp_port).voidcmd("NOOP")
        self.assertEqual(get_json(self.http_port, "/api/admin/status")[1]["camera"]["state"], "connected")

    def test_ftp_that_binds_but_cannot_start_brings_the_old_server_back(self):
        ftp_port = self.raw["ftp"]["port"]
        real_start = FtpService.start
        for ftp_change in ({"password": "other-pw"}, {"port": free_port()}):
            with self.subTest(ftp_change):
                calls = []

                def fails_once(service):
                    calls.append(service)
                    if len(calls) == 1:
                        raise RuntimeError("can't start new thread")
                    real_start(service)

                with mock.patch.object(FtpService, "start", fails_once):
                    self.assertEqual(self.save({}, ftp_change)[0], 500)
                self.login(ftp_port).voidcmd("NOOP")
                if "port" in ftp_change:
                    self.assertTrue(refused(ftp_change["port"]), "the port the new server bound must be released")

    def test_ftp_that_cannot_start_at_all_is_reported_down_and_a_resave_restarts_it(self):
        ftp_port = self.raw["ftp"]["port"]
        with mock.patch.object(FtpService, "start", side_effect=RuntimeError("can't start new thread")):
            status, body = self.save({}, {"password": "other-pw"})
        self.assertEqual((status, body["errors"].get("")), (400, "ftp_down"))
        self.assertTrue(refused(ftp_port))
        self.assertEqual(get_json(self.http_port, "/api/admin/status")[1]["camera"], {"state": "ftp_down", "last_sent": None})

        self.assertEqual(self.save({}, {"password": "other-pw"})[0], 200)
        self.login(ftp_port, USER, "other-pw").voidcmd("NOOP")

    def test_viewer_that_binds_but_cannot_start_leaves_ftp_and_the_web_port_as_they_were(self):
        """Otherwise the camera needs a password the page does not show, and the new port stays taken by this program."""
        ftp_port, new_http = self.raw["ftp"]["port"], free_port()
        with mock.patch.object(ViewerServer, "start", side_effect=RuntimeError("can't start new thread")):
            self.assertEqual(self.save({"http_port": new_http}, {"password": "other-pw"})[0], 500)
        self.assertTrue(refused(new_http), "the new web port must be released")
        self.login(ftp_port).voidcmd("NOOP")
        self.assertEqual(get_json(self.http_port, "/api/admin/settings")[1]["settings"], self.raw)

    def test_retry_on_a_taken_port_while_ftp_is_down_brings_the_old_server_back(self):
        """The admin may try another port to recover; that port being taken must not keep the camera without a server."""
        ftp_port = self.raw["ftp"]["port"]
        with mock.patch.object(self.station, "_new_ftp", side_effect=OSError(errno.EADDRINUSE, "Address already in use")):
            self.assertEqual(self.save({}, {"password": "other-pw"})[1]["errors"][""], "ftp_down")
        with socket.socket() as blocker:
            blocker.bind(("127.0.0.1", 0))
            blocker.listen()
            self.assertEqual(self.save({}, {"port": blocker.getsockname()[1]}), (400, {"errors": {"ftp.port": "in_use"}}))
        self.login(ftp_port).voidcmd("NOOP")
        self.assertEqual(get_json(self.http_port, "/api/admin/status")[1]["camera"]["state"], "connected")

    def test_unexpected_failure_while_switching_keeps_the_old_servers(self):
        ftp_port, old_http, new_http = self.raw["ftp"]["port"], self.http_port, free_port()
        self.login(ftp_port)
        real, calls = self.station._new_ftp, []

        def fails_once(ftp):
            calls.append(ftp)
            if len(calls) == 1:
                raise RuntimeError("boom")
            return real(ftp)

        with mock.patch.object(self.station, "_new_ftp", side_effect=fails_once):
            status, _ = self.save({"http_port": new_http}, {"password": "other-pw"})
        self.assertEqual(status, 500)
        self.assertEqual(get_json(old_http, "/api/admin/status")[1]["camera"], {"state": "none", "last_sent": None}, "the restart cut the camera's session")
        self.login(ftp_port).voidcmd("NOOP")
        self.assertTrue(refused(new_http), "the new web port must not stay bound")
        self.assertEqual(get_json(old_http, "/api/admin/settings")[1]["settings"], self.raw)

    def test_saving_keeps_other_keys_and_writes_only_what_changed(self):
        """A --password given for one launch must not be saved by an unrelated edit, and the folder must survive."""
        new_port = free_port()
        self.assertEqual(self.save({}, {"port": new_port})[0], 200)
        self.assertEqual(self.saved(), {"password": PASSWORD, "last_dir": "/kept", "ftp_port": new_port})
        self.applied.assert_called_once_with(parse_settings({**self.raw, "ftp": {**self.raw["ftp"], "port": new_port}}, True))

    def test_hand_edit_made_while_running_survives_a_save(self):
        """The README says the config file may be edited by hand; a later save must not put the old contents back."""
        self.config_path.write_text(json.dumps({**self.saved(), "note": "typed by hand"}))
        self.assertEqual(self.save({}, {"password": "other-pw"})[0], 200)
        self.assertEqual(self.saved(), {"password": "other-pw", "last_dir": "/kept", "note": "typed by hand"})

    def test_settings_that_cannot_be_saved_still_run_and_the_page_says_so_until_a_resave_writes_them(self):
        """Otherwise the next launch quietly goes back to the old password and the camera stops getting in."""
        with mock.patch.object(ConfigFile, "update", side_effect=PermissionError(13, "read-only")):
            status, body = self.save({}, {"password": "other-pw"})
        self.assertEqual((status, body["settings"]["ftp"]["password"], body["saved"]), (200, "other-pw", False))
        self.login(self.raw["ftp"]["port"], USER, "other-pw").voidcmd("NOOP")
        self.assertFalse(get_json(self.http_port, "/api/admin/settings")[1]["saved"], "a reloaded page must still warn")

        status, body = self.save({}, {"password": "other-pw"})
        self.assertEqual((status, body["saved"]), (200, True))
        self.assertEqual(self.saved()["password"], "other-pw")
        self.applied.assert_called_once()  # the retry changed nothing, so the Terminal must not announce new settings

    def test_ports_cannot_move_onto_the_other_servers_port_in_one_save(self):
        """The new port is bound before the old server lets go, so the page must say why instead of blaming another program."""
        ftp_port, http_port = self.raw["ftp"]["port"], self.http_port
        self.assertEqual(self.save({"http_port": ftp_port}, {"port": http_port}),
                         (400, {"errors": {"http_port": "held", "ftp.port": "held"}}))
        self.assertEqual(self.save({"http_port": ftp_port}, {"port": free_port()}), (400, {"errors": {"http_port": "held"}}))
        self.login(ftp_port).voidcmd("NOOP")

    def test_second_save_while_one_is_being_applied_is_refused(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        self.applied.side_effect = lambda settings: (entered.set(), release.wait(10))
        first: list = []
        worker = threading.Thread(target=lambda: first.append(self.save({}, {"password": "first-pw"})[0]))
        worker.start()
        self.assertTrue(entered.wait(5))

        self.assertEqual(self.save({}, {"password": "second-pw"})[0], 409)
        release.set()
        worker.join(5)
        self.assertEqual(first, [200])
        self.assertEqual(self.saved()["password"], "first-pw")


if __name__ == "__main__":
    unittest.main()
