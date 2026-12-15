# Copyright 2019 The GNOME Music developers
#
# GNOME Music is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation; either version 2 of the License, or
# (at your option) any later version.
#
# GNOME Music is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License along
# with GNOME Music; if not, write to the Free Software Foundation, Inc.,
# 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.
#
# The GNOME Music authors hereby grant permission for non-GPL compatible
# GStreamer plugins to be used and distributed together with GStreamer
# and GNOME Music.  This permission is above and beyond the permissions
# granted by the GPL license by which GNOME Music is covered.  If you
# modify this code, you may extend this exception to your version of the
# code, but you are not obligated to do so.  If you do not wish to do so,
# delete this exception statement from your version.

from typing import Optional

from gi.repository import Adw, Gtk, Gdk, GLib, GObject
from gettext import gettext as _

from gnomemusic.player import RepeatMode
from gnomemusic.trackerwrapper import TrackerState
from gnomemusic.utils import View
from gnomemusic.views.albumsview import AlbumsView
from gnomemusic.views.artistsview import ArtistsView
from gnomemusic.views.searchview import SearchView
from gnomemusic.views.libraryview import LibraryView
from gnomemusic.views.homeview import HomeView
from gnomemusic.views.genresview import GenresView
from gnomemusic.views.radioview import RadioView
from gnomemusic.views.audiobooksview import AudiobooksView
from gnomemusic.librarybrowse import LibraryBrowse
from gnomemusic.widgets.statusnavigationpage import StatusNavigationPage
from gnomemusic.widgets.headerbar import HeaderBar
from gnomemusic.widgets.playertoolbar import PlayerToolbar  # noqa: F401
from gnomemusic.widgets.playlistdialog import PlaylistDialog
from gnomemusic.windowplacement import WindowPlacement


