"""Exercise radio against a local HTTP stream, never a public radio station.

The test server is a fixture only; Music streams directly through GStreamer.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time
import unittest
import gc
import weakref
from unittest.mock import Mock, patch

import test_queue_audio as fixture
from gi.repository import Gdk, GLib, Gst, Gtk

from gnomemusic.gstplayer import Playback
from gnomemusic.mpris import MPRIS
from gnomemusic.player import RepeatMode
from gnomemusic.radio import RadioStation
from gnomemusic.radiometadata import RadioMetadata
from gnomemusic import nrjmetadata as nrj
from test_nrjmetadata import metadata_server, payload
from test_radioart import thumbnail
from gnomemusic import radioart
from gnomemusic.views.radioview import RadioView
from gnomemusic.utils import DefaultIconType
from gnomemusic.widgets.playertoolbar import PlayerToolbar
from gnomemusic.widgets.queuepanel import QueuePanel


class StreamHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        server = self.server
        server.requests.append(self.path)
        server.headers_received.append({k.lower(): v for k, v in self.headers.items()})
        server.active += 1
        try:
            if self.path == '/error':
                self.send_error(503)
                return
            if self.path == '/slow':
                server.release.wait(5)
            self.send_response(200)
            self.send_header('Content-Type', 'audio/mpeg')
            self.send_header('Connection', 'close')
            if self.path == '/icy':
                self.send_header('icy-metaint', '4096')
            self.end_headers()
            if self.path == '/finite':
                self.wfile.write(server.audio[:16000])
                return
            # A fast initial fill, followed by a paced, endless MP3 stream.
            data = server.audio
            offset = 0
            while not server.finished.is_set():
                if server.drop.is_set():
                    return
                icy = self.path == '/icy'
                size = 4096 if icy else (65536 if offset == 0 else 2048)
                chunk = (data + data)[offset % len(data):][:size]
                self.wfile.write(chunk)
                if icy:
                    metadata = server.metadata
                    blocks = (len(metadata) + 15) // 16
                    self.wfile.write(bytes([blocks]))
                    self.wfile.write(metadata.ljust(blocks * 16, b'\0'))
                self.wfile.flush()
                offset += len(chunk)
                server.bytes_sent += len(chunk)
                if offset > 65536:
                    server.finished.wait(len(chunk) / 16000)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass
        finally:
            server.active -= 1


class RadioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.QueueAudioTests.setUpClass.__func__(cls)
        path = Path(cls.temp.name) / 'broadcast.mp3'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-f', 'lavfi', '-i',
            'sine=frequency=440:duration=12', '-ac', '2', '-ar', '44100',
            '-b:a', '128k', '-write_xing', '0', '-id3v2_version', '0', str(path)
        ], check=True, timeout=20)
        cls.audio = path.read_bytes()

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def setUp(self):
        fixture.QueueAudioTests.setUp(self)
        covers = patch('gnomemusic.radiocover.cover_folder',
                       return_value=Path(self.temp.name) / 'absent-covers')
        covers.start()
        self.addCleanup(covers.stop)
        for song in self.songs:
            song.props.thumbnail = 'generic'
        self.app.props.player = self.player
        self.app.props.window = Mock()
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), StreamHandler)
        self.server.audio = self.audio
        self.server.requests = []
        self.server.headers_received = []
        self.server.metadata = b"StreamTitle='';"
        self.server.drop = threading.Event()
        self.server.active = 0
        self.server.bytes_sent = 0
        self.server.finished = threading.Event()
        self.server.release = threading.Event()
        self.thread = threading.Thread(
            target=self.server.serve_forever, kwargs={'poll_interval': .05},
            daemon=True)
        self.thread.start()
        self.station = RadioStation('test', 'Test Radio',
                                    f'http://127.0.0.1:{self.server.server_port}/live')

    def tearDown(self):
        self.player.close()
        self.server.release.set()
        self.server.finished.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)
        fixture.spin(.1)
        self.assertEqual(fixture.CALLBACK_ERRORS, [], str(fixture.CALLBACK_ERRORS))

    start_music = fixture.QueueAudioTests.start

    def start_radio(self):
        self.player.play_radio(self.station)
        self.assertTrue(fixture.spin(5, lambda: self.player.props.state == Playback.PLAYING),
                        self.player.props.radio_status)

    def assert_disconnected(self):
        self.assertTrue(fixture.spin(2, lambda: self.server.active == 0))
        requests, sent = len(self.server.requests), self.server.bytes_sent
        fixture.spin(.2)
        self.assertEqual(len(self.server.requests), requests)
        self.assertEqual(self.server.bytes_sent, sent)
        self.assertEqual(self.player._gst_player._timer, 0)
        for deck in self.player._gst_player._decks:
            self.assertEqual(deck._clock_id, 0)
            self.assertEqual(deck._player.get_state(0)[1], Gst.State.NULL)

    def test_cover_starts_radio_without_navigation_or_duplicate_connections(self):
        with patch('gnomemusic.views.radioview.NRJ_FRANCE', self.station):
            view = RadioView(self.app)
            fixture.spin(.2)
            self.assertEqual(self.server.requests, [])
            for _ in range(3):
                view._station_card.emit('clicked')
                self.assertTrue(fixture.spin(5, lambda: self.player.props.state == Playback.PLAYING))
                self.assertEqual(view._status.props.label, 'Live')
                requests = len(self.server.requests)
                view._station_card.emit('clicked')
                fixture.spin(.2)
                self.assertEqual(self.player.props.state, Playback.PLAYING)
                self.assertEqual(len(self.server.requests), requests)
                self.player.play_pause()
                self.assertEqual(view._status.props.label, 'Stopped')
                self.assert_disconnected()
            self.assertEqual(len(self.server.requests), 3)
            self.app.props.window.props.navigation_view.push.assert_not_called()

    def test_station_cover_in_card_and_toolbar_preserves_playback(self):
        folder = Path(self.temp.name) / 'station-covers'
        (folder / self.station.id).mkdir(parents=True, exist_ok=True)
        (folder / self.station.id / 'cover.jpg').write_bytes(thumbnail(size=512))
        with patch('gnomemusic.radiocover.cover_folder', return_value=folder), \
                patch('gnomemusic.views.radioview.NRJ_FRANCE', self.station):
            view = RadioView(self.app)
            toolbar = PlayerToolbar()
            toolbar.props.player = self.player
            toolbar.setup_song_controls(self.app)
            body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            body.append(view)
            body.append(toolbar)
            window = Gtk.Window(child=body)
            self.addCleanup(window.destroy)
            window.present()
            self.assertTrue(fixture.spin(3, lambda: view._radio_cover._fallback is not None))
            self.assertEqual(self.server.requests, [])
            queue = self.player.queue_songs()
            view._station_card.emit('clicked')
            self.assertTrue(fixture.spin(5, lambda: self.player.props.state == Playback.PLAYING))
            self.assertTrue(fixture.spin(3, lambda: toolbar._radio_cover._fallback is not None))
            live = Gdk.Texture.new_from_bytes(GLib.Bytes.new(thumbnail()))
            self.player.props.radio_metadata = RadioMetadata('A song', cover=live)
            for image in (view._cover, toolbar._cover_image):
                self.assertIs(image.props.paintable._texture, live)
            self.player.props.radio_metadata = RadioMetadata('Next song')
            for image, controller in ((view._cover, view._radio_cover),
                                       (toolbar._cover_image, toolbar._radio_cover)):
                self.assertIs(image.props.paintable._texture, controller._fallback)
            self.assertEqual(self.player.props.state, Playback.PLAYING)
            self.assertEqual(self.player.queue_songs(), queue)
            self.assertEqual(self.server.requests, ['/live'])
            self.player.stop()
            self.assertIs(toolbar._cover_image.props.paintable._texture,
                          toolbar._radio_cover._fallback)
            self.player.play_queue_position(0)
            self.assertTrue(fixture.spin(2, lambda: self.player.props.state == Playback.PLAYING))
            self.assertIsNone(toolbar._radio_cover._station)
            self.assertIs(toolbar._cover_image.props.paintable, toolbar._cover_paintable)

    def test_radio_preserves_queue_eq_and_resume_position(self):
        self.player.set_volume(.35)
        self.start_music()
        fixture.spin(.4)
        position = self.player.get_position()
        queue = self.player.queue_songs()
        settings = self.app.props.settings
        settings.set_double('crossfade-seconds', 10.)
        settings.set_boolean('equalizer-enabled', True)
        settings.set_value('equalizer-bands', GLib.Variant('ad', [3.] * 10))
        active = self.player._gst_player._active
        self.start_radio()
        self.assertEqual(self.player.queue_songs(), queue)
        self.assertIsNone(self.player.props.current_song)
        self.assertIs(self.player.props.queue_song, queue[0])
        self.assertFalse(self.player.props.has_next)
        self.assertFalse(self.player.props.has_previous)
        self.assertEqual(self.player.props.duration, -1.)
        self.assertIs(self.player._gst_player._active, active)
        self.assertAlmostEqual(active._player.props.volume, .35)
        self.player.set_volume(.2)
        self.assertAlmostEqual(active._player.props.volume, .2)
        self.player.toggle_mute()
        self.assertTrue(active._player.props.mute)
        self.assertEqual(active._equalizer.get_property('band0'), 3.)
        self.assertEqual(active._clock_id, 0)
        self.assertEqual(self.player._gst_player._timer, 0)
        self.assertIsNone(self.player._gst_player._pending)
        self.assertIsNone(self.player._gst_player._outgoing)
        source = active._player.props.source
        self.assertEqual(source.props.retries, 0)
        self.assertEqual(source.props.timeout, 10)
        self.assertFalse(source.props.keep_alive)
        self.player.next()
        self.player.previous()
        self.player.set_position(1.)
        self.assertEqual(self.player.props.position, 0)
        self.player.enqueue(queue[2], play_next=True)
        self.assertIs(self.player.queue_songs()[1].props.media, queue[2].props.media)
        settings.set_double('crossfade-seconds', 0.)
        self.player.resume_music()
        self.assertTrue(fixture.spin(2, lambda: self.player.get_position() >= position))
        self.assertFalse(self.player.props.radio_mode)
        self.assertAlmostEqual(active._player.props.volume, .2)
        self.assertTrue(active._player.props.mute)
        self.player.toggle_mute()
        self.assertFalse(active._player.props.mute)
        self.assertIs(self.player.props.current_song, queue[0])
        self.assertTrue(fixture.spin(2, lambda: self.server.active == 0))
        self.assertEqual(active._player.props.buffer_size, -1)

    def test_playing_a_queue_song_closes_radio(self):
        self.start_music()
        self.start_radio()
        self.player.play_queue_position(1)
        self.assertTrue(fixture.spin(2, lambda: self.player.props.state == Playback.PLAYING))
        self.assertIs(self.player.props.current_song, self.songs[1])
        self.assertFalse(self.player.props.radio_mode)
        self.assertTrue(fixture.spin(2, lambda: self.server.active == 0))

    def test_entering_radio_during_a_crossfade_stops_the_outgoing_deck(self):
        self.app.props.settings.set_double('crossfade-seconds', .9)
        self.start_music()
        transport = self.player._gst_player
        self.assertTrue(fixture.spin(4, lambda: transport._outgoing is not None))
        song = self.player.props.current_song
        self.start_radio()
        self.assertIs(self.player.props.queue_song, song)
        self.assertEqual(self.player.queue_songs(), self.songs)
        self.assertIsNone(transport._pending)
        self.assertIsNone(transport._outgoing)
        self.assertEqual(transport._timer, 0)
        self.assertEqual(transport._active._player.props.volume, 1.)
        for deck in transport._decks:
            if deck is not transport._active:
                self.assertEqual(deck._player.get_state(0)[1], Gst.State.NULL)

    def test_broadcast_end_keeps_music_on_hold_without_reconnecting(self):
        self.start_music()
        self.player.play_radio(RadioStation('finite', 'Short broadcast',
                                           self.station.url.replace('/live', '/finite')))
        self.assertTrue(fixture.spin(5, lambda: self.player.props.state == Playback.STOPPED))
        self.assertIn('Broadcast ended', self.player.props.radio_status)
        self.assertEqual(self.player.queue_songs(), self.songs)
        self.assertIs(self.player.props.queue_song, self.songs[0])
        self.assert_disconnected()
        self.assertEqual(self.server.requests, ['/finite'])

    def test_connection_error_does_not_damage_or_advance_local_queue(self):
        self.start_music()
        queue = self.player.queue_songs()
        validation = [s.props.validation for s in queue]
        self.player.play_radio(RadioStation('error', 'Offline',
                                           self.station.url.replace('/live', '/error')))
        self.assertTrue(fixture.spin(3, lambda: self.player.props.state == Playback.STOPPED))
        self.assertIn('Unable to connect', self.player.props.radio_status)
        self.assertEqual(self.player.queue_songs(), queue)
        self.assertEqual([s.props.validation for s in queue], validation)
        self.assertEqual(self.player.props.position, 0)
        self.assert_disconnected()
        self.assertEqual(self.server.requests, ['/error'])

    def test_stop_while_connecting_cancels_without_late_restart(self):
        self.player.play_radio(RadioStation('slow', 'Slow station',
                                           self.station.url.replace('/live', '/slow')))
        self.assertTrue(fixture.spin(2, lambda: self.server.active > 0))
        before = time.monotonic()
        self.player.play_pause()
        self.assertLess(time.monotonic() - before, 1.)
        self.server.release.set()
        self.assert_disconnected()
        self.assertEqual(self.player.props.state, Playback.STOPPED)

    def test_stream_metadata_updates_ui_without_replacing_local_queue(self):
        self.station = RadioStation('test', 'Test Radio',
                                    self.station.url.replace('/live', '/icy'))
        self.server.metadata = "StreamTitle='Élodie - À la maison';".encode()
        toolbar = PlayerToolbar()
        toolbar.props.player = self.player
        toolbar.setup_song_controls(self.app)
        with patch('gnomemusic.views.radioview.NRJ_FRANCE', self.station):
            view = RadioView(self.app)
            mpris = MPRIS.__new__(MPRIS)
            mpris._player = self.player
            mpris._properties_changed = Mock()
            self.player.connect('notify::radio-metadata', mpris._on_radio_metadata_changed)
            self.start_music()
            queue = self.player.queue_songs()
            self.start_radio()
            expected = RadioMetadata('Élodie - À la maison')
            self.assertTrue(fixture.spin(3, lambda: self.player.props.radio_metadata == expected))
            self.assertEqual(toolbar._title_label.props.label, expected.title)
            self.assertEqual(toolbar._artist_label.props.label, 'Test Radio · Live')
            self.assertIn(expected.title, view._status.props.label)
            self.assertEqual(mpris._get_metadata()['xesam:title'].unpack(), expected.title)
            calls = mpris._properties_changed.call_count
            fixture.spin(.5)
            self.assertEqual(mpris._properties_changed.call_count, calls)
            self.server.metadata = b"StreamTitle='<b>Next & Song</b>';"
            # Metadata travels through the same buffered audio pipeline.
            self.assertTrue(fixture.spin(8, lambda: self.player.props.radio_metadata == RadioMetadata('<b>Next & Song</b>')))
            self.assertFalse(view._status.props.use_markup)
            self.assertFalse(toolbar._title_label.props.use_markup)
            self.assertIn('<b>Next & Song</b>', view._status.props.label)
            # Source-side blank titles must remove stale information.
            self.server.metadata = b"StreamTitle='';"
            self.assertTrue(fixture.spin(8, lambda: self.player.props.radio_metadata is None))
            self.assertEqual(toolbar._title_label.props.label, self.station.name)
            self.server.metadata = b"StreamTitle='Another song';"
            self.assertTrue(fixture.spin(8, lambda: self.player.props.radio_metadata is not None))
            self.server.metadata = b"StreamTitle='nrjaudio_703757 - nrjaudio_703757';"
            self.assertTrue(fixture.spin(8, lambda: self.player.props.radio_metadata is None))
            self.assertEqual(toolbar._title_label.props.label, self.station.name)
            self.assertEqual(mpris._get_metadata()['xesam:title'].unpack(), self.station.name)
            self.assertEqual(self.player.queue_songs(), queue)
            self.assertEqual(self.server.requests, ['/icy'])
            self.assertEqual(self.server.headers_received[0].get('icy-metadata'), '1')
            self.assertEqual(self.player._gst_player._timer, 0)
            self.assertIsNone(toolbar._progress_scale._timeout)
            self.assertTrue(all(deck._clock_id == 0 for deck in self.player._gst_player._decks))

    def test_metadata_is_cleared_on_disconnect_and_local_playback_resumes(self):
        self.start_music()
        queue = self.player.queue_songs()
        self.station = RadioStation('test', 'Test Radio',
                                    self.station.url.replace('/live', '/icy'))
        self.server.metadata = b"StreamTitle='Before disconnect';"
        self.start_radio()
        self.assertTrue(fixture.spin(3, lambda: self.player.props.radio_metadata is not None))
        self.server.drop.set()
        self.assertTrue(fixture.spin(8, lambda: self.player.props.state == Playback.STOPPED))
        self.assertIsNone(self.player.props.radio_metadata)
        self.assert_disconnected()
        self.assertEqual(self.server.requests, ['/icy'])
        self.assertEqual(self.player.queue_songs(), queue)
        self.player.resume_music()
        self.assertTrue(fixture.spin(2, lambda: self.player.props.state == Playback.PLAYING))
        self.assertFalse(self.player.props.radio_mode)
        self.assertIsNone(self.player._gst_player._active._radio_metadata_reader)
        self.assertIsNone(self.player.props.radio_metadata)

    def test_nrj_api_failure_keeps_audio_queue_and_volume_playing(self):
        self.station = RadioStation('nrj_france', 'NRJ France',
                                    self.station.url.replace('/live', '/icy'))
        self.server.metadata = b"StreamTitle='5645 - 5645';"
        toolbar = PlayerToolbar()
        toolbar.props.player = self.player
        toolbar.setup_song_controls(self.app)
        with metadata_server() as api, \
                patch('gnomemusic.radiometadata.NRJ_FRANCE', self.station), \
                patch.object(nrj, 'ENDPOINT', api.url), \
                patch.object(nrj, 'SETTLE_MS', 10), \
                patch.object(nrj, 'MIN_INTERVAL', .1), \
                patch.object(nrj, 'DEADLINE_MS', 120):
            self.start_music()
            queue = self.player.queue_songs()
            self.player.set_volume(.25)
            self.start_radio()
            expected = RadioMetadata("D'or et d'étain", 'VIANNEY')
            self.assertTrue(fixture.spin(3, lambda: self.player.props.radio_metadata == expected))
            self.assertEqual(toolbar._title_label.props.label, expected.title)
            self.assertIn('VIANNEY', toolbar._artist_label.props.label)
            reader = self.player._gst_player._active._radio_metadata_reader
            provider = reader._lookup
            # Simulate the next genuine stream ID, with a stalled API.
            api.slow_body = True
            api.data = payload(track='123-456', title='Next song')
            self.server.metadata = b"StreamTitle='123 - 456';"
            self.assertTrue(fixture.spin(8, lambda: provider._failed))
            self.assertIsNone(self.player.props.radio_metadata)
            self.assertEqual(toolbar._title_label.props.label, 'NRJ France')
            self.assertEqual(self.player.props.state, Playback.PLAYING)
            self.assertEqual(self.player.props.radio_status, 'Live')
            self.assertEqual(self.player.queue_songs(), queue)
            self.assertAlmostEqual(self.player._gst_player._active._player.props.volume, .25)
            sent = self.server.bytes_sent
            fixture.spin(.3)
            self.assertGreater(self.server.bytes_sent, sent)
            self.assertEqual(self.server.requests, ['/icy'])
            self.assertEqual(len(api.requests), 2)
            self.server.metadata = b"StreamTitle='987 - 987';"
            self.assertTrue(fixture.spin(8, lambda: reader._last_raw[0] == '987 - 987'))
            self.assertEqual(len(api.requests), 2)
            self.assertIsNone(provider._session)
            self.assertEqual((provider._timer, provider._request, provider._expiry), (0, None, 0))
            api.release.set()
            api.slow_body = False
            api.data = payload(track='987-987', title='Recovered')
            self.player.stop()
            self.assert_disconnected()
            self.assertTrue(provider._closed)
            self.start_radio()
            self.assertTrue(fixture.spin(3, lambda: self.player.props.radio_metadata == RadioMetadata('Recovered', 'VIANNEY')))
            self.assertEqual(len(api.requests), 3)
            self.player.resume_music()
            self.assertTrue(fixture.spin(2, lambda: self.player.props.state == Playback.PLAYING))
            self.assertFalse(self.player.props.radio_mode)
            self.assertIsNone(self.player.props.radio_metadata)
            self.assertEqual(self.player.queue_songs(), queue)

    def test_nrj_info_disabled_and_pending_request_cancelled_on_stop(self):
        self.station = RadioStation('nrj_france', 'NRJ France',
                                    self.station.url.replace('/live', '/icy'))
        self.server.metadata = b"StreamTitle='5645 - 5645';"
        with metadata_server() as api, \
                patch('gnomemusic.radiometadata.NRJ_FRANCE', self.station), \
                patch.object(nrj, 'ENDPOINT', api.url), \
                patch.object(nrj, 'SETTLE_MS', 10):
            with patch('gnomemusic.radiometadata.ENABLED', False):
                self.start_radio()
                fixture.spin(.1)
                self.assertEqual(api.requests, [])
                self.assertIsNone(self.player._gst_player._active._radio_metadata_reader)
                self.player.stop()
                self.assert_disconnected()
            api.slow_body = True
            self.start_radio()
            self.assertTrue(fixture.spin(3, lambda: api.active > 0))
            provider = self.player._gst_player._active._radio_metadata_reader._lookup
            self.player.stop()
            self.assert_disconnected()
            api.release.set()
            fixture.spin(.2)
            self.assertIsNone(self.player.props.radio_metadata)
            self.assertTrue(provider._closed)
            self.assertIsNone(provider._session)
            self.assertEqual((provider._timer, provider._request, provider._expiry), (0, None, 0))
            self.assertEqual(len(api.requests), 1)

    def test_radio_cover_is_shared_and_failure_keeps_text_and_audio(self):
        self.station = RadioStation('nrj_france', 'NRJ France',
                                    self.station.url.replace('/live', '/icy'))
        self.server.metadata = b"StreamTitle='5645 - 5645';"
        toolbar = PlayerToolbar()
        toolbar.props.player = self.player
        toolbar.setup_song_controls(self.app)
        with metadata_server() as api, \
                patch('gnomemusic.radiometadata.NRJ_FRANCE', self.station), \
                patch('gnomemusic.views.radioview.NRJ_FRANCE', self.station), \
                patch.object(nrj, 'ENDPOINT', api.url), \
                patch.object(nrj, 'SETTLE_MS', 10), \
                patch.object(nrj, 'MIN_INTERVAL', .1), \
                patch.object(radioart, 'BASE_URL', api.url.rsplit('/', 1)[0] + '/art/'):
            api.data = payload(cov='cover.jpg')
            api.art_data = thumbnail()
            view = RadioView(self.app)
            body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            body.append(view)
            body.append(toolbar)
            window = Gtk.Window(child=body)
            window.present()
            self.addCleanup(window.destroy)
            fixture.spin(.2)
            queue = self.player.queue_songs()
            self.player.set_volume(.25)
            self.start_radio()
            self.assertTrue(fixture.spin(3, lambda: self.player.props.radio_metadata and self.player.props.radio_metadata.cover))
            cover = self.player.props.radio_metadata.cover
            self.assertIs(toolbar._cover_image.props.paintable._texture, cover)
            self.assertIs(view._cover.props.paintable._texture, cover)
            window.set_visible(False)
            fixture.spin(.1)
            self.assertIsNone(view._cover.props.paintable._texture)
            window.present()
            fixture.spin(.2)
            self.assertIs(view._cover.props.paintable._texture, cover)
            weak = weakref.ref(cover)
            del cover
            # A missing image on the next song leaves its text and audio intact.
            api.art_status = 404
            api.data = payload(track='123-456', title='Next song', cov='missing.jpg')
            self.server.metadata = b"StreamTitle='123 - 456';"
            self.assertTrue(fixture.spin(8, lambda: len(api.requests) == 4))
            fixture.spin(.1)
            self.assertEqual(self.player.props.radio_metadata, RadioMetadata('Next song', 'VIANNEY'))
            self.assertEqual(toolbar._title_label.props.label, 'Next song')
            self.assertIsNone(toolbar._cover_image.props.paintable._texture)
            self.assertEqual(toolbar._cover_image.props.paintable.props.icon_type,
                             DefaultIconType.RADIO)
            self.assertIsNone(view._cover.props.paintable._texture)
            self.assertEqual(view._cover.props.paintable.props.icon_type,
                             DefaultIconType.RADIO)
            self.assertEqual(self.player.props.state, Playback.PLAYING)
            self.assertEqual(self.server.requests, ['/icy'])
            self.assertEqual(self.player.queue_songs(), queue)
            self.assertAlmostEqual(self.player._gst_player._active._player.props.volume, .25)
            gc.collect()
            self.assertIsNone(weak())
            self.player.stop()
            self.assert_disconnected()
            self.assertIsNone(self.player.props.radio_metadata)
            reference = weakref.ref(view)
            body.remove(view)
            fixture.spin(.1)
            del view
            gc.collect()
            self.assertIsNone(reference())

    def test_offline_connection_failure_preserves_local_music(self):
        self.start_music()
        queue = self.player.queue_songs()
        # A reserved, non-listening port simulates an unreachable station,
        # without changing the user's network connection.
        with socket.socket() as offline:
            offline.bind(('127.0.0.1', 0))
            station = RadioStation('offline', 'Offline radio',
                                   f'http://127.0.0.1:{offline.getsockname()[1]}/live')
            self.player.play_radio(station)
            self.assertTrue(fixture.spin(3, lambda: self.player.props.state == Playback.STOPPED))
            self.assertIn('Unable to connect', self.player.props.radio_status)
            self.assertIsNone(self.player.props.radio_metadata)
            self.assertEqual(self.player.queue_songs(), queue)
            self.assertTrue(all(song.props.validation == fixture.CoreSong.Validation.SUCCEEDED for song in queue))
            self.player.resume_music()
            self.assertTrue(fixture.spin(2, lambda: self.player.props.state == Playback.PLAYING))
            self.assertIs(self.player.props.current_song, queue[0])
            self.assertEqual(self.server.requests, [])
            result = subprocess.run([
                sys.executable, str(Path(__file__).with_name('check_radio_lifecycle.py')),
                station.url, 'offline'], capture_output=True, text=True, timeout=25)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn('Radio application shutdown passed', result.stdout)

    def test_late_tags_are_ignored_after_stop_and_during_local_playback(self):
        self.start_radio()
        active = self.player._gst_player._active
        reader = active._radio_metadata_reader
        tags = Gst.TagList.new_empty()
        tags.add_value(Gst.TagMergeMode.REPLACE, Gst.TAG_TITLE, 'Song\nTitle')
        tags.add_value(Gst.TagMergeMode.REPLACE, Gst.TAG_ARTIST, 'Artist')
        message = Gst.Message.new_tag(active._player, tags)
        reader._on_tag(active._bus, message)
        self.assertEqual(self.player.props.radio_metadata, RadioMetadata('Song Title', 'Artist'))
        unrelated = Gst.TagList.new_empty()
        unrelated.add_value(Gst.TagMergeMode.REPLACE, Gst.TAG_ORGANIZATION, 'Station')
        reader._on_tag(active._bus, Gst.Message.new_tag(active._player, unrelated))
        self.assertEqual(self.player.props.radio_metadata, RadioMetadata('Song Title', 'Artist'))
        oversized = Gst.TagList.new_empty()
        oversized.add_value(Gst.TagMergeMode.REPLACE, Gst.TAG_TITLE, 'Long title ' * 400)
        reader._on_tag(active._bus, Gst.Message.new_tag(active._player, oversized))
        self.assertLessEqual(len(self.player.props.radio_metadata.title), 512)
        self.player.stop()
        self.assertIsNone(self.player.props.radio_metadata)
        self.assertIsNone(active._radio_metadata_reader)
        reader._on_tag(active._bus, message)
        self.assertIsNone(self.player.props.radio_metadata)
        self.player.play_queue_position(0)
        self.assertTrue(fixture.spin(2, lambda: self.player.props.state == Playback.PLAYING))
        reader._on_tag(active._bus, message)
        self.assertIsNone(self.player.props.radio_metadata)
        self.assertEqual(self.player.props.current_song.props.title, 'Song 0')

    def test_metadata_can_be_disabled_without_disabling_radio(self):
        toolbar = PlayerToolbar()
        toolbar.props.player = self.player
        with patch('gnomemusic.radiometadata.ENABLED', False):
            self.start_music()
            queue = self.player.queue_songs()
            self.start_radio()
            active = self.player._gst_player._active
            self.assertIsNone(active._radio_metadata_reader)
            self.assertFalse(active._player.props.source.props.iradio_mode)
            self.player.set_volume(.25)
            self.assertAlmostEqual(active._player.props.volume, .25)
            self.assertNotIn('icy-metadata', self.server.headers_received[0])
            self.assertIsNone(self.player.props.radio_metadata)
            self.assertEqual(toolbar._title_label.props.label, self.station.name)
            self.player.stop()
            self.assert_disconnected()
            self.player.resume_music()
            self.assertTrue(fixture.spin(2, lambda: self.player.props.state == Playback.PLAYING))
            self.assertEqual(self.player.queue_songs(), queue)
            self.assertIsNone(active._radio_metadata_reader)
            self.assertAlmostEqual(active._player.props.volume, .25)

    def test_media_pause_disconnects_play_reconnects_and_close_stops(self):
        self.start_radio()
        self.player.pause()
        self.assert_disconnected()
        self.player.play()
        self.assertTrue(fixture.spin(5, lambda: self.player.props.state == Playback.PLAYING))
        self.player.close()
        self.assert_disconnected()
        self.assertEqual(len(self.server.requests), 2)

    def test_toolbar_and_media_controls_have_no_radio_seek_or_tick_timer(self):
        toolbar = PlayerToolbar()
        toolbar.props.player = self.player
        toolbar.setup_song_controls(self.app)
        panel = QueuePanel(self.app, self.app.props.window)
        host = Gtk.Window(child=toolbar)
        host.present()
        try:
            self.start_music()
            self.assertTrue(toolbar._cover_button.get_sensitive())
            self.player.props.repeat_mode = RepeatMode.SONG
            self.start_radio()
            self.assertFalse(toolbar._cover_button.get_sensitive())
            self.assertEqual(toolbar._title_label.props.label, self.station.name)
            self.assertEqual(toolbar._artist_label.props.label, 'Live')
            self.assertFalse(toolbar.scale_and_timer.props.visible)
            self.assertFalse(toolbar._song_controls.props.visible)
            self.assertIsNone(toolbar._progress_scale._timeout)
            self.assertIsNone(toolbar._progress_scale._seek_timeout)
            self.assertFalse(toolbar._next_button.props.sensitive)
            self.assertEqual(toolbar._play_pause_image.props.icon_name,
                             'media-playback-stop-symbolic')
            self.assertEqual(panel._now_label.props.label, 'Music on Hold')
            self.assertEqual(len([e for e in panel._entries if e.song]), 2)
            # Use the same MPRIS handlers without registering a desktop name.
            mpris = MPRIS.__new__(MPRIS)
            mpris._player = self.player
            props = mpris._get_all(MPRIS.MEDIA_PLAYER2_PLAYER_IFACE)
            self.assertEqual(props['Metadata'].unpack()['xesam:title'], self.station.name)
            self.assertFalse(props['CanSeek'].unpack())
            self.assertFalse(props['CanGoNext'].unpack())
            self.assertTrue(props['CanPlay'].unpack())
            self.assertEqual(mpris._get_metadata(self.songs[0], 0)['xesam:title'].unpack(), 'Song 0')
            self.player.resume_music()
            self.assertTrue(fixture.spin(2, lambda: self.player.props.state == Playback.PLAYING))
            self.assertTrue(toolbar.scale_and_timer.props.visible)
            self.assertEqual(toolbar._title_label.props.label, 'Song 0')
            self.assertIs(toolbar._cover_image.props.paintable,
                          toolbar._cover_paintable)
        finally:
            self.player.stop()
            host.destroy()

    def test_empty_library_radio_and_window_close_release_the_stream(self):
        result = subprocess.run([
            sys.executable, str(Path(__file__).with_name('check_radio_lifecycle.py')),
            self.station.url], capture_output=True, text=True, timeout=25)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('Radio application shutdown passed', result.stdout)
        self.assert_disconnected()
        self.assertEqual(self.server.requests, ['/live'])
