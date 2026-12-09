"""Live genre metadata, listening history and isolated browsing queues."""
import logging
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import test_queue_audio as playback_fixture
from test_queue_audio import CALLBACK_ERRORS, spin
from gi.repository import Gio, GLib, GObject, Grl, Gtk
from gnomemusic.corealbum import CoreAlbum
from gnomemusic.coremodel import CoreModel
from gnomemusic.coresong import CoreSong
from gnomemusic.librarybrowse import LibraryBrowse, song_genres
from gnomemusic.search import Search
from gnomemusic.views.genresview import GenresView
from gnomemusic.widgets.songwidget import SongWidget


class PlayerStub(GObject.Object):
    __gsignals__ = {'song-changed': (GObject.SignalFlags.RUN_FIRST, None, (int,))}
    current_song = GObject.Property(type=CoreSong)


class LibraryBrowseTests(unittest.TestCase):
    def setUp(self):
        CALLBACK_ERRORS.clear()
        self.settings = Gio.Settings.new('org.gnome.Music')
        self.settings.reset('recently-played')
        self.app = SimpleNamespace(props=SimpleNamespace(
            settings=self.settings, player=PlayerStub(), search=Search(),
            log=logging.getLogger('test'), window=Mock(),
            coregrilo=SimpleNamespace(writeback_tracker=Mock())))
        self.core = CoreModel(self.app)
        self.app.props.coremodel = self.core
        self.songs = Gio.ListStore.new(CoreSong)
        self.albums = Gio.ListStore.new(CoreAlbum)
        self.core.props.songs_proxy.append(self.songs)
        self.core.props.albums_proxy.append(self.albums)
        self.library = LibraryBrowse(self.app)

    def tearDown(self):
        self.library.close()
        spin(.12)
        self.assertEqual(CALLBACK_ERRORS, [], str(CALLBACK_ERRORS))

    def song(self, title, genres=(), album='Album', artist='Artist', album_artist=None):
        media = Grl.Media.audio_new()
        media.set_source('grl-tracker3-source')
        media.set_id(str(len(self.songs)))
        media.set_url('file:///test/' + title)
        media.set_title(title)
        media.set_artist(artist)
        if album_artist:
            media.set_album_artist(album_artist)
        media.set_album(album)
        for genre in genres:
            media.add_genre(genre)
        song = CoreSong(self.app, media)
        song.props.state = SongWidget.State.UNPLAYED
        self.songs.append(song)
        return song

    def album(self, title='Album', artist='Artist'):
        media = Grl.Media.container_new()
        media.set_title(title)
        media.set_artist(artist)
        album = CoreAlbum(self.app, media)
        self.albums.append(album)
        return album

    def groups(self):
        spin(.2)
        return {g.key: g for g in self.library.genres}

    def test_multiple_tags_and_missing_tags_update_without_file_writes(self):
        tagged = self.song('One', [' Electronic ; HOUSE ; electronic ', 'R&B/Soul'])
        untagged = self.song('Two')
        groups = self.groups()
        self.assertEqual(set(groups), {None, 'electronic', 'house', 'r&b/soul', ''})
        self.assertEqual(groups[''].songs[0], untagged)
        self.assertEqual(song_genres(tagged)['r&b/soul'], 'R&B/Soul')
        media = tagged.props.media
        media.set_genre('Classical')
        # Grilo preserves additional genre values, so this changes its first tag.
        tagged.update(media)
        groups = self.groups()
        self.assertNotIn('electronic', groups)
        self.assertIn('classical', groups)
        self.songs.remove_all()
        self.assertEqual(set(self.groups()), {None})
        self.app.props.coregrilo.writeback_tracker.assert_not_called()

    def test_selected_genre_survives_insertions_and_falls_back_if_removed(self):
        self.song('One', ['Rock'])
        self.song('Two', ['Pop'])
        self.groups()
        view = GenresView(self.app, self.library)
        view.select_genre('rock')
        self.song('Three', ['Alternative'])
        self.groups()
        self.assertEqual(view._selected_key, 'rock')
        self.assertEqual([s.props.title for s in view._songs], ['One'])
        self.songs.remove(0)
        self.groups()
        self.assertIsNone(view._selected_key)
        self.assertEqual(len(view._songs), 2)

    def test_sorting_and_retagging_leave_existing_queue_alone(self):
        self.song('Zulu', ['Rock'], artist='Alpha')
        self.song('Alpha', ['Rock'], artist='Zulu')
        self.groups()
        view = GenresView(self.app, self.library)
        view.select_genre('rock')
        self.core.props.active_core_object = view._songs
        before = list(self.core.props.playlist)
        self.assertEqual([s.props.title for s in before], ['Alpha', 'Zulu'])
        view._sort.props.selected = 1
        self.assertEqual([s.props.title for s in view._songs], ['Zulu', 'Alpha'])
        self.songs[0].props.genres = ('Pop',)
        self.groups()
        self.assertEqual(list(self.core.props.playlist), before)
        view.select_genre('pop')
        self.assertEqual(list(self.core.props.playlist), before)
        self.core.props.active_core_object = view._songs
        self.assertEqual(list(self.core.props.playlist), [self.songs[0]])

    def test_history_uses_album_artist_and_deduplicates_albums(self):
        album = self.album(artist='Various Artists')
        other = self.album('Other')
        first = self.song('One', artist='Singer', album_artist='Various Artists')
        second = self.song('Two', artist='Guest', album_artist='Various Artists')
        third = self.song('Three', album='Other')
        for timestamp, song in [(100, first), (200, third), (300, second)]:
            self.app.props.player.props.current_song = song
            with patch('gnomemusic.librarybrowse.time.time', return_value=timestamp):
                self.app.props.player.emit('song-changed', 0)
        self.groups()
        self.assertEqual(list(self.library.recent_albums), [album, other])
        self.assertEqual(first.props.artist, 'Singer')
        self.library.close()
        self.library = LibraryBrowse(self.app)
        self.assertEqual(list(self.library.recent_albums), [album, other])

    def test_tracker_history_is_read_without_writing_it_back(self):
        album = self.album()
        song = self.song('One')
        song.props.media.set_last_played(GLib.DateTime.new_from_unix_utc(100))
        song.update(song.props.media)
        self.groups()
        self.assertEqual(list(self.library.recent_albums), [album])
        self.app.props.coregrilo.writeback_tracker.assert_not_called()
        song.props.last_played = GLib.DateTime.new_from_unix_utc(200)
        self.app.props.coregrilo.writeback_tracker.assert_called_once()

    def test_history_is_bounded_and_removed_albums_disappear(self):
        album = self.album()
        song = self.song('One')
        self.app.props.player.props.current_song = song
        for i in range(110):
            song.props.url = f'file:///test/{i}'
            with patch('gnomemusic.librarybrowse.time.time', return_value=i + 1):
                self.app.props.player.emit('song-changed', 0)
        self.groups()
        self.assertEqual(len(self.settings.get_value('recently-played').unpack()), 100)
        self.assertEqual(list(self.library.recent_albums), [album])
        self.albums.remove_all()
        self.groups()
        self.assertEqual(list(self.library.recent_albums), [])

    def test_unchanged_metadata_does_not_rebuild_genre_models(self):
        song = self.song('One', ['Rock'])
        group = self.groups()['rock']
        changed = Mock()
        group.songs.connect('items-changed', changed)
        self.library.genres.connect('items-changed', changed)
        song.update(song.props.media)
        self.groups()
        changed.assert_not_called()

    def test_genre_row_menu_uses_its_filtered_queue(self):
        song = self.song('One', ['Rock'])
        self.song('Two', ['Pop'])
        self.groups()
        self.app.props.player.play = Mock()
        view = GenresView(self.app, self.library)
        view.select_genre('rock')
        window = Gtk.Window(child=view, default_width=800, default_height=600)
        window.present()
        spin(.3)
        # Gtk.ListView wraps the SongWidget in its own row.
        row = view._list.get_first_child().get_first_child()
        self.assertIsInstance(row, SongWidget)
        row.grab_focus()
        row.props.menu.activate_action('songwidget.play', None)
        spin(.2)
        self.assertEqual(list(self.core.props.playlist), [song])
        self.app.props.player.play.assert_called_once_with(song)
        row.props.menu.popup()
        spin(.1)
        view.select_genre('pop')
        spin(.1)
        window.destroy()


