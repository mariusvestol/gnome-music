"""Live genre metadata, listening history and isolated browsing queues."""
import logging
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import test_queue_audio as playback_fixture
from test_queue_audio import CALLBACK_ERRORS, spin
from gi.repository import Adw, Gio, GLib, GObject, Grl, Gtk
from gnomemusic.corealbum import CoreAlbum
from gnomemusic.coreartist import CoreArtist
from gnomemusic.grilowrappers.grlsearchwrapper import GrlSearchWrapper
from gnomemusic.grilowrappers.grltrackerwrapper import GrlTrackerWrapper
from gnomemusic.grilowrappers.grltrackerplaylists import Playlist
from gnomemusic.widgets.playlistgenredialog import PlaylistGenreDialog
from gnomemusic.views.searchview import SearchView
from gnomemusic.views.homeview import HomeView
from gnomemusic.views.genresview import GenresView as GenreGrid
from gnomemusic.widgets.genrenavigationpage import (
    GenreCollectionPage, GenreNavigationPage)
from gnomemusic.coremodel import CoreModel
from gnomemusic.coresong import CoreSong
from gnomemusic.librarybrowse import LibraryBrowse, song_genres
from gnomemusic.search import Search
from gnomemusic.views.genresongsview import GenreSongsView as GenresView
from gnomemusic.widgets.songwidget import SongWidget


class PlayerStub(GObject.Object):
    __gsignals__ = {'song-changed': (GObject.SignalFlags.RUN_FIRST, None, (int,))}
    current_song = GObject.Property(type=CoreSong)


