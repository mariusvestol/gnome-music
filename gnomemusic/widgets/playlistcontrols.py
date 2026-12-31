# Copyright 2018 The GNOME Music Developers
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

import gettext
from gettext import gettext as _

from gi.repository import Gdk, GLib, GObject, Gio, Gtk

from gnomemusic.grilowrappers.grltrackerplaylists import Playlist
from gnomemusic.playlisttoast import PlaylistToast
from gnomemusic.librarybrowse import genre_labels
from gnomemusic.signals import connect_weak
from gnomemusic.widgets.playlistgenredialog import PlaylistGenreDialog
from gnomemusic.playlistart import (
    PlaylistCover, custom_cover_uri, import_cover, set_cover)
from gnomemusic.utils import ArtSize


@Gtk.Template(resource_path='/org/gnome/Music/ui/PlaylistControls.ui')
class PlaylistControls(Gtk.Box):
    """Widget holding the playlist controls"""

    __gtype_name__ = "PlaylistControls"

    _name_stack = Gtk.Template.Child()
    _name_label = Gtk.Template.Child()
    _play_button = Gtk.Template.Child()
    _rename_controller = Gtk.Template.Child()
    _rename_entry = Gtk.Template.Child()
    _rename_done_button = Gtk.Template.Child()
    _songs_count_label = Gtk.Template.Child()
    _details = Gtk.Template.Child()
    _cover_button = Gtk.Template.Child()

    def __init__(self):
        super().__init__()

        self._application = None
        connect_weak(self._rename_controller, 'key-pressed',
                     self._on_rename_entry_key_pressed)
        connect_weak(self._rename_entry, 'activate', self._on_playlist_renamed)
        connect_weak(self._rename_entry, 'changed', self._on_rename_entry_changed)
        connect_weak(self._rename_done_button, 'clicked', self._on_playlist_renamed)
        connect_weak(self._play_button, 'clicked', self._on_play_button_clicked)

        self._playlist = None
        self._count_id = 0
        self._binding_count = None
        self._genre_dialog = None
        self._genre_labels = Gtk.FlowBox(
            selection_mode=Gtk.SelectionMode.NONE, margin_top=8,
            min_children_per_line=1, max_children_per_line=5,
            row_spacing=6, column_spacing=6, visible=False)
        self._genre_signature = None
        self._details.insert_child_after(
            self._genre_labels, self._songs_count_label)
        self._genres_action = Gio.SimpleAction.new('playlist_genres', None)
        connect_weak(self._genres_action, 'activate', self._edit_genres)

        self._delete_action = Gio.SimpleAction.new("playlist_delete", None)
        connect_weak(self._delete_action, "activate", self._on_delete_action)

        self._play_action = Gio.SimpleAction.new("playlist_play", None)

        self._rename_action = Gio.SimpleAction.new("playlist_rename", None)
        connect_weak(self._rename_action, "activate",
                     self._enable_rename_playlist)
        self._cover_action = Gio.SimpleAction.new('cover', None)
        connect_weak(self._cover_action, 'activate', self._choose_cover)
        self._remove_cover_action = Gio.SimpleAction.new('remove_cover', None)
        connect_weak(self._remove_cover_action, 'activate', self._remove_cover)
        actions = Gio.SimpleActionGroup()
        for action in (self._delete_action, self._play_action,
                       self._rename_action, self._genres_action,
                       self._cover_action, self._remove_cover_action):
            actions.add_action(action)
        self.insert_action_group('playlist', actions)

    # FIXME: This is a workaround for not being able to pass the application
    # object via init when using Gtk.Builder.
    @GObject.Property(default=None)
    def application(self):
        """The Application object used

        :return: application object
        :rtype: Application
        """
        return self._application

    @application.setter  # type: ignore
    def application(self, application):
        """Set the Application object used

        :param Application application: The Application to use
        """
        if (application is None
                or (self._application is not None
                    and self._application != application)):
            return

        self._application = application
        self._coremodel = application.props.coremodel
        self._player = application.props.player
        self._window = application.props.window

        self._library = self._window._library_browse
        connect_weak(self._library, 'changed', self._update_genres)
        connect_weak(application.props.settings, 'changed::playlist-covers',
                     self._cover_changed)

    def _choose_cover(self, *args):
        playlist = self._playlist
        filters = Gio.ListStore.new(Gtk.FileFilter)
        images = Gtk.FileFilter(name=_('Images (JPEG, PNG)'))
        images.add_mime_type('image/jpeg')
        images.add_mime_type('image/png')
        filters.append(images)
        dialog = Gtk.FileDialog(title=_('Choose Playlist Image'),
                                filters=filters)

        def selected(dialog, result):
            try:
                file = dialog.open_finish(result)
            except GLib.Error:
                return
            path = file.get_path() if file else None
            if not path:
                return
            self._cover_action.props.enabled = False

            def completed(success):
                self._cover_action.props.enabled = True
                if not success:
                    self._window.show_toast(_(
                        'Could not use this image. Choose a JPEG or PNG '
                        'under 8 MB and 36 megapixels.'))

            import_cover(self._application.props.settings, playlist,
                         path, completed)

        dialog.open(self._window, None, selected)

    def _remove_cover(self, *args):
        set_cover(self._application.props.settings, self._playlist, None)

    def _cover_changed(self, *args):
        self._remove_cover_action.props.enabled = (
            self._playlist is not None and bool(custom_cover_uri(
                self._application.props.settings, self._playlist)))

    def _edit_genres(self, *args):
        self._genre_dialog = PlaylistGenreDialog(self._library, self._playlist)
        self._genre_dialog.present(self._window)

    def _update_genres(self, *args):
        tags = (genre_labels(self._library.playlist_genres(self._playlist))
                if self._playlist is not None else {})
        signature = tuple(tags.items())
        if signature == self._genre_signature:
            return
        self._genre_signature = signature
        self._genre_labels.props.visible = bool(tags)
        while self._genre_labels.get_first_child():
            self._genre_labels.remove(self._genre_labels.get_first_child())
        if self._playlist is None:
            return
        for key, name in tags.items():
            button = Gtk.Button(label=name, css_classes=['pill', 'flat'])
            button.connect(
                'clicked', lambda _, k=key, window=self._window: window.show_genre(k))
            self._genre_labels.append(button)

    def _on_delete_action(self, menutime, data=None):
        active_core_object = self._coremodel.props.active_core_object
        if (active_core_object is not None
                and active_core_object == self.props.playlist):
            self._player.stop()
            self._window.set_player_visible(False)

        PlaylistToast(self._application, self.props.playlist)
        self._window.show_library('playlists')

    def _on_play_button_clicked(self, button: Gtk.Button) -> None:
        self._play_action.activate(None)

    def _on_rename_entry_changed(self, selection):
        selection_length = selection.props.text_length
        self._rename_done_button.props.sensitive = selection_length > 0

    def _on_rename_entry_key_pressed(self, controller, keyval, keycode, state):
        if keyval == Gdk.KEY_Escape:
            self._disable_rename_playlist()

    def _on_playlist_renamed(self, widget):
        new_name = self._rename_entry.props.text

        if not new_name:
            return

        self.props.playlist.props.title = new_name
        self._disable_rename_playlist()

    def _on_songs_count_changed(self, klass, data=None):
        self._songs_count_label.props.label = gettext.ngettext(
            "{} Song", "{} Songs", self.props.playlist.count).format(
                self.props.playlist.count)

        empty_pl = (self.props.playlist.props.count == 0)
        self._play_button.props.sensitive = not empty_pl
        self._play_action.props.enabled = not empty_pl

    def _enable_rename_playlist(self, menuitem, data=None):
        self._name_stack.props.visible_child_name = "renaming_dialog"
        self._rename_entry.props.text = self.props.playlist.props.title
        self._rename_entry.grab_focus()

    def _disable_rename_playlist(self):
        """Disables rename button and entry"""
        self._name_stack.props.visible_child = self._name_label

    @GObject.Property(type=bool, default=False)
    def rename_active(self):
        """Indicate if renaming dialog is active

        :return: Renaming dialog active
        :rtype: bool
        """
        return self._name_stack.props.visible_child_name == "renaming_dialog"

    @GObject.Property(
        type=Playlist, default=None, flags=GObject.ParamFlags.READWRITE)
    def playlist(self):
        """Playlist property getter.

        :returns: current playlist
        :rtype: Playlist
        """
        return self._playlist

    @playlist.setter  # type: ignore
    def playlist(self, new_playlist):
        """Playlist property setter.

        :param Playlist new_playlist: new playlist
        """
        if self._count_id > 0:
            self._playlist.disconnect(self._count_id)
            self._count_id = 0
            self._binding_count.unbind()

        self._playlist = new_playlist
        self._disable_rename_playlist()
        self._delete_action.props.enabled = not self._playlist.props.is_smart
        self._rename_action.props.enabled = not self._playlist.props.is_smart

        self._binding_count = self._playlist.bind_property(
            "title", self._name_label, "label",
            GObject.BindingFlags.SYNC_CREATE)
        self._count_id = connect_weak(
            self._playlist, "notify::count", self._on_songs_count_changed)
        self._on_songs_count_changed(None)
        self._update_genres()
        self._cover_button.props.child = PlaylistCover(
            self._application.props.settings, new_playlist, ArtSize.LARGE)
        self._cover_changed()
