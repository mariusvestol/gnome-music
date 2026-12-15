# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""Album-style playlist details with page-local controls."""

from gi.repository import Adw, GObject, Gtk

from gnomemusic.grilowrappers.grltrackerplaylists import Playlist
from gnomemusic.widgets.playlistswidget import PlaylistsWidget


class PlaylistNavigationPage(Adw.NavigationPage):
    current_playlist = GObject.Property(type=Playlist)

    def __init__(self, application, playlist):
        super().__init__(title=playlist.props.title)
        playlist.bind_property('title', self, 'title',
                               GObject.BindingFlags.SYNC_CREATE)
        self.widget = PlaylistsWidget(application, self)
        responsive = Adw.BreakpointBin(
            child=self.widget, width_request=300, height_request=240)
        compact = Adw.Breakpoint.new(
            Adw.BreakpointCondition.parse('max-width: 650px'))
        compact.add_setter(self.widget._pl_ctrls, 'orientation',
                           Gtk.Orientation.VERTICAL)
        compact.add_setter(self.widget, 'compact', True)
        responsive.add_breakpoint(compact)
        toolbar = Adw.ToolbarView(content=responsive)
        toolbar.add_top_bar(Adw.HeaderBar())
        self.props.child = toolbar
        self.props.current_playlist = playlist

    @property
    def rename_active(self):
        return self.widget.props.rename_active
