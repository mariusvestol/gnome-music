# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""Genre landing pages and complete, virtualized collections."""

from gettext import gettext as _, ngettext
from gi.repository import Adw, GObject, Gtk

from gnomemusic.coverpaintable import CoverPaintable
from gnomemusic.signals import connect_weak
from gnomemusic.utils import ArtSize, DefaultIconType
from gnomemusic.views.genresongsview import GenreSongsView
from gnomemusic.views.homeview import HomeView, PlaylistCard, album_card, label
from gnomemusic.widgets.artistnavigationpage import ArtistNavigationPage
from gnomemusic.widgets.genrecard import genre_tone
from gnomemusic.widgets.favoritebutton import FavoriteButton
from gnomemusic.widgets.songwidget import SongWidget
from gnomemusic.widgets.songwidgetmenu import SongWidgetMenu


def artist_card(application, artist):
    button = Gtk.Button(css_classes=['flat', 'home-album'])
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
    cover = Gtk.Image(width_request=192, height_request=192)
    CoverPaintable.new_for_image(cover, ArtSize.MEDIUM, DefaultIconType.ARTIST)
    cover.props.paintable.props.coreobject = artist
    box.append(cover)
    name = label('', 'heading')
    name.props.xalign = .5
    name.props.max_width_chars = 22
    artist.bind_property('artist', name, 'label',
                         GObject.BindingFlags.SYNC_CREATE)
    box.append(name)
    button.props.child = box
    button.connect('clicked', lambda *_: application.props.window.props
                   .navigation_view.push(ArtistNavigationPage(
                       application, artist)))
    return button


class GenreCollectionPage(Adw.NavigationPage):
    def __init__(self, application, library, group, kind, title):
        super().__init__(title='{} · {}'.format(group.props.name, title))
        if kind == 'songs':
            self.props.title = _('Songs by Genre')
            view = GenreSongsView(application, library)
            view.select_genre(group.key)
            self.props.child = view
            return
        factories = {
            'albums': lambda item: album_card(application, item),
            'artists': lambda item: artist_card(application, item),
            'playlists': lambda item: PlaylistCard(
                item, application)}
        factory = Gtk.SignalListItemFactory()
        factory.connect('bind', lambda _, item: item.set_child(
            factories[kind](item.props.item)))
        factory.connect('unbind', lambda _, item: item.set_child(None))
        grid = Gtk.GridView(
            model=Gtk.NoSelection.new(getattr(group, kind)), factory=factory,
            min_columns=1, max_columns=5, margin_top=20, margin_bottom=20,
            margin_start=24, margin_end=24)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, margin_top=16)
        heading = label(self.props.title, 'title-1')
        heading.props.margin_start = heading.props.margin_end = 24
        body.append(heading)
        # GridView must own the scroll adjustment. A viewport around the
        # entire box measures the grid as one tall column before it wraps.
        body.append(Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True, child=grid))
        self.props.child = Adw.Clamp(maximum_size=1200, child=body)


class GenreNavigationPage(Adw.NavigationPage):
    def __init__(self, application, library, group):
        super().__init__(title=group.props.name)
        self._app = application
        self._library = library
        self._group = group
        self._contents = {}
        self._sections = {}
        self._boxes = {}
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=28,
                       margin_top=12, margin_bottom=32,
                       margin_start=24, margin_end=24)
        hero = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                       css_classes=['genre-hero', genre_tone(group)])
        self._heading = label(group.props.name, 'genre-title')
        heading = Gtk.Box(spacing=12)
        self._heading.props.hexpand = True
        heading.append(self._heading)
        heading.append(FavoriteButton(library, 'genre', group))
        hero.append(heading)
        self._summary = label('', 'genre-summary')
        hero.append(self._summary)
        self._play = Gtk.Button(label=_('Play'), halign=Gtk.Align.START,
                                css_classes=['pill', 'genre-play'])
        self._play.connect('clicked', lambda *_: self._play_song(0))
        hero.append(self._play)
        body.append(hero)
        for kind, title in (('playlists', _('Playlists')),
                            ('albums', _('Albums')),
                            ('artists', _('Artists')),
                            ('songs', _('Songs'))):
            if kind == 'songs':
                box = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE,
                                  css_classes=['boxed-list'])
                box.connect('row-activated',
                            lambda _, row: self._play_song(row.get_index()))
                content = box
            else:
                box = Gtk.Box(spacing=16)
                content = HomeView._album_scroll(box)
            self._boxes[kind] = box
            section = HomeView._section(
                title, content,
                lambda k=kind, t=title: self._show_all(k, t))
            self._sections[kind] = section
            body.append(section)
        self._empty = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                              margin_top=24)
        self._empty.append(label(_('Make this genre yours'), 'title-2'))
        hint = label(_(
            'Label a playlist with this genre, or add it to your songs.'),
            'dim-label')
        hint.props.wrap = True
        self._empty.append(hint)
        playlists = Gtk.Button(label=_('Go to Playlists'),
                               halign=Gtk.Align.START)
        playlists.connect('clicked', lambda *_: application.props.window
                          .show_library('playlists'))
        self._empty.append(playlists)
        body.append(self._empty)
        self.props.child = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            child=Adw.Clamp(maximum_size=1200, child=body))
        connect_weak(library, 'changed', self._refresh)
        self._refresh()

    def _show_all(self, kind, title):
        self._app.props.window.props.navigation_view.push(GenreCollectionPage(
            self._app, self._library, self._group, kind, title))

    def _play_song(self, position):
        song = self._group.songs.get_item(position)
        if song is not None:
            self._app.props.coremodel.props.active_core_object = (
                self._group.songs)
            self._app.props.player.play(song)

    def _song_row(self, song):
        row = SongWidget(song, False, False)
        row.props.show_song_number = False
        row.props.menu = SongWidgetMenu(self._app, row, self._group.songs)
        return row

    def _refresh(self, *args):
        group = self._library.get_genre(self._group.key)
        if group is not None:
            self._group = group
        self.props.title = self._group.props.name
        self._heading.props.label = self._group.props.name
        factories = {
            'albums': lambda item: album_card(self._app, item),
            'artists': lambda item: artist_card(self._app, item),
            'playlists': lambda item: PlaylistCard(
                item, self._app),
            'songs': self._song_row}
        for kind, box in self._boxes.items():
            limit = 6 if kind == 'songs' else 8
            items = list(getattr(self._group, kind))[:limit]
            self._sections[kind].props.visible = bool(items)
            HomeView._replace(self, box, items, factories[kind])
        count = self._group.props.count
        playlists = len(self._group.playlists)
        self._summary.props.label = '{} · {}'.format(
            ngettext('%d song', '%d songs', count) % count,
            ngettext('%d playlist', '%d playlists', playlists) % playlists)
        self._play.props.sensitive = count > 0
        self._empty.props.visible = not count and not playlists
