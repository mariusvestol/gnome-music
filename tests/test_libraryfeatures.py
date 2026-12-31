"""Library favorites, playlist covers and page-local controls."""
import gc
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import weakref

import test_librarybrowse as fixture
from test_queue_audio import spin, CALLBACK_ERRORS
from gi.repository import Adw, GdkPixbuf, Gio, Gtk
from gnomemusic.coresong import CoreSong
from gnomemusic.coredisc import CoreDisc
from gnomemusic.views.homeview import HomeView
from gnomemusic.widgets.albumwidget import AlbumWidget
from gnomemusic.widgets.headerbar import HeaderBar
from gnomemusic.widgets.navigation import NavigationSidebar
from gnomemusic.librarybrowse import LibraryBrowse
from gnomemusic.playlistart import (
    BUILTIN_COVERS, PlaylistCover, cover_uri, import_cover, set_cover)
from gnomemusic.widgets.playlistcontrols import PlaylistControls
from gnomemusic.widgets.playlistdialog import PlaylistDialog
from gnomemusic.views.libraryview import LibraryView
from gnomemusic.widgets.favoritebutton import FavoriteButton
from gnomemusic.widgets.playlistnavigationpage import PlaylistNavigationPage


class LibraryFeaturesTests(unittest.TestCase):
    song = fixture.LibraryBrowseTests.song
    album = fixture.LibraryBrowseTests.album
    playlist = fixture.LibraryBrowseTests.playlist
    groups = fixture.LibraryBrowseTests.groups

    def setUp(self):
        fixture.LibraryBrowseTests.setUp(self)
        for key in ('favorite-albums', 'favorite-genres', 'playlist-covers'):
            self.settings.reset(key)
        self.app.props.window._library_browse = self.library
        self.temp = tempfile.TemporaryDirectory()
        self.folder = Path(self.temp.name)
        self.cover_path = patch('gnomemusic.playlistart.cover_folder',
                                return_value=self.folder / 'covers')
        self.cover_path.start()

    def tearDown(self):
        fixture.LibraryBrowseTests.tearDown(self)
        self.cover_path.stop()
        self.temp.cleanup()

    def test_playlist_picker_toggles_each_row_and_only_adds_on_confirm(self):
        tracks = [self.song('One'), self.song('Two')]
        for i in range(3):
            self.playlist(f'urn:playlist:{i}', f'List {i}').add_songs = Mock()
        host = Adw.Window(default_width=800, default_height=700)
        self.addCleanup(host.destroy)
        host.present()
        dialog = PlaylistDialog(self.app, tracks)
        dialog.present(host)
        spin(.15)
        first, second, third = dialog._listbox
        self.assertFalse(any(r.props.selected for r in dialog._listbox))
        self.assertFalse(dialog._select_button.props.sensitive)
        first.activate()
        self.assertTrue(dialog._select_button.props.sensitive)
        first.activate()
        self.assertFalse(dialog._select_button.props.sensitive)
        second.activate()
        first.activate()
        third.activate()
        first.activate()
        dialog._new_playlist_entry.grab_focus()
        self.assertEqual([r.props.selected for r in dialog._listbox],
                         [False, True, True])
        for row in dialog._listbox:
            row.props.playlist.add_songs.assert_not_called()
        dialog._select_button.emit('clicked')
        first.props.playlist.add_songs.assert_not_called()
        for row in (second, third):
            row.props.playlist.add_songs.assert_called_once_with(tracks)

    def test_playlist_creation_preserves_choices_and_cancel_adds_no_songs(self):
        def create(title, callback):
            created = self.playlist('urn:playlist:new', title)
            created.add_songs = Mock()
            callback(created)

        self.app.props.coregrilo.create_playlist = create
        self.playlist('urn:playlist:old').add_songs = Mock()
        dialog = PlaylistDialog(self.app, [self.song('Song')])
        host = Adw.Window(default_width=800, default_height=700)
        self.addCleanup(host.destroy)
        host.present()
        dialog.present(host)
        dialog._listbox.get_row_at_index(0).activate()
        dialog._new_playlist_entry.props.text = 'New & Old'
        dialog._new_playlist_button.emit('clicked')
        rows = list(dialog._listbox)
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row.props.selected for row in rows))
        dialog._cancel_button.emit('clicked')
        for row in rows:
            row.props.playlist.add_songs.assert_not_called()

    def test_first_playlist_waits_for_add_and_can_be_unchecked(self):
        tracks = [self.song('First track')]
        dialog = PlaylistDialog(self.app, tracks)
        host = Adw.Window(default_width=800, default_height=700)
        self.addCleanup(host.destroy)
        host.present()
        dialog.present(host)
        self.app.props.coregrilo.create_playlist = Mock()
        dialog._first_playlist_entry.props.text = 'First'
        dialog._first_playlist_button.emit('clicked')
        _, created = self.app.props.coregrilo.create_playlist.call_args.args
        playlist = self.playlist('urn:playlist:first', 'First')
        playlist.add_songs = Mock()
        created(playlist)
        row = dialog._listbox.get_row_at_index(0)
        self.assertTrue(row.props.selected)
        playlist.add_songs.assert_not_called()
        row.activate()
        self.assertFalse(dialog._select_button.props.sensitive)
        row.activate()
        dialog._select_button.emit('clicked')
        playlist.add_songs.assert_called_once_with(tracks)

    def test_sidebar_and_pill_share_destinations_and_live_playlist_rows(self):
        visits = []
        sidebar = NavigationSidebar(self.app, visits.append, Mock())
        header = HeaderBar(visits.append, Mock(), Mock())
        first = self.playlist('urn:playlist:one', 'First')
        row = sidebar._playlists.get_row_at_index(0)
        self.assertIs(row.key, first)
        self.assertIsNone(first._model)
        first._title = 'Renamed'
        first.notify('title')
        self.assertEqual(row.get_child().get_last_child().get_label(), 'Renamed')
        sidebar._playlists.emit('row-activated', row)
        header._buttons['home'].emit('clicked')
        self.assertEqual(visits, [first, 'home'])
        sidebar.select(first)
        self.assertTrue(row.has_css_class('current'))
        sidebar.select('home')
        self.assertFalse(row.has_css_class('current'))
        self.assertTrue(sidebar._rows['home'].has_css_class('current'))
        self.assertEqual(list(header._buttons),
                         ['home', 'audiobooks', 'radio', 'search'])
        self.assertIn('favorite-songs', sidebar._rows)
        header.select('favorite-songs', False)
        self.assertFalse(any(button.has_css_class('current')
                             for button in header._buttons.values()))
        header.select('audiobooks', False)
        self.assertTrue(header._buttons['audiobooks'].has_css_class('current'))
        self.assertIsNone(first._model)
        self.core.props.playlists.remove_all()
        self.assertIsNone(sidebar._playlists.get_row_at_index(0))

    def test_home_waits_for_sorted_models_when_playlists_are_added(self):
        view = HomeView(self.app, self.library)
        for index in range(8):
            self.playlist(str(index))
        self.groups()
        self.assertEqual(len(view._contents[view._playlists]), 6)
        self.assertTrue(all(item is not None
                            for item in view._contents[view._playlists]))

    def test_album_star_does_not_star_tracks_and_widget_is_released(self):
        album = self.album()
        album._model = Gio.ListStore.new(CoreDisc)
        album._thumbnail = 'generic'
        song = self.song('One')
        widget = AlbumWidget(self.app)
        widget.props.corealbum = album
        widget._favorite_button.props.active = True
        self.groups()
        self.assertTrue(self.library.is_favorite_album(album))
        self.assertFalse(song.props.favorite)
        reference = weakref.ref(widget)
        del widget
        gc.collect()
        self.assertIsNone(reference())
        self.library.set_favorite_album(album, False)
        self.groups()

    def test_song_album_and_genre_favorites_are_independent_and_persist(self):
        album = self.album('First')
        other = self.album('Other')
        song = self.song('One', ['French'], album='First')
        song.props.favorite = True
        group = self.groups()['fransk']
        self.library.set_favorite_album(other, True)
        self.library.set_favorite_genre(group, True)
        self.groups()
        self.assertEqual(list(self.library.favorite_songs), [song])
        self.assertEqual(list(self.library.favorite_albums), [other])
        self.assertEqual(list(self.library.favorite_genres), [group])
        self.assertIsNone(album._model)
        self.assertIsNone(other._model)
        before = self.app.props.coregrilo.writeback_tracker.call_count
        self.library.close()
        self.library = LibraryBrowse(self.app)
        self.assertTrue(self.library.is_favorite_album(other))
        self.assertTrue(self.library.is_favorite_genre(group))
        self.assertFalse(self.library.is_favorite_album(album))
        # Reindexing creates a different object; metadata identity stays saved.
        self.albums.remove(1)
        reindexed = self.album('Other')
        self.groups()
        self.assertEqual(list(self.library.favorite_albums), [reindexed])
        self.assertEqual(self.app.props.coregrilo.writeback_tracker.call_count,
                         before)
        self.library.set_favorite_album(reindexed, False)
        self.library.set_favorite_genre(group, False)
        song.props.favorite = False
        self.groups()
        self.assertEqual(len(self.library.favorite_albums), 0)
        self.assertEqual(len(self.library.favorite_genres), 0)
        self.assertEqual(len(self.library.favorite_songs), 0)

    def test_library_has_separate_favorites_and_does_not_load_playlists(self):
        favorite_playlist = self.playlist('favorites')
        favorite_playlist.props.tag_text = 'FAVORITES'
        ordinary = self.playlist('one')
        song = self.song('Favorite', ['Rock'])
        song.props.favorite = True
        self.groups()
        view = LibraryView(self.app, self.library)
        self.assertEqual([p.props.name for p in view._stack.get_pages()],
                         ['songs', 'playlists', 'albums', 'genres'])
        self.assertEqual(list(view._playlists), [ordinary])
        self.assertIsNone(ordinary._model)
        songs = view._stack.get_child_by_name('songs')
        self.assertEqual(list(songs._songs), [song])
        self.core.props.active_core_object = songs._songs
        before = list(self.core.props.playlist)
        song.props.favorite = False
        self.groups()
        self.assertEqual(list(songs._songs), [])
        self.assertEqual(list(self.core.props.playlist), before)

    def _image(self, name='original.png', color=0xaabbccff):
        file = self.folder / name
        image = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 1200, 800)
        image.fill(color)
        image.savev(str(file), 'png', [], [])
        return file

    def _import(self, playlist, path):
        results = []
        import_cover(self.settings, playlist, str(path), results.append)
        self.assertTrue(spin(4, lambda: bool(results)))
        return results[0]

    def test_cover_is_a_bounded_copy_and_survives_rename_and_failed_import(self):
        playlist = self.playlist('one')
        original = self._image()
        original_bytes = original.read_bytes()
        self.assertTrue(self._import(playlist, original))
        uri = cover_uri(self.settings, playlist)
        target = Path(Gio.File.new_for_uri(uri).get_path())
        image = GdkPixbuf.Pixbuf.new_from_file(str(target))
        self.assertEqual(image.get_width(), image.get_height())
        self.assertLessEqual(image.get_width(), 512)
        playlist._title = 'Renamed'
        self.assertEqual(cover_uri(self.settings, playlist), uri)
        self.assertEqual(original.read_bytes(), original_bytes)
        bad = self.folder / 'bad.png'
        bad.write_bytes(b'not an image')
        self.assertFalse(self._import(playlist, bad))
        self.assertEqual(cover_uri(self.settings, playlist), uri)
        self.assertTrue(self._import(playlist, original))
        self.assertFalse(target.exists())
        set_cover(self.settings, playlist, None)
        self.assertEqual(cover_uri(self.settings, playlist), 'generic')
        self.assertEqual(list((self.folder / 'covers').iterdir()), [])
        self.assertEqual(original.read_bytes(), original_bytes)

    def test_cover_cancellation_keeps_original_and_existing_selection(self):
        playlist = self.playlist('one')
        original = self._image()
        self.assertTrue(self._import(playlist, original))
        uri = cover_uri(self.settings, playlist)
        results = []
        cancel = import_cover(self.settings, playlist, str(original), results.append)
        cancel.cancel()
        self.assertTrue(spin(4, lambda: bool(results)))
        self.assertEqual(results, [False])
        self.assertEqual(cover_uri(self.settings, playlist), uri)
        self.assertEqual(len(list((self.folder / 'covers').iterdir())), 1)

    def test_covers_load_only_when_mapped_and_discarded_widgets_release(self):
        playlist = self.playlist('one')
        self.assertTrue(self._import(playlist, self._image()))
        image = PlaylistCover(self.settings, playlist)
        self.assertIsNone(image.props.paintable.props.coreobject)
        window = Gtk.Window(child=image)
        window.present()
        self.assertTrue(spin(3, lambda: image.props.paintable._texture is not None))
        set_cover(self.settings, playlist, None)
        spin(.2)
        self.assertIsNone(image.props.paintable._texture)
        self.assertEqual(image._art.props.thumbnail, 'generic')
        window.props.child = None
        self.assertIsNone(image.props.paintable.props.coreobject)
        self.assertIsNone(image.props.paintable._texture)
        reference = weakref.ref(image)
        del image
        gc.collect()
        self.assertIsNone(reference())
        window.destroy()
        host = Gtk.Box()
        group = self.groups()['fransk']
        references = []
        for _ in range(40):
            button = FavoriteButton(self.library, 'genre', group)
            host.append(button)
            references.append(weakref.ref(button))
            host.remove(button)
            del button
        gc.collect()
        self.assertTrue(all(reference() is None for reference in references))
        self.library.set_favorite_genre(group, True)
        self.groups()

    def test_smart_covers_follow_theme_and_custom_images_take_priority(self):
        style = Adw.StyleManager.get_default()
        previous = style.props.color_scheme
        host = Gtk.Box()
        window = Gtk.Window(child=host)
        covers = []
        try:
            for tag in BUILTIN_COVERS:
                playlist = self.playlist(tag)
                playlist.props.is_smart = True
                playlist.props.tag_text = tag
                image = PlaylistCover(self.settings, playlist)
                covers.append((playlist, image))
                host.append(image)
            window.present()
            for scheme, dark in ((Adw.ColorScheme.FORCE_LIGHT, False),
                                 (Adw.ColorScheme.FORCE_DARK, True)):
                style.props.color_scheme = scheme
                self.assertTrue(spin(4, lambda: all(
                    image.props.paintable._texture is not None
                    for _, image in covers)))
                for playlist, image in covers:
                    self.assertEqual(image._art.props.thumbnail,
                                     cover_uri(self.settings, playlist, dark))
                    self.assertTrue(image._art.props.thumbnail.endswith(
                        '-dark.svg' if dark else '-light.svg'))
                    self.assertLessEqual(image.props.paintable._texture.get_width(),
                                         192 * image.get_scale_factor())
                    self.assertIsNone(playlist._model)
            playlist, image = covers[0]
            controls = PlaylistControls()
            controls.props.application = self.app
            controls.props.playlist = playlist
            self.assertFalse(controls._remove_cover_action.props.enabled)
            self.assertTrue(self._import(playlist, self._image()))
            custom = cover_uri(self.settings, playlist)
            self.assertTrue(spin(4, lambda: image.props.paintable._texture is not None))
            self.assertTrue(controls._remove_cover_action.props.enabled)
            texture = image.props.paintable._texture
            style.props.color_scheme = Adw.ColorScheme.FORCE_LIGHT
            self.assertEqual(image._art.props.thumbnail, custom)
            self.assertIs(image.props.paintable._texture, texture)
            controls._remove_cover_action.activate(None)
            self.assertTrue(spin(4, lambda: image.props.paintable._texture is not None))
            self.assertTrue(image._art.props.thumbnail.endswith('-light.svg'))
            self.assertFalse(controls._remove_cover_action.props.enabled)
            host.remove(image)
            style.props.color_scheme = Adw.ColorScheme.FORCE_DARK
            self.assertIsNone(image.props.paintable.props.coreobject)
            self.assertIsNone(image.props.paintable._texture)
            host.append(image)
            self.assertTrue(spin(4, lambda: image.props.paintable._texture is not None))
            self.assertTrue(image._art.props.thumbnail.endswith('-dark.svg'))
            ordinary = self.playlist('ordinary', 'Most Played')
            ordinary.props.tag_text = 'MOST_PLAYED'
            self.assertEqual(cover_uri(self.settings, ordinary), 'generic')
            ordinary.props.is_smart = True
            ordinary.props.tag_text = 'UNKNOWN'
            self.assertEqual(cover_uri(self.settings, ordinary), 'generic')
        finally:
            window.destroy()
            style.props.color_scheme = previous
            spin(.1)

    def test_smart_playlist_only_updates_while_its_page_exists(self):
        playlist = self.playlist('smart')
        playlist.props.is_smart = True
        playlist.props.model = Gio.ListStore.new(CoreSong)
        playlist.update = Mock()
        page = PlaylistNavigationPage(self.app, playlist)
        self.core.emit('smart-playlist-change')
        self.assertEqual(playlist.update.call_count, 2)
        reference = weakref.ref(page.widget)
        del page
        gc.collect()
        self.assertIsNone(reference())
        self.core.emit('smart-playlist-change')
        self.assertEqual(playlist.update.call_count, 2)

    def test_two_playlist_pages_have_independent_actions_and_release_on_pop(self):
        first, second = self.playlist('one'), self.playlist('two')
        for index, playlist in enumerate((first, second)):
            playlist.props.model = Gio.ListStore.new(CoreSong)
            playlist.props.model.append(self.song(str(index)))
            playlist.props.count = 1
        self.app.props.player.play = Mock()
        self.groups()
        navigation = Adw.NavigationView()
        navigation.add(Adw.NavigationPage(title='Library', tag='library', child=Gtk.Box()))
        window = Gtk.Window(child=navigation, default_width=1000, default_height=700)
        window.present()
        page = PlaylistNavigationPage(self.app, first)
        navigation.push(page)
        spin(.3)
        other = PlaylistNavigationPage(self.app, second)
        navigation.push(other)
        spin(.3)
        self.assertIs(page.widget._pl_ctrls.props.playlist, first)
        self.assertIs(other.widget._pl_ctrls.props.playlist, second)
        page.widget._pl_ctrls._rename_action.activate(None)
        self.assertTrue(page.rename_active)
        self.assertFalse(other.rename_active)
        page.widget._pl_ctrls._play_action.activate(None)
        self.assertIs(self.core.props.active_core_object, first)
        other.widget._pl_ctrls._play_button.emit('clicked')
        self.assertIs(self.core.props.active_core_object, second)
        self.assertEqual(self.app.props.player.play.call_count, 2)
        self.library.set_playlist_genres(second, ['Rock', 'French'])
        self.groups()
        self.assertEqual(self.library.playlist_genres(first), [])
        self.assertEqual(set(self.library.playlist_genres(second)), {'Rock', 'French'})
        references = [
            weakref.ref(widget) for p in (page, other)
            for widget in (p, p.widget, p.widget._pl_ctrls,
                           p.widget._songs_list.get_row_at_index(0))]
        navigation.replace_with_tags(['library'])
        del page, other
        spin(.4)
        gc.collect()
        self.core.emit('smart-playlist-change')
        for reference in references:
            self.assertIsNone(reference())
        window.destroy()
        self.assertEqual(CALLBACK_ERRORS, [])