class LibraryBrowseTests(unittest.TestCase):
    def setUp(self):
        CALLBACK_ERRORS.clear()
        self.settings = Gio.Settings.new('org.gnome.Music')
        self.settings.reset('recently-played')
        self.settings.reset('playlist-genres')
        self.settings.reset('custom-genres')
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

    def test_tracker_batches_refresh_collections_only_when_needed(self):
        song = self.song('Track')
        media = song.props.media
        media.set_id('urn:track')
        self.app.props.coregrilo.emit = Mock()
        wrapper = GrlTrackerWrapper.__new__(GrlTrackerWrapper)
        GObject.Object.__init__(wrapper)
        wrapper._application = self.app
        wrapper._desktop = True
        wrapper._source = Mock()
        wrapper._songs_model = self.songs
        wrapper._hash = {'urn:track': song}
        wrapper._batch_changed_media_ids = {}
        wrapper._containers_changed = False
        wrapper._content_changed_timeout = 0
        wrapper._tracker_wrapper = SimpleNamespace(
            props=SimpleNamespace(miner_fs_busname='test'), location_filter=lambda: '')
        wrapper._fast_options = Grl.OperationOptions()
        wrapper._tracker_playlists = Mock()
        wrapper._check_album_change = Mock()
        wrapper._check_artist_change = Mock()
        change = Grl.SourceChangeType
        notify = wrapper._batch_content_changed
        uri = Grl.Media.audio_new()
        uri.set_id('file:///test/Track')
        notify(None, [uri], change.REMOVED, False)
        self.assertEqual(wrapper._content_changed_timeout, 0)

        def flush():
            GLib.source_remove(wrapper._content_changed_timeout)
            wrapper._on_content_changed()

        def update():
            notify(None, [media, media], change.CHANGED, False)
            flush()
            deliver = wrapper._source.query.call_args.args[3]
            deliver(None, 0, media, 1, None)
            deliver(None, 0, None, 0, None)

        notify(None, [media], change.REMOVED, False)
        media.set_play_count(5)
        update()
        self.assertIs(self.songs[0], song)
        self.assertEqual(song.props.play_count, 5)
        wrapper._check_album_change.assert_not_called()
        wrapper._check_artist_change.assert_not_called()
        wrapper._tracker_playlists.check_smart_playlist_change.assert_called_once()
        media.set_album('Other')
        update()
        wrapper._check_album_change.assert_called_once()
        wrapper._check_artist_change.assert_called_once()
        unknown = Grl.Media.audio_new()
        unknown.set_id('urn:missing')
        notify(None, [unknown, media, media], change.REMOVED, False)
        flush()
        self.assertEqual(len(self.songs), 0)
        self.assertFalse(wrapper._hash)

    def test_large_genre_grid_keeps_album_rows_at_card_height(self):
        for index in range(100):
            self.album(f'Album {index}')._thumbnail = 'generic'
        group = SimpleNamespace(props=SimpleNamespace(name='French'),
                                albums=self.albums)
        page = GenreCollectionPage(
            self.app, self.library, group, 'albums', 'Albums')
        nav = Adw.NavigationView()
        nav.add(page)
        host = Adw.Window(default_width=1600, default_height=800, content=nav)
        self.addCleanup(host.destroy)
        host.present()
        spin(.2)
        scroll = page.get_child().get_child().get_last_child()
        grid = scroll.get_child()
        self.assertIsInstance(grid, Gtk.GridView)
        self.assertEqual(grid.props.model.get_n_items(), 100)
        item = grid.get_first_child()
        self.assertGreater(item.get_height(), 0)
        natural = item.measure(Gtk.Orientation.VERTICAL, item.get_width())[1]
        self.assertLessEqual(item.get_height(), natural + 24)
        self.assertGreater(scroll.get_vadjustment().get_upper(), grid.get_height())

    def test_multiple_tags_and_missing_tags_update_without_file_writes(self):
        tagged = self.song('One', [' Electronic ; HOUSE ; electronic ', 'R&B/Soul'])
        untagged = self.song('Two')
        groups = self.groups()
        self.assertEqual(set(groups), {None, 'fransk', 'electronic', 'house', 'r&b/soul', ''})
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
        self.assertEqual(set(self.groups()), {None, 'fransk'})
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

    def test_star_changes_only_favorites_and_preserves_source_order(self):
        last = self.song('Zulu')
        first = self.song('Alpha')
        middle = self.song('Beta')
        self.groups()
        changed = Mock()
        for signal in ('changed', 'history-changed'):
            self.library.connect(signal, changed)
        for song in (last, first, middle):
            song.props.favorite = True
        self.groups()
        self.assertEqual(list(self.library.favorite_songs), [first, middle, last])
        middle.props.favorite = False
        last.props.favorite = False
        last.props.favorite = True
        self.groups()
        self.assertEqual(list(self.library.favorite_songs), [first, last])
        # A Tracker reply replaces the media instance but repeats its fields.
        echo = Grl.Media.audio_new()
        echo.set_source('grl-tracker3-source')
        echo.set_id(last.props.media.get_id())
        echo.set_url(last.url)
        echo.set_title(last.title)
        echo.set_artist(last.artist)
        echo.set_album(last.album)
        echo.set_favourite(True)
        self.assertFalse(last.update(echo))
        self.groups()
        changed.assert_not_called()
        # A pending star must not reintroduce a song removed in the same burst.
        middle.props.favorite = True
        self.songs.remove(2)
        self.groups()
        self.assertEqual(list(self.library.favorite_songs), [first, last])

    def test_playback_only_refreshes_history_and_reuses_cards(self):
        albums = [self.album(title) for title in ('One', 'Two')]
        for album in albums:
            album._thumbnail = 'generic'
        songs = [self.song(title, ['Rock'], album=title) for title in ('One', 'Two')]
        self.groups()
        home = HomeView(self.app, self.library)
        changed = Mock()
        self.library.connect('changed', changed)
        for i in range(3):
            self.app.props.player.props.current_song = songs[i % 2]
            with patch('gnomemusic.librarybrowse.time.time', return_value=100 + i):
                self.app.props.player.emit('song-changed', 0)
            self.groups()
            if i == 0:
                original = home._recent.get_first_child()
            elif i == 1:
                self.assertIs(home._recent.get_last_child(), original)
            else:
                self.assertIs(home._recent.get_first_child(), original)
        changed.assert_not_called()
        self.assertEqual(list(self.library.recent_albums), albums)
        self.assertEqual(home._contents[home._recent], albums)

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

    def test_discovery_prefers_unheard_tracks_then_fewer_plays_per_track(self):
        # Deliberately oppose the alphabetic order, and include albums and
        # singles with different track counts.
        expected = []
        for title, counts in [('Zulu', [0, 0]), ('Unfinished', [1, 0, 0, 0]),
                              ('Partial', [1, 0]), ('Once', [1]),
                              ('Again', [4, 4])]:
            expected.append(self.album(title))
            for i, count in enumerate(counts):
                song = self.song(f'{title}-{i}', album=title)
                song.props.media.set_play_count(count)
                song.update(song.props.media)
        self.album('Not indexed yet')
        self.groups()
        self.assertEqual(list(self.library.discovery_albums), expected)
        self.assertTrue(all(album._model is None for album in self.albums))
        self.app.props.coregrilo.writeback_tracker.assert_not_called()

        # Counts alone can change without a new last-played timestamp.
        self.songs[-2].props.play_count = 0
        self.groups()
        self.assertEqual(list(self.library.discovery_albums),
                         expected[:3] + [expected[4], expected[3]])

    def test_discovery_uses_timestamps_and_live_starts_without_changing_recent(self):
        untouched = self.album('Untouched')
        self.song('Untouched', album='Untouched')
        partial = self.album('Partial')
        first = self.song('First', album='Partial')
        self.song('Second', album='Partial')
        old = self.album('Old')
        old_song = self.song('Old', album='Old')
        old_song.props.media.set_last_played(GLib.DateTime.new_from_unix_utc(100))
        old_song.update(old_song.props.media)
        self.groups()
        self.assertEqual(list(self.library.recent_albums), [old])
        self.app.props.player.props.current_song = first
        for stamp in (200, 300):
            with patch('gnomemusic.librarybrowse.time.time', return_value=stamp):
                self.app.props.player.emit('song-changed', 0)
        self.groups()
        self.assertEqual(list(self.library.discovery_albums), [untouched, partial, old])
        self.assertEqual(list(self.library.recent_albums), [partial, old])
        self.assertEqual(first.props.play_count, 0)
        self.app.props.coregrilo.writeback_tracker.assert_not_called()
        self.library.close()
        self.library = LibraryBrowse(self.app)
        self.assertEqual(list(self.library.discovery_albums), [untouched, partial, old])
        self.assertEqual(list(self.library.recent_albums), [partial, old])

    def test_discovery_matches_album_artist_and_drops_missing_tracks(self):
        compilation = self.album('Shared', 'Various Artists')
        solo = self.album('Shared', 'Solo')
        self.song('Guest', album='Shared', artist='Singer', album_artist='Various Artists')
        played = self.song('Solo', album='Shared', artist='Solo')
        played.props.play_count = 1
        self.groups()
        self.assertEqual(list(self.library.discovery_albums), [compilation, solo])
        self.songs.remove(0)
        self.groups()
        self.assertEqual(list(self.library.discovery_albums), [solo])
        self.albums.remove_all()
        self.groups()
        self.assertEqual(list(self.library.discovery_albums), [])

    def test_discovery_freshness_favors_time_away_without_hiding_unheard_tracks(self):
        now = 2_000_000_000
        old = self.album('Older')
        recent = self.album('Recent')
        unexplored = self.album('Mostly unheard')
        for title, size, listened, timestamp in [
                ('Older', 5, 3, now-30*86400),
                ('Recent', 2, 1, now), ('Mostly unheard', 10, 1, now)]:
            for i in range(size):
                song = self.song(f'{title}-{i}', album=title)
                if i < listened:
                    song.props.media.set_last_played(GLib.DateTime.new_from_unix_utc(timestamp))
                    song.props.media.set_play_count(1)
                    song.update(song.props.media)
        with patch('gnomemusic.librarybrowse.time.time', return_value=now):
            self.groups()
        self.assertEqual(list(self.library.discovery_albums), [unexplored, old, recent])
        # A month later, the temporary penalty no longer outweighs coverage.
        with patch('gnomemusic.librarybrowse.time.time', return_value=now+30*86400):
            self.library.refresh()
        self.assertEqual(list(self.library.discovery_albums), [unexplored, recent, old])
        self.app.props.coregrilo.writeback_tracker.assert_not_called()

    def test_discovery_quick_start_counts_less_than_a_confirmed_listen(self):
        quick = self.album('Quick skip')
        self.album('Half heard')
        started = self.song('Quick', album='Quick skip')
        heard = self.song('Heard', album='Half heard')
        self.song('Unheard', album='Half heard')
        heard.props.play_count = 1
        self.app.props.player.props.current_song = started
        self.app.props.player.emit('song-changed', 0)
        self.groups()
        self.assertIs(self.library.discovery_albums[0], quick)
        self.assertIs(self.library.recent_albums[0], quick)
        self.assertEqual(started.props.play_count, 0)
        self.app.props.coregrilo.writeback_tracker.assert_not_called()

    def test_discovery_ties_vary_between_launches_but_remain_stable_on_refresh(self):
        self.assertEqual(list(self.library.discovery_albums), [])
        for i in range(30):
            title = f'Album {i:02}'
            self.album(title)
            self.song(title, album=title)
        self.groups()
        self.library.close()
        with patch('gnomemusic.librarybrowse.urandom', return_value=b'first launch'):
            self.library = LibraryBrowse(self.app)
        original = list(self.library.discovery_albums)
        self.assertEqual(len(original), 8)
        self.assertNotEqual(original, list(self.core.props.albums_sort)[:8])
        changed = Mock()
        self.library.discovery_albums.connect('items-changed', changed)
        self.songs[0].update(self.songs[0].props.media)
        self.groups()
        self.assertEqual(list(self.library.discovery_albums), original)
        changed.assert_not_called()
        self.library.close()
        with patch('gnomemusic.librarybrowse.urandom', return_value=b'next launch'):
            self.library = LibraryBrowse(self.app)
        self.assertNotEqual(list(self.library.discovery_albums), original)
        self.assertTrue(all(album._model is None for album in self.albums))

    def test_home_uses_discovery_and_keeps_recent_cards_when_counts_change(self):
        old = self.album('Alpha')
        fresh = self.album('Zulu')
        for album in (old, fresh):
            album._thumbnail = 'generic'
        played = self.song('Old', album='Alpha')
        played.props.play_count = 1
        played.props.media.set_last_played(GLib.DateTime.new_from_unix_utc(100))
        self.song('New', album='Zulu')
        self.groups()
        view = HomeView(self.app, self.library)
        self.assertEqual(view._contents[view._albums], [fresh, old])
        self.assertEqual(view._contents[view._recent], [old])
        recent_card = view._recent.get_first_child()
        discovery_card = view._albums.get_first_child()
        played.props.play_count = 2
        self.groups()
        self.assertIs(view._recent.get_first_child(), recent_card)
        self.assertIs(view._albums.get_first_child(), discovery_card)
        with patch('gnomemusic.views.homeview.AlbumNavigationPage') as page:
            discovery_card.emit('clicked')
            page.assert_called_once_with(self.app, fresh)
            self.app.props.window.props.navigation_view.push.assert_called_once_with(
                page.return_value)
        self.assertEqual(list(self.core.props.playlist), [])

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

    def playlist(self, identifier, title='Playlist'):
        self.app.props.notificationmanager = Mock()
        media = Grl.Media.container_new()
        media.set_id(identifier)
        media.set_creation_date(GLib.DateTime.new_now_utc())
        media.set_title(title)
        playlist = Playlist(media=media, application=self.app,
            tracker_wrapper=SimpleNamespace(props=SimpleNamespace(local_db=Mock())))
        self.core.props.playlists.append(playlist)
        return playlist

    def test_playlist_genres_persist_by_id_and_do_not_retag_songs(self):
        song = self.song('One', ['Rock'])
        first = self.playlist('urn:playlist:one', 'Same name')
        second = self.playlist('urn:playlist:two', 'Same name')
        self.library.set_playlist_genres(first, ['French', ' rock ', 'ROCK'])
        groups = self.groups()
        self.assertEqual(self.library.playlist_genres(first), ['French', 'rock'])
        self.assertEqual(list(groups['fransk'].playlists), [first])
        self.assertEqual(self.library.playlist_genres(second), [])
        self.assertEqual(song.props.genres, ('Rock',))
        self.assertIsNone(first._model)  # Labeling never loads playlist tracks.
        first._title = 'Renamed'
        self.library.close()
        self.library = LibraryBrowse(self.app)
        self.assertEqual(self.library.playlist_genres(first), ['French', 'rock'])
        self.assertEqual(list(self.library.get_genre('fransk').playlists), [first])
        self.core.props.playlists.remove(0)
        self.groups()
        self.assertEqual(list(self.library.get_genre('fransk').playlists), [])
        self.app.props.coregrilo.writeback_tracker.assert_not_called()

    def test_genre_collections_contain_matching_albums_and_round_artist_models(self):
        first = self.album('Shared title', 'One artist')
        self.album('Shared title', 'Other artist')
        media = Grl.Media.container_new()
        media.set_artist('One artist')
        artist = CoreArtist(self.app, media)
        artists = Gio.ListStore.new(CoreArtist)
        artists.append(artist)
        self.core.props.artists_proxy.append(artists)
        song = self.song('One', ['Rock'], album='Shared title', artist='One artist')
        group = self.groups()['rock']
        self.assertEqual(list(group.albums), [first])
        self.assertEqual(list(group.artists), [artist])
        song.props.genres = ('Pop',)
        self.groups()
        self.assertEqual(list(group.albums), [])
        self.assertEqual(list(group.artists), [])
        self.assertEqual(list(self.library.get_genre('pop').albums), [first])

    def test_playlist_dialog_preserves_ampersands_custom_labels_and_cancellation(self):
        playlist = self.playlist('urn:test')
        self.library.set_playlist_genres(playlist, ['R&B/Soul'])
        self.groups()
        dialog = PlaylistGenreDialog(self.library, playlist)
        row = next(row for row in dialog._list if row.props.title == 'R&B/Soul')
        self.assertFalse(row.props.use_markup)
        dialog._choices['fransk'][1].props.active = True
        self.assertEqual(self.library.playlist_genres(playlist), ['R&B/Soul'])
        dialog._entry.props.text = 'Downtempo; Jazz'
        dialog._save()
        self.assertEqual(set(self.library.playlist_genres(playlist)),
                         {'R&B/Soul', 'French', 'Downtempo', 'Jazz'})
        self.groups()
        fresh = PlaylistGenreDialog(self.library, playlist)
        self.assertTrue(fresh._choices['jazz'][1].props.active)
        for _, checkbox in fresh._choices.values():
            checkbox.props.active = False
        fresh._save()
        self.groups()
        self.assertEqual(self.library.playlist_genres(playlist), [])
        self.assertIsNotNone(self.library.get_genre('fransk'))
        self.assertIsNone(self.library.get_genre('jazz'))

    def test_grid_keeps_all_live_genres_and_has_fransk_when_empty(self):
        view = GenreGrid(self.app, self.library)
        self.assertEqual([g.key for g in view._model], ['fransk'])
        self.assertEqual(view._model[0].props.name, 'French')
        for index in range(30):
            self.song(str(index), [f'Genre {index:02}'])
        self.groups()
        self.assertEqual(len(view._model), 31)
        self.assertEqual([g.key for g in view._model],
                         [g.key for g in self.library.genres if g.key is not None])

    def search_view(self):
        class WindowStub(GObject.Object):
            navigation_view = GObject.Property(type=Adw.NavigationView)
            headerbar = GObject.Property(type=GObject.Object)
            default_width = GObject.Property(type=int, default=1000)
        window = WindowStub(navigation_view=Adw.NavigationView(), headerbar=Gtk.Box())
        window._library_browse = self.library
        window.show_genre = Mock()
        self.app.props.window = window
        self.app.props.coregrilo.search = Mock()
        view = SearchView(self.app)
        view.props.search_mode_active = True
        return view

    def test_genre_only_search_is_a_result_and_clearing_removes_it(self):
        view = self.search_view()
        window = self.app.props.window
        self.app.props.search.props.query = 'FRAN'
        self.assertEqual([g.key for g in view._genre_model], ['fransk'])
        self.assertEqual(view.props.search_state, Search.State.RESULT)
        card = view._genre_flowbox.get_first_child().get_child()
        card.emit('clicked')
        window.show_genre.assert_called_once_with('fransk')
        self.app.props.search.props.query = 'French'
        self.assertEqual(len(view._genre_model), 1)
        self.app.props.search.props.query = 'no such genre'
        self.assertEqual(view.props.search_state, Search.State.NO_RESULT)
        self.app.props.search.props.query = ''
        self.assertEqual(view.props.search_state, Search.State.NONE)
        self.assertEqual(len(view._genre_model), 0)

    def test_each_search_section_matches_its_own_name(self):
        from gi.repository import Tracker

        # Run the real SPARQL against a private in-memory music index.
        def database():
            db = Tracker.SparqlConnection.new(
                Tracker.SparqlConnectionFlags.NONE, None,
                Tracker.sparql_get_ontology_nepomuk(), None)
            self.addCleanup(db.close)
            return db

        index, db = database(), database()
        db.map_connection('music', index)
        index.update("""
            INSERT DATA { GRAPH tracker:Audio {
                <urn:artist> a nmm:Artist ; nmm:artistName 'Fetty Wap' .
                <urn:guest> a nmm:Artist ; nmm:artistName 'Guest' .
                <urn:album> a nmm:MusicAlbum ; nie:title 'Fetty Wap' .
                <urn:other> a nmm:MusicAlbum ; nie:title 'Café' ;
                    nmm:albumArtist <urn:artist> .
                <urn:track> a nmm:MusicPiece ; nie:title '679 (feat. Monty)' ;
                    nmm:artist <urn:artist> ; nmm:musicAlbum <urn:album> .
                <urn:duet> a nmm:MusicPiece ; nie:title 'Duet (feat. Fetty Wap)' ;
                    nmm:artist <urn:guest> ; nmm:musicAlbum <urn:other> .
            } }
        """, None)

        wrapper = GrlTrackerWrapper.__new__(GrlTrackerWrapper)
        GObject.Object.__init__(wrapper)
        wrapper._notificationmanager = Mock()
        wrapper._tracker_wrapper = SimpleNamespace(
            props=SimpleNamespace(miner_fs_busname='test'), location_filter=lambda: '')
        wrapper._fast_options = Grl.OperationOptions()
        wrapper._source = Mock()
        artists = Gio.ListStore.new(CoreArtist)
        for name, store in (('artists', artists), ('albums', self.albums),
                            ('songs', self.songs)):
            results = Gtk.FilterListModel.new(store, Gtk.AnyFilter())
            setattr(wrapper, f'_{name}_search', results)
            getattr(self.core.props, f'{name}_search_proxy').append(results)

        media = Grl.Media.container_new()
        media.set_id('urn:artist')
        media.set_artist('Fetty Wap')
        artist = CoreArtist(self.app, media)
        artist._thumbnail = 'generic'
        artists.append(artist)
        album = self.album('Fetty Wap', 'Fetty Wap')
        other = self.album('Café', 'Fetty Wap')
        track = self.song('679 (feat. Monty)', album='Fetty Wap', artist='Fetty Wap')
        duet = self.song('Duet (feat. Fetty Wap)', album='Café', artist='Guest')
        for item, key in ((album, 'album'), (other, 'other'),
                          (track, 'track'), (duet, 'duet')):
            item.props.media.set_id('urn:' + key)
            item._thumbnail = 'generic'
        view = self.search_view()

        def submit(text):
            self.app.props.search.props.query = text
            wrapper._source.reset_mock()
            wrapper.search(text)
            return wrapper._source.query.call_args_list.copy()

        def deliver(queries):
            for call in queries:
                query, _, _, callback = call.args
                cursor = db.query(query.replace('dbus:test', 'private:music'), None)
                while cursor.next(None):
                    result = Grl.Media.audio_new()
                    result.set_id(cursor.get_string(1)[0])
                    callback(None, 0, result, 1, None)
                cursor.close()
                callback(None, 0, None, 0, None)

        stale = submit('Monty')
        deliver(submit('FeTTy'))
        deliver(stale)
        self.assertEqual(list(view._artist_model), [artist])
        self.assertEqual(list(view._album_model), [album])
        self.assertEqual(list(view._model), [duet])
        deliver(submit('679'))
        self.assertEqual(list(view._model), [track])
        self.assertFalse(view._artist_header.props.visible)
        self.assertFalse(view._album_header.props.visible)
        deliver(submit('cafe'))
        self.assertEqual(list(view._album_model), [other])
        self.assertFalse(view._songs_header.props.visible)
        deliver(submit('Guest'))
        self.assertEqual(view.props.search_state, Search.State.NO_RESULT)

    def test_generic_song_search_ignores_artist_source_and_late_results(self):
        source = Mock()
        source.props.source_name = 'Fetty'
        wrapper = GrlSearchWrapper(source, self.app)
        song = self.song('679 (feat. Monty)', artist='Fetty Wap')
        wrapper.search('fetty')
        stale = source.search.call_args.args[-1]
        wrapper.search('679')
        wrapper.search('fetty')
        current = source.search.call_args.args[-1]
        current(source, 1, song.props.media, 0, None)
        duet = self.song('Duet (feat. Fetty Wap)')
        stale(source, 0, duet.props.media, 0, None)
        self.assertEqual(len(self.core.props.songs_search), 0)
        current(source, 1, duet.props.media, 0, None)
        self.assertEqual(len(self.core.props.songs_search), 1)
        self.assertEqual(self.core.props.songs_search[0].props.title,
                         'Duet (feat. Fetty Wap) (Fetty)')

    def test_search_previews_survive_resizing_before_results_are_visible(self):
        view = self.search_view()
        window = self.app.props.window
        # The real window also resizes while Home is showing and Search has
        # never been allocated. This used to set both preview sizes to zero.
        window.props.default_width = 1450
        artists = Gio.ListStore.new(CoreArtist)
        albums = Gio.ListStore.new(CoreAlbum)
        self.core.props.artists_search_proxy.append(
            Gtk.FilterListModel.new(artists, None))
        self.core.props.albums_search_proxy.append(
            Gtk.FilterListModel.new(albums, None))

        media = Grl.Media.container_new()
        media.set_artist('Coldplay')
        artist = CoreArtist(self.app, media)
        artist._thumbnail = 'generic'
        self.app.props.search.props.query = 'Cold'
        artists.append(artist)
        self.assertEqual(view.props.search_state, Search.State.RESULT)
        self.assertTrue(view._artist_header.props.visible)
        tile = view._artist_flowbox.get_child_at_index(0)
        self.assertIsNotNone(tile)
        self.assertIs(tile.props.coreartist, artist)
        self.assertFalse(view._album_header.props.visible)

        artists.remove_all()
        self.assertEqual(view.props.search_state, Search.State.NO_RESULT)
        # Even a narrow window must retain an album/artist preview.
        window.props.default_width = 360
        album = self.album('Dans ma ruche', 'Guizmo')
        album._thumbnail = 'generic'
        self.app.props.search.props.query = 'Dans ma'
        albums.append(album)
        self.assertEqual(view.props.search_state, Search.State.RESULT)
        self.assertTrue(view._album_header.props.visible)
        tile = view._album_flowbox.get_child_at_index(0)
        self.assertIsNotNone(tile)
        self.assertIs(tile.props.corealbum, album)
        self.assertFalse(view._artist_header.props.visible)

    def test_playlist_only_genre_landing_shows_playlist_without_invented_albums(self):
        playlist = self.playlist('urn:test')
        self.library.set_playlist_genres(playlist, ['Fransk'])
        self.groups()
        group = self.library.get_genre('fransk')
        page = GenreNavigationPage(self.app, self.library, group)
        self.assertTrue(page._sections['playlists'].props.visible)
        self.assertFalse(page._sections['albums'].props.visible)
        self.assertFalse(page._sections['songs'].props.visible)
        self.assertFalse(page._empty.props.visible)
        self.library.set_playlist_genres(playlist, [])
        self.groups()
        self.assertFalse(page._sections['playlists'].props.visible)
        self.assertTrue(page._empty.props.visible)


