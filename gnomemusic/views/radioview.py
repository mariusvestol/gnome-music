# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""A small station list, with no network work until the user presses Play."""

from gettext import gettext as _

from gi.repository import Adw, GObject, Gtk

from gnomemusic.gstplayer import Playback
from gnomemusic.radio import NRJ_FRANCE


class RadioView(Adw.Bin):
    title = GObject.Property(type=str, default=_('Radio'))
    icon_name = GObject.Property(type=str, default='music-radio-symbolic')

    def __init__(self, application):
        super().__init__(name='radio')
        self._player = application.props.player
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24,
                       margin_start=24, margin_end=24,
                       margin_top=32, margin_bottom=32)
        heading = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        heading.append(Gtk.Label(label=_('Radio'), xalign=0,
                                 css_classes=['title-1']))
        heading.append(Gtk.Label(label=_('Tune in live.'), xalign=0,
                                 css_classes=['dim-label']))
        body.append(heading)
        group = Adw.PreferencesGroup()
        self._station_row = Adw.ActionRow(
            title=NRJ_FRANCE.name, use_markup=False, subtitle_lines=2)
        self._cover = Gtk.Image(
            icon_name='music-radio-symbolic', pixel_size=32,
            margin_start=8, margin_end=8)
        self._station_row.add_prefix(self._cover)
        self._play_button = Gtk.Button(
            valign=Gtk.Align.CENTER, css_classes=['suggested-action', 'pill'])
        self._play_button.connect('clicked', self._toggle)
        self._station_row.add_suffix(self._play_button)
        self._station_row.props.activatable_widget = self._play_button
        group.add(self._station_row)
        body.append(group)
        self._resume_button = Gtk.Button(label=_('Resume Music'),
                                         halign=Gtk.Align.START)
        self._resume_button.connect(
            'clicked', lambda *_: self._player.resume_music())
        body.append(self._resume_button)
        self.props.child = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            child=Adw.Clamp(maximum_size=800, child=body))
        for signal in ('notify::radio-status', 'notify::radio-station',
                       'notify::state', 'notify::radio-metadata',
                       'queue-changed'):
            self._player.connect(signal, self._refresh)
        self._refresh()

    def _toggle(self, *args):
        if (self._player.props.radio_station == NRJ_FRANCE
                and self._player.props.state != Playback.STOPPED):
            self._player.stop()
        else:
            self._player.play_radio(NRJ_FRANCE)

    def _refresh(self, *args):
        selected = self._player.props.radio_station == NRJ_FRANCE
        active = selected and self._player.props.state != Playback.STOPPED
        self._play_button.props.label = _('Stop') if active else _('Play')
        subtitle = (self._player.props.radio_status if selected
                    else _('France · Live radio'))
        metadata = self._player.props.radio_metadata
        if selected and metadata:
            subtitle += ' · ' + metadata.display
        if selected and metadata and metadata.cover:
            self._cover.set_from_paintable(metadata.cover)
            self._cover.props.pixel_size = 48
        else:
            self._cover.set_from_icon_name('music-radio-symbolic')
            self._cover.props.pixel_size = 32
        self._station_row.props.subtitle = subtitle
        self._resume_button.props.visible = (
            self._player.props.radio_mode
            and self._player.props.queue_song is not None)
