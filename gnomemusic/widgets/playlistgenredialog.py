# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""Edit playlist labels without modifying its songs or their file tags."""

from gettext import gettext as _
from gi.repository import Adw, Gtk

from gnomemusic.librarybrowse import genre_labels


class PlaylistGenreDialog(Adw.Dialog):
    def __init__(self, library, playlist):
        super().__init__(title=_('Playlist Genres'), content_width=440,
                         content_height=520)
        self._library = library
        self._playlist = playlist
        self._choices = {}
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18,
                       margin_top=18, margin_bottom=24,
                       margin_start=24, margin_end=24)
        body.append(Gtk.Label(label=playlist.props.title, xalign=0, wrap=True,
                              css_classes=['title-2']))
        body.append(Gtk.Label(label=_('Choose one or more genres.'), xalign=0,
                              css_classes=['dim-label']))
        self._list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE,
                                 css_classes=['boxed-list'])
        selected = genre_labels(library.playlist_genres(playlist))
        names = {group.key: group.props.name for group in library.genres
                 if group.key}
        names.update(selected)
        for key, name in sorted(names.items()):
            self._add_choice(key, name, key in selected)
        entry_row = Gtk.Box(spacing=8)
        self._entry = Gtk.Entry(
            placeholder_text=_('Add a genre'), hexpand=True)
        self._entry.connect('activate', self._add_genre)
        entry_row.append(self._entry)
        add = Gtk.Button(icon_name='list-add-symbolic',
                         tooltip_text=_('Add genre'))
        add.connect('clicked', self._add_genre)
        entry_row.append(add)
        body.append(entry_row)
        body.append(self._list)
        toolbar = Adw.ToolbarView(content=Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER, child=body))
        header = Adw.HeaderBar(show_start_title_buttons=False,
                               show_end_title_buttons=False)
        cancel = Gtk.Button(label=_('Cancel'))
        cancel.connect('clicked', lambda *_: self.close())
        header.pack_start(cancel)
        save = Gtk.Button(label=_('Save'), css_classes=['suggested-action'])
        save.connect('clicked', self._save)
        header.pack_end(save)
        toolbar.add_top_bar(header)
        self.props.child = toolbar

    def _add_choice(self, key, name, active):
        check = Gtk.CheckButton(active=active, valign=Gtk.Align.CENTER)
        row = Adw.ActionRow(title=name, use_markup=False,
                            activatable_widget=check)
        row.add_suffix(check)
        self._choices[key] = (name, check)
        self._list.append(row)

    def _add_genre(self, *args):
        for key, name in genre_labels([self._entry.props.text]).items():
            if key in self._choices:
                self._choices[key][1].props.active = True
            else:
                self._add_choice(key, name, True)
        self._entry.props.text = ''

    def _save(self, *args):
        self._add_genre()
        self._library.set_playlist_genres(self._playlist, [
            name for name, check in self._choices.values()
            if check.props.active])
        self.close()
