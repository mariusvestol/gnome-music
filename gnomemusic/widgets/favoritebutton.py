# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""A small, shared favorite control for albums and genres."""

from gettext import gettext as _
from gi.repository import Gtk

from gnomemusic.signals import connect_weak


class FavoriteButton(Gtk.ToggleButton):
    def __init__(self, library, kind, item):
        super().__init__(css_classes=['circular', 'flat', 'star'],
                         valign=Gtk.Align.CENTER)
        self._library = library
        self._kind = kind
        self._item = item
        self._updating = False
        connect_weak(self, 'toggled', self._toggle)
        connect_weak(library, 'changed', self._refresh)
        connect_weak(library, 'favorites-changed', self._refresh)
        self._refresh()

    def _refresh(self, *args):
        self._updating = True
        self.props.active = getattr(
            self._library, 'is_favorite_' + self._kind)(self._item)
        self.props.icon_name = ('music-starred-symbolic' if self.props.active
                                else 'music-star-symbolic')
        self.props.tooltip_text = (_('Remove from Favorites')
                                   if self.props.active
                                   else _('Add to Favorites'))
        self._updating = False

    def _toggle(self, *args):
        if not self._updating:
            getattr(self._library, 'set_favorite_' + self._kind)(
                self._item, self.props.active)
            self._refresh()
