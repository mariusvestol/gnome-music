# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""Album-style radio cards that start playback directly when activated."""

from gettext import gettext as _

from gi.repository import Adw, GObject, Gtk, Pango

from gnomemusic.coverpaintable import CoverPaintable
from gnomemusic.radio import NRJ_FRANCE
from gnomemusic.signals import connect_weak
from gnomemusic.utils import ArtSize, DefaultIconType


def _label(text='', style=None):
    label = Gtk.Label(label=text, xalign=0, wrap=True,
                      wrap_mode=Pango.WrapMode.WORD_CHAR)
    if style:
        label.add_css_class(style)
    return label


class RadioCover(Gtk.Image):
    """Share the player's existing texture; no downloads or hidden copies."""

    def __init__(self, player, station, size):
        super().__init__(halign=Gtk.Align.START, valign=Gtk.Align.START)
        self._player = player
        self._station = station
        self.set_art_size(size)
        connect_weak(player, 'notify::radio-metadata', self._refresh)
        connect_weak(player, 'notify::radio-station', self._refresh)

    def set_art_size(self, size):
        self.set_size_request(size.width, size.height)
        CoverPaintable.new_for_image(self, size, DefaultIconType.RADIO)
        self._refresh()

    def do_map(self):
        Gtk.Image.do_map(self)
        self._refresh()

    def do_unmap(self):
        self.props.paintable.set_texture(None)
        Gtk.Image.do_unmap(self)

    def _refresh(self, *args):
        metadata = self._player.props.radio_metadata
        selected = self._player.props.radio_station == self._station
        texture = (metadata.cover if self.get_mapped() and selected
                   and metadata else None)
        self.props.paintable.set_texture(texture)


class RadioView(Adw.Bin):
    title = GObject.Property(type=str, default=_('Radio'))
    icon_name = GObject.Property(type=str, default='music-radio-symbolic')

    def __init__(self, application):
        super().__init__(name='radio')
        self._player = application.props.player
        self._station = NRJ_FRANCE
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=28,
                       margin_start=24, margin_end=24,
                       margin_top=28, margin_bottom=36)
        heading = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        heading.append(_label(_('Radio'), 'title-1'))
        heading.append(_label(_('Tune in live.'), 'dim-label'))
        body.append(heading)
        self._station_card = Gtk.Button(
            css_classes=['home-album', 'flat'], halign=Gtk.Align.START)
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self._cover = RadioCover(
            application.props.player, self._station, ArtSize.MEDIUM)
        card.append(self._cover)
        card.append(_label(self._station.name, 'heading'))
        self._status = _label(_('Live radio'), 'dim-label')
        self._status.props.wrap = False
        self._status.props.ellipsize = Pango.EllipsizeMode.END
        self._status.props.max_width_chars = 22
        card.append(self._status)
        self._station_card.props.child = card
        connect_weak(self._station_card, 'clicked', self._play)
        body.append(self._station_card)
        self._resume_button = Gtk.Button(label=_('Resume Music'),
                                         halign=Gtk.Align.START)
        connect_weak(self._resume_button, 'clicked', self._resume)
        body.append(self._resume_button)
        self.props.child = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            child=Adw.Clamp(maximum_size=1100, child=body))

        for signal in ('notify::radio-status', 'notify::radio-station',
                       'notify::state', 'notify::radio-metadata',
                       'queue-changed'):
            connect_weak(self._player, signal, self._refresh)
        self._refresh()

    def _play(self, *args):
        self._player.play_radio(self._station)

    def _resume(self, *args):
        self._player.resume_music()

    def _refresh(self, *args):
        selected = self._player.props.radio_station == self._station
        status = (self._player.props.radio_status if selected
                  else _('Live radio'))
        metadata = self._player.props.radio_metadata if selected else None
        self._status.props.label = metadata.display if metadata else status
        self._station_card.props.tooltip_text = '\n'.join(filter(None, (
            self._station.name, status, metadata.display if metadata else '')))
        self._resume_button.props.visible = (
            self._player.props.radio_mode
            and self._player.props.queue_song is not None)
