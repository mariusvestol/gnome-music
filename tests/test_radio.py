"""Exercise radio against a local HTTP stream, never a public radio station.

The test server is a fixture only; Music streams directly through GStreamer.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import Mock, patch

import test_queue_audio as fixture
from gi.repository import GLib, Gst, Gtk

from gnomemusic.gstplayer import Playback
from gnomemusic.mpris import MPRIS
from gnomemusic.player import RepeatMode
from gnomemusic.radio import RadioStation
from gnomemusic.views.radioview import RadioView
from gnomemusic.widgets.playertoolbar import PlayerToolbar
from gnomemusic.widgets.queuepanel import QueuePanel


class StreamHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        server = self.server
        server.requests.append(self.path)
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
            self.end_headers()
            if self.path == '/finite':
                self.wfile.write(server.audio[:16000])
                return
            # A fast initial fill, followed by a paced, endless MP3 stream.
            data = server.audio
            offset = 0
            while not server.finished.is_set():
                size = 65536 if offset == 0 else 2048
                chunk = data[offset % len(data):][:size]
                self.wfile.write(chunk)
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
        for song in self.songs:
            song.props.thumbnail = 'generic'
        self.app.props.player = self.player
        self.app.props.window = Mock()
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), StreamHandler)
        self.server.audio = self.audio
        self.server.requests = []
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

    def test_view_is_idle_and_play_stop_is_the_only_connection_trigger(self):
        with patch('gnomemusic.views.radioview.NRJ_FRANCE', self.station):
            view = RadioView(self.app)
            fixture.spin(.2)
            self.assertEqual(self.server.requests, [])
            for _ in range(3):
                view._play_button.emit('clicked')
                self.assertTrue(fixture.spin(5, lambda: self.player.props.state == Playback.PLAYING))
                self.assertEqual(view._station_row.props.subtitle, 'Live')
                self.assertEqual(view._play_button.props.label, 'Stop')
                view._play_button.emit('clicked')
                self.assertEqual(view._play_button.props.label, 'Play')
                self.assert_disconnected()
            self.assertEqual(len(self.server.requests), 3)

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
            self.player.props.repeat_mode = RepeatMode.SONG
            self.start_radio()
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
            self.assertEqual(len(panel._entries), 2)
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
