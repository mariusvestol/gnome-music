# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""Album-style station browsing; only the Play action connects to a stream."""

from gettext import gettext as _

from gi.repository import Adw, GObject, Gtk, Pango

from gnomemusic.coverpaintable import CoverPaintable
from gnomemusic.gstplayer import Playback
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


class RadioStationPage(Adw.NavigationPage):
    def __init__(self, application, station):
        super().__init__(title=station.name)
        self._player = application.props.player
        self._station = station
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=32,
                       margin_start=24, margin_end=24,
                       margin_top=24, margin_bottom=32)
        hero = Gtk.Box(spacing=32)
        self._cover = RadioCover(self._player, station, ArtSize.LARGE)
        hero.append(self._cover)
        words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                        hexpand=True, valign=Gtk.Align.CENTER)
        words.append(_label(_('Live radio'), 'dim-label'))
        words.append(_label(station.name, 'title-1'))
        self._status = _label('', 'dim-label')
        words.append(self._status)
        controls = Gtk.Box(spacing=12, margin_top=8)
        self._play_button = Gtk.Button(
            width_request=44, height_request=44, css_classes=['circular'])
        connect_weak(self._play_button, 'clicked', self._toggle)
        controls.append(self._play_button)
        self._resume_button = Gtk.Button(label=_('Resume Music'),
                                         valign=Gtk.Align.CENTER)
        connect_weak(self._resume_button, 'clicked', self._resume)
        controls.append(self._resume_button)
        words.append(controls)
        hero.append(words)
        body.append(hero)
        self._now_playing = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,
                                    spacing=8)
        self._now_playing.append(_label(_('Now Playing'), 'heading'))
        self._song_title = _label('', 'title-2')
        self._artist = _label('', 'dim-label')
        self._now_playing.append(self._song_title)
        self._now_playing.append(self._artist)
        body.append(self._now_playing)
        scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            child=Adw.Clamp(maximum_size=1100, child=body))
        responsive = Adw.BreakpointBin(
            child=scroll, width_request=320, height_request=240)
        compact = Adw.Breakpoint.new(
            Adw.BreakpointCondition.parse('max-width: 650px'))
        compact.add_setter(hero, 'orientation', Gtk.Orientation.VERTICAL)
        compact.add_setter(hero, 'spacing', 24)
        responsive.add_breakpoint(compact)
        toolbar = Adw.ToolbarView(content=responsive)
        toolbar.add_top_bar(Adw.HeaderBar())
        self.props.child = toolbar
        for signal in ('notify::radio-status', 'notify::radio-station',
                       'notify::state', 'notify::radio-metadata',
                       'queue-changed'):
            connect_weak(self._player, signal, self._refresh)
        self._refresh()

    def _toggle(self, *args):
        if (self._player.props.radio_station == self._station
                and self._player.props.state != Playback.STOPPED):
            self._player.stop()
        else:
            self._player.play_radio(self._station)

    def _resume(self, *args):
        self._player.resume_music()

    def _refresh(self, *args):
        selected = self._player.props.radio_station == self._station
        active = selected and self._player.props.state != Playback.STOPPED
        self._play_button.props.icon_name = (
            'media-playback-stop-symbolic' if active
            else 'media-playback-start-symbolic')
        self._play_button.props.tooltip_text = (
            _('Stop') if active else _('Play'))
        self._status.props.label = (
            self._player.props.radio_status if selected else '')
        self._status.props.visible = bool(self._status.props.label)
        metadata = self._player.props.radio_metadata if selected else None
        self._now_playing.props.visible = metadata is not None
        self._song_title.props.label = metadata.title if metadata else ''
        self._artist.props.label = metadata.artist if metadata else ''
        self._artist.props.visible = bool(self._artist.props.label)
        self._resume_button.props.visible = (
            self._player.props.radio_mode
            and self._player.props.queue_song is not None)


class RadioView(Adw.Bin):
    title = GObject.Property(type=str, default=_('Radio'))
    icon_name = GObject.Property(type=str, default='music-radio-symbolic')

    def __init__(self, application):
        super().__init__(name='radio')
        self._app = application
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
        card.append(_label(_('Live radio'), 'dim-label'))
        self._station_card.props.child = card
        connect_weak(self._station_card, 'clicked', self._open_station)
        body.append(self._station_card)
        self.props.child = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            child=Adw.Clamp(maximum_size=1100, child=body))

    def _open_station(self, *args):
        page = RadioStationPage(self._app, self._station)
        self._app.props.window.props.navigation_view.push(page)
