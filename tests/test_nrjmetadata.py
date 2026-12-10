"""First-party metadata isolation, bounded requests and cancellation.

All HTTP in this suite stays on loopback; no tests contact NRJ.
"""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import socket
import threading
import time
import unittest
from unittest.mock import patch

from gi.repository import GLib
from gnomemusic import nrjmetadata as nrj
from gnomemusic.radiometadata import RadioMetadata


def spin(seconds, until=lambda: False):
    deadline = time.monotonic() + seconds
    context = GLib.MainContext.default()
    while time.monotonic() < deadline:
        while context.pending():
            context.iteration(False)
        if until():
            return True
        time.sleep(.005)
    return until()


def payload(track='5645-5645', title="D'or et d'étain", artist='VIANNEY',
            kind='SINGLE', **changes):
    item = dict(id=0, sg=track, t_ofs=0, t_dur=196503, art=artist,
                tit=title, ts=int(time.time()), id_plst=158, type=kind)
    item.update(changes)
    return json.dumps({'itms': [item]}).encode()


class MetadataHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        server = self.server
        server.requests.append((self.path, time.monotonic()))
        server.active += 1
        try:
            # Capture now so a late response really contains the old song.
            art = self.path.startswith('/art/')
            data = server.art_data if art else server.data
            if server.art_slow_headers if art else server.slow_headers:
                server.release.wait(3)
            self.send_response(server.art_status if art else server.status)
            self.send_header('Connection', 'close')
            if server.declare_length:
                self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            if server.art_slow_body if art else server.slow_body:
                server.release.wait(3)
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            server.active -= 1


@contextmanager
def metadata_server():
    server = ThreadingHTTPServer(('127.0.0.1', 0), MetadataHandler)
    server.status = 200
    server.requests = []
    server.data = payload()
    server.art_data = b''
    server.art_status = 200
    server.art_slow_headers = server.art_slow_body = False
    server.active = 0
    server.slow_headers = server.slow_body = False
    server.declare_length = True
    server.release = threading.Event()
    thread = threading.Thread(target=server.serve_forever,
                              kwargs={'poll_interval': .02}, daemon=True)
    thread.start()
    server.url = f'http://127.0.0.1:{server.server_port}/current'
    try:
        yield server
    finally:
        server.release.set()
        server.shutdown()
        server.server_close()
        thread.join(2)


class NrjParserTests(unittest.TestCase):
    def test_observed_music_and_programme_types(self):
        now = time.time()
        self.assertEqual(nrj.broadcast_id(' 5645 — 5645 '), '5645-5645')
        self.assertIsNone(nrj.broadcast_id('Artist - Real Song'))
        for kind in ('SINGLE', 'SONG'):
            text, expires, cover = nrj.parse_current(payload(kind=kind), '5645-5645', now)
            self.assertEqual(text, RadioMetadata("D'or et d'étain", 'VIANNEY'))
            self.assertGreater(expires, now)
        programme = payload(track='nrjaudio_572229-nrjaudio_572229',
                            kind='NRJAUDIODEFAULT', title='HIT LIST NRJ avec Marine',
                            artist='Les 30 Hits à mettre dans votre Playlist !')
        result = nrj.parse_current(programme, 'nrjaudio_572229-nrjaudio_572229', now)
        self.assertEqual(result[0], RadioMetadata('HIT LIST NRJ avec Marine'))
        self.assertIsNone(nrj.parse_current(
            payload(kind='NRJAUDIODEFAULT', title='NRJ'), '5645-5645', now))

    def test_mismatched_expired_future_unknown_or_malformed_data(self):
        now = time.time()
        for data in (payload(track='999-999'), payload(id_plst=999),
                     payload(ts=int(now)-400), payload(ts=int(now)+400),
                     payload(ts=10**400), payload(ts=-(10**400)),
                     payload(kind='ADVERTISEMENT'), b'{"itms": []}'):
            self.assertIsNone(nrj.parse_current(data, '5645-5645', now))
        for data in (b'not json', b'[]', b'{"itms": [null]}',
                     payload(tit={}), payload(art=None), payload(ts='now'),
                     payload(t_dur=-1)):
            with self.assertRaises(ValueError):
                nrj.parse_current(data, '5645-5645', now)


