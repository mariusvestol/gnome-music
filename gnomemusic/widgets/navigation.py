# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""Shared destinations for the library sidebar and compact navigation."""

from gettext import gettext as _

from gi.repository import Adw, GObject, Gtk, Pango

from gnomemusic.playlistart import PlaylistCover
from gnomemusic.signals import connect_weak
from gnomemusic.utils import ArtSize


PRIMARY = (
    ('search', _('Search'), 'search'),
    ('home', _('Home'), 'home'),
    ('audiobooks', _('Audiobooks'), 'audiobooks'),
    ('radio', _('Radio'), 'radio'),
)
LIBRARY = (
    ('recent', _('Recently Added'), 'recent'),
    ('artists', _('Artists'), 'artists'),
    ('albums', _('Albums'), 'albums'),
    ('songs', _('Songs'), 'songs'),
    ('genres', _('Genres'), 'genres'),
)
PLAYLISTS = (
    ('playlists', _('All Playlists'), 'playlists'),
    ('favorite-songs', _('Favorite Songs'), 'favorites'),
)
FAVORITES = (
    ('favorite-albums', _('Favorite Albums'), 'albums'),
    ('favorite-genres', _('Favorite Genres'), 'genres'),
)
OFFLINE = ('radio', 'audiobooks')


def icon(name):
    return Gtk.Image(icon_name=f'music-nav-{name}-symbolic', pixel_size=20)


def icon_button(name, title, callback):
    button = Gtk.Button(child=icon(name), tooltip_text=title,
                        css_classes=['flat', 'nav-icon'], valign=Gtk.Align.CENTER)
    button.connect('clicked', lambda *_: callback())
    return button


def _favorites_menu(navigate):
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
    menu = Gtk.Popover(child=box, has_arrow=False)

    def activate(button, key):
        menu.popdown()
        navigate(key)

    for key, title, symbol in FAVORITES:
        line = Gtk.Box(spacing=10)
        line.append(icon(symbol))
        line.append(Gtk.Label(label=title))
        button = Gtk.Button(child=line, css_classes=['flat'])
        button.connect('clicked', activate, key)
        box.append(button)
    return menu


class NavigationSidebar(Gtk.Box):
    """Use the same playlist objects as the library, without loading tracks."""

    def __init__(self, app, navigate, toggle):
        super().__init__(orientation=Gtk.Orientation.VERTICAL,
                         css_classes=['music-sidebar'])
        self._navigate = navigate
        self._settings = app.props.settings
        self._rows = {}
        header = Adw.HeaderBar(show_title=False, css_classes=['flat'])
        self.toggle = icon_button('sidebar', _('Hide Sidebar'), toggle)
        header.pack_end(self.toggle)
        self.append(header)

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,
                       margin_start=10, margin_end=10,
                       margin_top=3, margin_bottom=16)
        self.append(Gtk.ScrolledWindow(
            child=body, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER))
        self._current = None
        self._section(body, PRIMARY)
        heading = Gtk.Box(spacing=4, css_classes=['nav-heading'])
        heading.append(Gtk.Label(label=_('Library')))
        heading.append(Gtk.Image(icon_name='pan-down-symbolic', pixel_size=10))
        self._library = Gtk.MenuButton(
            child=heading, popover=_favorites_menu(navigate),
            css_classes=['flat', 'nav-heading-button'],
            tooltip_text=_('Library'), halign=Gtk.Align.START)
        body.append(self._library)
        self._section(body, LIBRARY)
        body.append(Gtk.Label(label=_('Playlists'), xalign=0,
                              css_classes=['nav-heading']))
        self._section(body, PLAYLISTS)
        self._playlists = self._new_list(body)
        playlists = app.props.coremodel.props.user_playlists_sort
        self._playlists.bind_model(playlists, self._playlist_row)
        connect_weak(playlists, 'items-changed', self._playlists_changed)

    def _playlists_changed(self, *args):
        # A rename or deletion can replace the selected row during resort.
        if self._current is not None and self._current.get_parent() is None:
            self.select(self._current.key)

    def _new_list(self, body):
        rows = Gtk.ListBox(css_classes=['nav-list'],
                           selection_mode=Gtk.SelectionMode.NONE)
        rows.connect('row-activated', lambda box, row: self._navigate(row.key))
        body.append(rows)
        return rows

    def _section(self, body, entries):
        rows = self._new_list(body)
        for key, title, symbol in entries:
            row = self._row(key, title, icon(symbol))
            self._rows[key] = row
            rows.append(row)

    def _row(self, key, title, image):
        line = Gtk.Box(spacing=9)
        line.append(image)
        line.append(Gtk.Label(label=title, xalign=0, hexpand=True,
                              ellipsize=Pango.EllipsizeMode.END))
        row = Gtk.ListBoxRow(child=line)
        row.key = key
        return row

    def _playlist_row(self, playlist):
        cover = PlaylistCover(self._settings, playlist, ArtSize.SIDEBAR)
        cover.props.pixel_size = ArtSize.SIDEBAR.width
        row = self._row(playlist, '', cover)
        playlist.bind_property('title', row.get_child().get_last_child(),
                               'label', GObject.BindingFlags.SYNC_CREATE)
        playlist.bind_property('title', row, 'tooltip-text',
                               GObject.BindingFlags.SYNC_CREATE)
        return row

    def set_recent_available(self, available):
        self._rows['recent'].props.sensitive = available

    def set_available(self, available):
        for key, row in self._rows.items():
            row.props.sensitive = available or key in OFFLINE
        self._library.props.sensitive = available
        self._playlists.props.sensitive = available

    def select(self, key):
        row = self._rows.get(key)
        if key in ('favorite-albums', 'favorite-genres'):
            self._library.add_css_class('current')
        else:
            self._library.remove_css_class('current')
        if key is not None and not isinstance(key, str):
            row = next((item for item in self._playlists if item.key == key),
                       self._rows['playlists'])
        if self._current is row:
            return
        if self._current is not None:
            self._current.remove_css_class('current')
            self._current.update_state([Gtk.AccessibleState.SELECTED], [0])
        self._current = row
        if row is not None:
            row.add_css_class('current')
            row.update_state([Gtk.AccessibleState.SELECTED], [1])
