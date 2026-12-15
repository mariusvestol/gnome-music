# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""Lazy audiobook persistence using Music's existing playback deck."""

from gettext import gettext as _
from pathlib import Path
import math
import time

from gi.repository import GLib

from gnomemusic.audiobooks import BookLibrary
from gnomemusic.gstplayer import Playback


class AudiobookPlayer:
    def __init__(self, player, catalog=None, folder=None):
        self.player = player
        self.folder = Path(folder) if folder else Path.home() / 'Audiobooks'
        path = catalog or (Path(GLib.get_user_data_dir())
                           / 'gnome-music-mod' / 'audiobooks.json')
        self.library = BookLibrary(path)
        self._last_save = 0.
        self._resume_pending = False

    @property
    def speed(self):
        return self.player._settings.get_double('audiobook-speed')

    def set_speed(self, speed):
        if not math.isfinite(speed) or not .5 <= speed <= 2.:
            return False
        player = self.player
        error = _(
            'Unable to change playback speed. Try again after loading.')
        if (player.props.audiobook is not None
                and not player._gst_player.set_playback_rate(speed)):
            player.props.audiobook_status = error
            return False
        if player.props.audiobook_status == error:
            player.props.audiobook_status = ''
        player._settings.set_double('audiobook-speed', speed)
        player.notify('playback-rate')
        return True

    def select(self, book):
        """Prepare a different book for the toolbar without autoplay."""
        if self.player.props.audiobook is not book:
            self.play(book, paused=True)

    def play(self, book, position=None, *, paused=False):
        player = self.player
        if (player.props.audiobook is book
                and player.props.state in (Playback.PLAYING, Playback.PAUSED)):
            if position is not None:
                player.set_position(position)
            player._gst_player.props.state = Playback.PLAYING
            return
        if not player.props.radio_mode and player.props.audiobook is None:
            player._saved_song = player.props.queue_song
            player._saved_position = max(0., player.get_position())
        if player.props.radio_mode:
            player._leave_radio(preserve_position=True)
        player.stop()
        player.props.audiobook = book
        player.props.audiobook_status = ''
        player._gst_player.set_sequential_mode(True)
        if not self.set_speed(self.speed):
            player._settings.set_double('audiobook-speed', 1.)
            player.props.audiobook_status = _(
                'Playback speed is unavailable. Playing at normal speed.')
            player.notify('playback-rate')
        player.emit('song-changed')
        player._queue_changed()
        if not Path(book.audio).is_file():
            player.props.audiobook_status = _(
                'MP3 file not found. Restore the file or add the book again.')
            return
        target = (position if position is not None else
                  0. if book.finished else book.position)
        if book.duration > 0:
            target = min(target, max(0., book.duration - .1))
        book.finished = False
        self._resume_pending = target > 0 or player.props.playback_rate != 1.
        player._gst_player.props.state = Playback.LOADING
        player._gst_player.props.url = book.uri
        player._gst_player.seek_when_ready(target)
        player._gst_player.props.state = (
            Playback.PAUSED if paused else Playback.PLAYING)

    def save_progress(self, force=False):
        player = self.player
        book = player.props.audiobook
        if (book is None or book.finished or self._resume_pending
                or player.props.state not in (Playback.PLAYING,
                                              Playback.PAUSED)):
            return
        position = player._gst_player.props.position
        duration = player.props.duration
        if position < 0 or duration <= 0:
            return
        book.position = position
        book.duration = duration
        now = time.monotonic()
        if force or now - self._last_save >= 15:
            self._last_save = now
            self._save()

    def _save(self):
        try:
            self.library.save()
        except (OSError, ValueError) as error:
            self.player._log.warning(f'Unable to save audiobook: {error}')
            self.player.props.audiobook_status = _(
                'Unable to save listening position. Check available storage.')

    def seek_finished(self):
        self._resume_pending = False
        self.save_progress(force=True)

    def finish(self):
        book = self.player.props.audiobook
        book.finished = True
        book.position = 0.
        book.duration = max(book.duration, self.player.props.duration)
        self._save()
        self.player.stop()

    def leave(self):
        self.player.stop()
        self.player.props.audiobook = None
        self.player.props.audiobook_status = ''
        self.player._gst_player.set_sequential_mode(False)
        self.player.notify('playback-rate')
        self._resume_pending = False