class NrjRequestTests(unittest.TestCase):
    def setUp(self):
        self.patches = [patch.object(nrj, 'SETTLE_MS', 5),
                        patch.object(nrj, 'MIN_INTERVAL', .12)]
        for p in self.patches:
            p.start()
        self.values = []
        self.reader = nrj.NrjMetadata(self.values.append)

    def tearDown(self):
        self.reader.close()
        spin(.03)
        for p in reversed(self.patches):
            p.stop()

    def test_lazy_rate_limited_updates_no_polling_and_cleanup(self):
        with metadata_server() as server, patch.object(nrj, 'ENDPOINT', server.url):
            spin(.03)
            self.assertEqual(server.requests, [])
            self.reader.set_track('5645-5645')
            self.assertTrue(spin(2, lambda: bool(self.values)))
            self.assertEqual(self.values, [RadioMetadata("D'or et d'étain", 'VIANNEY')])
            for _ in range(5):
                self.reader.set_track('5645-5645')
            spin(.2)
            self.assertEqual(len(server.requests), 1)
            server.data = payload(track='123-456', title='Next Song')
            self.reader.set_track('123-456')
            self.reader.set_track('222-333')
            self.reader.set_track('123-456')
            self.assertTrue(spin(2, lambda: len(self.values) == 2))
            self.assertEqual(self.values[-1].title, 'Next Song')
            self.assertEqual(len(server.requests), 2)
            self.assertGreaterEqual(server.requests[1][1]-server.requests[0][1], .12)
            self.reader.close()
            self.assertIsNone(self.reader._session)
            self.assertEqual((self.reader._timer, self.reader._request, self.reader._expiry), (0, None, 0))
            self.reader.set_track('999-999')
            spin(.2)
            self.assertEqual(len(server.requests), 2)

    def test_http_malformed_large_and_timeout_fail_once(self):
        for mode in ('http', 'malformed', 'declared-large', 'streamed-large',
                     'slow-headers', 'slow-body'):
            with self.subTest(mode=mode), metadata_server() as server, \
                    patch.object(nrj, 'ENDPOINT', server.url), \
                    patch.object(nrj, 'DEADLINE_MS', 120):
                self.reader.close()
                self.reader = nrj.NrjMetadata(self.values.append)
                if mode == 'http':
                    server.status = 503
                elif mode == 'malformed':
                    server.data = b'{broken'
                elif mode.endswith('large'):
                    server.data = b'x' * (nrj.MAX_BYTES + 1)
                    server.declare_length = mode == 'declared-large'
                else:
                    server.slow_headers = mode == 'slow-headers'
                    server.slow_body = mode == 'slow-body'
                self.reader.set_track('5645-5645')
                self.assertTrue(spin(2, lambda: self.reader._failed))
                self.assertIsNone(self.values[-1])
                self.assertIsNone(self.reader._session)
                server.release.set()
                self.reader.set_track('999-999')
                spin(.2)
                self.assertEqual(len(server.requests), 1)
                self.assertEqual((self.reader._timer, self.reader._request, self.reader._expiry), (0, None, 0))

    def test_unreachable_info_endpoint_is_disabled(self):
        with socket.socket() as port:
            port.bind(('127.0.0.1', 0))
            with patch.object(nrj, 'ENDPOINT', f'http://127.0.0.1:{port.getsockname()[1]}'):
                self.reader.set_track('5645-5645')
                self.assertTrue(spin(2, lambda: self.reader._failed))
                self.assertEqual(self.values, [None])

    def test_late_response_is_ignored_after_close_or_track_change(self):
        for close in (False, True):
            with self.subTest(close=close), metadata_server() as server, \
                    patch.object(nrj, 'ENDPOINT', server.url):
                self.reader.close()
                self.values.clear()
                self.reader = nrj.NrjMetadata(self.values.append)
                server.slow_body = True
                self.reader.set_track('5645-5645')
                self.assertTrue(spin(2, lambda: server.active > 0))
                if close:
                    self.reader.close()
                else:
                    self.reader.set_track(None)
                server.release.set()
                spin(.25)
                self.assertEqual(self.values, [])
                self.assertEqual((self.reader._timer, self.reader._request, self.reader._expiry), (0, None, 0))

    def test_expired_info_clears_without_another_request(self):
        with metadata_server() as server, patch.object(nrj, 'ENDPOINT', server.url):
            server.data = payload(ts=int(time.time())-15, t_dur=1400)
            self.reader.set_track('5645-5645')
            self.assertTrue(spin(2, lambda: bool(self.values)))
            self.assertIsNotNone(self.values[0])
            self.assertTrue(spin(2, lambda: self.values[-1] is None))
            self.assertEqual(len(server.requests), 1)
