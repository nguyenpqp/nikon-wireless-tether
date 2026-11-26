from __future__ import annotations

import contextlib
import ftplib
import socket
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.camera import ftp as ftp_module  # noqa: E402
from app.camera.ftp import FtpService  # noqa: E402
from app.library.photo_library import PhotoLibrary  # noqa: E402
from tests.support import PASSWORD, USER, setUpModule, temp_cache, wait_until  # noqa: E402


class FtpLoginLimitTests(unittest.TestCase):
    """The FTP password may be four digits, so guessing it from the Wi-Fi must take far longer than a shoot lasts."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.library = PhotoLibrary(Path(tmp.name), temp_cache(self))
        self.library.scan()
        self.serve(auth_failed_timeout=0)

    def serve(self, auth_failed_timeout: float) -> None:
        self.ftp = FtpService(self.library, USER, PASSWORD, host="127.0.0.1", port=0, auth_failed_timeout=auth_failed_timeout)
        self.ftp.start()
        self.addCleanup(self.ftp.stop)

    def connect(self) -> ftplib.FTP:
        session = ftplib.FTP()
        session.connect("127.0.0.1", self.ftp.port, timeout=10)
        self.addCleanup(session.close)
        return session

    def login(self, password: str) -> str:
        """The reply code to logging in, or 'closed' when the server hangs up instead of answering."""
        session = ftplib.FTP()
        try:
            session.connect("127.0.0.1", self.ftp.port, timeout=10)
            session.login(USER, password)
        except ftplib.Error as err:
            return str(err)[:3]
        except (EOFError, OSError):
            return "closed"
        finally:
            session.close()
        return "230"

    def guess_wrong(self, times: int) -> list[str]:
        return [self.login("wrong") for _ in range(times)]

    def test_after_too_many_wrong_passwords_even_the_right_one_is_refused(self):
        """Letting the right password in during a lock would tell a guesser when they found it."""
        self.assertEqual(self.guess_wrong(ftp_module.FAILED_LOGINS), ["530"] * ftp_module.FAILED_LOGINS)
        self.assertEqual(self.login(PASSWORD), "421")

    def test_sessions_open_before_the_lock_cannot_go_on_guessing(self):
        """pyftpdlib gives each session three tries, so a guesser keeps several sessions open side by side."""
        early = self.connect()
        early.sendcmd(f"USER {USER}")
        self.guess_wrong(ftp_module.FAILED_LOGINS)
        with self.assertRaises(ftplib.error_temp) as ctx:
            early.sendcmd(f"PASS {PASSWORD}")
        self.assertTrue(str(ctx.exception).startswith("421"))

    def test_the_lock_ends_on_time_however_often_the_camera_retries(self):
        """A camera left with a typo keeps retrying; once the user fixes it, the camera must get back in."""
        self.enterContext(mock.patch("app.camera.ftp.LOCKOUT_SECONDS", 0.6))
        self.guess_wrong(ftp_module.FAILED_LOGINS)
        locked_at = time.monotonic()
        while time.monotonic() - locked_at < 0.4:
            self.assertEqual(self.login("wrong"), "421")
        self.assertTrue(wait_until(lambda: self.login(PASSWORD) == "230", timeout=2))

    def test_a_good_login_forgets_earlier_typos(self):
        """Typos spread over a long day of shooting must not add up to a lock."""
        for _ in range(2):
            self.guess_wrong(ftp_module.FAILED_LOGINS - 1)
            self.assertEqual(self.login(PASSWORD), "230")

    def test_each_address_has_its_own_count(self):
        """The camera must still get in while something else on the Wi-Fi is locked out."""
        with mock.patch("app.camera.ftp.FAILED_LOGINS", 1):
            lockout = ftp_module._Lockout()
            lockout.failed("192.168.1.50")
            self.assertTrue(lockout.locked("192.168.1.50"))
            self.assertFalse(lockout.locked("192.168.1.20"))

    def test_a_lock_is_logged_once(self):
        with self.assertLogs("app.camera.ftp", "WARNING") as logs:
            self.guess_wrong(ftp_module.FAILED_LOGINS)
            for _ in range(3):
                self.login(PASSWORD)
        self.assertEqual(len(logs.records), 1, logs.output)
        self.assertIn("127.0.0.1", logs.output[0])

    def test_a_session_that_never_logs_in_gives_its_place_back(self):
        """Sessions that never log in would otherwise each hold one of the camera's connections for five minutes."""
        self.enterContext(mock.patch("app.camera.ftp.LOGIN_SECONDS", 0.3))
        silent = self.connect()
        camera = self.connect()
        camera.login(USER, PASSWORD)
        time.sleep(0.6)
        with self.assertRaises(ftplib.error_temp) as ctx:
            silent.voidcmd("NOOP")
        self.assertTrue(str(ctx.exception).startswith("421"))
        self.assertTrue(camera.voidcmd("NOOP").startswith("200"), "a logged-in camera is left alone")

    def test_a_session_cut_off_while_its_wrong_password_waits_stays_gone(self):
        """pyftpdlib parks a session while it delays a wrong password's reply, then puts it back unasked.
        Put back after being cut off, it would take the descriptor of the camera that connected meanwhile."""
        self.ftp.stop()
        self.serve(auth_failed_timeout=0.5)
        with mock.patch("app.camera.ftp.LOGIN_SECONDS", 0.2):
            late = self.connect()
        late.sendcmd(f"USER {USER}")
        # Made now, so the descriptor freed by the cut goes to the camera's accepted connection, not to this socket.
        camera_sock = socket.socket()
        late.putcmd("PASS wrong")
        time.sleep(0.3)
        camera_sock.connect(("127.0.0.1", self.ftp.port))
        camera = ftplib.FTP()
        self.addCleanup(camera.close)
        camera.sock, camera.af = camera_sock, camera_sock.family
        camera.file = camera_sock.makefile("r", encoding=camera.encoding)
        camera_sock.settimeout(5)
        camera.getresp()
        time.sleep(0.4)
        camera.login(USER, PASSWORD)
        self.assertTrue(camera.voidcmd("NOOP").startswith("200"))

    def test_sessions_that_never_read_their_replies_still_give_their_places_back(self):
        """Waiting for queued replies to go out would let a client that never reads them keep its place for good."""
        self.enterContext(mock.patch("app.camera.ftp.LOGIN_SECONDS", 0.3))
        with mock.patch.multiple("app.camera.ftp", FTP_CONNECTIONS=3, FTP_CONNECTIONS_PER_IP=0):
            self.ftp.stop()
            self.serve(auth_failed_timeout=0)
        for _ in range(2):
            sock = socket.socket()
            self.addCleanup(sock.close)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1024)
            sock.connect(("127.0.0.1", self.ftp.port))
            sock.setblocking(False)
            with contextlib.suppress(BlockingIOError):
                for _ in range(3000):
                    sock.send(b"HELP\r\n")
        time.sleep(0.8)
        self.assertEqual(self.login(PASSWORD), "230")


if __name__ == "__main__":
    unittest.main()
