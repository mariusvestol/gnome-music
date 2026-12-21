# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""Visual entry point to genre collections."""

from gettext import gettext as _
from gi.repository import Adw, GObject, Gtk

from gnomemusic.views.homeview import label
from gnomemusic.widgets.genrecard import GenreCard


class GenresView(Adw.Bin):
    title = GObject.Property(type=str, default=_('Genres'))
    icon_name = GObject.Property(type=str, default='folder-music-symbolic')

    def __init__(self, application, library):
        super().__init__(name='genres')
        self._window = application.props.window
        self._library = library
        body = Gtk.Box(css_classes=['player-inset'],
                       orientation=Gtk.Orientation.VERTICAL, spacing=10,
                       margin_top=28, margin_bottom=24,
                       margin_start=24, margin_end=24)
        body.append(label(_('Genres'), 'title-1'))
        body.append(label(_('Find your next mood.'), 'dim-label'))
        factory = Gtk.SignalListItemFactory()
        factory.connect('bind', self._bind_card)
        factory.connect('unbind', lambda _, item: item.set_child(None))
        self._model = Gtk.FilterListModel.new(
            library.genres, Gtk.CustomFilter.new(
                lambda group: group.key is not None))
        self._grid = Gtk.GridView(
            model=Gtk.NoSelection.new(self._model), factory=factory,
            min_columns=1, max_columns=4, css_classes=['genre-grid'],
            margin_top=18)
        body.append(self._grid)
        self.props.child = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            child=Adw.Clamp(maximum_size=1200, child=body))

    def _bind_card(self, factory, item):
        item.props.child = GenreCard(
            item.props.item, lambda group: self._window.show_genre(group.key))