class LibrarySyncTests(unittest.TestCase):
    """The terminal can share GTK's sorted models and keep its own revision."""

    song = LibraryBrowseTests.song
    playlist = LibraryBrowseTests.playlist

    def setUp(self):
        from gnomemusic.controls import Controls
        from gnomemusic.coregrilo import CoreGrilo
        from gnomemusic.player import Player
        LibraryBrowseTests.setUp(self)
        grilo = CoreGrilo.__new__(CoreGrilo)
        GObject.Object.__init__(grilo)
        grilo._tracker_wrapper = Mock()
        self.app.props.coregrilo = grilo
        self.app.props.player = Player(self.app)
        self.controls = Controls(self.app, Mock())

    def tearDown(self):
        self.controls.close()
        self.app.props.player.close()
        LibraryBrowseTests.tearDown(self)

    def catalog(self, since=None):
        return self.controls.handle(dict(op='catalog', since=since))

    def test_sorted_insert_remove_and_retag_replay_in_order(self):
        alpha = self.song('Alpha')
        zulu = self.song('Zulu')
        spin(.15)
        snapshot = self.catalog()
        middle = self.song('Middle')
        spin(.15)
        delta = self.catalog(snapshot['revision'])
        self.assertNotIn('tracks', delta)
        rows = snapshot['tracks']
        for edit in delta['changes']:
            start = edit['start']
            end = start + len(edit['removed'])
            self.assertEqual([r['id'] for r in rows[start:end]], edit['removed'])
            rows[start:end] = edit['added']
        self.assertEqual(rows, self.catalog()['tracks'])
        self.assertEqual([r['id'] for r in rows], [alpha.grlid, middle.grlid, zulu.grlid])
        middle.props.genres = ('Rock',)
        self.app.props.coregrilo.emit('song-updated', middle)
        change = self.catalog(delta['revision'])
        self.assertEqual(change['changes'][0]['track']['genres'], ['Rock'])
        self.songs.remove(2)
        spin(.15)
        deleted = self.catalog(change['revision'])
        self.assertEqual(deleted['changes'][0]['removed'], [middle.grlid])
        self.assertEqual([r['id'] for r in self.catalog()['tracks']], [alpha.grlid, zulu.grlid])
        with self.assertRaises(ValueError):
            self.controls.handle(dict(op='star', id=middle.grlid))

    def test_playlist_updates_and_expired_history(self):
        song = self.song('One')
        spin(.15)
        base = self.catalog()['revision']
        self.playlist('urn:playlist:test')
        update = self.catalog(base)
        self.assertNotIn('tracks', update)
        self.assertEqual(update['playlists'][0]['title'], 'Playlist')
        for i in range(35):
            song.props.favorite = not song.props.favorite
        full = self.catalog(base)
        self.assertTrue(full['tracks'][0]['favorite'])
        self.assertNotIn('changes', full)
        self.assertEqual(self.catalog(full['revision'])['changes'], [])

    def test_star_catches_up_on_pending_queue_insert(self):
        song = self.song('One')
        spin(.15)
        self.catalog()
        old = self.controls.handle(dict(op='queue'))
        self.app.props.player.enqueue(song)
        song.props.favorite = True
        delta = self.controls.handle(dict(op='queue', since=old['revision']))
        self.assertTrue(delta['edits'][0]['added'][0]['favorite'])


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
