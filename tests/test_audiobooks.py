"""Audiobooks use local MP3 fixtures, temporary catalogs and silent output."""
import gc
from array import array
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import weakref

import test_queue_audio as fixture
from gi.repository import Adw, GLib, Gst, Gtk

from gnomemusic.audiobooks import (
    BookLibrary, check_audio_match, load_transcript, prepare_import, read_json)
from gnomemusic.audiobookplayer import AudiobookPlayer
from gnomemusic.gstplayer import Playback
from gnomemusic.mpris import MPRIS
from gnomemusic.musiclogger import MusicLogger
from gnomemusic.player import RepeatMode
from gnomemusic.radio import RadioStation
from gnomemusic.views.audiobooksview import AudiobooksView
from gnomemusic.widgets.chapterpanel import ChapterPanel
from gnomemusic.widgets.playertoolbar import PlayerToolbar


def document(audio='book.mp3', count=3):
    return {
        'title': 'A Book · Éléonore', 'language': 'fr', 'audioFile': audio,
        'chapters': [
            {'title': 'Part One', 'level': 'part', 'start': 0.4},
            {'title': 'Chapter One', 'level': 'chapter', 'start': 0.4},
            {'title': 'Chapter Two', 'start': 2.0}],
        'segments': [
            {'id': f'segment-{index}', 'start': 0.4 + index * 0.8,
             'text': f'This is passage {index}: <b>plain text</b>.'}
            for index in range(count)]}


class AudiobookFormatTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.audio = self.root / 'book.mp3'
        self.audio.write_bytes(b'Fixture; parser does not decode audio')
        self.path = self.root / 'book.json'

    def write(self, data):
        self.path.write_text(json.dumps(data), encoding='utf-8')
        return self.path

    def test_existing_format_unicode_chapters_and_timing(self):
        transcript = load_transcript(self.write(document()))
        self.assertEqual(transcript.title, 'A Book · Éléonore')
        self.assertEqual(transcript.segment_at(0), -1)
        self.assertEqual(transcript.segment_at(.4), 0)
        self.assertEqual(transcript.segment_at(1.19), 0)
        self.assertEqual(transcript.segment_at(2.1), 2)
        self.assertEqual(transcript.chapter_at(.4), 1)
        self.assertEqual(transcript.chapter_at(3), 2)
        book, warning = prepare_import(self.path)
        self.assertEqual(book.audio, str(self.audio))
        self.assertEqual(book.transcript, str(self.path))
        self.assertFalse(warning)

    def test_mp3_alone_and_broken_or_optional_sidecar(self):
        book, warning = prepare_import(self.audio)
        self.assertEqual(book.title, 'book')
        self.assertEqual(book.transcript, '')
        self.path.write_text('{invalid')
        book, warning = prepare_import(self.audio)
        self.assertTrue(warning)
        self.assertEqual(book.audio, str(self.audio))
        self.write({'chapters': [], 'segments': []})
        book, warning = prepare_import(self.audio)
        self.assertFalse(warning)
        self.assertEqual(book.transcript, str(self.path))

    def test_reject_invalid_timing_and_shapes(self):
        for value in (float('nan'), float('inf'), -1, True, '1', None,
                      10 ** 1000):
            with self.subTest(value=value):
                data = document()
                data['segments'][0]['start'] = value
                with self.assertRaises(ValueError):
                    load_transcript(self.write(data))
        for changes in ({'segments': {}}, {'chapters': 'wrong'},
                        {'segments': [1]}, {'title': None},
                        {'segments': [{'start': 0, 'text': ''}]}):
            with self.subTest(changes=changes):
                with self.assertRaises(ValueError):
                    load_transcript(self.write(document() | changes))
        data = document()
        data['segments'].reverse()
        with self.assertRaises(ValueError):
            load_transcript(self.write(data))

    def test_audio_association_missing_wrong_and_remote(self):
        for audio in ('missing.mp3', 'https://example.com/book.mp3',
                      '/absolute.mp3', ''):
            with self.subTest(audio=audio):
                with self.assertRaises(ValueError):
                    prepare_import(self.write(document(audio)))
        other = self.root / 'other.mp3'
        other.touch()
        transcript = load_transcript(self.write(document('other.mp3')))
        with self.assertRaises(ValueError):
            check_audio_match(self.audio, self.path, transcript)
        book, warning = prepare_import(self.audio)
        self.assertTrue(warning)
        self.assertEqual(book.title, 'book')

    def test_bounded_reads_and_nonregular_files(self):
        self.path.write_bytes(b' ' * 1000)
        with self.assertRaises(ValueError):
            read_json(self.path, 100)
        fifo = self.root / 'fifo.json'
        os.mkfifo(fifo)
        with self.assertRaises(ValueError):
            read_json(fifo)

    def test_catalog_resume_duplicate_import_and_remove_keep_files(self):
        library = BookLibrary(self.root / 'catalog.json')
        book, _ = prepare_import(self.audio)
        library.add(book)
        book.position, book.duration = 123.45, 3600.
        library.save()
        identity = book.id
        self.write(document())
        updated, _ = prepare_import(self.path)
        self.assertIs(library.add(updated), book)
        self.assertEqual(book.position, 123.45)
        self.assertEqual(len(library.books), 1)
        restored = BookLibrary(library.path).books[0]
        self.assertEqual(restored.id, identity)
        self.assertEqual(restored.position, 123.45)
        self.assertEqual(restored.transcript, str(self.path))
        library.remove(book)
        self.assertTrue(self.audio.exists())
        self.assertTrue(self.path.exists())
        self.assertFalse(BookLibrary(library.path).books)


class AudiobookPlaybackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.QueueAudioTests.setUpClass.__func__(cls)
        cls.mp3 = Path(cls.temp.name) / 'book.mp3'
        subprocess.run([
            'ffmpeg', '-loglevel', 'error', '-y', '-f', 'lavfi',
            '-i', 'sine=frequency=250:sample_rate=22050:duration=12',
            '-codec:a', 'libmp3lame', '-b:a', '64k', str(cls.mp3)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def setUp(self):
        fixture.QueueAudioTests.setUp(self)
        self.app.props.coregrilo.get_song_art = (
            lambda song, *args: setattr(song.props, 'thumbnail', 'generic'))
        self.state = tempfile.TemporaryDirectory()
        self.addCleanup(self.state.cleanup)
        self.catalog = Path(self.state.name) / 'catalog.json'
        self.folder = Path(self.state.name) / 'books'
        self.folder.mkdir()
        (self.folder / 'book.mp3').symlink_to(self.mp3)
        self.player._audiobooks = AudiobookPlayer(self.player, self.catalog, self.folder)
        self.book, _ = prepare_import(self.mp3)
        self.player.audiobooks.library.add(self.book)
        self.app.props.player = self.player
        self.app.props.window = SimpleNamespace(show_toast=Mock())

    def tearDown(self):
        fixture.QueueAudioTests.tearDown(self)

    def start_book(self, position=None):
        self.player.play_audiobook(self.book, position)
        self.assertTrue(fixture.spin(3, lambda:
            self.player.props.state == Playback.PLAYING
            and self.player.props.duration > 0))
        if position:
            self.assertTrue(fixture.spin(2, lambda:
                self.player.get_position() >= position - .15))

    def test_mp3_without_json_seek_volume_pause_resume_and_restart(self):
        self.start_book(3)
        self.assertIsNone(self.player.props.current_song)
        self.assertIs(self.player.props.audiobook, self.book)
        self.assertEqual(self.player._gst_player._timer, 0)
        self.assertIsNone(self.player._gst_player._pending)
        self.player.set_volume(.25)
        self.assertAlmostEqual(
            self.player._gst_player._active._player.props.volume, .25)
        self.player.set_position(5)
        self.assertTrue(fixture.spin(2, lambda:
            self.player.get_position() >= 4.95))
        self.player.pause()
        self.assertTrue(fixture.spin(2, lambda:
            self.player.props.state == Playback.PAUSED))
        saved = BookLibrary(self.catalog).books[0]
        self.assertGreaterEqual(saved.position, 4.9)
        self.player.close()
        # A new controller reads the on-disk checkpoint, not the old object.
        self.player._audiobooks = AudiobookPlayer(self.player, self.catalog, self.folder)
        restored = self.player.audiobooks.library.books[0]
        self.player.play_audiobook(restored)
        self.assertTrue(fixture.spin(3, lambda:
            self.player.props.state == Playback.PLAYING
            and self.player.get_position() >= 4.9))

    def test_speed_menu_pause_seek_persistence_and_music_reset(self):
        toolbar = PlayerToolbar()
        toolbar.props.player = self.player
        self.assertFalse(toolbar._book_speed.props.visible)
        self.start_book(3)
        self.player.pause()
        self.assertTrue(fixture.spin(2, lambda: self.player.props.state == Playback.PAUSED))
        self.assertTrue(toolbar._book_speed.props.visible)
        toolbar._book_speed._action.activate(GLib.Variant('d', 1.5))
        self.assertTrue(fixture.spin(2, lambda: not self.player._gst_player._active._seek))
        self.assertEqual(toolbar._book_speed.props.label, '1.5×')
        self.assertEqual(self.player.props.playback_rate, 1.5)
        self.assertEqual(self.player.props.state, Playback.PAUSED)
        self.assertAlmostEqual(self.player.get_position(), 3, delta=.15)
        self.player.set_position(5)
        self.assertTrue(fixture.spin(2, lambda: not self.player._gst_player._active._seek))
        self.assertAlmostEqual(self.player.get_position(), 5, delta=.05)
        self.assertEqual(self.player.props.state, Playback.PAUSED)
        mpris = MPRIS.__new__(MPRIS)
        mpris._player = self.player
        props = mpris._get_all(MPRIS.MEDIA_PLAYER2_PLAYER_IFACE)
        self.assertEqual(props['Rate'].unpack(), 1.5)
        self.assertEqual(props['MinimumRate'].unpack(), .5)
        self.assertEqual(props['MaximumRate'].unpack(), 2.)
        mpris._set(MPRIS.MEDIA_PLAYER2_PLAYER_IFACE, 'Rate', .75)
        self.assertEqual(toolbar._book_speed.props.label, '0.75×')
        self.player.play_queue_position(0)
        self.assertTrue(fixture.spin(2, lambda: self.player.props.state == Playback.PLAYING))
        self.assertFalse(toolbar._book_speed.props.visible)
        self.assertEqual(self.player.props.playback_rate, 1.)
        self.assertTrue(all(deck._tempo is None for deck in self.player._gst_player._decks))
        self.player._audiobooks = AudiobookPlayer(self.player, self.catalog, self.folder)
        self.start_book(0)
        self.assertEqual(self.player.props.playback_rate, .75)
        self.assertEqual(self.player.audiobooks.speed, .75)

    def test_speed_advances_media_time_and_reader_at_slow_and_fast_rates(self):
        self.book.transcript = str(self.folder / 'book.json')
        Path(self.book.transcript).write_text(json.dumps(document(count=12)))
        view = AudiobooksView(self.app)
        window = Gtk.Window(child=view)
        window.present()
        try:
            view.open_book(self.book)
            self.assertTrue(fixture.spin(3, lambda: view._transcript is not None))
            self.player.play_audiobook(self.book)
            for rate in (.5, 2.):
                with self.subTest(rate=rate):
                    self.assertTrue(self.player.audiobooks.set_speed(rate))
                    self.player.set_position(3)
                    self.assertTrue(fixture.spin(3, lambda:
                        not self.player._gst_player._active._seek
                        and not self.player.audiobooks._resume_pending))
                    start = self.player.get_position()
                    clock = time.monotonic()
                    fixture.spin(.65)
                    elapsed = time.monotonic() - clock
                    self.assertAlmostEqual(self.player.get_position() - start,
                                           elapsed * rate, delta=.15)
                    self.player.pause()
                    self.assertTrue(fixture.spin(2, lambda: self.player.props.state == Playback.PAUSED))
                    view._update_position()
                    self.assertEqual(view._active,
                        view._transcript.segment_at(self.player.get_position()))
                    self.assertAlmostEqual(BookLibrary(self.catalog).books[0].position,
                                           self.player.get_position(), delta=.15)
                    self.player.play_audiobook(self.book)
        finally:
            window.destroy()

    def test_speed_keeps_decoded_voice_pitch(self):
        sink = Gst.ElementFactory.make('appsink')
        sink.props.caps = Gst.Caps.from_string(
            'audio/x-raw,format=S16LE,rate=8000,channels=1,layout=interleaved')
        sink.props.sync = False
        sink.props.max_buffers = 2
        self.player._gst_player._active._player.props.audio_sink = sink
        completed = []
        self.player.connect('seek-finished', lambda *_: completed.append(True))
        for rate in (.5, 2.):
            with self.subTest(rate=rate):
                self.player.stop()
                completed.clear()
                self.assertTrue(self.player.audiobooks.set_speed(rate))
                self.player.play_audiobook(self.book, 2)
                self.assertTrue(fixture.spin(3, lambda: bool(completed)))
                samples = array('h')
                while len(samples) < 10000:
                    sample = sink.emit('try-pull-sample', Gst.SECOND)
                    self.assertIsNotNone(sample)
                    buffer = sample.get_buffer()
                    samples.frombytes(buffer.extract_dup(0, buffer.get_size()))
                if sys.byteorder != 'little':
                    samples.byteswap()
                # Measure steady speech pitch after the native overlap and
                # MP3 decoder have settled following the flushing rate seek.
                samples = samples[2000:10000]
                crossings = [n-a/(b-a) for n, (a, b) in
                             enumerate(zip(samples, samples[1:])) if a < 0 <= b]
                frequency = (len(crossings)-1)*8000/(crossings[-1]-crossings[0])
                self.assertAlmostEqual(frequency, 250., delta=2.)

    def test_invalid_speed_and_failed_rate_change_keep_existing_setting(self):
        self.start_book()
        for value in (0, -.5, 3, float('nan'), float('inf')):
            self.assertFalse(self.player.audiobooks.set_speed(value))
        with patch.object(self.player._gst_player, 'set_playback_rate', return_value=False):
            self.assertFalse(self.player.audiobooks.set_speed(2.))
        self.assertEqual(self.player.audiobooks.speed, 1.)
        self.assertEqual(self.player.props.playback_rate, 1.)
        self.assertEqual(self.player.props.state, Playback.PLAYING)
        self.assertTrue(self.player.audiobooks.set_speed(1.25))
        self.assertEqual(self.player.props.audiobook_status, '')

    def test_missing_tempo_filter_falls_back_to_normal_playback(self):
        self.player.audiobooks.set_speed(1.5)
        with patch('gnomemusic.gstplayer.Gst.ElementFactory.make', return_value=None):
            self.start_book()
        self.assertEqual(self.player.props.playback_rate, 1.)
        self.assertEqual(self.player.audiobooks.speed, 1.)
        self.assertIn('normal speed', self.player.props.audiobook_status)
        self.assertIsNone(self.player._gst_player._active._tempo)
        self.assertTrue(fixture.spin(2, lambda: self.player.get_position() > .1))

    def test_music_queue_survives_book_radio_and_music_switches(self):
        fixture.QueueAudioTests.start(self)
        fixture.spin(.3)
        original = self.player.get_position()
        queue = self.player.queue_songs()
        self.start_book(2)
        queued = self.player.enqueue(self.songs[1])
        self.assertIs(self.player.props.audiobook, self.book)
        self.player.play_radio(RadioStation('local', 'Local fixture', self.uri[1]))
        self.assertTrue(fixture.spin(2, lambda:
            self.player.props.state == Playback.PLAYING))
        self.assertIsNone(self.player.props.audiobook)
        self.start_book()
        self.assertFalse(self.player.props.radio_mode)
        self.player.resume_music()
        self.assertTrue(fixture.spin(2, lambda:
            self.player.props.current_song is queue[0]
            and self.player.props.state == Playback.PLAYING
            and self.player.get_position() >= original - .1))
        self.assertEqual(self.player.queue_songs(), [queue[0], queued] + queue[1:])
        self.assertEqual(self.player.manual_queue_songs(), [queued])
        self.assertIsNone(self.player.props.audiobook)
        self.assertFalse(self.player._gst_player._sequential)
        self.assertFalse(self.player._gst_player._active._accurate_seek)

    def test_mp3_seek_audio_matches_time_after_resume_and_repeated_jumps(self):
        # A chirp encodes time in its frequency: f(t) = 100 + 2*t Hz.
        # Check decoded samples, not position queries: an approximate MP3
        # seek can report the requested time while playing different audio.
        path = Path(self.state.name) / 'chirp.mp3'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i',
            'aevalsrc=0.3*sin(2*PI*(100*t+t*t)):s=44100:d=300',
            '-ac', '1', '-codec:a', 'libmp3lame', '-b:a', '64k',
            str(path)], check=True)
        book, _ = prepare_import(path)
        self.player.audiobooks.library.add(book)
        sink = Gst.ElementFactory.make('appsink')
        sink.props.caps = Gst.Caps.from_string(
            'audio/x-raw,format=S16LE,rate=8000,channels=1,layout=interleaved')
        sink.props.sync = False
        sink.props.max_buffers = 2
        self.player._gst_player._active._player.props.audio_sink = sink
        completed = []
        self.player.connect('seek-finished', lambda *args: completed.append(True))
        for index, target in enumerate((211.25, 73.7, 290.4)):
            with self.subTest(target=target):
                completed.clear()
                if index == 0:
                    book.position = target
                    self.player.play_audiobook(book)
                else:
                    self.player.set_position(target)
                self.assertTrue(fixture.spin(3, lambda: bool(completed)))
                samples = array('h')
                first_pts = None
                while len(samples) < 8000:
                    sample = sink.emit('try-pull-sample', Gst.SECOND)
                    self.assertIsNotNone(sample)
                    buffer = sample.get_buffer()
                    if first_pts is None:
                        first_pts = buffer.pts / Gst.SECOND
                    samples.frombytes(buffer.extract_dup(0, buffer.get_size()))
                if sys.byteorder != 'little':
                    samples.byteswap()
                samples = samples[:8000]
                crossings = [
                    n - a / (b - a)
                    for n, (a, b) in enumerate(zip(samples, samples[1:]))
                    if a < 0 <= b]
                self.assertGreater(len(crossings), 100)
                frequency = ((len(crossings) - 1) * 8000
                             / (crossings[-1] - crossings[0]))
                midpoint = (crossings[-1] + crossings[0]) / (2 * 8000)
                decoded_time = (frequency - 100) / 2 - midpoint
                self.assertAlmostEqual(first_pts, target, delta=.03)
                # Allow encoder delay / one MP3 frame, not seconds of drift.
                self.assertAlmostEqual(decoded_time, target, delta=.08)

    def test_eos_ignores_music_repeat_and_never_starts_queue(self):
        self.player.audiobooks.set_speed(2.)
        self.player.props.repeat_mode = RepeatMode.ALL
        self.app.props.settings.set_double('crossfade-seconds', 4.)
        # Observe startup before the short ending; under load, EOS can arrive
        # before a test polling for PLAYING after a near-end resume sees it.
        self.start_book()
        self.player.set_position(11.6)
        self.assertTrue(fixture.spin(3, lambda:
            self.player.props.state == Playback.STOPPED))
        self.assertTrue(self.book.finished)
        self.assertEqual(self.book.position, 0)
        self.assertIsNone(self.player.props.current_song)
        self.assertTrue(BookLibrary(self.catalog).books[0].finished)
        self.start_book()
        self.assertFalse(self.book.finished)
        self.assertLess(self.player.get_position(), 1)

    def test_missing_mp3_is_recoverable_and_keeps_queue(self):
        self.book.audio += '.missing'
        self.player.play_audiobook(self.book)
        self.assertEqual(self.player.props.state, Playback.STOPPED)
        self.assertIn('not found', self.player.props.audiobook_status)
        self.assertEqual(len(self.player.queue_songs()), 3)
        self.book.audio = str(self.mp3)
        self.start_book()
        self.assertFalse(self.player.props.audiobook_status)

    def test_unreadable_audio_and_progress_write_failure_do_not_crash(self):
        invalid = Path(self.state.name) / 'invalid.mp3'
        invalid.write_bytes(b'This is not audio.')
        broken, _ = prepare_import(invalid)
        self.player.audiobooks.library.add(broken)
        self.player.play_audiobook(broken)
        self.assertTrue(fixture.spin(3, lambda:
            'Unable to play' in self.player.props.audiobook_status))
        self.assertEqual(self.player.props.state, Playback.STOPPED)
        self.start_book(2)
        self.player._log = MusicLogger()
        with patch.object(self.player.audiobooks.library, 'save',
                          side_effect=OSError('Storage fixture unavailable')):
            self.player.pause()
            self.assertTrue(fixture.spin(2, lambda:
                self.player.props.state == Playback.PAUSED))
            self.assertIn('Unable to save', self.player.props.audiobook_status)

    def test_rapid_text_load_cancel_and_replacement_release_old_book(self):
        path = self.folder / 'text.json'
        path.write_text(json.dumps(document('', 3000)))
        self.book.transcript = str(path)
        view = AudiobooksView(self.app)
        self.assertFalse(view._built)
        self.assertEqual(view._timer, 0)
        host = Gtk.Window(child=view)
        try:
            host.present()
            for _ in range(5):
                view.open_book(self.book)
                view._back()
            fixture.spin(.2)
            self.assertIsNone(view._transcript)
            self.assertIsNone(view._book)
            self.assertIsNone(view._job)
            view.open_book(self.book)
            self.assertTrue(fixture.spin(3, lambda: view._transcript is not None))
            previous = weakref.ref(view._transcript)
            view._load_text(path)
            self.assertTrue(fixture.spin(3, lambda: view._job is None))
            gc.collect()
            self.assertTrue(previous() is None)
        finally:
            host.destroy()

    def test_toolbar_and_mpris_treat_book_as_seekable_not_music(self):
        toolbar = PlayerToolbar()
        toolbar.props.player = self.player
        toolbar.setup_song_controls(self.app)
        self.start_book()
        self.assertEqual(toolbar._title_label.props.label, self.book.title)
        self.assertFalse(toolbar._cover_button.get_sensitive())
        self.assertTrue(toolbar.scale_and_timer.props.visible)
        self.assertFalse(toolbar._song_controls.props.visible)
        self.assertFalse(toolbar._repeat_button.props.visible)
        self.assertFalse(toolbar._shuffle_button.props.visible)
        self.assertTrue(toolbar._prev_button.props.sensitive)
        self.assertEqual(toolbar._prev_button.props.tooltip_text,
                         'Back 15 Seconds')
        mpris = MPRIS.__new__(MPRIS)
        mpris._player = self.player
        props = mpris._get_all(MPRIS.MEDIA_PLAYER2_PLAYER_IFACE)
        self.assertTrue(props['CanPlay'].unpack())
        self.assertTrue(props['CanSeek'].unpack())
        self.assertEqual(props['Metadata'].unpack()['xesam:title'], self.book.title)
        self.assertIn('/Audiobook/', mpris._get_song_dbus_path())
        self.player.play_queue_position(0)
        self.assertTrue(fixture.spin(2, lambda:
            self.player.props.state == Playback.PLAYING))
        self.assertTrue(toolbar._repeat_button.props.visible)
        self.assertTrue(toolbar._shuffle_button.props.visible)
        self.assertEqual(toolbar._title_label.props.label, 'Song 0')

    def test_folder_book_uses_toolbar_and_live_text_keeps_playing(self):
        toolbar = PlayerToolbar()
        toolbar.props.player = self.player
        toolbar.setup_song_controls(self.app)
        view = AudiobooksView(self.app)
        host = Gtk.Window(child=view, default_width=900, default_height=650)
        try:
            host.present()
            self.assertTrue(fixture.spin(3, lambda:
                view._folder_library and view._folder_library._job is None))
            view.open_book(self.book)
            self.assertTrue(fixture.spin(3, lambda:
                self.player.props.state == Playback.PAUSED
                and self.player.props.duration > 0))
            self.assertEqual(view._timer, 0)
            self.assertEqual(toolbar._title_label.props.label, self.book.title)
            toolbar._play_button.emit('clicked')
            self.assertTrue(fixture.spin(2, lambda:
                self.player.props.state == Playback.PLAYING))
            path = self.folder / 'book.json'
            path.write_text(json.dumps(document()))
            self.assertTrue(fixture.spin(4, lambda: view._transcript is not None))
            self.assertEqual(self.player.props.state, Playback.PLAYING)
            self.assertEqual(self.book.title, 'A Book · Éléonore')
            path.unlink()
            self.assertTrue(fixture.spin(4, lambda: view._transcript is None))
            self.assertEqual(self.player.props.state, Playback.PLAYING)
            toolbar._play_button.emit('clicked')
            self.assertTrue(fixture.spin(2, lambda:
                self.player.props.state == Playback.PAUSED))
            self.assertGreater(self.book.position, 0)
            watcher = view._folder_library
            host.set_visible(False)
            self.assertFalse(watcher._monitors)
            self.assertIsNone(watcher._job)
            self.assertEqual(watcher._timer, 0)
        finally:
            host.destroy()

    def test_reader_sync_chapters_bounded_rows_and_unmap_cleanup(self):
        path = self.folder / 'text.json'
        data = document('', 9840)
        path.write_text(json.dumps(data))
        self.book.transcript = str(path)
        view = AudiobooksView(self.app)
        host = Gtk.Window(child=view, default_width=900, default_height=650)
        try:
            host.present()
            fixture.spin(.1)
            view.open_book(self.book)
            self.assertTrue(fixture.spin(3, lambda: view._transcript is not None))
            self.assertEqual(len(view._transcript.segments), 9840)
            self.assertLess(len(view._rows), 250)
            self.assertEqual(view._active, -1)
            self.start_book(2.1)
            self.assertTrue(fixture.spin(2, lambda: view._active == 2))
            self.assertIn('current-passage', view._rows[2].get_css_classes())
            self.assertGreater(view._timer, 0)
            view.play_chapter(1)
            self.assertTrue(fixture.spin(2, lambda:
                .35 <= self.player.get_position() < 1.))
            self.assertTrue(view._follow.props.active)
            view._manual_scroll()
            self.assertFalse(view._follow.props.active)
            self.player.pause()
            self.assertTrue(fixture.spin(2, lambda: view._timer == 0))
            transcript_ref = weakref.ref(view._transcript)
            host.set_visible(False)
            fixture.spin(.1)
            gc.collect()
            self.assertIsNone(view._transcript)
            self.assertTrue(transcript_ref() is None)
            self.assertEqual(view._timer, 0)
            host.present()
            self.assertTrue(fixture.spin(3, lambda: view._transcript is not None))
            self.assertLess(len(view._rows), 250)
            view._back()
            self.assertIsNone(view._transcript)
        finally:
            host.destroy()

    def test_live_covers_preserve_audio_text_progress_and_music_art(self):
        from test_audiobookart import write_cover
        path = self.folder / 'cover.jpg'
        write_cover(path)
        (self.folder / 'book.json').write_text(json.dumps(document()))
        toolbar = PlayerToolbar()
        toolbar.props.player = self.player
        toolbar.props.revealed = True
        toolbar.setup_song_controls(self.app)
        view = AudiobooksView(self.app)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.append(view)
        box.append(toolbar)
        host = Gtk.Window(child=box, default_width=1000, default_height=700)
        try:
            host.present()
            self.assertTrue(fixture.spin(4, lambda: self.book.cover == str(path)))
            identity = self.book.id
            view.open_book(self.book)
            self.assertTrue(fixture.spin(4, lambda:
                toolbar._book_cover and toolbar._book_cover._texture is not None
                and view._transcript is not None))
            transcript = view._transcript
            self.start_book(1)
            old = toolbar._book_cover._texture
            write_cover(path, color=0xa83244ff)
            self.assertTrue(fixture.spin(4, lambda:
                toolbar._book_cover._texture is not None
                and toolbar._book_cover._texture is not old))
            self.assertIs(view._transcript, transcript)
            self.assertEqual(self.player.props.state, Playback.PLAYING)
            path.write_bytes(b'broken cover')
            self.assertTrue(fixture.spin(4, lambda:
                toolbar._book_cover._texture is None
                and toolbar._book_cover._loaded))
            self.assertIs(view._transcript, transcript)
            self.assertEqual(self.player.props.state, Playback.PLAYING)
            # The shelf also refreshes the currently playing cover when
            # there is no open reader book.
            view._back()
            path.unlink()
            png = self.folder / 'cover.png'
            write_cover(png, 'png')
            self.assertTrue(fixture.spin(4, lambda:
                self.book.cover == str(png)
                and toolbar._book_cover._texture is not None))
            self.assertEqual(self.book.id, identity)
            self.assertGreater(self.player.get_position(), 1)
            png.unlink()
            self.assertTrue(fixture.spin(4, lambda:
                self.book.cover == '' and toolbar._book_cover._texture is None))
            self.assertEqual(toolbar._cover_image.props.icon_name,
                             'audio-x-generic-symbolic')
            self.assertEqual(self.player.props.state, Playback.PLAYING)
            self.player.play_queue_position(0)
            self.assertTrue(fixture.spin(2, lambda:
                self.player.props.audiobook is None))
            self.assertIsNone(toolbar._book_cover._source)
            self.assertIs(toolbar._cover_image.props.paintable,
                          toolbar._cover_paintable)
            self.assertGreater(BookLibrary(self.catalog).books[0].position, 1)
        finally:
            host.destroy()

    def test_chapter_sidebar_reveals_resume_and_releases_hidden_rows(self):
        data = document()
        data['chapters'] = [
            {'start': index / 200, 'title': f'Chapter {index}'}
            for index in range(2000)]
        path = self.folder / 'text.json'
        path.write_text(json.dumps(data))
        self.book.transcript = str(path)
        self.book.position = 8
        view = AudiobooksView(self.app)
        split = Adw.OverlaySplitView(content=view, show_sidebar=False)
        host = Gtk.Window(child=split, default_width=900, default_height=650)
        host._queue_split = split
        host.toggle_queue = lambda: setattr(
            split.props, 'show_sidebar', not split.props.show_sidebar)
        try:
            host.present()
            view.open_book(self.book)
            self.assertTrue(fixture.spin(3, lambda:
                view._transcript is not None and view.current_chapter == 1600))
            panel = ChapterPanel(view, host)
            split.props.sidebar = panel
            split.props.show_sidebar = True
            self.assertTrue(fixture.spin(3, lambda:
                1600 in panel._rows and panel._rows[1600].get_mapped()
                and not panel._reveal_tick and not panel._scroll._settle_tick))
            label = panel._rows[1600]
            viewport = panel._list.get_parent()
            valid, bounds = label.compute_bounds(viewport)
            self.assertTrue(valid)
            self.assertGreaterEqual(bounds.get_y(), 0)
            self.assertLessEqual(bounds.get_y() + bounds.get_height(),
                                 viewport.get_height())
            self.assertLess(len(panel._rows), 250)
            self.assertTrue(label.has_css_class('current-chapter'))
            split.props.show_sidebar = False
            self.assertIsNone(panel._model)
            self.assertFalse(panel._rows)
            self.assertEqual(panel._reveal_tick, 0)
            self.assertEqual(panel._scroll._settle_tick, 0)
            split.props.show_sidebar = True
            self.assertTrue(fixture.spin(2, lambda: panel._active == 1600))
            host.set_visible(False)
            self.assertIsNone(panel._model)
            self.assertIsNone(view._transcript)
        finally:
            host.destroy()

    def test_reader_centers_wrapped_rows_after_long_jumps_and_cancels_motion(self):
        settings = Gtk.Settings.get_default()
        self.addCleanup(setattr, settings.props, 'gtk_enable_animations',
                        settings.props.gtk_enable_animations)
        settings.props.gtk_enable_animations = True
        data = document('', 9840)
        for index, segment in enumerate(data['segments']):
            segment['text'] *= 1 + index % 5
        path = self.folder / 'wrapped.json'
        path.write_text(json.dumps(data))
        self.book.transcript = str(path)
        view = AudiobooksView(self.app)
        host = Gtk.Window(child=view, default_width=600, default_height=650)
        try:
            host.present()
            view.open_book(self.book)
            self.assertTrue(fixture.spin(3, lambda: view._transcript is not None))
            scroll = view._reader_scroll
            self.player.audiobooks.leave()
            for index in (4000, 9000, 20):
                self.book.position = data['segments'][index]['start']
                view._update_position()
                self.assertTrue(fixture.spin(2, lambda: scroll._settle_tick == 0))
                fixture.spin(.05)
                self.assertEqual(view._active, index)
                self.assertIn(index, view._rows)
                self.assertTrue(view._rows[index].get_mapped())
                self.assertAlmostEqual(scroll._adjustment.get_value(),
                                       scroll._target(index), delta=4)
                self.assertEqual(scroll._settle_tick, 0)
                self.assertLess(len(view._rows), 250)
                # Follow several sentences after each deep jump. Gtk can
                # change the adjustment origin as it measures nearby rows.
                # A cached, unmapped label may still have a plausible old
                # allocation, so verify the actual displayed row as well.
                for following in range(index + 1, index + 5):
                    scroll.scroll_to(following, animate=True)
                    self.assertTrue(fixture.spin(2, lambda:
                        scroll._animation.get_state()
                        != Adw.AnimationState.PLAYING
                        and scroll._settle_tick == 0))
                    fixture.spin(.05)
                    self.assertTrue(view._rows[following].get_mapped())
                    self.assertAlmostEqual(
                        scroll._adjustment.get_value(),
                        scroll._target(following), delta=4)
                # Include a previously laid-out row now hidden in GTK's
                # cache; it must not be used as a screen-space destination.
                for cached, label in view._rows.items():
                    if not label.get_mapped():
                        self.assertIsNone(scroll._target(cached))
            scroll.scroll_to(20)
            self.assertTrue(fixture.spin(2, lambda: scroll._settle_tick == 0))
            settings = Gtk.Settings.get_default()
            previous = settings.props.gtk_enable_animations
            try:
                settings.props.gtk_enable_animations = True
                scroll.scroll_to(21, animate=True)
                fixture.spin(.05)
                self.assertEqual(scroll._animation.get_state(),
                                 Adw.AnimationState.PLAYING)
                view._manual_scroll()
                stopped = scroll._adjustment.get_value()
                fixture.spin(.4)
                self.assertAlmostEqual(scroll._adjustment.get_value(), stopped)
                settings.props.gtk_enable_animations = False
                scroll.scroll_to(22, animate=True)
                fixture.spin(.05)
                self.assertAlmostEqual(scroll._adjustment.get_value(),
                                       scroll._target(22), delta=4)
            finally:
                settings.props.gtk_enable_animations = previous
            scroll.scroll_to(6000)
            host.set_visible(False)
            self.assertEqual(scroll._settle_tick, 0)
            self.assertNotEqual(scroll._animation.get_state(),
                                Adw.AnimationState.PLAYING)
        finally:
            host.destroy()

    def test_invalid_json_does_not_interrupt_audio_and_can_be_replaced(self):
        path = self.folder / 'broken.json'
        path.write_text('{bad')
        self.book.transcript = str(path)
        view = AudiobooksView(self.app)
        host = Gtk.Window(child=view)
        try:
            host.present()
            view.open_book(self.book)
            self.start_book(2)
            self.assertTrue(fixture.spin(2, lambda: view._job is None))
            self.assertIsNone(view._transcript)
            self.assertEqual(self.player.props.state, Playback.PLAYING)
            self.assertIn('still listen', view._notice.props.label)
            path.write_text(json.dumps(document('')))
            view._load_text(path)
            self.assertTrue(fixture.spin(2, lambda: view._transcript is not None))
            self.assertEqual(self.player.props.state, Playback.PLAYING)
            self.assertGreaterEqual(self.player.get_position(), 2)
            self.assertTrue(fixture.spin(3, lambda:
                BookLibrary(self.catalog).books[0].title == 'A Book · Éléonore'))
        finally:
            host.destroy()

    def test_real_application_offline_import_and_shutdown(self):
        import sys
        result = subprocess.run([
            sys.executable,
            str(Path(__file__).with_name('check_audiobook_lifecycle.py')),
            str(self.mp3)], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('Audiobook application shutdown passed', result.stdout)
