# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""A small, live overview of the user's own music library."""

from gettext import gettext as _, ngettext

from gi.repository import Adw, GObject, Gtk, Pango

from gnomemusic.coverpaintable import CoverPaintable
from gnomemusic.signals import connect_weak
from gnomemusic.utils import ArtSize, DefaultIconType
from gnomemusic.widgets.albumnavigationpage import AlbumNavigationPage
from gnomemusic.playlistart import PlaylistCover


def label(text, style=None):
    widget = Gtk.Label(label=text, xalign=0, ellipsize=Pango.EllipsizeMode.END)
    if style:
        widget.add_css_class(style)
    return widget


class PlaylistCard(Gtk.Button):
    def __init__(self, playlist, application):
        super().__init__(css_classes=['home-album', 'flat'],
                         halign=Gtk.Align.CENTER)
        self._playlist = playlist
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.append(PlaylistCover(application.props.settings, playlist))
        words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4,
                        valign=Gtk.Align.CENTER)
        title = label('', 'heading')
        title.props.max_width_chars = 22
        playlist.bind_property('title', title, 'label',
                               GObject.BindingFlags.SYNC_CREATE)
        self._count = label('', 'dim-label')
        words.append(title)
        words.append(self._count)
        box.append(words)
        self.props.child = box
        connect_weak(playlist, 'notify::count', self._update_count)
        self._update_count()
        self.connect('clicked', lambda *_:
                     application.props.window.show_playlist(playlist))

    def _update_count(self, *args):
        count = self._playlist.props.count
        self._count.props.label = ngettext(
            '%d song', '%d songs', count) % count


def album_card(application, album):
    button = Gtk.Button(css_classes=['flat', 'home-album'],
                        halign=Gtk.Align.CENTER)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    cover = Gtk.Image()
    cover.set_size_request(ArtSize.MEDIUM.width, ArtSize.MEDIUM.height)
    CoverPaintable.new_for_image(cover, ArtSize.MEDIUM,
                                 DefaultIconType.ALBUM)
    cover.props.paintable.props.coreobject = album
    box.append(cover)
    for prop, style in (('title', 'heading'), ('artist', 'dim-label')):
        text = label('', style)
        text.props.max_width_chars = 22
        album.bind_property(prop, text, 'label',
                            GObject.BindingFlags.SYNC_CREATE)
        box.append(text)
    button.props.child = box
    button.props.tooltip_text = '{} — {}'.format(
        album.props.title, album.props.artist)
    button.connect('clicked', lambda *_: application.props.window.props
                   .navigation_view.push(AlbumNavigationPage(
                       application, album)))
    return button