class GenrePlaybackTests(unittest.TestCase):
    def test_playing_genre_survives_switch_sort_and_metadata_change(self):
        # Reuse real silent GStreamer playback, not a mocked player.
        fixture = playback_fixture.QueueAudioTests(
            'test_new_search_preserves_playback_and_queue')
        fixture.setUpClass()
        fixture.setUp()
        try:
            core, results, filtered = fixture._start_search_playback()
            fixture.app.props.player = fixture.player
            fixture.app.props.window = Mock()
            fixture.app.props.settings.reset('recently-played')
            core.props.songs_proxy.append(results)
            for song in results:
                song.props.genres = ('Rock',)
            library = LibraryBrowse(fixture.app)
            try:
                view = GenresView(fixture.app, library)
                view.select_genre('rock')
                view._activate(None, 0)
                spin(.2)
                before = list(fixture.player.queue_songs())
                current = fixture.player.props.current_song
                results[0].props.genres = ('Pop',)
                spin(.2)
                view.select_genre('pop')
                view._sort.props.selected = 1
                self.assertEqual(list(fixture.player.queue_songs()), before)
                self.assertIs(fixture.player.props.current_song, current)
                self.assertTrue(fixture.player.props.playing)
            finally:
                library.close()
        finally:
            fixture.tearDown()
            fixture.temp.cleanup()
