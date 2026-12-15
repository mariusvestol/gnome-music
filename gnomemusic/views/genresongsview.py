# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""Browse file genre metadata with a virtualized song list."""

from gettext import gettext as _, ngettext

from gi.repository import Adw, GObject, Gtk

from gnomemusic.librarybrowse import Genre, normalized
from gnomemusic.playlistart import BuiltinCover
from gnomemusic.signals import connect_weak
from gnomemusic.utils import ArtSize
from gnomemusic.views.homeview import label
from gnomemusic.widgets.songwidget import SongWidget
from gnomemusic.widgets.songwidgetmenu import SongWidgetMenu


class GenreSongsView(Adw.Bin):
    title = GObject.Property(type=str, default=_('Songs'))
    icon_name = GObject.Property(type=str, default='folder-music-symbolic')

    def __init__(self, application, library, songs=None, title=None):
        super().__init__(name='genre-songs')
        self._app = application
        self._library = library
        self._selected_key = None
        self._fixed_songs = songs
        self._compact = False
        self._rows = set()
        self._sorter = Gtk.CustomSorter.new(self._compare)
        self._songs = Gtk.SortListModel.new(None, self._sorter)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16,
                       margin_top=24, margin_bottom=16,
                       margin_start=24, margin_end=24)
        heading = label(title or _('Songs'), 'title-1')
        if songs is None:
            body.append(heading)
            body.append(label(_('Browse songs by genre.'), 'dim-label'))
        controls = Gtk.Box(spacing=10)
        self._genre = Gtk.DropDown(
            model=library.genres, hexpand=True, enable_search=True,
            expression=Gtk.PropertyExpression.new(Genre, None, 'name'))
        self._genre.props.tooltip_text = _('Genre')
        self._genre.props.visible = songs is None
        self._genre.connect('notify::selected-item', self._genre_changed)
        controls.append(self._genre)
        self._play = Gtk.Button(icon_name='media-playback-start-symbolic',
                                tooltip_text=_('Play'),
                                css_classes=['circular'] if songs is not None
                                else ['suggested-action'])
        self._play.connect('clicked', lambda *_: self._activate(None, 0))
        controls.append(self._play)
        details = Gtk.Box(spacing=12)
        self._count = label('', 'dim-label')
        self._sort = Gtk.DropDown.new_from_strings(
            [_('Title'), _('Artist'), _('Album')])
        self._sort.props.tooltip_text = _('Sort by')
        self._sort.connect('notify::selected', self._sort_changed)
        if songs is None:
            body.append(controls)
            self._count.props.hexpand = True
            details.append(self._count)
            details.append(label(_('Sort by'), 'dim-label'))
            details.append(self._sort)
            body.append(details)
        else:
            self._hero = Gtk.Box(spacing=28, margin_bottom=12)
            self._cover = BuiltinCover('favorites')
            self._cover.props.valign = Gtk.Align.START
            self._hero.append(self._cover)
            words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                            valign=Gtk.Align.CENTER, hexpand=True)
            words.append(heading)
            words.append(self._count)
            self._hero.append(words)
            body.append(self._hero)
            self._play.set_size_request(44, 44)
            controls.append(Gtk.Box(hexpand=True))
            controls.append(label(_('Sort by'), 'dim-label'))
            self._sort.props.valign = Gtk.Align.CENTER
            controls.append(self._sort)
            body.append(controls)

        factory = Gtk.SignalListItemFactory()
        factory.connect('bind', self._bind_row)
        factory.connect('unbind', self._unbind_row)
        self._list = Gtk.ListView(
            model=Gtk.NoSelection.new(self._songs), factory=factory,
            show_separators=True, single_click_activate=False,
            css_classes=['favorite-songs-list'] if songs is not None
            else ['genre-songs'])
        self._list.connect('activate', self._activate)
        self._scroll = Gtk.ScrolledWindow(
            vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER,
            child=self._list)
        self._empty = label(_('Star a song to find it here.'), 'dim-label')
        self._empty.props.visible = False
        if songs is not None:
            self._scroll.props.propagate_natural_height = True
            self._scroll.props.valign = Gtk.Align.START
            self._scroll.props.overflow = Gtk.Overflow.HIDDEN
            self._scroll.add_css_class('favorite-songs-frame')
            body.append(self._empty)
        body.append(self._scroll)
        self._clamp = Adw.Clamp(maximum_size=1100, child=body)
        responsive = Adw.BreakpointBin(child=self._clamp, width_request=300,
                                       height_request=240)
        breakpoint = Adw.Breakpoint.new(
            Adw.BreakpointCondition.parse('max-width: 650px'))
        breakpoint.connect('apply', self._set_compact, True)
        breakpoint.connect('unapply', self._set_compact, False)
        responsive.add_breakpoint(breakpoint)
        self.props.child = responsive
        connect_weak(self._songs, 'items-changed', self._update_count)
        connect_weak(library, 'changed', self._library_changed)
        if songs is not None:
            self._songs.props.model = songs
            self._update_count()
        else:
            self.select_genre(None)

    def select_genre(self, key):
        self._selected_key = key
        index = next((i for i, group in enumerate(self._library.genres)
                      if group.key == key), 0)
        self._genre.props.selected = index
        self._genre_changed()

    def _genre_changed(self, *args):
        if self._library.refreshing or self._fixed_songs is not None:
            return
        group = self._genre.props.selected_item
        if group is None:
            return
        self._selected_key = group.key
        self._songs.props.model = group.songs
        self._update_count()

    def _library_changed(self, *args):
        if self._fixed_songs is None:
            self.select_genre(self._selected_key)
        self._sort_changed()

    def _sort_changed(self, *args):
        self._sorter.changed(Gtk.SorterChange.DIFFERENT)

    def _compare(self, left, right, *args):
        prop = ('title', 'artist', 'album')[self._sort.props.selected]

        def key(song):
            return (normalized(getattr(song.props, prop)),
                    normalized(song.props.album), song.props.album_disc_number,
                    song.props.track_number, normalized(song.props.title))
        a, b = key(left), key(right)
        return (a > b) - (a < b)

    def _update_count(self, *args):
        count = self._songs.get_n_items()
        self._count.props.label = ngettext(
            '%d song', '%d songs', count) % count
        self._play.props.sensitive = count > 0
        if self._fixed_songs is not None:
            self._empty.props.visible = count == 0
            self._scroll.props.visible = count > 0

    def _bind_row(self, factory, item):
        row = SongWidget(item.props.item, False, True)
        row.props.show_song_number = False
        row._size_group.remove_widget(row._album_duration_box)
        if self._fixed_songs is not None:
            self._align_columns(row)
        self._rows.add(row)
        self._size_row(row)
        menu = SongWidgetMenu(self._app, row, self._songs)
        row.props.menu = menu
        item.props.child = row

    def _unbind_row(self, factory, item):
        self._rows.discard(item.props.child)
        item.props.child = None

    def _set_compact(self, breakpoint, compact):
        self._compact = compact
        if self._fixed_songs is not None:
            self._hero.props.spacing = 16 if compact else 28
            self._cover.set_art_size(
                ArtSize.SMALL if compact else ArtSize.MEDIUM)
        for row in self._rows:
            self._size_row(row)

    @staticmethod
    def _align_columns(row):
        # Equal columns share the remaining width; duration and actions keep
        # their natural size. Long titles cannot shift the next row's artist.
        content = row.get_child()
        title = row._title_label.get_parent()
        columns = Gtk.Box(homogeneous=True, spacing=16, hexpand=True)
        for child in (title, row._artist_box):
            row._size_group.remove_widget(child)
            content.remove(child)
            columns.append(child)
        row._album_duration_box.remove(row._album_label)
        columns.append(row._album_label)
        row._album_duration_box.props.hexpand = False
        row._duration_label.props.hexpand = False
        row._duration_label.props.width_chars = 5
        content.insert_child_after(columns, row._play_icon.get_parent())

    def _size_row(self, row):
        row._artist_box.props.visible = not self._compact
        row._album_label.props.visible = not self._compact

    def _activate(self, widget, position):
        song = self._songs.get_item(position)
        if song is not None:
            self._app.props.coremodel.props.active_core_object = self._songs
            self._app.props.player.play(song)