class HomeView(Adw.Bin):
    title = GObject.Property(type=str, default=_('Home'))
    icon_name = GObject.Property(type=str, default='user-home-symbolic')

    def __init__(self, application, library):
        super().__init__(name='home')
        self._app = application
        self._library = library
        self._window = application.props.window
        self._core = application.props.coremodel
        self._contents = {}
        body = Gtk.Box(css_classes=['player-inset'],
                       orientation=Gtk.Orientation.VERTICAL, spacing=28,
                       margin_top=28, margin_bottom=36,
                       margin_start=24, margin_end=24)
        heading = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        heading.append(label(_('Home'), 'title-1'))
        heading.append(label(
            _('Your music, ready when you are.'), 'dim-label'))
        body.append(heading)

        self._playlists = Gtk.Box(spacing=16)
        body.append(self._section(
            _('Your Playlists'), self._album_scroll(self._playlists),
            lambda: self._window.show_library('playlists')))
        self._recent = Gtk.Box(spacing=16)
        recent_scroll = self._album_scroll(self._recent)
        recent_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self._recent_empty = label(
            _('Play a song and its album will appear here.'), 'dim-label')
        self._recent_empty.props.wrap = True
        recent_box.append(self._recent_empty)
        recent_box.append(recent_scroll)
        body.append(self._section(_('Recently Played'), recent_box))

        self._genres = self._flow()
        body.append(self._section(
            _('Explore Genres'), self._genres,
            lambda: self._window.show_genre(None)))
        self._albums = Gtk.Box(spacing=16)
        discovery = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        description = label(
            _('Albums you’ve heard little or nothing from.'), 'dim-label')
        description.props.wrap = True
        discovery.append(description)
        discovery.append(self._album_scroll(self._albums))
        body.append(self._section(
            _('Less Played'), discovery,
            lambda: self._window.show_library('albums')))
        self._artists = Gtk.Box(spacing=16)
        body.append(self._section(
            _('Discover Artists'), self._album_scroll(self._artists),
            lambda: self._window.show_library('artists')))

        clamp = Adw.Clamp(maximum_size=1120, tightening_threshold=900,
                          child=body)
        self.props.child = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER, child=clamp)
        connect_weak(library, 'changed', self._refresh)
        connect_weak(library, 'history-changed', self._refresh_history)
        # LibraryBrowse coalesces changes after all sibling GTK models finish
        # updating; reading them within items-changed can see transient gaps.
        self._refresh()

    @staticmethod
    def _flow():
        return Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE,
                           homogeneous=True, min_children_per_line=1,
                           max_children_per_line=3, row_spacing=10,
                           column_spacing=10)

    @staticmethod
    def _album_scroll(box):
        return Gtk.ScrolledWindow(
            vscrollbar_policy=Gtk.PolicyType.NEVER,
            hscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            propagate_natural_height=True, child=box)

    @staticmethod
    def _section(title, content, action=None):
        section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        heading = Gtk.Box(spacing=12)
        title_label = label(title, 'title-2')
        title_label.props.hexpand = True
        heading.append(title_label)
        if action:
            button = Gtk.Button(label=_('See All'), css_classes=['flat'])
            button.connect('clicked', lambda *_: action())
            heading.append(button)
        section.append(heading)
        section.append(content)
        return section

    def _replace(self, box, items, factory):
        previous = self._contents.get(box, [])
        if len(previous) == len(items) and all(
                old is new for old, new in zip(previous, items)):
            return
        self._contents[box] = items
        if isinstance(box, Gtk.Box):
            # A new listen normally moves one card to the front. Keep the
            # others attached, including their paintables and focus state.
            child = box.get_first_child()
            cards = {}
            for item in previous:
                cards[id(item)] = child
                child = child.get_next_sibling()
            sibling = None
            for item in items:
                card = cards.pop(id(item), None)
                if card is None:
                    card = factory(item)
                    box.insert_child_after(card, sibling)
                elif card.get_prev_sibling() is not sibling:
                    box.reorder_child_after(card, sibling)
                sibling = card
            for card in cards.values():
                box.remove(card)
            return
        while box.get_first_child():
            box.remove(box.get_first_child())
        for item in items:
            box.append(factory(item))

    def _album_card(self, album):
        return album_card(self._app, album)

    def _genre_card(self, group):
        button = Gtk.Button(css_classes=['flat', 'home-genre'])
        box = Gtk.Box(spacing=12)
        title = label('', 'heading')
        group.bind_property('name', title, 'label',
                            GObject.BindingFlags.SYNC_CREATE)
        title.props.hexpand = True
        box.append(title)
        count = label('', 'dim-label')
        group.bind_property('count', count, 'label',
                            GObject.BindingFlags.SYNC_CREATE)
        box.append(count)
        button.props.child = box
        button.connect(
            'clicked', lambda *_: self._window.show_genre(group.key))
        return button

    def _refresh_history(self, *args):
        recent = list(self._library.recent_albums)
        self._recent_empty.props.visible = not recent
        self._replace(self._recent, recent, self._album_card)
        self._replace(self._albums, list(self._library.discovery_albums),
                      self._album_card)

    def _refresh(self, *args):
        playlists = list(self._core.props.user_playlists_sort)
        if not playlists:
            playlists = list(self._core.props.playlists_sort)
        self._replace(self._playlists, playlists[:6],
                      lambda item: PlaylistCard(item, self._app))
        self._refresh_history()
        genres = sorted(
            list(self._library.genres)[1:],
            key=lambda group: (group.key == '', -group.props.count))
        self._replace(self._genres, genres[:6], self._genre_card)
        # A bounded preview; the complete collection stays virtualized.
        from gnomemusic.widgets.genrenavigationpage import artist_card
        artists = list(self._core.props.artists_sort)
        from hashlib import blake2b
        artists.sort(key=lambda artist: blake2b(
            artist.props.artist.encode(), key=self._library._discovery_seed,
            digest_size=8).digest())
        self._replace(self._artists, artists[:8],
                      lambda artist: artist_card(self._app, artist))
