from __future__ import annotations

import contextlib
import ftplib
import http.client
import queue
import socket
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from PIL import ImageOps

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.camera.ftp import FtpService  # noqa: E402
from app.library.model import RENDITIONS  # noqa: E402
from app.server import access, handler, servers  # noqa: E402
from app.server.events import CameraChanged  # noqa: E402
from app.server.servers import ViewerServer  # noqa: E402
from tests.support import PASSWORD, USER, AppCase, ftp_login, get_json, make_jpeg, setUpModule, wait_until  # noqa: E402


class ServingLimitTests(AppCase):
    """Viewers and cameras come and go for hours; what each holds on the server must have a ceiling and be let go."""

    def add(self, name: str, seed: int) -> None:
        path = self.photos_dir / name
        path.write_bytes(make_jpeg(seed=seed, size=(300, 200)))
        self.library.add(path)

    def test_a_viewer_that_stops_reading_events_is_dropped_not_queued_for(self):
        """A phone asleep with its stream open would otherwise collect every later event in the server's memory."""
        with mock.patch("app.library.photo_library.EVENTS_KEPT", 3):
            stalled = self.library.subscribe()
        for i in range(5):
            self.add(f"DSC_{i:04d}.JPG", seed=70 + i)
        events = []
        while not stalled.empty():
            events.append(stalled.get_nowait())
        self.assertEqual([type(e).__name__ for e in events], ["Added"] * 3 + ["FellBehind"])
        self.assertNotIn(stalled, self.library._subscribers)

    def test_camera_news_for_a_viewer_that_stopped_reading_is_bounded_too(self):
        """Every camera session and upload is news on the streams, and the camera's own thread must never wait on a viewer."""
        with mock.patch("app.library.photo_library.EVENTS_KEPT", 3):
            stalled = self.library.subscribe()
        flood = threading.Thread(target=lambda: [self.library.notify(CameraChanged()) for _ in range(10)], daemon=True)
        flood.start()
        flood.join(5)
        waited = flood.is_alive()
        events = []
        while flood.is_alive() or not stalled.empty():
            with contextlib.suppress(queue.Empty):
                events.append(stalled.get(timeout=0.1))
        self.assertFalse(waited, "notify waited for a stream that stopped reading")
        self.assertEqual([type(e).__name__ for e in events], ["CameraChanged"] * 3 + ["FellBehind"])

    def test_ending_a_full_stream_for_a_newer_one_never_holds_up_the_camera(self):
        """A stream at its event limit can also be the oldest over the stream limit; ending it twice must not block an upload."""
        with mock.patch("app.library.photo_library.EVENTS_KEPT", 3), mock.patch("app.server.servers.MAX_STREAMS", 1):
            scope = access.Scope(access.Role.VIEWER, self.library, "/events")
            stalled = self.library.subscribe()
            self.web.open_stream(scope, stalled)
            for i in range(3):
                self.add(f"DSC_{i:04d}.JPG", seed=90 + i)
            self.web.open_stream(scope, self.library.subscribe())
        upload = threading.Thread(target=self.add, args=("DSC_0003.JPG", 93), daemon=True)
        upload.start()
        upload.join(5)
        waited = upload.is_alive()
        events = []
        while upload.is_alive() or not stalled.empty():
            with contextlib.suppress(queue.Empty):
                events.append(stalled.get(timeout=0.1))
        self.assertFalse(waited, "the upload waited for a stream that was already ended")
        self.assertEqual([type(e).__name__ for e in events], ["Added"] * 3 + ["FellBehind"])

    def test_event_stream_of_a_viewer_that_fell_behind_ends_so_the_page_reconnects(self):
        with mock.patch("app.library.photo_library.EVENTS_KEPT", 0):
            stream = socket.create_connection(("127.0.0.1", self.web.port), timeout=5)
            self.addCleanup(stream.close)
            stream.sendall(b"GET /events HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
            opened = b""
            while b"retry: 2000" not in opened:
                opened += stream.recv(4096)
        self.add("DSC_0001.JPG", seed=71)
        rest = b""
        while chunk := stream.recv(4096):
            rest += chunk
        self.assertNotIn(b"photo-added", rest)

    def test_a_new_event_stream_over_the_limit_ends_the_oldest(self):
        """Tabs left open keep their streams for good, and enough of them would take every connection."""
        def open_stream():
            stream = socket.create_connection(("127.0.0.1", self.web.port), timeout=5)
            self.addCleanup(stream.close)
            stream.sendall(b"GET /events HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
            opened = b""
            while b"retry: 2000" not in opened:
                opened += stream.recv(4096)
            return stream

        with mock.patch("app.server.servers.MAX_STREAMS", 2):
            oldest, kept = open_stream(), open_stream()
            newest = open_stream()
        while oldest.recv(4096):
            pass
        self.add("DSC_0001.JPG", seed=72)
        for stream in (kept, newest):
            got = b""
            while b"photo-added" not in got:
                got += stream.recv(4096)

    def _full_viewer(self, limit):
        """A viewer with every one of its <limit> connections kept alive after one answered request."""
        with mock.patch("app.server.servers.MAX_CONNECTIONS", limit):
            viewer = ViewerServer(self.library, "127.0.0.1", 0)
        viewer.start()
        self.addCleanup(viewer.stop)
        kept = []
        for _ in range(limit):
            conn = http.client.HTTPConnection("127.0.0.1", viewer.port, timeout=5)
            self.addCleanup(conn.close)
            conn.request("GET", "/api/folder")
            conn.getresponse().read()
            kept.append(conn)
        return viewer, kept

    def test_a_viewer_over_the_limit_takes_the_place_of_the_longest_idle_connection(self):
        """Each phone keeps up to six connections open between requests, so 43 phones would fill the server and the next get 503."""
        self.enterContext(mock.patch("app.server.servers.RECLAIM_IDLE_SECONDS", 0.1))
        viewer, kept = self._full_viewer(2)
        time.sleep(0.2)
        self.assertEqual(get_json(viewer.port, "/api/folder")[0], 200)
        self.assertEqual(kept[0].sock.recv(1), b"", "the connection idle the longest is closed")
        kept[1].request("GET", "/api/folder")
        self.assertEqual(kept[1].getresponse().status, 200, "the other idle connection is kept")

    def test_a_connection_that_has_begun_its_next_request_is_not_closed_for_a_new_one(self):
        """Closing it would lose that request; the browser sees an error for a photo it asked for."""
        self.enterContext(mock.patch("app.server.servers.RECLAIM_IDLE_SECONDS", 0.1))
        viewer, kept = self._full_viewer(2)
        kept[0].sock.sendall(b"GET /api/fol")
        time.sleep(0.2)
        self.assertEqual(get_json(viewer.port, "/api/folder")[0], 200)
        self.assertEqual(kept[1].sock.recv(1), b"", "the connection with nothing on the way is closed instead")
        kept[0].sock.sendall(b"der HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        self.assertTrue(kept[0].sock.recv(12).startswith(b"HTTP/1.1 200"), "the request already on its way is answered")

    def test_a_connection_answered_a_moment_ago_is_not_closed_for_a_new_one(self):
        """A browser sends its next request on a connection right after the last answer, so closing it then would lose that request."""
        viewer, (kept,) = self._full_viewer(1)
        self.assertEqual(get_json(viewer.port, "/api/folder")[0], 503)
        kept.request("GET", "/api/folder")
        self.assertEqual(kept.getresponse().status, 200)
        time.sleep(servers.RECLAIM_IDLE_SECONDS + 0.2)
        self.assertEqual(get_json(viewer.port, "/api/folder")[0], 200, "once it has been idle a while it makes room")

    def test_connections_over_the_limit_get_a_503_when_none_is_idle_and_idle_ones_are_closed(self):
        """Each connection holds a thread; one that has not been answered yet is about to send its request and is never closed for another."""
        with mock.patch("app.server.servers.MAX_CONNECTIONS", 2):
            viewer = ViewerServer(self.library, "127.0.0.1", 0)
        viewer.start()
        self.addCleanup(viewer.stop)
        held = [socket.create_connection(("127.0.0.1", viewer.port), timeout=5) for _ in range(2)]
        for sock in held:
            self.addCleanup(sock.close)
        time.sleep(0.2)
        self.assertEqual(get_json(viewer.port, "/api/folder")[0], 503)
        held.pop().close()
        self.assertTrue(wait_until(lambda: get_json(viewer.port, "/api/folder")[0] == 200))

        self.assertTrue(0 < handler._Handler.timeout <= 300, "idle connections must be closed by default")
        with mock.patch.object(handler._Handler, "timeout", 0.3):
            quiet = socket.create_connection(("127.0.0.1", self.web.port), timeout=5)
            self.addCleanup(quiet.close)
            self.assertEqual(quiet.recv(1), b"", "an idle connection is closed by the server")

    def test_ftp_sessions_over_the_total_limit_are_refused(self):
        """Something on the Wi-Fi opening sessions without end must not exhaust the server the camera needs."""
        with mock.patch.multiple("app.camera.ftp", FTP_CONNECTIONS=3, FTP_CONNECTIONS_PER_IP=0):
            ftp = FtpService(self.library, USER, PASSWORD, host="127.0.0.1", port=0)
        ftp.start()
        self.addCleanup(ftp.stop)
        # The listening socket counts towards pyftpdlib's limit.
        for _ in range(2):
            self.addCleanup(AppCase._quit, ftp_login(ftp.port, USER, PASSWORD))
        refused_session = ftplib.FTP()
        self.addCleanup(refused_session.close)
        with self.assertRaises(ftplib.error_temp) as ctx:
            refused_session.connect("127.0.0.1", ftp.port, timeout=10)
        self.assertTrue(str(ctx.exception).startswith("421"))

    def test_a_new_ftp_session_over_the_per_ip_limit_replaces_the_oldest(self):
        """A camera whose Wi-Fi keeps dropping leaves sessions open until they time out, and must still get back in at once."""
        with mock.patch("app.camera.ftp.FTP_CONNECTIONS_PER_IP", 2):
            ftp = FtpService(self.library, USER, PASSWORD, host="127.0.0.1", port=0)
        ftp.start()
        self.addCleanup(ftp.stop)
        oldest, kept = ftp_login(ftp.port, USER, PASSWORD), ftp_login(ftp.port, USER, PASSWORD)
        self.addCleanup(oldest.close)
        self.addCleanup(AppCase._quit, kept)
        newest = ftp_login(ftp.port, USER, PASSWORD)
        self.addCleanup(AppCase._quit, newest)
        self.assertTrue(newest.voidcmd("NOOP").startswith("200"))
        self.assertTrue(kept.voidcmd("NOOP").startswith("200"))
        with self.assertRaises((EOFError, OSError, ftplib.Error)):
            oldest.voidcmd("NOOP")

    def test_a_backlog_of_renders_keeps_only_the_newest_photos(self):
        """A burst of shots faster than rendering would queue every one; the viewer renders an older one when it is opened."""
        rendering, finish = threading.Event(), threading.Event()
        transpose = ImageOps.exif_transpose

        def slow_once(image):
            if not rendering.is_set():
                rendering.set()
                finish.wait(5)
            return transpose(image)

        with mock.patch("app.library.prerender.PRERENDER_KEPT_PHOTOS", 1), \
                mock.patch("app.library.photo_library.ImageOps.exif_transpose", side_effect=slow_once):
            self.add("DSC_0000.JPG", seed=80)
            self.assertTrue(rendering.wait(5))
            for i in range(1, 5):
                self.add(f"DSC_{i:04d}.JPG", seed=80 + i)
            time.sleep(0.2)
            finish.set()
            newest = [self.photos_dir / kind.dir / "DSC_0004.JPG" for kind in RENDITIONS]
            self.assertTrue(wait_until(lambda: all(p.exists() for p in newest)))
            time.sleep(0.3)
        skipped = [self.photos_dir / kind.dir / f"DSC_{i:04d}.JPG" for kind in RENDITIONS for i in (1, 2, 3)]
        self.assertEqual([p.name for p in skipped if p.exists()], [])


if __name__ == "__main__":
    unittest.main()
