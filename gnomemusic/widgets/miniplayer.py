# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""Compact presentation of the existing Music transport."""

from bisect import bisect_right
from gettext import gettext as _
from pathlib import Path

from gi.repository import Adw, Gdk, GObject, Gtk, Pango

from gnomemusic.coverpaintable import CoverPaintable
from gnomemusic.gstplayer import Playback
from gnomemusic.utils import ArtSize, DefaultIconType, View
from gnomemusic.widgets.audiobookspeed import AudiobookSpeed
from gnomemusic.widgets.startoggle import StarToggle


def _button(icon, tooltip):
    return Gtk.Button(icon_name=icon, tooltip_text=tooltip,
                      valign=Gtk.Align.CENTER, css_classes=['flat'])


def _label(style):
    return Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END,
                     max_width_chars=1, hexpand=True, css_classes=[style])


class MiniPlayer(Adw.Window):
    """Reuse one compact window, attached to Music only while visible."""

    def __init__(self, window):
        super().__init__(title=_('Music'), default_width=396, resizable=False)
        self.add_css_class('mini-player')
        self._bar = window._player_toolbar
        self._player = self._bar.props.player
        self._reader = window.views[View.AUDIOBOOK]
        self._book = self._job = self._transcript = None
        self._chapter_starts = ()
        self._song = self._binding = None
        self._radio_art = self._book_art = None

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,
                       css_classes=['mini-body'])
        row = Gtk.Box(spacing=15, valign=Gtk.Align.CENTER)
        row.append(self._artwork())
        info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,
                       valign=Gtk.Align.CENTER, hexpand=True)
        info.append(self._heading())
        self._timeline = Gtk.Box(height_request=20)
        info.append(self._timeline)
        info.append(self._transport())
        row.append(info)
        body.append(row)
        self._passage = Gtk.Label(
            wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, lines=3,
            ellipsize=Pango.EllipsizeMode.END, max_width_chars=1,
            justify=Gtk.Justification.CENTER, visible=False,
            css_classes=['mini-passage'])
        body.append(self._passage)
        self.set_content(body)

        self.connect('close-request', self._close)
        keys = Gtk.EventControllerKey()
        keys.connect('key-pressed', self._key)
        self.add_controller(keys)
        self._player.connect('song-changed', self._sync_source)
        self._player.connect('queue-changed', self._sync_source)
        self._player.connect('notify::state', self._sync_transport)
        self._player.connect('notify::audiobook-status', self._sync_text)
        self._player.connect('seek-finished', self._sync_text)
        self._progress_handler = None

    def _artwork(self):
        size = ArtSize.MINI
        self._image = Gtk.Image(pixel_size=size.width)
        self._album = CoverPaintable.new_for_image(
            self._image, size, DefaultIconType.ALBUM)
        # Render the same thumbnail behind the cover for a soft colored halo.
        halo = Gtk.Image(pixel_size=size.width, css_classes=['mini-halo'])
        self._image.bind_property('paintable', halo, 'paintable',
                                  GObject.BindingFlags.SYNC_CREATE)
        art = Gtk.Overlay(child=halo, valign=Gtk.Align.CENTER)
        art.add_overlay(self._image)
        return Gtk.WindowHandle(child=art)

    def _heading(self):
        heading = Gtk.Box(spacing=4, margin_top=2)
        labels = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        self._title = _label('mini-title')
        self._subtitle = _label('mini-subtitle')
        labels.append(self._title)
        labels.append(self._subtitle)
        heading.append(Gtk.WindowHandle(child=labels, hexpand=True))
        self._text_button = Gtk.ToggleButton(
            icon_name='media-view-subtitles-symbolic',
            tooltip_text=_('Show Current Passage'), visible=False,
            valign=Gtk.Align.CENTER, css_classes=['flat'])
        self._text_button.connect('toggled', self._sync_text)
        heading.append(self._text_button)
        expand = _button('music-expand-symbolic', _('Back to Music (Esc)'))
        expand.props.action_name = 'app.mini-player'
        expand.add_css_class('mini-expand')
        heading.append(expand)
        self._bar._title_label.bind_property(
            'label', self._title, 'label', GObject.BindingFlags.SYNC_CREATE)
        self._bar._title_label.bind_property(
            'label', self._title, 'tooltip-text',
            GObject.BindingFlags.SYNC_CREATE)
        self._bar._artist_label.connect('notify::label', self._sync_text)
        self._player.connect('notify::radio-metadata', self._sync_text)
        return heading

    def _transport(self):
        row = Gtk.CenterBox(margin_top=2)
        leading = Gtk.Box()
        self._star = StarToggle()
        self._star.props.valign = Gtk.Align.CENTER
        self._speed = AudiobookSpeed(self._player)
        leading.append(self._star)
        leading.append(self._speed)
        self._live = Gtk.Label(label=_('LIVE'), css_classes=['mini-live'],
                               valign=Gtk.Align.CENTER)
        leading.append(self._live)
        row.set_start_widget(leading)
        middle = Gtk.Box(spacing=2)
        self._prev = _button('music-previous-symbolic', _('Previous'))
        self._play = _button('music-play-symbolic', _('Play'))
        self._play.add_css_class('mini-play')
        self._next = _button('music-next-symbolic', _('Next'))
        for button in (self._prev, self._next):
            button.add_css_class('mini-skip')
        for button, original in (
                (self._prev, self._bar._prev_button),
                (self._play, self._bar._play_button),
                (self._next, self._bar._next_button)):
            for prop in ('sensitive', 'tooltip-text'):
                original.bind_property(prop, button, prop,
                                       GObject.BindingFlags.SYNC_CREATE)
            button.connect('clicked', lambda _, b=original: b.emit('clicked'))
            middle.append(button)
        row.set_center_widget(middle)
        row.set_end_widget(self._volume())
        return row

    def _volume(self):
        volume = self._bar._volume_control.mini_controls()
        volume.add_css_class('mini-volume')
        mute = volume.get_first_child()
        scale = volume.get_last_child()
        scale.set_size_request(60, -1)
        volume.remove(scale)
        self._slider = Gtk.Revealer(
            child=scale, transition_type=Gtk.RevealerTransitionType.SLIDE_LEFT,
            transition_duration=145)
        volume.prepend(self._slider)
        motion = Gtk.EventControllerMotion()
        focus = Gtk.EventControllerFocus()

        def reveal(*args):
            self._slider.props.reveal_child = (
                motion.contains_pointer()
                or (focus.contains_focus() and self.get_focus_visible()))

        motion.connect('notify::contains-pointer', reveal)
        focus.connect('notify::contains-focus', reveal)
        self.connect('notify::focus-visible', reveal)
        volume.add_controller(motion)
        volume.add_controller(focus)
        mute.set_focus_on_click(False)
        return volume

    def open(self, application):
        self.set_application(application)
        self._bar.move_progress_scale(self._timeline)
        self.present()
        self._sync_source()

    def dismiss(self):
        self._speed.popdown()
        self._slider.props.reveal_child = False
        self.set_visible(False)
        self._bar.move_progress_scale()
        self._clear_book()
        self._set_song(None)
        if self._radio_art:
            self._radio_art.set_station(None)
        self.set_application(None)

    def _close(self, *args):
        # Alt+F4 and the window menu have the same meaning as in Music.
        self.get_application().activate_action('quit', None)
        return True

    def _key(self, controller, key, code, state):
        modifiers = state & Gtk.accelerator_get_default_mod_mask()
        if key == Gdk.KEY_Escape and not modifiers:
            self.get_application().activate_action('mini-player', None)
            return True
        if modifiers == Gdk.ModifierType.CONTROL_MASK:
            if self._song is not None and key in (Gdk.KEY_s, Gdk.KEY_r):
                if key == Gdk.KEY_s:
                    self._player.toggle_shuffle()
                else:
                    self._player.cycle_repeat()
                return True
            button = {Gdk.KEY_space: self._play, Gdk.KEY_n: self._next,
                      Gdk.KEY_b: self._prev}.get(key)
            if button and button.is_sensitive() and button.get_visible():
                button.emit('clicked')
                return True
        return False

    def _set_song(self, song):
        if self._song is not song:
            if self._binding:
                self._binding.unbind()
                self._binding = None
            self._song = song
            if song and song.props.is_tracker:
                self._binding = song.bind_property(
                    'favorite', self._star, 'active',
                    GObject.BindingFlags.BIDIRECTIONAL
                    | GObject.BindingFlags.SYNC_CREATE)
            self._album.props.coreobject = song
        self._star.props.visible = self._binding is not None

    def _sync_source(self, *args):
        if not self.get_visible():
            return
        player = self._player.props
        book, station = player.audiobook, player.radio_station
        if self._book is not book:
            self._clear_book()
        if not station and self._radio_art:
            self._radio_art.set_station(None)
        self._set_song(player.current_song)
        if book is not None:
            self._show_book(book)
        elif station is not None:
            if not self._radio_art:
                from gnomemusic.radiocover import RadioCover
                self._radio_art = RadioCover(
                    self._image, self._player, ArtSize.MINI)
            self._radio_art.set_station(station)
        else:
            self._image.props.paintable = self._album
        self._prev.props.visible = self._next.props.visible = not station
        self._timeline.props.visible = not station
        self._prev.props.icon_name = (
            'music-back15-symbolic' if book else 'music-previous-symbolic')
        self._next.props.icon_name = (
            'music-forward15-symbolic' if book else 'music-next-symbolic')
        self._sync_transport()

    def _sync_transport(self, *args):
        if not self.get_visible():
            return
        player = self._player.props
        live = player.radio_mode and player.state != Playback.STOPPED
        icon = ('stop' if live else
                'pause' if player.state == Playback.PLAYING else 'play')
        self._play.props.icon_name = f'music-{icon}-symbolic'
        self._live.props.visible = live and player.state == Playback.PLAYING
        self._sync_text()

    def _show_book(self, book):
        if not self._book_art:
            from gnomemusic.audiobookart import BookCover
            frame = CoverPaintable.new_for_image(
                self._image, ArtSize.MINI, DefaultIconType.BOOK)
            self._book_art = BookCover(
                self._image, ArtSize.MINI.width, frame=frame)
        self._book_art.set_book(book)
        if self._book is book:
            return
        self._book = book
        if self._reader.book is book and self._reader.transcript:
            self._loaded(self._reader.transcript, None)
        elif book.transcript:
            from gnomemusic.views.audiobooksview import read_book_text
            self._job = read_book_text(book, Path(book.transcript), self._loaded)

    def _clear_book(self):
        if self._job:
            self._job.cancel()
        if self._progress_handler:
            self._bar._progress_scale.disconnect(self._progress_handler)
            self._progress_handler = None
        self._book = self._job = self._transcript = None
        self._chapter_starts = ()
        self._text_button.props.visible = self._passage.props.visible = False
        self._passage.props.label = ''
        if self._book_art:
            self._book_art.set_book(None)

    def _loaded(self, transcript, error):
        self._job = None
        if transcript is not None:
            self._transcript = transcript
            self._progress_handler = self._bar._progress_scale.connect(
                'value-changed', self._sync_text)
            self._chapter_starts = tuple(c.start for c in transcript.chapters)
            self._text_button.props.visible = bool(transcript.segments)
            self._sync_text()

    def _sync_text(self, *args):
        if not self.get_visible():
            return
        player = self._player.props
        subtitle = self._bar._artist_label.props.label
        if player.radio_mode and self._live.get_visible():
            metadata = player.radio_metadata
            subtitle = ' · '.join(filter(None, (
                metadata.artist if metadata else '',
                player.radio_station.name if metadata else '')))
        transcript = self._transcript
        if transcript and player.audiobook is self._book:
            seconds = self._bar._progress_scale.get_value() / 60
            if player.state == Playback.PAUSED and not seconds:
                seconds = max(0, self._player.get_position())
            index = bisect_right(self._chapter_starts, seconds) - 1
            if index >= 0 and not player.audiobook_status:
                subtitle = transcript.chapters[index].title
            show = self._text_button.props.active and bool(transcript.segments)
            self._passage.props.visible = show
            if show:
                line = transcript.segment_at(seconds)
                text = transcript.segments[line].text if line >= 0 else ''
                if text != self._passage.props.label:
                    self._passage.props.label = text
        if subtitle != self._subtitle.props.label:
            self._subtitle.props.label = subtitle
            self._subtitle.props.tooltip_text = subtitle
        self._subtitle.props.visible = bool(subtitle)
