"""Integration checks using real GTK models and silent GStreamer output.

Run after ./run-local --build-only:
GSETTINGS_BACKEND=memory GSETTINGS_SCHEMA_DIR=$PWD/.local-build \
  /usr/bin/python3 -m unittest discover -s tests -v
"""
import logging
import gc
from array import array
import math
import os
import random
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import wave
import weakref

os.environ['GSETTINGS_BACKEND'] = 'memory'
os.environ.setdefault('GSETTINGS_SCHEMA_DIR', str(Path(__file__).resolve().parents[1] / '.local-build'))
import gi
gi.require_versions({'Gtk': '4.0', 'Adw': '1', 'Gst': '1.0', 'Grl': '0.3'})
from gi.repository import Adw, Gdk, Gio, GLib, Graphene, Grl, Gst, Gtk
Adw.init()
Gst.init(None)
Grl.init(None)
CALLBACK_ERRORS = []
sys.excepthook = lambda *error: CALLBACK_ERRORS.append(error)
Gio.resources_register(Gio.Resource.load(str(Path(os.environ['GSETTINGS_SCHEMA_DIR']) / 'org.gnome.Music.gresource')))
from gnomemusic.coresong import CoreSong
from gnomemusic.coremodel import CoreModel
from gnomemusic.search import Search
from gnomemusic.gstplayer import Playback
from gnomemusic.player import Player, RepeatMode
from gnomemusic.widgets.songwidget import SongWidget
from gnomemusic.widgets.currentsongcontrols import CurrentSongControls


def spin(seconds=0, until=None):
    deadline = time.monotonic() + seconds
    context = GLib.MainContext.default()
    while True:
        while context.pending():
            context.iteration(False)
        if until and until():
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(.005)


class QueueAudioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.uri = []
        for index in range(3):
            path = Path(cls.temp.name) / f'{index}.wav'
            with wave.open(str(path), 'wb') as output:
                output.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
                data = b''.join(struct.pack('<h', int(2000 * math.sin(2*math.pi*(220+index*220)*n/16000))) for n in range(48000))
                output.writeframes(data)
            cls.uri.append(path.as_uri())

    def setUp(self):
        CALLBACK_ERRORS.clear()
        settings = Gio.Settings.new('org.gnome.Music')
        for key in ('repeat', 'crossfade-seconds', 'equalizer-enabled', 'equalizer-bands', 'equalizer-preamp', 'replaygain', 'volume', 'muted', 'audiobook-speed'):
            settings.reset(key)
        store = Gio.ListStore.new(CoreSong)
        ordered = Gtk.SortListModel.new(store, None)
        recent = Gtk.SliceListModel.new(ordered, 0, 20)
        self.detached = 0
        def detach():
            self.detached += 1
        coremodel = SimpleNamespace(props=SimpleNamespace(playlist=store,
            playlist_sort=ordered, recent_playlist=recent, recent_playlist_size=10),
            detach_playback_queue=detach)
        self.app = SimpleNamespace(props=SimpleNamespace(
            settings=settings, coremodel=coremodel,
            coregrilo=SimpleNamespace(writeback_tracker=lambda *args: None),
            log=logging.getLogger('music-test')))
        self.player = Player(self.app)
        for deck in self.player._gst_player._decks:
            sink = Gst.ElementFactory.make('fakesink')
            sink.props.sync = True
            deck._player.props.audio_sink = sink
        self.songs = []
        for index, uri in enumerate(self.uri):
            media = Grl.Media.audio_new()
            media.set_id(str(index))
            media.set_source('test')
            media.set_url(uri)
            media.set_title(f'Song {index}')
            media.set_artist('Test artist')
            media.set_album('Test album')
            media.set_duration(3)
            song = CoreSong(self.app, media)
            song.props.validation = CoreSong.Validation.SUCCEEDED
            song.props.state = SongWidget.State.UNPLAYED
            self.songs.append(song)
        store.splice(0, 0, self.songs)

    def tearDown(self):
        self.player.close()
        spin(.08)
        self.assertEqual(CALLBACK_ERRORS, [], str(CALLBACK_ERRORS))

    def start(self):
        self.player.play_queue_position(0)
        self.assertTrue(spin(2, lambda: self.player.props.state == Playback.PLAYING))

    def test_hidden_progress_bar_sleeps_and_catches_up_on_return(self):
        from gnomemusic.widgets.smoothscale import SmoothScale
        scale = SmoothScale()
        scale.props.player = self.player
        host = Gtk.Window(child=scale, default_width=320)
        self.addCleanup(host.destroy)
        host.present()
        self.start()
        self.assertTrue(spin(1, lambda: scale._timeout is not None))
        host.set_visible(False)
        self.player.notify('state')
        spin(.2)
        self.assertIsNone(scale._timeout)
        before = scale.get_value()
        host.present()
        self.assertTrue(spin(1, lambda: scale.get_value() > before))
        self.assertIsNotNone(scale._timeout)

    def _tracked_song(self, index):
        media = self.songs[index].props.media
        media.set_source('grl-tracker3-source')
        song = CoreSong(self.app, media)
        song.props.validation = CoreSong.Validation.SUCCEEDED
        song.props.state = SongWidget.State.UNPLAYED
        return song

    def _current_controls(self):
        self.app.props.player = self.player
        self.app.props.window = SimpleNamespace(show_album=Mock(), show_toast=Mock())
        return (CurrentSongControls(self.app, Gtk.PositionType.TOP),
                CurrentSongControls(self.app))

    def test_player_cover_opens_current_album_without_changing_playback(self):
        from gnomemusic.widgets.playertoolbar import PlayerToolbar
        self.app.props.player = self.player
        self.app.props.window = SimpleNamespace(show_album=Mock())
        bar = PlayerToolbar()
        bar.props.player = self.player
        bar.setup_song_controls(self.app)
        self.assertFalse(bar._cover_button.get_sensitive())
        for song in self.songs:
            song.props.thumbnail = 'generic'
        before = [id(song) for song in self.player.queue_songs()]
        self.start()
        for position in (0, 1):
            if position:
                bar.props.compact = True
                self.player.play_queue_position(position)
                self.assertTrue(spin(2, lambda: self.player.props.playing))
                self.player.pause()
                self.assertTrue(spin(2, lambda:
                    self.player.props.state == Playback.PAUSED))
            state = self.player.props.state
            self.assertTrue(bar._cover_button.get_sensitive())
            bar._cover_button.emit('clicked')
            self.app.props.window.show_album.assert_called_once_with(
                self.songs[position])
            self.app.props.window.show_album.reset_mock()
            self.assertEqual(self.player.props.position, position)
            self.assertEqual(self.player.props.state, state)
            self.assertEqual([id(song) for song in self.player.queue_songs()], before)

    def test_player_toolbar_keeps_controls_centered_with_long_titles(self):
        from gnomemusic.widgets.playertoolbar import PlayerToolbar
        self.app.props.player = self.player
        self.app.props.window = SimpleNamespace(show_album=Mock(), show_toast=Mock())
        bar = PlayerToolbar()
        bar.props.player = self.player
        bar.setup_song_controls(self.app)
        host = Gtk.Window(child=bar, default_width=850)
        try:
            self.app.props.coremodel.props.playlist.remove_all()
            queued = self.player.enqueue(self._tracked_song(0))
            queued.props.thumbnail = 'generic'
            self.start()
            bar._title_label.set_label('Long title ' * 40)
            bar._artist_label.set_label('Artist name ' * 40)
            host.present()
            self.assertTrue(spin(1, lambda: bar._revealer.get_child_revealed()))
            actions = bar._menu_box
            self.assertEqual(bar._mini_button.get_action_name(), 'app.mini-player')
            self.assertEqual(bar._mini_button.get_next_sibling(), bar._volume_control)
            self.assertEqual(actions.get_last_child(), bar._queue_button)
            self.assertEqual(bar._song_controls.get_last_child(),
                             bar._song_controls._star)
            for compact in (False, True, False):
                bar.props.compact = compact
                spin(.08)
                self.assertEqual(bar._song_info_box.get_parent(),
                                 bar._layout if compact else bar._row)
                transport = bar.buttons.compute_bounds(bar._row)[1]
                menu = actions.compute_bounds(bar._row)[1]
                self.assertLessEqual(transport.get_x() + transport.get_width(),
                                     menu.get_x())
                if not compact:
                    center = transport.get_x() + transport.get_width() / 2
                    self.assertAlmostEqual(center, bar._row.get_width() / 2, delta=1)
        finally:
            host.destroy()

    def test_current_song_star_syncs_copies_and_follows_song_changes(self):
        first, second = self._tracked_song(0), self._tracked_song(1)
        self.app.props.coremodel.props.playlist.remove_all()
        queued = self.player.enqueue(first)
        second_queued = self.player.enqueue(second)
        toolbar, sidebar = self._current_controls()
        self.assertFalse(toolbar.props.visible)
        self.start()
        self.assertIs(toolbar._song, queued)
        self.assertTrue(toolbar._star.props.visible)
        toolbar._star.props.active = True
        self.assertTrue(first.props.favorite)
        self.assertTrue(sidebar._star.props.active)
        first.props.favorite = False
        self.assertFalse(toolbar._star.props.active)
        self.assertFalse(sidebar._star.props.active)
        toolbar._menu.activate_action('songwidget.favorite', None)
        self.assertTrue(first.props.favorite)
        self.player.play_queue_position(1)
        self.assertTrue(spin(2, lambda: self.player.props.state == Playback.PLAYING))
        self.assertIs(toolbar._song, second_queued)
        self.assertIs(toolbar._menu._coresong, second_queued)
        self.assertFalse(toolbar._star.props.active)
        sidebar._star.props.active = True
        first.props.favorite = False
        self.assertTrue(toolbar._star.props.active)
        self.assertTrue(second.props.favorite)
        self.assertEqual(self.player.props.position, 1)

    def test_current_song_menu_targets_song_without_replacing_queue(self):
        toolbar, sidebar = self._current_controls()
        self.start()
        original = self.player.props.current_song
        before = [id(song) for song in self.player.queue_songs()]
        self.assertTrue(toolbar._menu.activate_action('songwidget.go_album', None))
        self.app.props.window.show_album.assert_called_once_with(original)
        with patch('gnomemusic.widgets.songwidgetmenu.PlaylistDialog') as dialog:
            self.assertTrue(sidebar._menu.activate_action('songwidget.add_playlist', None))
            self.assertIs(dialog.call_args.args[1][0], original)
            dialog.return_value.present.assert_called_once_with(self.app.props.window)
            self.player.play_queue_position(1)
            self.assertTrue(spin(2, lambda: self.player.props.state == Playback.PLAYING))
            sidebar._menu.activate_action('songwidget.add_playlist', None)
            self.assertIs(dialog.call_args.args[1][0], self.player.props.current_song)
        self.assertEqual([id(song) for song in self.player.queue_songs()], before)
        self.assertEqual(self.player.props.state, Playback.PLAYING)
        self.assertEqual(self.player.props.position, 1)

    def test_current_song_hides_star_for_sources_without_favorites(self):
        toolbar, sidebar = self._current_controls()
        self.start()
        self.assertTrue(toolbar.props.visible)
        self.assertFalse(toolbar._star.props.visible)
        self.assertFalse(toolbar._menu._favorite_action.get_enabled())
        self.player.stop()
        self.app.props.coremodel.props.playlist.remove_all()
        self.assertFalse(toolbar.props.visible)
        self.assertIsNone(toolbar._menu)
        self.assertIsNone(sidebar._star_binding)

    def test_rooted_menus_have_no_dangling_position_callbacks(self):
        env = dict(os.environ, G_DEBUG='fatal-criticals', PYTHONFAULTHANDLER='1')
        result = subprocess.run(
            [sys.executable, str(Path(__file__).with_name('check_menu_lifecycle.py'))],
            env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('Menu lifecycle passed', result.stdout)

    def test_song_context_menu_waits_for_right_button_release(self):
        from gnomemusic.widgets.songwidgetmenu import SongWidgetMenu
        self.app.props.player = self.player
        self.app.props.window = Mock()
        row = SongWidget(self.songs[0])
        row.props.menu = SongWidgetMenu(self.app, row, self.songs[0])
        rows = Gtk.ListBox()
        rows.append(row)
        host = Gtk.Window(child=rows)
        try:
            host.present()
            spin(.1)
            click = next(c for c in row.observe_controllers()
                         if isinstance(c, Gtk.GestureClick)
                         and c.props.button == 3)
            click.emit('pressed', 1, 10., 10.)
            self.assertFalse(row.props.menu.get_mapped())
            click.emit('released', 1, 10., 10.)
            self.assertTrue(row.props.menu.get_mapped())
            anchored, rect = row.props.menu.get_pointing_to()
            self.assertTrue(anchored)
            ok, point = row._menu_button.compute_point(
                row, Graphene.Point().init(rect.x, rect.y))
            self.assertTrue(ok)
            self.assertAlmostEqual(point.x, 10, delta=1)
            self.assertAlmostEqual(point.y, 10, delta=1)
            row.props.menu.popdown()
            row._menu_button.popup()
            self.assertFalse(row.props.menu.get_pointing_to()[0])
            row.props.menu.popdown()
        finally:
            host.destroy()

    def test_opening_song_menu_preserves_unchanged_menu_items(self):
        from gnomemusic.widgets.songwidgetmenu import SongWidgetMenu
        self.app.props.player = self.player
        self.app.props.window = Mock()
        song = self._tracked_song(0)
        menu = SongWidgetMenu(self.app, None, song)
        changes = []
        menu._favorite_section.connect(
            'items-changed', lambda *args: changes.append(args))
        for _ in range(3):
            menu._watch_favorite()
            menu._unwatch_favorite()
        self.assertEqual(changes, [])
        menu._watch_favorite()
        song.props.favorite = True
        self.assertTrue(menu._favorite_action.get_state().get_boolean())
        label = menu._favorite_section.get_item_attribute_value(
            0, 'label', GLib.VariantType.new('s'))
        self.assertEqual(label.get_string(), 'Unstar')
        menu._unwatch_favorite()

    def test_menu_queue_action_finishes_click_and_keeps_original_target(self):
        toolbar, _ = self._current_controls()
        self.start()
        original = self.player.props.current_song
        for action, index in [('enqueue', 1), ('play_next', 1)]:
            with self.subTest(action=action):
                toolbar._menu.props.coreobject = original
                before = self.player.queue_songs()
                toolbar._menu.activate_action('songwidget.' + action, None)
                self.assertEqual(self.player.queue_songs(), before)
                toolbar._menu.props.coreobject = self.songs[2]
                self.assertTrue(spin(1, lambda: len(self.player.queue_songs()) == len(before) + 1))
                self.assertEqual(self.player.queue_songs()[index].props.media.get_id(),
                                 original.props.media.get_id())
                self.assertIs(self.player.props.current_song, original)

    def test_playlist_playback_copy_syncs_favorite_with_library(self):
        from gnomemusic.player import PlayerPlaylist
        self.app.props.search = Search()
        coremodel = CoreModel(self.app)
        original = self._tracked_song(0)
        source = Gio.ListStore.new(CoreSong)
        source.append(original)
        coremodel._set_player_model(PlayerPlaylist.Type.PLAYLIST, source)
        copy = coremodel.props.playlist[0]
        self.assertIsNot(copy, original)
        copy.props.favorite = True
        self.assertTrue(original.props.favorite)
        original.props.favorite = False
        self.assertFalse(copy.props.favorite)

    def test_removed_song_rows_and_menus_are_released(self):
        from gnomemusic.widgets.songwidgetmenu import SongWidgetMenu
        self.app.props.player = self.player
        self.app.props.window = Mock()
        host = Gtk.ListBox()
        references = []
        for _ in range(100):
            row = SongWidget(self.songs[0], can_dnd=True)
            row.props.menu = SongWidgetMenu(self.app, row, self.songs[0])
            host.append(row)
            references.append(weakref.ref(row))
            host.remove(row)
            del row
        gc.collect()
        self.assertEqual(sum(ref() is not None for ref in references), 0)

    def test_album_widgets_are_released_while_library_survives(self):
        from gnomemusic.corealbum import CoreAlbum
        from gnomemusic.widgets.albumwidget import AlbumWidget
        self.app.props.player = self.player
        album = CoreAlbum(self.app, self.songs[0].props.media)
        album._thumbnail = 'generic'
        album._model = Gtk.SortListModel.new(Gio.ListStore(), None)
        references = []
        for _ in range(30):
            widget = AlbumWidget(self.app)
            widget.props.corealbum = album
            references.append(weakref.ref(widget))
            del widget
        gc.collect()
        self.assertEqual(sum(ref() is not None for ref in references), 0)
        album.notify('duration')

    def test_queue_order_duplicates_and_clear_do_not_interrupt(self):
        self.start()
        original = self.player.props.current_song
        duplicate = self.player.enqueue(self.songs[0], play_next=True)
        self.assertIs(self.player.queue_songs()[1], duplicate)
        self.assertIsNot(duplicate, original)
        self.player.move_queue_song(1, 3)
        self.assertIs(self.player.queue_songs()[3], duplicate)
        self.player.remove_queue_song(2)
        self.assertEqual(len(self.player.queue_songs()), 3)
        self.player.remove_queue_song(0)
        self.assertIs(self.player.props.current_song, original)
        self.player.clear_queue()
        self.assertEqual(len(self.player.queue_songs()), 1)
        self.assertEqual(self.player.props.state, Playback.PLAYING)
        self.assertFalse(self.player.props.has_next)
        self.assertGreater(self.detached, 0)

    def test_play_duplicate_selects_correct_occurrence(self):
        duplicate = self.player.enqueue(self.songs[0])
        duplicate.props.validation = CoreSong.Validation.SUCCEEDED
        self.player.play_queue_position(0)
        self.assertTrue(spin(2, lambda: self.player.props.state == Playback.PLAYING))
        self.assertEqual(self.player.props.position, 0)
        self.assertIs(self.player.props.current_song, duplicate)

    def test_queue_edits_only_splice_the_affected_rows(self):
        from gnomemusic.widgets.queuepanel import QueuePanel
        self.app.props.player = self.player
        self.app.props.window = Mock()
        for song in self.songs:
            song._thumbnail = 'generic'
        self.start()
        panel = QueuePanel(self.app, self.app.props.window)
        untouched = panel._entries[-1]
        changes = []
        store = self.app.props.coremodel.props.playlist
        store.connect('items-changed', lambda model, *args: changes.append(args))
        with patch.object(self.player, 'queue_songs', side_effect=AssertionError):
            first = self.player.enqueue(self.songs[1])
            second = self.player.enqueue(self.songs[1], play_next=True)
            self.player.move_queue_song(2, 1)
            self.assertIs(panel._entries[0].song, first)
            self.assertIs(panel._entries[1].song, second)
            self.assertIsNone(panel._entries[2].song)
            self.player.remove_queue_song(1)
            self.player.remove_queue_song(1)
        self.assertEqual(changes, [(1, 0, 1), (1, 0, 1), (1, 2, 2),
                                   (1, 1, 0), (1, 1, 0)])
        self.assertIs(panel._entries[-1], untouched)
        self.assertIsNone(panel._entries[0].song)
        self.assertEqual(self.player.manual_queue_songs(), [])
        self.assertIs(self.player.props.current_song, self.songs[0])
        self.assertIsNone(self.player.queue_edit)

    def test_mixed_edits_keep_manual_boundary_and_panel_in_sync(self):
        from gnomemusic.widgets.queuepanel import QueuePanel
        self.app.props.player = self.player
        self.app.props.window = Mock()
        for song in self.songs:
            song._thumbnail = 'generic'
        self.start()
        panel = QueuePanel(self.app, self.app.props.window)
        rng = random.Random(777)
        # Include promotion/demotion in place and removal of the last
        # automatic song, which also removes the gap from the UI.
        self.player.move_queue_song(1, 1, True)
        self.assertEqual(len(self.player.manual_queue_songs()), 1)
        self.player.move_queue_song(2, 2, True)
        self.assertTrue(all(entry.song for entry in panel._entries))
        self.player.move_queue_song(2, 2, False)
        self.assertIsNone(panel._entries[1].song)
        for _ in range(250):
            n = len(self.player.queue_songs())
            action = rng.randrange(5)
            if n < 3 or (action == 0 and n < 20):
                self.player.enqueue(rng.choice(self.songs), play_next=rng.choice([True, False]))
            elif action == 1:
                self.player.remove_queue_song(rng.randrange(1, n))
            elif action == 2 and n < 20:
                end = 1 + len(self.player.manual_queue_songs())
                manual = rng.choice((True, False))
                slot = rng.randint(1, end) if manual else rng.randint(end, n)
                self.player.enqueue_at(rng.choice(self.songs), slot, manual=manual)
            else:
                self.player.move_queue_song(rng.randrange(1, n), rng.randrange(1, n+1),
                                            rng.choice([None, True, False]))
            songs = self.player.queue_songs()[1:]
            manual = self.player.manual_queue_songs()
            self.assertEqual(list(map(id, manual)), list(map(id, songs[:len(manual)])))
            expected = [(id(s), i < len(manual)) for i, s in enumerate(songs)]
            if len(manual) < len(songs):
                expected.insert(len(manual), (id(None), True))
            self.assertEqual([(id(e.song), e.manual) for e in panel._entries], expected)
            for entry in panel._entries:
                index = panel._position(entry)
                if entry.song is None:
                    self.assertEqual(index, 1 + len(manual))
                else:
                    self.assertIs(songs[index - 1], entry.song)
        self.player.clear_queue()
        self.assertEqual(len(panel._entries), 0)

    def test_navigation_skips_failed_songs_and_stops_if_all_failed(self):
        playlist = self.player._playlist
        playlist.set_song(self.songs[0])
        self.songs[1].props.validation = CoreSong.Validation.FAILED
        self.assertIs(playlist.get_next(), self.songs[2])
        self.assertTrue(playlist.next())
        self.assertIs(playlist.props.current_song, self.songs[2])
        self.assertTrue(playlist.previous())
        self.assertIs(playlist.props.current_song, self.songs[0])
        for song in self.songs:
            song.props.validation = CoreSong.Validation.FAILED
        for mode in (RepeatMode.NONE, RepeatMode.ALL, RepeatMode.SONG):
            playlist.props.repeat_mode = mode
            self.assertIsNone(playlist.get_next())
            self.assertFalse(playlist.next())
            self.assertFalse(playlist.previous())
            self.assertIs(playlist.props.current_song, self.songs[0])

    def test_shuffle_edit_preserves_current_song_and_shuffle_mode(self):
        self.start()
        current = self.player.props.current_song
        self.player.props.repeat_mode = RepeatMode.SHUFFLE
        self.player.enqueue(self.songs[1], play_next=True)
        self.assertIs(self.player.props.current_song, current)
        self.assertEqual(self.player.props.repeat_mode, RepeatMode.SHUFFLE)
        self.assertEqual(self.player.props.state, Playback.PLAYING)

    def test_manual_queue_is_fifo_ahead_of_album_and_play_next_is_first(self):
        self.start()
        original = self.player.props.current_song
        first = self.player.enqueue(self.songs[2])
        second = self.player.enqueue(self.songs[1])
        urgent = self.player.enqueue(self.songs[0], play_next=True)
        self.assertEqual(self.player.queue_songs(),
                         [original, urgent, first, second] + self.songs[1:])
        self.assertEqual(self.player.manual_queue_songs(), [urgent, first, second])
        self.assertIs(self.player.props.current_song, original)
        self.assertEqual(self.player.props.state, Playback.PLAYING)
        self.player.next()
        self.assertTrue(spin(2, lambda: self.player.props.current_song is urgent))
        self.assertEqual(self.player.manual_queue_songs(), [first, second])
        appended = self.player.enqueue(self.songs[0])
        self.assertEqual(self.player.queue_songs(),
                         [original, urgent, first, second, appended] + self.songs[1:])

    def test_manual_order_survives_enabling_shuffle(self):
        self.start()
        current = self.player.props.current_song
        first = self.player.enqueue(self.songs[2])
        second = self.player.enqueue(self.songs[1])
        self.player.props.repeat_mode = RepeatMode.SHUFFLE
        self.assertEqual(self.player.queue_songs()[:3], [current, first, second])
        self.assertEqual(self.player.manual_queue_songs(), [first, second])
        self.assertIs(self.player.props.current_song, current)
        self.player.next()
        self.assertTrue(spin(2, lambda: self.player.props.current_song is first))
        self.assertEqual(self.player.manual_queue_songs(), [second])
        self.player.props.repeat_mode = RepeatMode.NONE
        self.assertEqual(self.player.manual_queue_songs(), [second])

    def _shuffle_library(self, count=33, repeat_mode=None):
        core, _, _ = self._start_search_playback(repeat_mode)
        self.app.props.settings.reset('recently-played')
        source = Gio.ListStore.new(CoreSong)
        for index in range(count):
            media = Grl.Media.audio_new()
            media.set_source('test')
            media.set_id(f'shuffle-{index}')
            media.set_url(self.uri[index % len(self.uri)])
            media.set_title(f'Track {index:02}')
            media.set_artist('Test artist')
            media.set_album('Shuffle album')
            media.set_duration(3)
            song = CoreSong(self.app, media)
            song.props.validation = CoreSong.Validation.SUCCEEDED
            song.props.state = SongWidget.State.UNPLAYED
            song._thumbnail = 'generic'
            source.append(song)
        return core, source

    def test_shuffle_restart_keeps_all_33_tracks_and_manual_choices(self):
        from gnomemusic.player import PlayerPlaylist
        core, source = self._shuffle_library()
        first = self.player.enqueue(self.songs[2])
        second = self.player.enqueue(self.songs[1])
        self.player.props.repeat_mode = RepeatMode.SHUFFLE
        orders = []
        with patch('gnomemusic.freshness.random', random.Random(120)):
            for _ in range(5):
                core._set_player_model(PlayerPlaylist.Type.PLAYLIST, source)
                self.player.play(source[19])
                self.assertTrue(spin(2, lambda: self.player.props.state == Playback.PLAYING))
                queue = self.player.queue_songs()
                self.assertEqual(self.player.props.position, 0)
                self.assertIs(self.player.props.current_song, queue[0])
                self.assertEqual(queue[0].props.title, 'Track 19')
                self.assertEqual(queue[1:3], [first, second])
                self.assertEqual(len(queue[3:]), 32)
                self.assertCountEqual([s.props.title for s in [queue[0]] + queue[3:]],
                                      [s.props.title for s in source])
                self.assertEqual(self.player.manual_queue_songs(), [first, second])
                self.assertEqual(self.player.props.repeat_mode, RepeatMode.SHUFFLE)
                orders.append(tuple(s.props.title for s in queue[3:]))
        self.assertEqual(len(set(orders)), 5)
        self.assertEqual([s.props.title for s in source],
                         [f'Track {i:02}' for i in range(33)])

    def test_loop_buttons_and_mpris_preserve_shuffle_and_manual_order(self):
        from gnomemusic.mpris import MPRIS
        from gnomemusic.widgets.playertoolbar import PlayerToolbar
        for song in self.songs:
            song.props.thumbnail = 'generic'
        bar = PlayerToolbar()
        bar.props.player = self.player
        self.start()
        manual = self.player.enqueue(self.songs[2])
        bar._shuffle_button.emit('clicked')
        self.assertTrue(bar._shuffle_button.props.active)
        order = self.player.queue_songs()
        self.assertIs(order[1], manual)
        mpris = MPRIS.__new__(MPRIS)
        mpris._player = self.player
        iface = MPRIS.MEDIA_PLAYER2_PLAYER_IFACE
        for loop, name in [(RepeatMode.ALL, 'Playlist'),
                           (RepeatMode.SONG, 'Track'), (RepeatMode.NONE, 'None')]:
            bar._repeat_button.emit('clicked')
            self.assertTrue(self.player.props.repeat_mode.shuffled)
            self.assertEqual(self.player.props.repeat_mode.loop, loop)
            self.assertEqual(self.player._playlist.props.repeat_mode, loop)
            self.assertEqual(bar._repeat_button.props.active, loop != RepeatMode.NONE)
            self.assertEqual(mpris._get_loop_status(), name)
            self.assertEqual(self.player.queue_songs(), order)
            self.assertEqual(self.player.manual_queue_songs(), [manual])
            expected = order[0] if loop == RepeatMode.SONG else manual
            self.assertIs(self.player._playlist.get_next(), expected)
        mpris._set(iface, 'LoopStatus', 'Playlist')
        self.assertEqual(self.player.props.repeat_mode, RepeatMode.SHUFFLE_ALL)
        mpris._set(iface, 'Shuffle', False)
        self.assertEqual(self.player.props.repeat_mode, RepeatMode.ALL)
        self.assertFalse(bar._shuffle_button.props.active)
        self.assertIs(self.player.queue_songs()[1], manual)
        self.assertEqual(self.app.props.settings.get_enum('repeat'), RepeatMode.ALL.value)

    def test_shuffle_play_without_selection_starts_at_front_of_complete_mix(self):
        core, source = self._shuffle_library()
        self.player.props.repeat_mode = RepeatMode.SHUFFLE
        orders = []
        with patch('gnomemusic.freshness.random', random.Random(180)):
            for _ in range(4):
                core.props.active_core_object = source
                self.player.play()
                self.assertTrue(spin(2, lambda: self.player.props.state == Playback.PLAYING))
                queue = self.player.queue_songs()
                self.assertEqual(self.player.props.position, 0)
                self.assertIs(self.player.props.current_song, queue[0])
                self.assertEqual(len(queue[1:]), 32)
                self.assertCountEqual([id(s) for s in queue], [id(s) for s in source])
                orders.append(tuple(id(s) for s in queue))
        self.assertEqual(len(set(orders)), 4)

    def test_shuffle_resume_next_and_queue_selection_keep_existing_order(self):
        core, source = self._shuffle_library()
        self.player.props.repeat_mode = RepeatMode.SHUFFLE
        with patch.object(self.player, '_fresh_order', wraps=self.player._fresh_order) as fresh:
            core.props.active_core_object = source
            self.player.play(source[19])
            self.assertTrue(spin(2, lambda: self.player.props.state == Playback.PLAYING))
            queue = self.player.queue_songs()
            self.player.pause()
            spin(.05)
            self.player.play()
            self.player.next()
            self.assertTrue(spin(2, lambda: self.player.props.current_song is queue[1]))
            self.player.play_queue_position(8)
            self.assertTrue(spin(2, lambda: self.player.props.current_song is queue[8]))
            self.assertEqual(self.player.queue_songs(), queue)
            self.assertEqual(fresh.call_count, 1)

    def test_saved_shuffle_setting_applies_to_first_library_play(self):
        core, source = self._shuffle_library(repeat_mode=RepeatMode.SHUFFLE)
        self.assertEqual(self.player.props.repeat_mode, RepeatMode.SHUFFLE)
        core.props.active_core_object = source
        self.player.play(source[19])
        self.assertTrue(spin(2, lambda: self.player.props.state == Playback.PLAYING))
        self.assertIs(self.player.props.current_song, source[19])
        self.assertEqual(self.player.props.position, 0)
        self.assertEqual(len(self.player.queue_songs()[1:]), 32)
        self.assertCountEqual([id(s) for s in self.player.queue_songs()],
                              [id(s) for s in source])

    def test_manual_queue_edits_do_not_disable_or_regenerate_shuffle(self):
        core, source = self._shuffle_library()
        self.player.props.repeat_mode = RepeatMode.SHUFFLE
        core.props.active_core_object = source
        self.player.play(source[0])
        self.assertTrue(spin(2, lambda: self.player.props.state == Playback.PLAYING))
        current = self.player.props.current_song
        automatic = self.player.queue_songs()[1:]
        with patch.object(self.player, '_fresh_order', wraps=self.player._fresh_order) as fresh:
            first = self.player.enqueue(self.songs[0])
            second = self.player.enqueue(self.songs[1])
            urgent = self.player.enqueue(self.songs[2], play_next=True)
            self.assertEqual(self.player.queue_songs(),
                             [current, urgent, first, second] + automatic)
            self.player.move_queue_song(4, 1, manual=True)
            promoted = self.player.manual_queue_songs()[0]
            self.assertIs(promoted.props.media, automatic[0].props.media)
            self.player.remove_queue_song(2)
            self.assertEqual(self.player.manual_queue_songs(), [promoted, first, second])
            self.assertEqual(self.player.queue_songs()[4:], automatic[1:])
            self.assertIs(self.player.props.current_song, current)
            self.assertEqual(self.player.props.repeat_mode, RepeatMode.SHUFFLE)
            self.player.clear_queue()
            self.assertEqual(self.player.queue_songs(), [current])
            self.assertEqual(self.player.manual_queue_songs(), [])
            self.assertEqual(self.player.props.repeat_mode, RepeatMode.SHUFFLE)
            fresh.assert_not_called()
            self.assertEqual(set(self.player._source_order), {id(current)})

    def test_toggle_shuffle_protects_history_and_restores_remaining_source_order(self):
        core, source = self._shuffle_library()
        core.props.active_core_object = source
        self.player.play(source[5])
        self.assertTrue(spin(2, lambda: self.player.props.state == Playback.PLAYING))
        before = self.player.queue_songs()
        self.player.props.repeat_mode = RepeatMode.SHUFFLE
        self.assertEqual(self.player.queue_songs()[:6], before[:6])
        queued = self.player.enqueue(self.songs[1])
        self.player.props.repeat_mode = RepeatMode.NONE
        self.assertEqual(self.player.queue_songs(), before[:6] + [queued] + before[6:])
        self.assertIs(self.player.props.current_song, source[5])
        self.assertEqual(self.player._source_order, {})

    def test_shuffle_preserves_duplicate_occurrences_and_selected_identity(self):
        core, source = self._shuffle_library(3)
        duplicate = self.player._manual_copy(source[0])
        source.append(duplicate)
        self.player.props.repeat_mode = RepeatMode.SHUFFLE
        core.props.active_core_object = source
        self.player.play(duplicate)
        self.assertTrue(spin(2, lambda: self.player.props.state == Playback.PLAYING))
        self.assertIs(self.player.props.current_song, duplicate)
        self.assertIs(self.player.queue_songs()[0], duplicate)
        self.assertCountEqual([id(s) for s in self.player.queue_songs()],
                              [id(s) for s in source])

    def test_previous_keeps_pending_manual_choices_ahead_of_history(self):
        self.start()
        first = self.player.enqueue(self.songs[2])
        second = self.player.enqueue(self.songs[1])
        self.player.next()
        self.assertTrue(spin(2, lambda: self.player.props.current_song is first))
        self.player.previous()
        self.assertTrue(spin(2, lambda: self.player.props.current_song is self.songs[0]))
        self.assertEqual(self.player.queue_songs()[:3],
                         [self.songs[0], second, first])
        self.assertEqual(self.player.manual_queue_songs(), [second])
        self.player.next()
        self.assertTrue(spin(2, lambda: self.player.props.current_song is second))

    def test_edit_manual_queue_between_loading_and_starting_a_source(self):
        core, results, _ = self._start_search_playback()
        first = self.player.enqueue(self.songs[2])
        second = self.player.enqueue(self.songs[0])
        core.props.active_core_object = results
        # As in Up Next, a queued duplicate comes before the new source.
        self.player.remove_queue_song(0)
        self.assertFalse(any(song is first for song in self.player.queue_songs()))
        self.assertIs(self.player.manual_queue_songs()[0], second)
        self.player.play(self.songs[0])
        self.assertIs(self.player.props.current_song, self.songs[0])
        self.assertIs(self.player.queue_songs()[1], second)
        self.assertIs(self.player.queue_songs()[2], self.songs[1])

    def test_empty_replacement_stops_old_audio_without_losing_manual_choices(self):
        core, results, filtered = self._start_search_playback()
        results.remove_all()
        core.props.active_core_object = results
        self.player.play()
        self.assertEqual(self.player.props.state, Playback.STOPPED)
        self.assertEqual(self.player.queue_songs(), [])
        queued = self.player.enqueue(self.songs[2])
        core.props.active_core_object = results
        self.player.play()
        self.assertTrue(spin(2, lambda: self.player.props.current_song is queued
                             and self.player.props.state == Playback.PLAYING))
        self.assertEqual(self.player.manual_queue_songs(), [])

    def test_album_play_from_radio_starts_album_before_preserved_manual_queue(self):
        from gnomemusic.player import PlayerPlaylist
        from gnomemusic.radio import RadioStation
        core, results, filtered = self._start_search_playback()
        queued = self.player.enqueue(self.songs[2])
        self.player.play_radio(RadioStation('local', 'Test', self.uri[0]))
        self.assertTrue(spin(2, lambda: self.player.props.state == Playback.PLAYING))
        source = Gio.ListStore.new(CoreSong)
        source.splice(0, 0, self.songs[1:])
        core._set_player_model(PlayerPlaylist.Type.ALBUM, [
            SimpleNamespace(props=SimpleNamespace(model=source))])
        self.player.play()
        self.assertTrue(spin(2, lambda: self.player.props.state == Playback.PLAYING))
        self.assertFalse(self.player.props.radio_mode)
        self.assertIs(self.player.props.current_song.props.media, self.songs[1].props.media)
        self.assertEqual(self.player.manual_queue_songs(), [queued])
        self.assertIs(self.player.queue_songs()[1], queued)
        self.assertEqual(len(self.player.queue_songs()), 3)

    def test_removing_or_clearing_manual_choices_does_not_reintroduce_them(self):
        core, results, filtered = self._start_search_playback()
        first = self.player.enqueue(self.songs[2])
        second = self.player.enqueue(self.songs[1])
        self.player.remove_queue_song(1)
        self.assertEqual(self.player.manual_queue_songs(), [second])
        results.splice(0, len(results), self.songs[1:])
        core.props.active_core_object = self.songs[1]
        self.player.play(self.songs[1])
        self.assertEqual(self.player.manual_queue_songs(), [second])
        self.assertFalse(any(song is first for song in self.player.queue_songs()))
        self.player.clear_queue()
        core.props.active_core_object = self.songs[2]
        self.player.play(self.songs[2])
        self.assertEqual(self.player.manual_queue_songs(), [])
        self.assertEqual(self.player.queue_songs(), list(results))

    def test_manual_choices_survive_new_sources_and_skip_played_occurrences(self):
        from gnomemusic.player import PlayerPlaylist
        core, results, filtered = self._start_search_playback()
        first = self.player.enqueue(self.songs[0])
        second = self.player.enqueue(self.songs[2])
        source = Gio.ListStore.new(CoreSong)
        source.splice(0, 0, self.songs)
        for kind in (PlayerPlaylist.Type.ALBUM, PlayerPlaylist.Type.PLAYLIST,
                     PlayerPlaylist.Type.SNAPSHOT, PlayerPlaylist.Type.SEARCH_RESULT):
            with self.subTest(kind=kind):
                model = ([SimpleNamespace(props=SimpleNamespace(model=source))]
                         if kind == PlayerPlaylist.Type.ALBUM else source)
                core._set_player_model(kind, model)
                self.player.play(self.songs[1])
                self.assertTrue(spin(2, lambda: self.player.props.state == Playback.PLAYING))
                queue = self.player.queue_songs()
                self.assertEqual(len(queue), 5)
                self.assertEqual([song.props.title for song in queue],
                                 ['Song 0', 'Song 1', 'Song 0', 'Song 2', 'Song 2'])
                self.assertIs(queue[2], first)
                self.assertIs(queue[3], second)
                self.assertIs(self.player.props.current_song, queue[1])
                self.assertEqual(self.player.manual_queue_songs(), [first, second])

        # Selecting the same track as a pending duplicate starts the source
        # occurrence; it does not silently consume the explicitly queued one.
        core._set_player_model(PlayerPlaylist.Type.PLAYLIST, source)
        self.player.play(self.songs[0])
        self.assertIsNot(self.player.props.current_song, first)
        self.assertIs(self.player.queue_songs()[1], first)
        self.player.next()
        self.assertTrue(spin(2, lambda: self.player.props.current_song is first))
        core._set_player_model(PlayerPlaylist.Type.PLAYLIST, source)
        self.player.play(self.songs[1])
        self.assertEqual(self.player.manual_queue_songs(), [second])
        self.assertFalse(any(song is first for song in self.player.queue_songs()))
        self.assertEqual(list(source), self.songs)
        self.assertTrue(spin(2, lambda: self.player.props.state == Playback.PLAYING))

    def test_queue_drag_preview_stays_in_window_and_escape_cancels(self):
        from gnomemusic.widgets.queuepanel import QueuePanel
        from gnomemusic.widgets.songdrag import SongDragOverlay

        self.app.props.player = self.player
        self.app.props.window = Mock()
        self.app.props.coregrilo.get_song_art = Mock()
        for song in self.songs:
            song._thumbnail = 'generic'
        panel = QueuePanel(self.app, self.app.props.window)
        row = SongWidget(self.songs[0], show_artist_and_album=True)
        rows = Gtk.ListBox(valign=Gtk.Align.CENTER)
        rows.append(row)
        split = Adw.OverlaySplitView(content=rows, sidebar=panel,
                                     sidebar_position=Gtk.PackType.END)
        overlay = SongDragOverlay(child=split)
        host = Adw.Window(content=overlay, default_width=1100, default_height=700)
        self.addCleanup(host.destroy)
        host.present()
        spin(.2)

        def drag_to(source, dest):
            def point(widget):
                ok, p = widget.compute_point(overlay, Graphene.Point().init(
                    80, widget.get_height() / 2))
                self.assertTrue(ok)
                return p

            gesture = Mock()
            start, end = point(source), point(dest)
            overlay._begin(gesture, start.x, start.y)
            overlay._update(gesture, 1, 1)
            self.assertIsNone(overlay._preview)
            dx, dy = end.x - start.x, end.y - start.y
            overlay._update(gesture, dx, dy)
            self.assertIs(overlay._preview.get_native(), host)
            self.assertIsNotNone(panel._marker)
            return gesture, dx, dy

        gap = panel._list.get_first_child().get_first_child()
        overlay._end(*drag_to(row, gap))
        spin(.1)
        self.assertEqual(len(self.player.manual_queue_songs()), 1)
        manual = panel._list.get_first_child().get_first_child()
        args = drag_to(manual, list(panel._list)[3].get_first_child())
        self.assertLess(manual.props.opacity, 1)
        self.assertTrue(overlay._key(None, Gdk.KEY_Escape, 0, 0))
        overlay._end(*args)
        spin()
        self.assertIsNone(overlay._preview)
        self.assertIsNone(panel._marker)
        self.assertEqual(manual.props.opacity, 1)
        self.assertEqual(len(self.player.manual_queue_songs()), 1)

        # Inserting before the visible first row in a long list must not
        # scroll the newly dropped song out of sight.
        for _ in range(20):
            self.player.enqueue(self.songs[1])
        spin(.1)
        adj = panel._list.get_vadjustment()
        self.assertGreater(adj.get_upper(), adj.get_page_size())
        adj.set_value(0)
        spin(.05)
        self.assertTrue(panel._drop_song(row, panel._entries[0]))
        spin(.15)
        self.assertEqual(adj.get_value(), 0)
        self.assertIs(panel._entries[0].song.props.media, self.songs[0].props.media)

    def test_library_drop_copies_song_to_chosen_slot_without_changing_source(self):
        from gnomemusic.widgets.queuepanel import QueuePanel
        core, results, _ = self._start_search_playback()
        self.app.props.player = self.player
        self.app.props.window = Mock()
        for song in self.songs:
            song._thumbnail = 'generic'
        self.app.props.coregrilo.get_song_art = Mock()
        panel = QueuePanel(self.app, self.app.props.window)
        row = SongWidget(self.songs[1], show_artist_and_album=True)
        gap, automatic = panel._entries
        self.assertTrue(panel._drop_song(row, gap))
        spin()
        manual = self.player.manual_queue_songs()[0]
        self.assertIsNot(manual, row.props.coresong)
        self.assertIs(manual.props.media, row.props.coresong.props.media)
        self.assertTrue(panel._drop_song(row, panel._entries[0]))
        spin()
        first, second = self.player.manual_queue_songs()
        self.assertIs(second, manual)
        self.assertTrue(panel._drop_song(row, automatic, after=True))
        spin()
        tail = self.player.queue_songs()[-1]
        self.assertIsNot(tail, manual)
        self.assertEqual([e.song for e in panel._entries],
                         [first, second, None, automatic.song, tail])
        self.assertEqual(self.player.manual_queue_songs(), [first, second])
        self.assertEqual(list(results), self.songs[:2])
        self.assertIs(self.player.props.current_song, self.songs[0])

    def test_empty_queue_drop_and_reordering_in_both_directions(self):
        from gnomemusic.widgets.queuepanel import QueuePanel
        self.app.props.player = self.player
        self.app.props.window = Mock()
        self.app.props.coregrilo.get_song_art = Mock()
        self.player.clear_queue()
        panel = QueuePanel(self.app, self.app.props.window)
        for song in self.songs:
            self.assertTrue(panel._drop_song(SongWidget(song), None))
            spin()
        one, two, three = self.player.manual_queue_songs()
        self.assertTrue(panel._drop_song(panel._entries[0], panel._entries[2],
                                         after=True))
        spin()
        self.assertEqual(self.player.manual_queue_songs(), [two, three, one])
        self.assertTrue(panel._drop_song(panel._entries[2], panel._entries[0]))
        spin()
        self.assertEqual(self.player.manual_queue_songs(), [one, two, three])
        self.assertIsNone(self.player.props.current_song)

    def test_drop_skips_a_song_that_started_playing_during_drag(self):
        from gnomemusic.widgets.queuepanel import QueuePanel
        self.app.props.player = self.player
        self.app.props.window = Mock()
        for song in self.songs:
            song._thumbnail = 'generic'
        self.start()
        panel = QueuePanel(self.app, self.app.props.window)
        gap, next_song, last = panel._entries
        self.assertTrue(panel._drop_song(next_song, gap))
        self.assertTrue(panel._drop_song(SongWidget(self.songs[2]), next_song,
                                         after=True))
        self.player.play_queue_position(1)
        spin()
        self.assertEqual(self.player.queue_songs(), self.songs)
        self.assertEqual(self.player.manual_queue_songs(), [])
        self.assertIs(self.player.props.current_song, self.songs[1])
        self.assertIs(panel._entries[-1], last)

    def test_dragging_to_manual_gap_preserves_song_on_source_change(self):
        from gnomemusic.widgets.queuepanel import QueuePanel
        core, results, filtered = self._start_search_playback()
        self.app.props.player = self.player
        self.app.props.window = Mock()
        for song in self.songs:
            song._thumbnail = 'generic'
        panel = QueuePanel(self.app, self.app.props.window)
        gap = panel._entries[0]
        automatic = panel._entries[1]
        self.assertIsNone(gap.song)
        self.assertTrue(panel._drop_song(automatic, gap))
        self.assertEqual(self.player.manual_queue_songs(), [])
        self.assertTrue(spin(1, lambda: len(self.player.manual_queue_songs()) == 1))
        promoted = self.player.manual_queue_songs()[0]
        self.assertIsNot(promoted, automatic.song)
        self.assertIs(promoted.props.media, automatic.song.props.media)
        results.splice(0, len(results), [self.songs[2], self.songs[0]])
        core.props.active_core_object = self.songs[2]
        self.player.play(self.songs[2])
        self.assertEqual(self.player.queue_songs(),
                         [self.songs[2], promoted, self.songs[0]])
        self.assertEqual([entry.song for entry in panel._entries],
                         [promoted, None, self.songs[0]])
        # The promoted occurrence must not share playback state with a fresh
        # source occurrence of the same song.
        results.splice(0, len(results), [self.songs[1], self.songs[0]])
        core.props.active_core_object = self.songs[1]
        self.player.play(self.songs[1])
        self.assertIs(self.player.props.current_song, self.songs[1])
        self.assertEqual(self.player.manual_queue_songs(), [promoted])
        self.assertEqual(promoted.props.state, SongWidget.State.UNPLAYED)
        # Dragging back below the gap makes it part of the replaceable tail.
        manual = panel._entries[0]
        self.assertTrue(panel._drop_song(manual, panel._entries[2]))
        self.assertTrue(spin(1, lambda: not self.player.manual_queue_songs()))
        core.props.active_core_object = self.songs[1]
        self.player.play(self.songs[1])
        self.assertEqual(self.player.queue_songs(), list(results))

    def test_equalizer_live_and_replaygain_independent(self):
        self.start()
        settings = self.app.props.settings
        settings.set_boolean('equalizer-enabled', True)
        settings.set_value('equalizer-bands', GLib.Variant('ad', [3.] * 10))
        settings.set_double('equalizer-preamp', -3.)
        spin(.1)
        for deck in self.player._gst_player._decks:
            self.assertEqual(deck._equalizer.get_property('band0'), 3.)
            self.assertAlmostEqual(deck._preamp.props.volume, 10 ** (-3/20), places=5)
        settings.set_boolean('replaygain', True)
        spin(.1)
        settings.set_boolean('replaygain', False)
        spin(.1)
        self.assertEqual(self.player._gst_player._active._equalizer.get_property('band0'), 3.)
        self.assertEqual(self.player.props.state, Playback.PLAYING)

    def test_equalizer_limits_and_pads_short_presets_on_both_decks(self):
        settings = self.app.props.settings
        settings.set_value('equalizer-bands', GLib.Variant('ad', [45., -45., 1.5]))
        settings.set_boolean('equalizer-enabled', True)
        for deck in self.player._gst_player._decks:
            self.assertTrue(deck._limiter.props.enabled)
            self.assertEqual([deck._equalizer.get_property(f'band{i}')
                              for i in range(10)], [12., -24., 1.5] + [0.] * 7)
        settings.set_boolean('equalizer-enabled', False)
        for deck in self.player._gst_player._decks:
            self.assertEqual(deck._equalizer.get_property('band0'), 0.)
            self.assertEqual(deck._preamp.props.volume, 1.)

    def test_replaygain_bypass_handles_new_gain_tags(self):
        deck = self.player._gst_player._active
        settings = self.app.props.settings
        self.assertFalse(deck._limiter.props.enabled)
        deck._rg_volume.set_property('fallback-gain', -6.)
        self.assertEqual(deck._rg_child.props.volume, 1.)
        settings.set_boolean('replaygain', True)
        spin(.05)
        self.assertAlmostEqual(deck._rg_child.props.volume, 10 ** (-6/20), places=5)
        self.assertTrue(deck._limiter.props.enabled)
        settings.set_boolean('replaygain', False)
        spin(.05)
        self.assertEqual(deck._rg_child.props.volume, 1.)
        deck._rg_volume.set_property('fallback-gain', -9.)
        self.assertEqual(deck._rg_child.props.volume, 1.)
        self.assertFalse(deck._limiter.props.enabled)

    def test_playing_before_clock_announcement_still_starts_ticks(self):
        deck = self.player._gst_player._active
        ticks = []
        deck.connect('clock-tick', lambda *args: ticks.append(args[-1]))
        # This ordering occurs during rapid MP3 track changes. The PLAYING
        # message must remain safe even before NEW_CLOCK reaches the UI thread.
        deck._on_state_changed(None, Gst.Message.new_state_changed(
            deck._player, Gst.State.PAUSED, Gst.State.PLAYING,
            Gst.State.VOID_PENDING))
        self.assertEqual(deck.props.state, Playback.PLAYING)
        self.assertEqual(ticks, [])
        deck._on_new_clock(None, Gst.Message.new_new_clock(
            deck._player, Gst.SystemClock.obtain()))
        self.assertTrue(spin(1, lambda: bool(ticks)))

    def test_mp3_rapid_switches_and_crossfade_keep_audio_playable(self):
        if any(Gst.ElementFactory.find(name) is None
               for name in ('lamemp3enc', 'id3v2mux')):
            self.skipTest('MP3 encoding plugins are required for this check')
        path = Path(self.temp.name) / 'switching.mp3'
        encoder = Gst.parse_launch(
            'audiotestsrc num-buffers=150 samplesperbuffer=960 ! '
            'audio/x-raw,rate=48000,channels=2 ! audioconvert ! '
            'lamemp3enc target=bitrate bitrate=192 ! id3v2mux ! '
            'filesink name=output')
        encoder.get_by_name('output').props.location = str(path)
        try:
            encoder.set_state(Gst.State.PLAYING)
            message = encoder.get_bus().timed_pop_filtered(
                10 * Gst.SECOND, Gst.MessageType.ERROR | Gst.MessageType.EOS)
            self.assertIsNotNone(message, 'MP3 encoding timed out')
            self.assertEqual(message.type, Gst.MessageType.EOS)
        finally:
            encoder.set_state(Gst.State.NULL)
        for song in self.songs:
            song.props.media.set_url(path.as_uri())
            song.props.url = path.as_uri()
        audio = self.player._gst_player
        errors = []
        for deck in audio._decks:
            deck.connect('error', lambda *args: errors.append(args))
        self.app.props.settings.set_double('crossfade-seconds', 1.2)
        for index in range(40):
            self.player.play_queue_position(index % 3)
            spin(.005 + (index % 8) * .005)
            if index % 5 == 0:
                self.player.pause()
                spin(.01)
                self.player.play()
        self.player.play_queue_position(0)
        self.assertTrue(spin(3, lambda: audio._outgoing is not None))
        self.assertEqual(self.player.props.position, 1)
        self.player.next()
        self.assertTrue(spin(2, lambda: self.player.props.state == Playback.PLAYING))
        self.assertEqual(self.player.props.position, 2)
        self.assertEqual(errors, [])

    def test_equalizer_changes_output_samples(self):
        long_path = Path(self.temp.name) / 'long.wav'
        with wave.open(str(Path(self.temp.name) / '0.wav'), 'rb') as original:
            params = original.getparams()
            data = original.readframes(original.getnframes())
        with wave.open(str(long_path), 'wb') as output:
            output.setparams(params)
            output.writeframes(data * 4)
        self.songs[0].props.media.set_url(long_path.as_uri())
        self.songs[0].props.url = long_path.as_uri()
        self.songs[0].props.duration = 12
        audio = self.player._gst_player
        sink = Gst.parse_bin_from_description(
            'audioconvert ! audio/x-raw,format=F32LE ! fakesink name=measure sync=true signal-handoffs=true', True)
        levels = []
        def measure(element, buffer, pad):
            samples = array('f', buffer.extract_dup(0, buffer.get_size()))
            if samples:
                levels.append(math.sqrt(sum(x*x for x in samples)/len(samples)))
        sink.get_by_name('measure').connect('handoff', measure)
        audio._active._player.props.audio_sink = sink
        self.start()
        spin(.3)
        baseline = sum(levels[-3:])/len(levels[-3:])
        settings = self.app.props.settings
        settings.set_boolean('equalizer-enabled', True)
        settings.set_value('equalizer-bands', GLib.Variant('ad', [0., 0., 0., 9., 0., 0., 0., 0., 0., 0.]))
        self.assertTrue(spin(3, lambda: levels[-1] > baseline * 1.5))
        settings.set_boolean('equalizer-enabled', False)
        self.assertTrue(spin(3, lambda: abs(levels[-1] - baseline) < baseline * .15))
        settings.set_boolean('replaygain', True)
        settings.set_boolean('equalizer-enabled', True)
        settings.set_value('equalizer-bands', GLib.Variant('ad', [0., 0., 0., -9., 0., 0., 0., 0., 0., 0.]))
        self.assertTrue(spin(3, lambda: levels[-1] < baseline * .75))

    def test_transition_sleeps_then_rearms_after_pause_and_seek(self):
        self.app.props.settings.set_double('crossfade-seconds', .65)
        self.start()
        audio = self.player._gst_player
        self.assertTrue(spin(.5, lambda: audio._timer))
        if audio._audio:
            def sleeping():
                source = GLib.MainContext.default().find_source_by_id(audio._timer)
                return (source and source.get_name() == 'Music playback transition'
                        and source.get_ready_time() > GLib.get_monotonic_time() + 500000)
            self.assertTrue(spin(.5, sleeping))
        self.player.pause()
        self.assertTrue(spin(1, lambda: self.player.props.state == Playback.PAUSED))
        self.assertEqual(audio._timer, 0)
        self.player.play()
        self.assertTrue(spin(1, lambda: audio._timer))
        self.player.set_position(2.1)
        self.assertTrue(spin(1.5, lambda: audio._outgoing is not None))
        self.assertTrue(spin(1.5, lambda: audio._outgoing is None))
        self.assertEqual(self.player.props.position, 1)
        # EOS can arrive just before the last tick of the incoming fade.
        self.assertTrue(spin(.35, lambda: audio._active._player.props.volume == 1.))
        self.player.stop()
        self.assertEqual(audio._timer, 0)

    def test_crossfade_overlaps_pause_and_seek(self):
        self.app.props.settings.set_double('crossfade-seconds', 1.2)
        self.start()
        audio = self.player._gst_player
        self.assertTrue(spin(3, lambda: audio._outgoing is not None))
        spin(.12)
        outgoing = audio._outgoing
        self.assertIsNotNone(outgoing)
        self.assertEqual(self.player.props.position, 1)
        self.assertGreater(audio._active._player.props.volume, 0)
        self.assertLess(outgoing._player.props.volume, 1)
        self.player.pause()
        spin(.15)
        self.assertEqual(audio._active.props.state, Playback.PAUSED)
        self.assertEqual(outgoing.props.state, Playback.PAUSED)
        volume = outgoing._player.props.volume
        spin(.15)
        self.assertAlmostEqual(outgoing._player.props.volume, volume)
        self.player.play()
        spin(.1)
        self.player.set_position(.3)
        spin(.1)
        self.assertIsNone(audio._outgoing)
        self.assertEqual(outgoing.props.state, Playback.STOPPED)
        self.assertEqual(audio._active._player.props.volume, 1.)
        self.assertEqual(self.player.props.position, 1)
        self.player.next()
        spin(.15)
        self.assertEqual(self.player.props.position, 2)

    def test_gapless_off_crossfade_advances_once(self):
        self.start()
        self.assertTrue(spin(4, lambda: self.player.props.position == 1))
        spin(.2)
        self.assertEqual(self.player.props.position, 1)
        self.assertEqual(self.player.props.state, Playback.PLAYING)

    def test_edit_queue_after_gapless_preload(self):
        self.start()
        self.assertTrue(spin(3, lambda: self.player._gapless_set))
        seen = []
        self.player.connect('song-changed', lambda *_: seen.append(self.player._gst_player.props.url))
        self.player.clear_queue()
        self.assertTrue(spin(4, lambda: self.player.props.state == Playback.STOPPED))
        self.assertEqual(seen, [])

    def test_adding_to_empty_queue_rearms_preload(self):
        self.start()
        self.player.clear_queue()
        audio = self.player._gst_player
        self.assertTrue(spin(2, lambda: audio._requested))
        self.assertIsNone(audio._pending)
        queued = self.player.enqueue(self.songs[2])
        self.assertTrue(spin(1, lambda: self.player._pending_song is queued))
        self.assertTrue(spin(3, lambda: self.player.props.current_song is queued))

    def test_play_next_replaces_preloaded_successor(self):
        self.start()
        self.assertTrue(spin(3, lambda: self.player._gapless_set))
        queued = self.player.enqueue(self.songs[2], play_next=True)
        self.assertTrue(spin(4, lambda: self.player.props.position == 1))
        self.assertIs(self.player.props.current_song, queued)
        self.assertEqual(self.player._gst_player.props.url, self.uri[2])

    def test_add_to_queue_replaces_preload_then_returns_to_album(self):
        self.start()
        self.assertTrue(spin(3, lambda: self.player._gapless_set))
        queued = self.player.enqueue(self.songs[2])
        self.assertTrue(spin(4, lambda: self.player.props.current_song is queued))
        self.assertEqual(self.player.manual_queue_songs(), [])
        self.assertEqual(self.player._gst_player.props.url, self.uri[2])
        self.player.next()
        self.assertTrue(spin(2, lambda: self.player.props.current_song is self.songs[1]))

    def test_enabling_shuffle_replaces_already_preloaded_successor(self):
        self.start()
        self.assertTrue(spin(3, lambda: self.player._gapless_set))
        with patch.object(self.player, '_fresh_order', side_effect=lambda songs: songs[::-1]):
            self.player.props.repeat_mode = RepeatMode.SHUFFLE
        self.assertIsNone(self.player._pending_song)
        self.assertTrue(spin(4, lambda: self.player.props.current_song is self.songs[2]))
        self.assertEqual(self.player._gst_player.props.url, self.uri[2])

    def test_resume_keeps_preloaded_song_at_start(self):
        self.start()
        self.assertTrue(spin(3, lambda: self.player._gst_player._pending is not None))
        audio = self.player._gst_player
        pending = audio._pending
        self.player.pause()
        spin(.1)
        self.player.play()
        spin(.2)
        self.assertEqual(pending.props.state, Playback.PAUSED)
        self.assertLessEqual(pending.props.position, .01)
        self.player.previous()
        spin(.15)
        self.assertEqual(self.player.props.position, 0)
        self.assertEqual(self.player.props.state, Playback.PLAYING)
        self.assertLess(self.player.get_position(), .5)

    def test_closed_player_ignores_later_shuffle_changes(self):
        self.player.close()
        before = self.player.props.repeat_mode
        self.app.props.settings.set_enum('repeat', RepeatMode.SHUFFLE.value)
        self.assertEqual(self.player.props.repeat_mode, before)

    def test_queue_does_not_edit_source_playlist(self):
        from gnomemusic.player import PlayerPlaylist
        self.app.props.search = Search()
        coremodel = CoreModel(self.app)
        self.player.close()
        self.app.props.coremodel = coremodel
        self.player = Player(self.app)
        source = Gio.ListStore.new(CoreSong)
        source.splice(0, 0, self.songs)
        coremodel._set_player_model(PlayerPlaylist.Type.PLAYLIST, source)
        self.player.move_queue_song(0, 2)
        self.player.remove_queue_song(1)
        self.assertEqual(list(source), self.songs)
        snapshot = [s.props.url for s in self.player.queue_songs()]
        source.remove(0)
        self.assertEqual([s.props.url for s in self.player.queue_songs()], snapshot)
        coremodel._set_player_model(PlayerPlaylist.Type.PLAYLIST, source)
        self.assertEqual(len(self.player.queue_songs()), 2)

    def _start_search_playback(self, repeat_mode=None):
        self.player.close()
        if repeat_mode is not None:
            self.app.props.settings.set_enum('repeat', repeat_mode.value)
        self.app.props.search = Search()
        self.app.props.search.props.search_mode_active = True
        coremodel = CoreModel(self.app)
        self.app.props.coremodel = coremodel
        self.player = Player(self.app)
        for deck in self.player._gst_player._decks:
            sink = Gst.ElementFactory.make('fakesink')
            sink.props.sync = True
            deck._player.props.audio_sink = sink
        results = Gio.ListStore.new(CoreSong)
        results.splice(0, 0, self.songs[:2])
        filtered = Gtk.FilterListModel.new(results, None)
        coremodel.props.songs_search_proxy.append(filtered)
        coremodel.props.active_core_object = self.songs[0]
        self.player.play(self.songs[0])
        self.assertTrue(spin(2, lambda: self.player.props.state == Playback.PLAYING))
        return coremodel, results, filtered

    def test_new_search_preserves_playback_and_queue(self):
        coremodel, results, filtered = self._start_search_playback()
        original = self.player.props.current_song
        queue = self.player.queue_songs()
        changes = []
        self.player.connect('queue-changed', lambda *args: changes.append(args))
        self.assertTrue(spin(1, lambda: self.player.get_position() > .15))
        position = self.player.get_position()

        # Tracker replaces the filter; remote sources clear/refill their store.
        filtered.set_filter(Gtk.AnyFilter())
        self.assertEqual(list(coremodel.props.songs_search), [])
        self.assertEqual(self.player.queue_songs(), queue)
        self.assertEqual(self.player.props.state, Playback.PLAYING)
        results.remove_all()
        results.append(self.songs[2])
        filtered.set_filter(None)
        results.append(self.songs[1])
        self.app.props.search.props.search_mode_active = False
        spin(.15)

        self.assertEqual(self.player.queue_songs(), queue)
        self.assertIs(self.player.props.current_song, original)
        self.assertEqual(self.player.props.state, Playback.PLAYING)
        self.assertGreater(self.player.get_position(), position)
        self.assertEqual(changes, [])
        self.player.next()
        self.assertTrue(spin(2, lambda: self.player.props.current_song is self.songs[1]))

    def test_play_from_new_search_uses_latest_results(self):
        coremodel, results, filtered = self._start_search_playback()
        results.splice(0, results.get_n_items(), [self.songs[2], self.songs[1]])
        coremodel.props.active_core_object = self.songs[2]
        self.player.play(self.songs[2])
        self.assertTrue(spin(2, lambda: (
            self.player.props.current_song is self.songs[2]
            and self.player.props.state == Playback.PLAYING)))
        self.assertEqual(self.player.queue_songs(), [self.songs[2], self.songs[1]])
        self.assertEqual(self.player.props.state, Playback.PLAYING)
        filtered.set_filter(Gtk.AnyFilter())
        self.assertEqual(self.player.queue_songs(), [self.songs[2], self.songs[1]])
        self.assertEqual(self.player.props.state, Playback.PLAYING)

    def test_enqueue_from_new_search_preserves_original_queue(self):
        coremodel, results, filtered = self._start_search_playback()
        original_queue = self.player.queue_songs()
        results.splice(0, results.get_n_items(), [self.songs[2]])
        queued = self.player.enqueue(coremodel.props.songs_search[0], play_next=True)
        self.assertEqual(self.player.queue_songs(),
                         [original_queue[0], queued, original_queue[1]])
        self.assertIs(self.player.props.current_song, original_queue[0])
        self.assertEqual(self.player.props.state, Playback.PLAYING)
        results.remove_all()
        self.player.next()
        self.assertTrue(spin(2, lambda: self.player.props.current_song is queued))

    def test_end_of_queue_stops_without_replaying(self):
        self.start()
        self.player.clear_queue()
        self.assertTrue(spin(4, lambda: self.player.props.state == Playback.STOPPED))
        self.assertEqual(self.player.props.position, 0)

if __name__ == '__main__':
    unittest.main()