@Gtk.Template(resource_path="/org/gnome/Music/ui/Window.ui")
class Window(Adw.ApplicationWindow):

    __gtype_name__ = "Window"

    active_view = GObject.Property(type=GObject.GObject, default=None)

    _loading_progress = Gtk.Template.Child()
    _main_navigation_page = Gtk.Template.Child()
    _main_toolbar_view = Gtk.Template.Child()
    _navigation_view = Gtk.Template.Child()
    _overlay = Gtk.Template.Child()
    _player_toolbar = Gtk.Template.Child()
    _stack = Gtk.Template.Child()
    _toast_overlay = Gtk.Template.Child()
    _queue_split = Gtk.Template.Child()

    def __init__(self, app):
        """Initialize the main window.

        :param Gtk.Application app: Application object
        """
        super().__init__(application=app, title=_("Music"))

        self._app = app

        self.set_size_request(360, 294)
        WindowPlacement(self)

        self._headerbar = HeaderBar(self._app)
        self._status_navpage = StatusNavigationPage(app)
        self._playlist_dialog: Optional[PlaylistDialog] = None

        self._player = app.props.player
        self._search = app.props.search

        self._startup_timeout_id = 0
        self._library_browse = None
        self._collection_pages = {}
        self._setup_view()
        from gnomemusic.widgets.queuepanel import QueuePanel
        self._sidebar_stack = Gtk.Stack(hhomogeneous=False, vhomogeneous=False)
        self._sidebar_stack.add_named(QueuePanel(app, self), 'queue')
        self._chapter_panel = None
        self._queue_split.props.sidebar = self._sidebar_stack
        self._navigation_view.connect(
            'notify::visible-page', self._sync_sidebar)
        self._sync_sidebar()
        self._queue_split.bind_property(
            'show-sidebar', self._player_toolbar._queue_button, 'active',
            GObject.BindingFlags.BIDIRECTIONAL
            | GObject.BindingFlags.SYNC_CREATE)
        breakpoint = Adw.Breakpoint.new(
            Adw.BreakpointCondition.parse('max-width: 850px'))
        breakpoint.add_setter(self._queue_split, 'collapsed', True)
        breakpoint.add_setter(
            self._player_toolbar._volume_control,
            'visible-child-name', 'compact')
        self.add_breakpoint(breakpoint)
        compact = Adw.Breakpoint.new(
            Adw.BreakpointCondition.parse('max-width: 600px'))
        compact.add_setter(self._queue_split, 'collapsed', True)
        compact.add_setter(
            self._player_toolbar._volume_control,
            'visible-child-name', 'compact')
        compact.add_setter(self._player_toolbar._cover_image, 'visible', False)
        compact.add_setter(
            self._player_toolbar._title_label.get_parent(), 'visible', False)
        compact.add_setter(self._switcher_bar, 'visible', False)
        compact.add_setter(self._compact_navigation, 'visible', True)
        self.add_breakpoint(compact)

    def toggle_queue(self):
        split = self._queue_split
        split.props.show_sidebar = not split.props.show_sidebar

    def _sync_sidebar(self, *args):
        if not hasattr(self, '_sidebar_stack'):
            return
        chapters = (self._is_main_view_active()
                    and self._stack.props.visible_child_name == 'audiobooks')
        if chapters and self._chapter_panel is None:
            from gnomemusic.widgets.chapterpanel import ChapterPanel
            self._chapter_panel = ChapterPanel(
                self.views[View.AUDIOBOOK], self)
            self._sidebar_stack.add_named(self._chapter_panel, 'chapters')
        self._sidebar_stack.props.visible_child_name = (
            'chapters' if chapters else 'queue')
        self._player_toolbar._queue_button.props.tooltip_text = (
            _('Chapters') if chapters else _('Queue'))

    def show_toast(self, title):
        self._toast_overlay.add_toast(Adw.Toast.new(title))

    def show_library(self, name):
        self._search.props.search_mode_active = False
        self._navigation_view.replace_with_tags(['mainview'])
        if name in ('playlists', 'favorite-songs', 'favorite-albums',
                    'favorite-genres'):
            self._stack.props.visible_child_name = 'library'
            section = {'favorite-songs': 'songs', 'favorite-albums': 'albums',
                       'favorite-genres': 'genres'}.get(name, name)
            self.views[View.LIBRARY].select(section)
        elif name in ('albums', 'artists', 'genres'):
            if name not in self._collection_pages:
                index = {'albums': View.ALBUM, 'artists': View.ARTIST,
                         'genres': View.GENRE}[name]
                if index == View.ARTIST and self.views[index] is None:
                    self.views[index] = ArtistsView(self._app)
                view = self.views[index]
                toolbar = Adw.ToolbarView(content=view)
                toolbar.add_top_bar(Adw.HeaderBar())
                self._collection_pages[name] = Adw.NavigationPage(
                    title=view.props.title, child=toolbar)
            self._navigation_view.push(self._collection_pages[name])
        else:
            self._stack.props.visible_child_name = name

    def show_playlist(self, playlist):
        if playlist.props.tag_text == 'FAVORITES':
            self.show_library('favorite-songs')
            return
        from gnomemusic.widgets.playlistnavigationpage import (
            PlaylistNavigationPage)
        self._navigation_view.push(PlaylistNavigationPage(self._app, playlist))

    def show_genre(self, key):
        if key is None:
            self.show_library('genres')
            return
        group = self._library_browse.get_genre(key)
        if group is not None:
            from gnomemusic.widgets.genrenavigationpage import (
                GenreNavigationPage)
            self._navigation_view.push(GenreNavigationPage(
                self._app, self._library_browse, group))

    def show_album(self, song):
        from gnomemusic.widgets.albumnavigationpage import AlbumNavigationPage
        albums = self._app.props.coremodel.props.albums_sort
        # Prefer MusicBrainz release IDs when present, then title and artist.
        album_id = song.props.media.get_mb_release_id()
        matches = [album for album in albums
                   if album.props.title == song.props.album]
        album = next((a for a in albums if album_id
                      and a.props.media.get_mb_release_id() == album_id), None)
        if album is None:
            artist = song.props.media.get_album_artist() or song.props.artist
            album = next((a for a in matches if a.props.artist == artist),
                         matches[0] if len(matches) == 1 else None)
        if album is None:
            self.show_toast(_("Album not found in the library"))
            return
        self._search.props.search_mode_active = False
        if self._queue_split.props.collapsed:
            self._queue_split.props.show_sidebar = False
        self._navigation_view.replace_with_tags(['mainview'])
        self._navigation_view.push(AlbumNavigationPage(self._app, album))

    def show_artist(self, name):
        from gnomemusic.widgets.artistnavigationpage import (
            ArtistNavigationPage)
        artists = self._app.props.coremodel.props.artists_sort
        artist = next((a for a in artists if a.props.artist == name), None)
        if artist is None:
            self.show_toast(_("Artist not found in the library"))
            return
        # Push onto the current stack so Back returns to this album/search.
        self._navigation_view.push(ArtistNavigationPage(self._app, artist))

    def _setup_view(self):
        self._headerbar.props.stack = self._stack
        self._main_toolbar_view.add_top_bar(self._headerbar)
        self._switcher_bar = Adw.ViewSwitcherBar(stack=self._stack)
        self._headerbar._stack_switcher.bind_property(
            'title-visible', self._switcher_bar, 'reveal',
            GObject.BindingFlags.SYNC_CREATE)
        self._main_toolbar_view.add_bottom_bar(self._switcher_bar)
        # Library tabs do not fit side by side in a phone-sized window.
        self._navigation_names = []
        self._updating_navigation = False
        self._compact_navigation = Gtk.DropDown(
            visible=False, margin_start=12, margin_end=12,
            margin_top=6, margin_bottom=6, tooltip_text=_('Library View'))
        self._compact_navigation.connect(
            'notify::selected', self._on_compact_navigation)
        self._main_toolbar_view.add_bottom_bar(self._compact_navigation)

        self._search.bind_property(
            "search-mode-active", self._headerbar, "search-mode-active",
            GObject.BindingFlags.BIDIRECTIONAL
            | GObject.BindingFlags.SYNC_CREATE)

        self._search.connect(
            "notify::search-mode-active", self._on_search_mode_changed)

        self._player_toolbar.props.player = self._player
        self._player_toolbar.setup_song_controls(self._app)

        self.views = [None] * len(View)
        self.views[View.RADIO] = RadioView(self._app)
        self.views[View.AUDIOBOOK] = AudiobooksView(self._app)
        self._status_navpage.connect('radio-requested', self._show_radio)
        self._status_navpage.connect(
            'audiobooks-requested', self._show_audiobooks)

        self._navigation_view.add(self._status_navpage)

        self._stack.connect(
            "notify::visible-child", self._on_stack_visible_child_changed)

        self._headerbar.props.state = HeaderBar.State.MAIN

        self._app.props.coremodel.connect(
            "notify::songs-available", self._on_songs_available)

        self._app.props.coregrilo.connect(
            "notify::tracker-available", self._on_tracker_available)

        def notify() -> bool:
            self._startup_timeout_id = 0
            self._app.props.coremodel.notify("songs-available")

            return GLib.SOURCE_REMOVE

        self._startup_timeout_id = GLib.timeout_add(1000, notify)

    def _switch_to_empty_view(self) -> None:
        tracker_state = self._app.props.coregrilo.props.tracker_available
        statusnp = self._status_navpage
        if tracker_state == TrackerState.UNAVAILABLE:
            statusnp.props.state = StatusNavigationPage.State.NO_TRACKER
        elif tracker_state == TrackerState.OUTDATED:
            statusnp.props.state = StatusNavigationPage.State.TRACKER_OUTDATED
        else:
            statusnp.props.state = StatusNavigationPage.State.EMPTY

    def _on_search_mode_changed(self, search, value):
        if self.views[View.ALBUM] is None:
            if self._search.props.search_mode_active:
                self._search.props.search_mode_active = False
            return
        if self._search.props.search_mode_active:
            self._navigation_view.replace_with_tags(["searchview"])
        else:
            self._navigation_view.replace_with_tags(["mainview"])

    def _on_songs_available(self, klass, value):
        if self._startup_timeout_id > 0:
            GLib.source_remove(self._startup_timeout_id)
            self._startup_timeout_id = 0

        if self._app.props.coremodel.props.songs_available:
            self._navigation_view.replace_with_tags(["mainview"])
            self._switch_to_player_view()
        else:
            if not (self._is_main_view_active()
                    and self._stack.props.visible_child_name in (
                        'radio', 'audiobooks')):
                self._navigation_view.replace_with_tags(["status"])
            self._switch_to_empty_view()

    def _show_radio(self, *args):
        self._show_offline_view('radio')

    def _show_audiobooks(self, *args):
        self._show_offline_view('audiobooks')

    def _show_offline_view(self, name):
        self._search.props.search_mode_active = False
        for index in (View.RADIO, View.AUDIOBOOK):
            view = self.views[index]
            if view.get_parent() is None:
                page = self._stack.add_titled(
                    view, view.props.name, view.props.title)
                page.props.icon_name = view.props.icon_name
        self._update_compact_navigation()
        if self.views[View.ALBUM] is None:
            self._headerbar.props.state = HeaderBar.State.MAIN
            self._headerbar._search_button.props.sensitive = False
        self._navigation_view.replace_with_tags(['mainview'])
        self._stack.props.visible_child_name = name

    def _on_stack_visible_child_changed(self, klass, value):
        self.props.active_view = self._stack.props.visible_child
        self._sync_sidebar()
        name = self._stack.props.visible_child_name
        if name in self._navigation_names:
            index = self._navigation_names.index(name)
            if self._compact_navigation.props.selected != index:
                self._compact_navigation.props.selected = index

    def _update_compact_navigation(self):
        pages = list(self._stack.get_pages())
        self._navigation_names = [p.props.name for p in pages]
        self._updating_navigation = True
        self._navigation_titles = Gtk.StringList.new(
            [p.props.title for p in pages])
        self._compact_navigation.props.model = self._navigation_titles
        self._updating_navigation = False
        self._on_stack_visible_child_changed(None, None)

    def _on_compact_navigation(self, *args):
        index = self._compact_navigation.props.selected
        if (not self._updating_navigation
                and index < len(self._navigation_names)):
            name = self._navigation_names[index]
            self._stack.props.visible_child_name = name

    def _on_tracker_available(self, klass, value):
        new_state = self._app.props.coregrilo.props.tracker_available

        if new_state != TrackerState.AVAILABLE:
            self._switch_to_empty_view()

        self._app.props.coremodel.notify("songs-available")

    def _switch_to_player_view(self):
        # Library and search are initialized together. Artists stay lazy
        # so opening Home does not load the first artist's album details.
        if self.views[View.ALBUM] is not None:
            return

        self._headerbar.props.state = HeaderBar.State.MAIN
        self._library_browse = LibraryBrowse(self._app)
        self.views[View.HOME] = HomeView(self._app, self._library_browse)
        self.views[View.ALBUM] = AlbumsView(self._app)
        self.views[View.LIBRARY] = LibraryView(self._app, self._library_browse)
        self.views[View.GENRE] = GenresView(self._app, self._library_browse)

        self._search_view = SearchView(self._app)
        self._search.bind_property(
            "state", self._search_view, "search-state",
            GObject.BindingFlags.BIDIRECTIONAL
            | GObject.BindingFlags.SYNC_CREATE)
        self._navigation_view.add(self._search_view)
        self._search.bind_property(
            "search-mode-active", self._search_view, "search-mode-active",
            GObject.BindingFlags.BIDIRECTIONAL
            | GObject.BindingFlags.SYNC_CREATE)

        previous_view = self._stack.props.visible_child_name
        for index in (View.RADIO, View.AUDIOBOOK):
            view = self.views[index]
            if view.get_parent() is not None:
                self._stack.remove(view)
        for index in (View.HOME, View.LIBRARY, View.RADIO, View.AUDIOBOOK):
            i = self.views[index]
            if i.props.title:
                stackpage = self._stack.add_titled(
                    i, i.props.name, i.props.title)
                stackpage.props.icon_name = i.props.icon_name
            else:
                self._stack.add_named(i, i.props.name)
        if previous_view in ('radio', 'audiobooks'):
            self._stack.props.visible_child_name = previous_view
        self._update_compact_navigation()

    @GObject.Property(
        type=HeaderBar, default=None, flags=GObject.ParamFlags.READABLE)
    def headerbar(self) -> HeaderBar:
        """Get headerbar instance.

        :returns: The headerbar
        :rtype: HeaderBar
        """
        return self._headerbar

    @GObject.Property(
        type=Adw.NavigationView, default=None,
        flags=GObject.ParamFlags.READABLE)
    def navigation_view(self) -> Adw.NavigationView:
        """Get NavigationView instance.

        :returns: The navigation view
        :rtype: Adw.NavigationView
        """
        return self._navigation_view

    @Gtk.Template.Callback()
    def _on_key_press(self, controller, keyval, keycode, state):
        modifiers = state & Gtk.accelerator_get_default_mod_mask()
        control_mask = Gdk.ModifierType.CONTROL_MASK
        shift_mask = Gdk.ModifierType.SHIFT_MASK
        alt_mask = Gdk.ModifierType.ALT_MASK

        # Ctrl+<KEY>
        search_active = self._search.props.search_mode_active
        page = self._navigation_view.props.visible_page
        can_search = (self.views[View.ALBUM] is not None
                      and not getattr(page, 'rename_active', False))
        if control_mask == modifiers:
            # Open search bar on Ctrl + F
            if (keyval == Gdk.KEY_f
                    and can_search
                    and not search_active):
                self._search.props.search_mode_active = True
            # Play / Pause on Ctrl + SPACE
            if keyval == Gdk.KEY_space:
                self._player.play_pause()
            # Play previous on Ctrl + B
            if keyval == Gdk.KEY_b:
                self._player.previous()
            # Play next on Ctrl + N
            if keyval == Gdk.KEY_n:
                self._player.next()
            # Toggle repeat on Ctrl + R
            if keyval == Gdk.KEY_r:
                if self._player.props.repeat_mode == RepeatMode.SONG:
                    self._player.props.repeat_mode = RepeatMode.NONE
                else:
                    self._player.props.repeat_mode = RepeatMode.SONG
            # Toggle shuffle on Ctrl + S
            if keyval == Gdk.KEY_s:
                if self._player.props.repeat_mode == RepeatMode.SHUFFLE:
                    self._player.props.repeat_mode = RepeatMode.NONE
                else:
                    self._player.props.repeat_mode = RepeatMode.SHUFFLE
        # Alt+<KEY>
        elif modifiers == alt_mask:
            # Headerbar switching
            if keyval in [Gdk.KEY_1, Gdk.KEY_KP_1]:
                self._switch_to_view("home")
            if keyval in [Gdk.KEY_2, Gdk.KEY_KP_2]:
                self._switch_to_view("library")
            if keyval in [Gdk.KEY_3, Gdk.KEY_KP_3]:
                self._show_radio()
            if keyval in [Gdk.KEY_4, Gdk.KEY_KP_4]:
                self._show_audiobooks()
        # No modifier
        else:
            if (keyval == Gdk.KEY_AudioPlay
                    or keyval == Gdk.KEY_AudioPause):
                self._player.play_pause()

            if keyval == Gdk.KEY_AudioStop:
                self._player.stop()

            if keyval == Gdk.KEY_AudioPrev:
                self._player.previous()

            if keyval == Gdk.KEY_AudioNext:
                self._player.next()

            from gnomemusic.widgets.playlistnavigationpage import (
                PlaylistNavigationPage)
            if (keyval == Gdk.KEY_Delete
                    and isinstance(page, PlaylistNavigationPage)
                    and can_search):
                page.widget._pl_ctrls._delete_action.activate(None)

            # Close the search bar after Esc is pressed
            if keyval == Gdk.KEY_Escape:
                if search_active:
                    self._search.props.search_mode_active = False

        # Open the search bar when typing printable chars.
        key_unic = Gdk.keyval_to_unicode(keyval)
        if ((not search_active
                and self._is_main_view_active()
                and not keyval == Gdk.KEY_space)
                and GLib.unichar_isprint(chr(key_unic))
                and (modifiers == shift_mask
                     or modifiers == 0)
                and can_search):
            self._search.props.search_mode_active = True

    def _switch_to_view(self, view_name: str) -> None:
        """Switch the view switcher to another page"""
        if (self._is_main_view_active()
                and self._stack.get_child_by_name(view_name) is not None):
            self._stack.props.visible_child_name = view_name

    def _is_main_view_active(self) -> bool:
        """Returns True if the main (view switcher) navigation page
        is active
        """
        visible_page = self._navigation_view.props.visible_page
        return visible_page == self._main_navigation_page

    def set_player_visible(self, visible):
        """Set PlayWidget action visibility

        :param bool visible: actionbar visibility
        """
        self._player_toolbar.props.revealed = visible

    def loading_pulse(self) -> bool:
        """Pulse the loading progress bar

        :returns: GLib.SOURCE_CONTINUE
        :rtype: bool
        """
        self._loading_progress.pulse()

        return GLib.SOURCE_CONTINUE

    def loading_visible(self, show: bool) -> None:
        """Sets visibility of the loading progressbar

        :param bool show: Wheter to show the loading bar
        """
        self._loading_progress.props.visible = show
