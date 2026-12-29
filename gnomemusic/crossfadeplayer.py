# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""Two playback decks with shared transport and optional overlapping fades."""
import math

from gi.repository import GLib, GObject

from gnomemusic.gstplayer import GstPlayer, Playback

# Matches the transition-due events in native/audio.c.
_PRELOAD, _CROSSFADE, _FINISHED = range(3)


class CrossfadePlayer(GObject.GObject):
    __gsignals__ = {
        'transition-due': (GObject.SignalFlags.RUN_FIRST, None, (int, float)),
        'about-to-finish': (GObject.SignalFlags.RUN_FIRST, None, ()),
        'clock-tick': (GObject.SignalFlags.RUN_FIRST, None, (int,)),
        'eos': (GObject.SignalFlags.RUN_FIRST, None, ()),
        'error': (GObject.SignalFlags.RUN_FIRST, None, ()),
        'seek-finished': (GObject.SignalFlags.RUN_FIRST, None, ()),
        'stream-start': (GObject.SignalFlags.RUN_FIRST, None, ()),
        'transition-cancelled': (GObject.SignalFlags.RUN_FIRST, None, ()),
        'radio-metadata': (GObject.SignalFlags.RUN_FIRST, None, (object,))
    }

    def __init__(self, application):
        super().__init__()
        self._settings = application.props.settings
        self._decks = [GstPlayer(application), GstPlayer(application)]
        self._active = self._decks[0]
        self._audio = self._active._audio
        self._pending = None
        self._outgoing = None
        self._requesting = False
        self._requested = False
        self._fade_progress = 1.0
        self._fade_length = 0.0
        self._last_tick = GLib.get_monotonic_time()
        self._timer = 0
        self._paused = False
        self._pending_mode = None
        self._active_ended = False
        self._radio = False
        self._sequential = False
        self.connect('transition-due', self._transition_due)
        self._fade_handler = self._settings.connect(
            'changed::crossfade-seconds', self._reschedule)
        for deck in self._decks:
            for signal in ('about-to-finish', 'clock-tick', 'eos', 'error',
                           'seek-finished', 'stream-start', 'radio-metadata'):
                deck.connect(signal, self._dispatch, signal)
            deck.connect('notify::state', self._notify_state)
            deck.connect('notify::duration', self._notify_duration)

    def _promote_pending(self):
        old = self._active
        mode = self._pending_mode
        self._active = self._pending
        self._pending = None
        self._pending_mode = None
        self._outgoing = (
            old if mode == 'fade' and not self._active_ended else None)
        self._active_ended = False
        self._fade_progress = 0.0 if mode == 'fade' else 1.0
        self._last_tick = GLib.get_monotonic_time()
        self._requested = False
        if self._outgoing is None:
            old.props.state = Playback.STOPPED
            if mode == 'gapless':
                self._active.set_fade_volume(1.0)
        else:
            # Loading the next file may have used part of the overlap.
            position = old.props.position
            if position >= 0 and old.props.duration > 0:
                remaining = old.props.duration - position
                self._fade_length = max(.04, min(self._fade_length, remaining))
        self._active.props.state = (
            Playback.PAUSED if self._paused else Playback.PLAYING)
        self._reschedule()
        self.notify('duration')
        self.notify('state')
        self.emit('stream-start')

    def _request_next(self, mode):
        if (self._radio or self._sequential or self._pending is not None
                or self._outgoing is not None or self._requested):
            return
        self._unschedule()
        self._requested = True
        self._requesting = mode
        try:
            self.emit('about-to-finish')
        finally:
            self._requesting = False

    def _dispatch(self, deck, *args):
        signal = args[-1]
        values = args[:-1]
        if deck is self._pending:
            if signal == 'stream-start' and self._pending_mode == 'fade':
                self._promote_pending()
            elif signal in ('error', 'eos'):
                ended = self._active_ended
                self.cancel_transition(reschedule=False)
                self._requested = True
                self.emit('transition-cancelled')
                if ended:
                    self.emit('eos')
            return
        if deck is not self._active:
            if signal in ('eos', 'error'):
                deck.props.state = Playback.STOPPED
                if deck is self._outgoing:
                    self._outgoing = None
                    # Finish the sine envelope from the current gain, even
                    # if the outgoing stream ended earlier than advertised.
                    self._reschedule()
            return
        if signal == 'eos':
            self._active_ended = True
            if self._pending is not None:
                if self._pending_mode == 'gapless':
                    self._promote_pending()
                return
        if signal == 'about-to-finish':
            if self._settings.get_double('crossfade-seconds') == 0:
                self._request_next('gapless')
        else:
            if signal == 'stream-start':
                self._requested = False
                self._active_ended = False
            if signal in ('seek-finished', 'stream-start'):
                self._reschedule()
            self.emit(signal, *values)

    def _notify_state(self, deck, pspec):
        if deck is not self._active:
            return
        self._reschedule()
        self.notify('state')

    def _notify_duration(self, deck, pspec):
        if deck is self._active:
            self._reschedule()
            self.notify('duration')

    def _unschedule(self):
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0

    def _reschedule(self, *args):
        self._unschedule()
        if (self._radio or self._sequential or self._paused or self._requested
                or self._pending is not None or self._active._seek
                or self._active.props.state != Playback.PLAYING):
            return
        if self._audio:
            outgoing = self._outgoing._player if self._outgoing else None
            seconds = (self._fade_length if outgoing else
                       self._settings.get_double('crossfade-seconds'))
            self._timer = self._audio.watch(
                self, self._active._player, outgoing,
                self._active.props.duration, seconds)
        else:
            self._last_tick = GLib.get_monotonic_time()
            interval = 40
            if self._fade_progress < 1:
                interval = max(8, min(40, round(self._fade_seconds() * 10)))
            self._timer = GLib.timeout_add(interval, self._update)

    def _fade_seconds(self):
        # Match the native recovery ramp when only the new track remains.
        return self._fade_length if self._outgoing is not None else .2

    def _transition_due(self, player, event, remaining):
        # The native source removes itself when dispatch returns.
        self._timer = 0
        if event == _FINISHED:
            old, self._outgoing = self._outgoing, None
            if old:
                old.props.state = Playback.STOPPED
            self._reschedule()
        elif remaining > 0:
            self._fade_length = max(.04, remaining)
            self._request_next('fade' if event == _CROSSFADE else 'gapless')

    def _update(self):
        now = GLib.get_monotonic_time()
        elapsed = (now - self._last_tick) / 1_000_000
        self._last_tick = now
        if self.props.state == Playback.STOPPED:
            self._timer = 0
            return GLib.SOURCE_REMOVE
        if self._paused or self.props.state != Playback.PLAYING:
            return GLib.SOURCE_CONTINUE
        if self._fade_progress < 1:
            self._fade_progress = min(
                1., self._fade_progress + elapsed / self._fade_seconds())
            angle = self._fade_progress * math.pi / 2
            if self._outgoing is not None:
                self._outgoing.set_fade_volume(
                    math.cos(angle) if self._fade_progress < 1 else 0.)
            self._active.set_fade_volume(math.sin(angle))
            if self._fade_progress >= 1:
                self._transition_due(self, _FINISHED, 0.)
                return GLib.SOURCE_REMOVE
            return GLib.SOURCE_CONTINUE
        seconds = self._settings.get_double('crossfade-seconds')
        duration = self._active.props.duration
        position = self._active.props.position
        if (duration > 0 and position >= 0 and not self._requested
                and self._pending is None and duration - position > 0):
            remaining = duration - position
            if seconds > 0 and remaining <= min(seconds, duration / 2):
                self._fade_length = max(.04, remaining)
                self._request_next('fade')
            elif seconds == 0 and remaining <= 2.0:
                self._request_next('gapless')
        return GLib.SOURCE_CONTINUE

    def queue_changed(self):
        # A request at the end of an empty queue didn't create a second
        # deck. Re-arm it too if the user queues a song at the last moment.
        if self._requested:
            self.cancel_transition()
            self.emit('transition-cancelled')

    def cancel_transition(self, *, reschedule=True):
        self._unschedule()
        pending, outgoing = self._pending, self._outgoing
        self._pending = self._outgoing = None
        for deck in (pending, outgoing):
            if deck is not None:
                deck.props.state = Playback.STOPPED
        self._active.set_fade_volume(1.0)
        self._fade_progress = 1.0
        self._requested = False
        self._pending_mode = None
        if reschedule:
            self._reschedule()

    def set_radio_mode(self, enabled):
        self.props.state = Playback.STOPPED
        self._radio = enabled
        self._active.set_radio_mode(enabled)
        self.notify('duration')

    def set_sequential_mode(self, enabled):
        """Single-file books have no crossfade/preload loop or second deck."""
        self.cancel_transition(reschedule=False)
        self._sequential = enabled
        self._active.set_audiobook_mode(enabled)

    def seek_when_ready(self, seconds):
        self._active.seek_when_ready(seconds)

    @property
    def playback_rate(self):
        return self._active.playback_rate

    def set_playback_rate(self, rate):
        return self._sequential and self._active.set_playback_rate(rate)

    @GObject.Property(type=int)
    def state(self):
        return self._active.props.state

    @state.setter  # type: ignore
    def state(self, value):
        if value in (Playback.STOPPED, Playback.LOADING):
            self.cancel_transition(reschedule=False)
        elif value != Playback.PLAYING:
            self._unschedule()
        self._paused = value == Playback.PAUSED
        self._active.props.state = value
        for deck in (self._outgoing, self._pending):
            if deck is not None:
                if (deck is self._pending
                        and self._pending_mode == 'gapless'):
                    deck.props.state = Playback.PAUSED
                else:
                    deck.props.state = value

    @GObject.Property(
        type=float, default=-1., flags=GObject.ParamFlags.READABLE)
    def duration(self):
        return self._active.props.duration

    @GObject.Property(type=float, flags=GObject.ParamFlags.READABLE)
    def position(self):
        return self._active.props.position

    @GObject.Property(type=str)
    def url(self):
        return self._active.props.url or ''

    @url.setter  # type: ignore
    def url(self, value):
        if self._requesting:
            self._pending = next(
                d for d in self._decks if d is not self._active)
            self._pending.props.state = Playback.STOPPED
            self._pending.set_fade_volume(0.0)
            self._pending.props.url = value
            self._pending_mode = self._requesting
            self._pending.props.state = (
                Playback.PLAYING if self._requesting == 'fade'
                else Playback.PAUSED)
        else:
            self._active.props.url = value
            self._requested = False

    def seek(self, seconds):
        self.cancel_transition(reschedule=False)
        self.emit('transition-cancelled')
        if not self._active.seek(seconds):
            self._reschedule()

    def close(self):
        self._unschedule()
        if self._fade_handler:
            self._settings.disconnect(self._fade_handler)
            self._fade_handler = None
