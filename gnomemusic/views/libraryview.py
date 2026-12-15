# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""The user's saved music, with independent library collections."""

from gettext import gettext as _
from gi.repository import Adw, GObject, Gtk

from gnomemusic.signals import connect_weak
from gnomemusic.views.genresongsview import GenreSongsView
from gnomemusic.views.homeview import PlaylistCard, album_card, label
from gnomemusic.widgets.genrecard import GenreCard


class LibraryView(Adw.Bin):
    title = GObject.Property(type=str, default=_('Library'))
    icon_name = GObject.Property(type=str, default='view-grid-symbolic')

    def __init__(self, application, library):
        super().__init__(name='library')
        self._app = application
        self._library = library
        self._stack = Gtk.Stack(vexpand=True, hhomogeneous=False,
                                vhomogeneous=False)
        self._collections = []
        self._playlists = Gtk.FilterListModel.new(
            application.props.coremodel.props.playlists_sort,
            Gtk.CustomFilter.new(
                lambda pl: pl.props.tag_text != 'FAVORITES'))
        songs = GenreSongsView(application, library, library.favorite_songs,
                               _('Favorite Songs'))
        self._stack.add_titled(songs, 'songs', _('Favorite Songs'))
        self._collection(
            'playlists', _('Playlists'), self._playlists,
            lambda item: PlaylistCard(item, application),
            _('Create a playlist to collect your music.'), self._create)
        self._collection(
            'albums', _('Favorite Albums'), library.favorite_albums,
            lambda album: album_card(application, album),
            _('Star an album to find it here.'))
        self._collection(
            'genres', _('Favorite Genres'), library.favorite_genres,
            lambda group: GenreCard(group, lambda selected:
                                    application.props.window.show_genre(
                                        selected.key)),
            _('Star a genre to find it here.'))
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        switcher = Gtk.StackSwitcher(stack=self._stack,
                                     halign=Gtk.Align.CENTER)
        wide = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            vscrollbar_policy=Gtk.PolicyType.NEVER,
            propagate_natural_height=True, margin_top=16,
            margin_start=16, margin_end=16, child=switcher)
        self._selector = Gtk.Stack()
        self._selector.add_named(wide, 'wide')
        self._sections = ['songs', 'playlists', 'albums', 'genres']
        self._dropdown = Gtk.DropDown.new_from_strings([
            _('Favorite Songs'), _('Playlists'), _('Favorite Albums'),
            _('Favorite Genres')])
        self._dropdown.set_margin_top(16)
        self._dropdown.set_margin_start(24)
        self._dropdown.set_margin_end(24)
        self._selector.add_named(self._dropdown, 'narrow')
        connect_weak(self._dropdown, 'notify::selected', self._selected)
        connect_weak(self._stack, 'notify::visible-child',
                     self._section_changed)
        body.append(self._selector)
        body.append(self._stack)
        responsive = Adw.BreakpointBin(
            child=body, width_request=300, height_request=240)
        compact = Adw.Breakpoint.new(
            Adw.BreakpointCondition.parse('max-width: 650px'))
        compact.add_setter(self._selector, 'visible-child-name', 'narrow')
        responsive.add_breakpoint(compact)
        self.props.child = responsive
        self.select('playlists')

    def _selected(self, *args):
        self.select(self._sections[self._dropdown.props.selected])

    def _section_changed(self, *args):
        self._dropdown.props.selected = self._sections.index(
            self._stack.props.visible_child_name)

    def select(self, section):
        self._stack.props.visible_child_name = section

    def _collection(self, key, title, model, card, empty, create=None):
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18,
                       margin_top=24, margin_bottom=32,
                       margin_start=24, margin_end=24)
        heading = Gtk.Box(spacing=12)
        text = label(title, 'title-1')
        text.props.hexpand = True
        heading.append(text)
        if create:
            button = Gtk.Button(icon_name='list-add-symbolic',
                                tooltip_text=_('New Playlist'),
                                css_classes=['flat', 'circular'])
            button.connect('clicked', create)
            heading.append(button)
        body.append(heading)
        hint = label(empty, 'dim-label')
        hint.props.wrap = True
        body.append(hint)
        factory = Gtk.SignalListItemFactory()
        factory.connect('bind', lambda _, item: item.set_child(
            card(item.props.item)))
        factory.connect('unbind', lambda _, item: item.set_child(None))
        grid = Gtk.GridView(
            model=Gtk.NoSelection.new(model), factory=factory,
            min_columns=1, max_columns=4 if key == 'genres' else 5,
            css_classes=['genre-grid'] if key == 'genres' else [])
        body.append(grid)
        self._collections.append((model, grid, hint))
        connect_weak(model, 'items-changed', self._update_empty)
        self._update_empty()
        self._stack.add_titled(Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            child=Adw.Clamp(maximum_size=1200, child=body)), key, title)

    def _update_empty(self, *args):
        for model, grid, hint in self._collections:
            hint.props.visible = model.get_n_items() == 0
            grid.props.visible = not hint.props.visible

    def _create(self, *args):
        dialog = Adw.Dialog(title=_('New Playlist'), content_width=400)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18,
                       margin_top=24, margin_bottom=24,
                       margin_start=24, margin_end=24)
        entry = Gtk.Entry(placeholder_text=_('Playlist name'), hexpand=True)
        body.append(entry)
        create = Gtk.Button(label=_('Create'), sensitive=False,
                            css_classes=['suggested-action', 'pill'])
        body.append(create)
        entry.connect('changed', lambda *_: create.set_sensitive(
            bool(entry.props.text.strip())))

        def submit(*args):
            name = entry.props.text.strip()
            if not name or not create.props.sensitive:
                return
            create.props.sensitive = False

            def created(playlist):
                dialog.close()
                self._app.props.window.show_playlist(playlist)

            self._app.props.coregrilo.create_playlist(name, created)

        create.connect('clicked', submit)
        entry.connect('activate', submit)
        toolbar = Adw.ToolbarView(content=body)
        toolbar.add_top_bar(Adw.HeaderBar())
        dialog.props.child = toolbar
        dialog.present(self._app.props.window)
