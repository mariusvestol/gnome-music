# Copyright 2018 The GNOME Music developers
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

from gettext import gettext as _

from gi.repository import Adw, Gtk

from gnomemusic.widgets.navigation import OFFLINE, PRIMARY, icon_button


@Gtk.Template(resource_path="/org/gnome/Music/ui/HeaderBar.ui")
class HeaderBar(Adw.Bin):
    """Keep one navigation strip across the entire browsing history."""

    __gtype_name__ = "HeaderBar"

    _header_bin = Gtk.Template.Child()
    _headerbar = Gtk.Template.Child()
    _back_button = Gtk.Template.Child()
    _menu_button = Gtk.Template.Child()

    def __init__(self, navigate, toggle, back):
        super().__init__()
        self._back_button.connect('clicked', lambda *_: back())
        self._headerbar.add_css_class('flat')
        self._headerbar.add_css_class('music-header')
        self._headerbar.props.centering_policy = Adw.CenteringPolicy.LOOSE
        pill = Gtk.Box(css_classes=['navigation-pill'], valign=Gtk.Align.CENTER)
        self.toggle = icon_button('sidebar', _('Show Sidebar'), toggle)
        pill.append(self.toggle)
        self._buttons = {}
        for key, title, symbol in PRIMARY[1:] + PRIMARY[:1]:
            button = icon_button(symbol, title, lambda k=key: navigate(k))
            pill.append(button)
            self._buttons[key] = button
        self.pill = Gtk.Revealer(
            child=pill, transition_type=Gtk.RevealerTransitionType.CROSSFADE,
            transition_duration=240, valign=Gtk.Align.CENTER)
        self._headerbar.props.title_widget = self.pill
        compact = Adw.Breakpoint.new(
            Adw.BreakpointCondition.parse('max-width: 510px'))
        compact.add_setter(self._header_bin, 'name', 'small-header')
        self._header_bin.add_breakpoint(compact)

    def show_pill(self, visible):
        if visible:
            self.pill.add_css_class('expanded')
        else:
            self.pill.remove_css_class('expanded')
        self.pill.props.reveal_child = visible

    def set_available(self, available):
        for key, button in self._buttons.items():
            button.props.sensitive = available or key in OFFLINE

    def select(self, key, can_go_back):
        self._back_button.props.visible = can_go_back
        for name, button in self._buttons.items():
            if name == key:
                button.add_css_class('current')
            else:
                button.remove_css_class('current')
