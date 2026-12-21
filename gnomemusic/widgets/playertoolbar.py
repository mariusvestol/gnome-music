# Copyright © 2018 The GNOME Music Developers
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
from gi.repository import Adw, GObject, Gtk

from gnomemusic.coverpaintable import CoverPaintable
from gnomemusic.gstplayer import Playback
from gnomemusic.utils import ArtSize, DefaultIconType
from gnomemusic.player import Player, RepeatMode
from gnomemusic.widgets.currentsongcontrols import CurrentSongControls
from gnomemusic.widgets.smoothscale import SmoothScale  # noqa: F401
from gnomemusic.widgets.twolinetip import TwoLineTip
from gnomemusic.widgets.volumecontrol import VolumeControl
import gnomemusic.utils as utils


@Gtk.Template(resource_path='/org/gnome/Music/ui/PlayerToolbar.ui')
class PlayerToolbar(Adw.Bin):
    """Main Player widget object

    Contains the ui of playing a song with Music.
    """

    __gtype_name__ = 'PlayerToolbar'

    _layout = Gtk.Template.Child()
    _row = Gtk.Template.Child()
    _revealer = Gtk.Template.Child()
    _artist_label = Gtk.Template.Child()
    _cover_button = Gtk.Template.Child()
    _cover_image = Gtk.Template.Child()
    _duration_label = Gtk.Template.Child()
    _next_button = Gtk.Template.Child()
    _play_button = Gtk.Template.Child()
    _play_pause_image = Gtk.Template.Child()
    _prev_button = Gtk.Template.Child()
    _progress_scale = Gtk.Template.Child()
    _progress_time_label = Gtk.Template.Child()
    _repeat_button = Gtk.Template.Child()
    _shuffle_button = Gtk.Template.Child()
    _song_info_box = Gtk.Template.Child()
    _title_label = Gtk.Template.Child()
    _queue_button = Gtk.Template.Child()
    _metadata = Gtk.Template.Child()
    _mini_button = Gtk.Template.Child()
    buttons = Gtk.Template.Child()
    scale_and_timer = Gtk.Template.Child()
    _menu_box = Gtk.Template.Child()
    _actions_area = Gtk.Template.Child()

    revealed = GObject.Property(type=bool, default=False)

    @GObject.Property(type=bool, default=False)
    def compact(self):
        return self._song_info_box.get_parent() == self._layout

    @compact.setter
    def compact(self, value):
        if self.props.compact == value:
            return
        # Keep one seek scale, even when switching to a two-line player.
        self._song_info_box.get_parent().remove(self._song_info_box)
        if value:
            self._sides.set_mode(Gtk.SizeGroupMode.NONE)
            self._layout.prepend(self._song_info_box)
            self._layout.add_css_class('compact')
        else:
            self._sides.set_mode(Gtk.SizeGroupMode.HORIZONTAL)
            self._row.prepend(self._song_info_box)
            self._layout.remove_css_class('compact')

    def __init__(self):
        super().__init__()

        # Equal side widths keep the transport centered even for long titles.
        self._sides = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL)
        self._sides.add_widget(self._song_info_box)
        self._sides.add_widget(self._actions_area)

        self.bind_property('revealed', self._revealer, 'reveal-child',
                           GObject.BindingFlags.SYNC_CREATE)
        self._player = None

        self._cover_image.set_size_request(
            ArtSize.PLAYER.width, ArtSize.PLAYER.height)
        CoverPaintable.new_for_image(
            self._cover_image, ArtSize.PLAYER, DefaultIconType.ALBUM)
        self._cover_paintable = self._cover_image.props.paintable
        self._book_cover = None
        self._radio_cover = None

        self._tooltip = TwoLineTip()

    def setup_song_controls(self, application):
        self._song_controls = CurrentSongControls(
            application, Gtk.PositionType.TOP, menu_first=True)
        self._menu_box.prepend(self._song_controls)
        self._song_controls.add_context_menu(self._song_info_box)
        self._song_controls.bind_property(
            'visible', self._cover_button, 'sensitive',
            GObject.BindingFlags.SYNC_CREATE)
        self._cover_button.set_cursor_from_name('pointer')
        self._cover_button.connect('clicked', self._on_cover_clicked, application)

    def _on_cover_clicked(self, button, application):
        song = self._player.props.current_song
        if song is not None:
            application.props.window.show_album(song)

    def move_progress_scale(self, destination=None):
        """Keep one seek handler and playback clock across both windows."""
        scale = self._progress_scale
        scale.get_parent().remove(scale)
        if destination is None:
            self.scale_and_timer.insert_child_after(
                scale, self._progress_time_label)
        else:
            destination.append(scale)

    # FIXME: This is a workaround for not being able to pass the player
    # object via init when using Gtk.Builder.
    @GObject.Property(type=Player, default=None)
    def player(self):
        """The GstPlayer object used

        :return: player object
        :rtype: GstPlayer
        """
        return self._player

    @player.setter  # type: ignore
    def player(self, player):
        """Set the GstPlayer object used

        :param GstPlayer player: The GstPlayer to use
        """
        if (player is None
                or (self._player is not None
                    and self._player != player)):
            return

        self._player = player
        self._progress_scale.props.player = self._player
        self._volume_control = VolumeControl(player)
        self._volume_control.props.visible_child_name = 'compact'
        self._menu_box.insert_child_after(self._volume_control, self._mini_button)
        from gnomemusic.widgets.audiobookspeed import AudiobookSpeed
        self._book_speed = AudiobookSpeed(player)
        self._menu_box.prepend(self._book_speed)

        self._player.connect('song-changed', self._update_view)
        self._player.connect(
            'notify::repeat-mode', self._on_repeat_mode_changed)
        self._player.connect('notify::state', self._sync_playing)
        self._player.connect('notify::radio-status', self._update_radio_status)
        self._player.connect(
            'notify::radio-metadata', self._update_radio_status)
        self._player.connect('notify::duration', self._update_book_status)
        self._player.connect(
            'notify::audiobook-status', self._update_book_status)
        self._player.connect(
            'queue-changed', lambda *args: self._sync_prev_next())

        self._shuffle_button.connect(
            'clicked', lambda *_: player.toggle_shuffle())
        self._repeat_button.connect(
            'clicked', lambda *_: player.cycle_repeat())
        self._on_repeat_mode_changed()

    @Gtk.Template.Callback()
    def _on_progress_value_changed(self, progress_scale):
        seconds = int(progress_scale.get_value() / 60)
        if self._player and self._player.props.audiobook is not None:
            from gnomemusic.audiobooks import format_time
            self._progress_time_label.set_label(format_time(seconds))
        else:
            self._progress_time_label.set_label(
                utils.seconds_to_string(seconds))

    @Gtk.Template.Callback()
    def _on_prev_button_clicked(self, button):
        self._player.previous()

    @Gtk.Template.Callback()
    def _on_play_button_clicked(self, button):
        self._player.play_pause()

    @Gtk.Template.Callback()
    def _on_next_button_clicked(self, button):
        self._player.next()

    def _on_repeat_mode_changed(self, *args):
        mode = self._player.props.repeat_mode
        self._shuffle_button.props.active = mode.shuffled
        self._shuffle_button.props.tooltip_text = (
            _('Turn Off Shuffle') if mode.shuffled else _('Shuffle'))
        self._repeat_button.props.active = mode.loop != RepeatMode.NONE
        self._repeat_button.props.icon_name = (
            'music-repeat-song-symbolic'
            if mode.loop == RepeatMode.SONG else 'music-repeat-symbolic')
        self._repeat_button.props.tooltip_text = {
            RepeatMode.NONE: _('Repeat All'),
            RepeatMode.ALL: _('Repeat Song'),
            RepeatMode.SONG: _('Turn Off Repeat')}[mode.loop]
        self._sync_prev_next()

    def _sync_playing(self, player, state):
        self._sync_prev_next()
        self.props.revealed = (
            player.props.state != Playback.STOPPED
            or player.props.radio_mode or player.props.audiobook is not None
            or player.props.has_next or player.props.has_previous)

        if (self._player.props.radio_mode
                and self._player.props.state != Playback.STOPPED):
            icon_name = 'media-playback-stop-symbolic'
            tooltip = _('Stop')
        elif self._player.props.state == Playback.PLAYING:
            icon_name = "music-pause-symbolic"
            tooltip = _("Pause")
        else:
            icon_name = "music-play-symbolic"
            tooltip = _("Play")

        if self._play_pause_image.props.icon_name != icon_name:
            self._play_pause_image.props.icon_name = icon_name

        self._play_button.set_tooltip_text(tooltip)

    def _sync_prev_next(self):
        self._next_button.props.sensitive = self._player.props.has_next
        self._prev_button.props.sensitive = self._player.props.has_previous
        book = self._player.props.audiobook is not None
        self._prev_button.props.icon_name = (
            'music-back15-symbolic' if book else 'music-previous-symbolic')
        self._next_button.props.icon_name = (
            'music-forward15-symbolic' if book else 'music-next-symbolic')
        self._next_button.props.tooltip_text = (
            _('Forward 15 Seconds') if book else _('Next'))
        self._prev_button.props.tooltip_text = (
            _('Back 15 Seconds') if book else _('Previous'))

    def _update_view(self, player):
        """Update all visual elements on song change

        :param Player player: The main player object
        """
        coresong = player.props.current_song
        radio = player.props.radio_mode
        book = player.props.audiobook
        if not radio and self._radio_cover is not None:
            self._radio_cover.set_station(None)
        if book is None and self._book_cover is not None:
            self._book_cover.set_book(None)
        self.scale_and_timer.props.visible = not radio
        self._metadata.props.orientation = (
            Gtk.Orientation.VERTICAL if radio else Gtk.Orientation.HORIZONTAL)
        self._metadata.props.spacing = 1 if radio else 7
        self._repeat_button.props.visible = not radio and book is None
        self._shuffle_button.props.visible = not radio and book is None
        self._play_button.props.sensitive = (
            radio or book is not None or coresong is not None)
        self._sync_prev_next()
        self._sync_playing(player, None)
        if book is not None:
            self._title_label.props.label = book.title
            self._tooltip.props.title = book.title
            self._cover_paintable.props.coreobject = None
            if self._book_cover is None:
                from gnomemusic.audiobookart import BookCover
                self._book_cover = BookCover(
                    self._cover_image, ArtSize.PLAYER.width)
            self._book_cover.set_book(book)
            self._update_book_status()
            return
        if radio:
            title = player.props.radio_station.name
            self._title_label.props.label = title
            self._tooltip.props.title = title
            self._cover_paintable.props.coreobject = None
            self._update_radio_status()
            return
        if coresong is None:
            return
        self._cover_image.props.paintable = self._cover_paintable
        self._duration_label.props.label = utils.seconds_to_string(
            coresong.props.duration)
        self._progress_time_label.props.label = "0:00"

        self._play_button.set_sensitive(True)
        self._sync_prev_next()

        artist = coresong.props.artist
        title = coresong.props.title

        self._title_label.props.label = title
        self._artist_label.props.label = artist

        self._tooltip.props.title = title
        self._tooltip.props.subtitle = artist

        self._cover_image.props.paintable.props.coreobject = coresong

    def _update_book_status(self, *args):
        book = self._player.props.audiobook
        if book is not None:
            from gnomemusic.audiobooks import format_time
            subtitle = self._player.props.audiobook_status or _('Audiobook')
            self._artist_label.props.label = subtitle
            self._tooltip.props.subtitle = subtitle
            duration = max(book.duration, self._player.props.duration, 0)
            self._duration_label.props.label = format_time(duration)

    def _update_radio_status(self, *args):
        if self._player.props.radio_mode:
            metadata = self._player.props.radio_metadata
            station = self._player.props.radio_station.name
            title = metadata.title if metadata else station
            subtitle = ' · '.join(filter(None, (
                metadata.artist if metadata else '',
                station if metadata else '', self._player.props.radio_status)))
            self._title_label.props.label = title
            self._artist_label.props.label = subtitle
            self._tooltip.props.title = title
            self._tooltip.props.subtitle = subtitle
            if self._radio_cover is None:
                from gnomemusic.radiocover import RadioCover
                self._radio_cover = RadioCover(
                    self._cover_image, self._player, ArtSize.PLAYER)
            self._radio_cover.set_station(self._player.props.radio_station)

    @Gtk.Template.Callback()
    def _on_tooltip_query(self, widget, x, y, kb, tooltip, data=None):
        tooltip.set_custom(self._tooltip)

        return True
