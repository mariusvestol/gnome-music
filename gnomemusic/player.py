# Copyright © 2018 The GNOME Music developers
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

from __future__ import annotations
from enum import Enum, IntEnum
from gettext import gettext as _
import time

import gi
gi.require_version('GstPbutils', '1.0')
from gi.repository import Gio, GLib, GObject, GstPbutils

from gnomemusic.coresong import CoreSong
from gnomemusic.gstplayer import Playback
from gnomemusic.crossfadeplayer import CrossfadePlayer
from gnomemusic.freshness import fresh_shuffle
from gnomemusic.recency import song_penalties
from gnomemusic.queueorder import Action, plan, step


class RepeatMode(Enum):
    """Persist shuffle and repeat together, retaining the four old values."""
    NONE = 0
    SONG = 1
    ALL = 2
    SHUFFLE = 3
    SHUFFLE_SONG = 4
    SHUFFLE_ALL = 5

    @property
    def shuffled(self):
        return self.value >= RepeatMode.SHUFFLE.value

    @property
    def loop(self):
        return RepeatMode(self.value % 3)

    def with_shuffle(self, enabled):
        return RepeatMode(self.loop.value + (3 if enabled else 0))

    def with_loop(self, mode):
        return mode.with_shuffle(self.shuffled)


class PlayerPlaylist(GObject.GObject):
    """PlayerPlaylist object

    Contains the logic to validate a song, handle RepeatMode and the
    list of songs being played.
    """

    class Type(IntEnum):
        """Type of playlist."""
        SONGS = 0
        ALBUM = 1
        ARTIST = 2
        PLAYLIST = 3
        SEARCH_RESULT = 4
        SNAPSHOT = 5

    repeat_mode = GObject.Property(type=object)

    def __init__(self, application):
        super().__init__()

        GstPbutils.pb_utils_init()

        self._app = application
        self._log = application.props.log
        self._position = 0

        self._validation_songs = {}
        self._discoverer = GstPbutils.Discoverer()
        self._discoverer.connect("discovered", self._on_discovered)
        self._discoverer.start()

        self._coremodel = self._app.props.coremodel
        self._model = self._coremodel.props.playlist_sort
        self._model_recent = self._coremodel.props.recent_playlist

    def _adjacent(self, direction):
        return step(len(self._model), self._position, direction,
                    self.props.repeat_mode.value)

    def has_next(self):
        return self._adjacent(1) >= 0

    def has_previous(self):
        return self._adjacent(-1) >= 0

    def get_next(self):
        index = self._playable_index(1)
        return self._model[index] if index >= 0 else None

    def next(self):
        return self._advance(1)

    def previous(self):
        return self._advance(-1)

    def _playable_index(self, direction):
        # A broken playlist under Repeat All can otherwise recurse forever.
        size = len(self._model)
        loop = self.props.repeat_mode
        index = self._position
        for _ in range(size):
            index = step(size, index, direction, loop.value)
            if index < 0:
                break
            if self._model[index].props.validation != CoreSong.Validation.FAILED:
                return index
            if loop == RepeatMode.SONG:
                break
        return -1

    def _advance(self, direction):
        index = self._playable_index(direction)
        if index < 0:
            return False
        self._model[self._position].props.state = CoreSong.State.PLAYED
        self._position = index
        self._update_model_recent()
        self._model[index].props.state = CoreSong.State.PLAYING
        self._validate_adjacent(direction)
        return True

    @GObject.Property(type=int, default=0, flags=GObject.ParamFlags.READABLE)
    def position(self):
        """Gets current song index.

        :returns: position of the current song in the playlist.
        :rtype: int
        """
        return self._position

    @GObject.Property(
        type=CoreSong, default=None, flags=GObject.ParamFlags.READABLE)
    def current_song(self):
        """Get current song.

        :returns: the song being played or None if there are no songs
        :rtype: CoreSong
        """
        n_items = self._model.get_n_items()
        if (n_items != 0
                and n_items > self._position):
            current_song = self._model[self._position]
            if current_song.props.state == CoreSong.State.PLAYING:
                return current_song

        for idx, coresong in enumerate(self._model):
            if coresong.props.state == CoreSong.State.PLAYING:
                self._position = idx
                self._update_model_recent()
                return coresong

        return None

    def set_song(self, song):
        """Sets current song.

        If no song is provided, a song is automatically selected.

        :param CoreSong song: song to set
        :returns: The selected song
        :rtype: CoreSong
        """
        if self._model.get_n_items() == 0:
            return None

        if song is None:
            position = 0
            song = self._model.get_item(position)
            song.props.state = CoreSong.State.PLAYING
            self._position = position
            self._validate_song(song)
            self._validate_adjacent(1)
            self._update_model_recent()
            return song

        # Prefer the exact queue occurrence when the same track appears twice.
        exact = any(coresong is song for coresong in self._model)
        for idx, coresong in enumerate(self._model):
            if coresong is song or (not exact and coresong == song):
                coresong.props.state = CoreSong.State.PLAYING
                self._position = idx
                self._validate_song(coresong)
                self._validate_adjacent(1)
                self._update_model_recent()
                return coresong

        return None

    def _update_model_recent(self):
        if self._model_recent is None:
            return
        recent_size = self._coremodel.props.recent_playlist_size
        offset = max(0, self._position - recent_size)
        self._model_recent.set_offset(offset)

    def _validate_song(self, coresong):
        # Song is being processed or has already been processed.
        # Nothing to do.
        if coresong.props.validation > CoreSong.Validation.PENDING:
            return

        url = coresong.props.url
        if not url:
            self._log.warning(
                "The item {} doesn't have a URL set.".format(coresong))
            return
        if not url.startswith("file://"):
            self._log.debug(
                "Skipping validation of {} as not a local file".format(url))
            return

        coresong.props.validation = CoreSong.Validation.IN_PROGRESS
        self._validation_songs[url] = coresong
        self._discoverer.discover_uri_async(url)

    def _validate_adjacent(self, direction):
        if self.props.repeat_mode != RepeatMode.SONG:
            index = self._adjacent(direction)
            if index >= 0:
                self._validate_song(self._model[index])

    def _on_discovered(self, discoverer, info, error):
        url = info.get_uri()
        coresong = self._validation_songs[url]

        if error:
            self._log.warning("Info {}: error: {}".format(info, error))
            coresong.props.validation = CoreSong.Validation.FAILED
        else:
            coresong.props.validation = CoreSong.Validation.SUCCEEDED


class Player(GObject.GObject):
    """Main Player object

    Contains the logic of playing a song with Music.
    """

    __gsignals__ = {
        'seek-finished': (GObject.SignalFlags.RUN_FIRST, None, ()),
        'song-changed': (GObject.SignalFlags.RUN_FIRST, None, ()),
        'queue-changed': (GObject.SignalFlags.RUN_FIRST, None, ())
    }

    state = GObject.Property(type=int, default=Playback.STOPPED)
    duration = GObject.Property(type=float, default=-1.)
    volume = GObject.Property(type=float, minimum=0., maximum=1., default=1.)
    muted = GObject.Property(type=bool, default=False)
    radio_station = GObject.Property(type=object)
    radio_status = GObject.Property(type=str, default='')
    radio_metadata = GObject.Property(type=object)
    audiobook = GObject.Property(type=object)
    audiobook_status = GObject.Property(type=str, default='')

    def __init__(self, application):
        """Initialize the player

        :param Application application: Application object
        """
        super().__init__()

        self._app = application
        # In the case of gapless playback, both 'about-to-finish'
        # and 'eos' can occur during the same stream. 'about-to-finish'
        # already sets self._playlist to the next song, so doing it
        # again on eos would skip a song.
        # TODO: Improve playlist handling so this hack is no longer
        # needed.
        self._gapless_set = False
        self._pending_song = None
        self._editing_queue = False
        self._loading_source = False
        self._source_pending = False
        self._manual_queue = []
        self.queue_edit = None
        # Identity/rank only: this must not keep removed song objects alive.
        self._source_order = {}
        self._saved_song = None
        self._saved_position = 0.
        self._audiobooks = None
        self._log = application.props.log
        self._playlist = PlayerPlaylist(self._app)

        self._playlist_model = self._app.props.coremodel.props.playlist_sort
        self._queue_handler = self._playlist_model.connect(
            "items-changed", self._on_playlist_model_items_changed)

        self._settings = application.props.settings
        for key in ('volume', 'muted'):
            self._settings.bind(key, self, key, Gio.SettingsBindFlags.DEFAULT)
        self._repeat_handler = self._settings.connect(
            "changed::repeat", self._on_repeat_mode_changed)

        self._repeat = RepeatMode(self._settings.get_enum("repeat"))
        self._playlist.props.repeat_mode = self._repeat.loop

        self._new_clock = True

        self._gst_player = CrossfadePlayer(application)
        self._gst_player.connect(
            'transition-cancelled', self._on_transition_cancelled)
        self._gst_player.connect("about-to-finish", self._on_about_to_finish)
        self._gst_player.connect('clock-tick', self._on_clock_tick)
        self._gst_player.connect('eos', self._on_eos)
        self._gst_player.connect("error", self._on_error)
        self._gst_player.connect('seek-finished', self._on_seek_finished)
        self._gst_player.connect("stream-start", self._on_stream_start)
        self._gst_player.connect('radio-metadata', self._on_radio_metadata)
        self._gst_player.bind_property(
            'duration', self, 'duration', GObject.BindingFlags.SYNC_CREATE)
        self._gst_player.bind_property(
            'state', self, 'state', GObject.BindingFlags.SYNC_CREATE)
        self.connect('notify::state', self._on_radio_state)
        self._connect_source(application.props.coremodel)

    def attach_desktop(self, application):
        """Keep both decks, pending transitions and queue entries intact."""
        core = application.props.coremodel
        assert core.props.playlist is self._app.props.coremodel.props.playlist
        self._app = self._playlist._app = application
        self._playlist._coremodel = core
        self._playlist_model.disconnect(self._queue_handler)
        self._playlist_model = self._playlist._model = core.props.playlist_sort
        self._playlist._model_recent = core.props.recent_playlist
        self._playlist._update_model_recent()
        self._queue_handler = self._playlist_model.connect(
            "items-changed", self._on_playlist_model_items_changed)
        self._connect_source(core)
        for deck in self._gst_player._decks:
            deck._application = application

    def _connect_source(self, core):
        if isinstance(core, GObject.Object):
            core.connect('playlist-loading', self._on_source_loading)
            core.connect('playlist-loaded', self._on_source_loaded)

    @GObject.Property(type=bool, default=False,
                      flags=GObject.ParamFlags.READABLE)
    def radio_mode(self):
        return self.props.radio_station is not None

    @GObject.Property(type=float, default=1.,
                      flags=GObject.ParamFlags.READABLE)
    def playback_rate(self):
        return self._gst_player.playback_rate

    @GObject.Property(type=CoreSong, flags=GObject.ParamFlags.READABLE)
    def queue_song(self):
        """The local queue's anchor, retained while listening to radio."""
        return self._playlist.props.current_song

    def _on_radio_state(self, *args):
        if self.props.radio_mode:
            if self.props.state == Playback.STOPPED:
                self._on_radio_metadata(self._gst_player, None)
            self.props.radio_status = {
                Playback.PLAYING: _('Live'),
                Playback.LOADING: _('Connecting…'),
                Playback.PAUSED: _('Connecting…'),
                Playback.STOPPED: _('Stopped'),
            }[self.props.state]

    def _on_radio_metadata(self, transport, metadata):
        if (self.props.radio_mode
                and (metadata is None or self.props.state != Playback.STOPPED)
                and self.props.radio_metadata != metadata):
            self.props.radio_metadata = metadata

    def play_radio(self, station):
        if (self.props.radio_station == station
                and self.props.state != Playback.STOPPED):
            return
        if not self.props.radio_mode and self.props.audiobook is None:
            self._saved_song = self.props.queue_song
            self._saved_position = max(0., self.get_position())
        if self.props.audiobook is not None:
            self.audiobooks.leave()
        self.stop()
        self.props.radio_station = station
        self._gst_player.set_radio_mode(True)
        self.notify('radio-mode')
        self.emit('song-changed')
        self._queue_changed()
        self._gst_player.props.url = station.url
        self._gst_player.props.state = Playback.PLAYING

    def _leave_radio(self, preserve_position=False):
        self.stop()
        self._gst_player.set_radio_mode(False)
        self.props.radio_station = None
        self.props.radio_status = ''
        self.notify('radio-mode')
        if not preserve_position:
            self._saved_song = None
            self._saved_position = 0.

    @property
    def audiobooks(self):
        """Read the small local catalog only when audiobook support is used."""
        if self._audiobooks is None:
            from gnomemusic.audiobookplayer import AudiobookPlayer
            self._audiobooks = AudiobookPlayer(self)
        return self._audiobooks

    def play_audiobook(self, book, position=None):
        self.audiobooks.play(book, position)

    def resume_music(self):
        if ((not self.props.radio_mode and self.props.audiobook is None)
                or self.props.queue_song is None):
            return
        song = self.props.queue_song
        position = (self._saved_position if song is self._saved_song else 0.)
        if self.props.radio_mode:
            self._leave_radio()
        else:
            self.audiobooks.leave()
        self._load(song)
        self._gst_player.seek_when_ready(position)
        self._gst_player.props.state = Playback.PLAYING

    def close(self):
        if self._repeat_handler:
            self._settings.disconnect(self._repeat_handler)
            self._repeat_handler = None
        self.stop()
        self._gst_player.close()
        self._playlist._discoverer.stop()

    def set_volume(self, volume):
        """Set audible volume, remembering the last level when muted."""
        volume = max(0., min(1., volume))
        if volume > 0:
            self.props.volume = volume
        self.props.muted = volume == 0

    def toggle_mute(self):
        if self.props.volume == 0:
            self.props.volume = 1.
            self.props.muted = False
        else:
            self.props.muted = not self.props.muted

    @GObject.Property(
        type=bool, default=False, flags=GObject.ParamFlags.READABLE)
    def has_next(self):
        """Test if the playlist has a next song.

        :returns: True if the current song is not the last one.
        :rtype: bool
        """
        if self.props.audiobook is not None:
            return self.props.state in (Playback.PLAYING, Playback.PAUSED)
        return not self.props.radio_mode and self._playlist.has_next()

    @GObject.Property(
        type=bool, default=False, flags=GObject.ParamFlags.READABLE)
    def has_previous(self):
        """Test if the playlist has a previous song.

        :returns: True if the current song is not the first one.
        :rtype: bool
        """
        if self.props.audiobook is not None:
            return self.props.state in (Playback.PLAYING, Playback.PAUSED)
        return not self.props.radio_mode and self._playlist.has_previous()

    @GObject.Property(
        type=bool, default=False, flags=GObject.ParamFlags.READABLE)
    def playing(self):
        """Test if a song is currently played.

        :returns: True if a song is currently played.
        :rtype: bool
        """
        return self.props.state == Playback.PLAYING

    def _on_playlist_model_items_changed(self, model, pos, removed, added):
        if self._editing_queue or self._loading_source:
            return
        if (not self.props.radio_mode and self.props.audiobook is None
                and removed > 0
                and model.get_n_items() == 0):
            self.stop()
        self._queue_changed()

    def _queue_changed(self, edit=None):
        if edit is None and not self._loading_source and not self._source_pending:
            self._manual_queue = self.manual_queue_songs()
        self.notify('has-next')
        self.notify('has-previous')
        # Incremental view updates are valid only during this notification.
        self.queue_edit = edit
        try:
            self.emit('queue-changed')
        finally:
            self.queue_edit = None

    def queue_songs(self):
        return list(self._playlist_model)

    def manual_queue_songs(self):
        """Pending user choices, identified by occurrence rather than track."""
        if not self._manual_queue:
            return []
        if self._loading_source or self._source_pending:
            return list(self._manual_queue)
        first = self.props.position + 1 if self.props.queue_song else 0
        # Edits detach from the source. Pending choices stay contiguous until
        # playback moves across the boundary or jumps back into history.
        if self._playlist_model.get_item(first) is self._manual_queue[0]:
            return list(self._manual_queue)
        # During ordinary forward playback the new current song is one
        # of the pending choices. Do not scan the automatic tail to drop it.
        if first:
            current = self._playlist_model[first - 1]
            for i, song in enumerate(self._manual_queue):
                if song is current:
                    return self._manual_queue[i + 1:]
        manual = {id(song) for song in self._manual_queue}
        return [song for song in self._playlist_model[first:] if id(song) in manual]

    def _on_source_loading(self, core):
        self._manual_queue = self.manual_queue_songs()
        self._loading_source = True
        self._source_pending = True
        self._source_order.clear()
        if not self.props.radio_mode and self.props.audiobook is None:
            self.stop()

    def _on_source_loaded(self, core, playlist_type):
        self._loading_source = False
        # Before play() selects a track, Up Next already shows manual choices
        # first. Keep the same order in the model for edits during that window.
        if self._manual_queue:
            manual = {id(song) for song in self._manual_queue}
            source = [song for song in self.queue_songs()
                      if id(song) not in manual]
            self._replace_queue(self._manual_queue + source)
        else:
            self._queue_changed()

    def _start_source(self, requested):
        if not self._manual_queue and not self.props.repeat_mode.shuffled:
            selected = self._playlist.set_song(requested)
            self._source_pending = selected is None
            return selected

        manual = {id(song) for song in self._manual_queue}
        source = [song for song in self.queue_songs()
                  if id(song) not in manual]
        if not source and not self._manual_queue:
            return None
        # An album or playlist can supply a different copy of the same song.
        # Match within the source before considering a queued duplicate.
        position = None
        if requested is not None and id(requested) not in manual:
            position = next((i for i, song in enumerate(source)
                             if song is requested), None)
            if position is None:
                position = next((i for i, song in enumerate(source)
                                 if song == requested), None)
            if position is None:
                return None
            requested = source[position]
        if self.props.repeat_mode.shuffled:
            # A library Play starts a fresh, complete pass. Queue activation,
            # pause/resume and Next never enter this path.
            self._source_order = {id(song): i for i, song in enumerate(source)}
            if position is not None:
                selected = source.pop(position)
                remaining = self._fresh_order(source)
                songs = [selected] + self._manual_queue + remaining
            elif requested is None and source:
                remaining = self._fresh_order(source)
                selected = remaining.pop(0)
                songs = [selected] + self._manual_queue + remaining
            else:
                songs = self._manual_queue + self._fresh_order(source)
                selected = requested or songs[0]
            self._replace_queue(songs)
            selected = self._playlist.set_song(selected)
            # Do not consume pending manual choices using the old queue's
            # position while the replacement and selection are in progress.
            self._source_pending = False
            self._queue_changed()
            return selected
        if requested is None:
            requested = source[0] if source else self._manual_queue[0]
            position = 0 if source else None
        selected = self._playlist.set_song(requested)
        if selected is None:
            return None
        self._source_pending = False
        if position is not None:
            first = position + 1
            self._replace_queue(
                source[:first] + self._manual_queue + source[first:])
        else:
            self._queue_changed()
        return selected

    def _fresh_order(self, songs):
        if len(songs) < 2:
            return list(songs)
        starts = dict(self._settings.get_value('recently-played').unpack())
        now = time.time()
        return fresh_shuffle(songs, song_penalties(songs, starts, now))

    def _change_shuffle(self, enabled):
        if self._loading_source or self._source_pending:
            return
        songs = self.queue_songs()
        current = self.props.queue_song
        first = self.props.position + 1 if current else 0
        manual = self.manual_queue_songs()
        manual_ids = {id(song) for song in manual}
        automatic = [song for song in songs[first:]
                     if id(song) not in manual_ids]
        if enabled:
            self._source_order = {id(song): i for i, song in enumerate(songs)
                                  if id(song) not in manual_ids}
            automatic = self._fresh_order(automatic)
        else:
            automatic.sort(key=lambda song: self._source_order.get(
                id(song), len(songs)))
            self._source_order.clear()
        self._replace_queue(songs[:first] + manual + automatic)

    def _prioritize_manual(self):
        # Going back into playback history can put a consumed manual track
        # before still-pending choices. Keep the visible and audible order
        # aligned without turning consumed entries back into manual ones.
        if not self._manual_queue:
            return
        first = self.props.position + 1 if self.props.queue_song else 0
        if self._playlist_model.get_item(first) is self._manual_queue[0]:
            return
        self._manual_queue = self.manual_queue_songs()
        if not self._manual_queue:
            return
        if self._playlist_model.get_item(first) is self._manual_queue[0]:
            return
        songs = self.queue_songs()
        ids = {id(song) for song in self._manual_queue}
        ordered = songs[:first] + self._manual_queue + [
            song for song in songs[first:] if id(song) not in ids]
        self._replace_queue(ordered)

    def _replace_queue(self, songs):
        """Commit the visible order without modifying the library source."""
        current = self.props.queue_song
        if self._source_order:
            ids = {id(song) for song in songs}
            self._source_order = {key: rank for key, rank in
                                  self._source_order.items() if key in ids}
        self._splice_queue(0, len(self._playlist_model), songs, current)

    def _splice_queue(self, start, removed, added, anchor=None, edit=None):
        """Apply one model change. Tail edits never move the playing row."""
        self._app.props.coremodel.detach_playback_queue()
        self._editing_queue = True
        try:
            queue = self._app.props.coremodel.props.playlist
            queue.splice(start, removed, added)
            if anchor is not None:
                self._playlist._position = next(
                    (i for i, song in enumerate(added) if song is anchor), 0)
                self._playlist._update_model_recent()
        finally:
            self._editing_queue = False
        self._gst_player.queue_changed()
        self._queue_changed(edit)

    def play_selection(self, songs, index):
        """Play a detached snapshot, preserving the pending manual queue."""
        if not 0 <= index < len(songs):
            raise ValueError("Select a song first")
        core = self._app.props.coremodel
        snapshot = Gio.ListStore.new(CoreSong)
        snapshot.splice(0, 0, [self._manual_copy(song) for song in songs])
        core.props.active_core_object = snapshot
        self.play(snapshot[index])

    def _manual_copy(self, song):
        # Promoting an album row must detach its playback state too: the same
        # song can subsequently occur in a new album and in the manual queue.
        queued = CoreSong(self._app, song.props.media)
        song.bind_property(
            'favorite', queued, 'favorite',
            GObject.BindingFlags.BIDIRECTIONAL
            | GObject.BindingFlags.SYNC_CREATE)
        queued.props.state = CoreSong.State.UNPLAYED
        if song.props.validation == CoreSong.Validation.SUCCEEDED:
            queued.props.validation = CoreSong.Validation.SUCCEEDED
        return queued

    def enqueue(self, song, play_next=False):
        action = Action.PLAY_NEXT if play_next else Action.APPEND
        return self._edit_queue(action, song=song)

    def enqueue_at(self, song, position, *, manual):
        """Insert a copy in the chosen section in a single queue edit."""
        return self._edit_queue(
            Action.INSERT, target=position, manual=manual, song=song)

    def move_queue_song(self, source, target, manual=None):
        self._edit_queue(Action.MOVE, source, target, manual)

    def remove_queue_song(self, position):
        self._edit_queue(Action.REMOVE, position)

    def clear_queue(self):
        self._edit_queue(Action.CLEAR)

    def _edit_queue(self, action, source=0, target=0, manual=None, song=None):
        """Apply the shared edit plan to occurrences, never to library tracks."""
        queue = self._playlist_model
        first = self.props.position + 1 if self.props.queue_song else 0
        pending = self.manual_queue_songs()
        count = len(pending)
        size = len(queue)
        edit = plan(action, size, first, count, source, target, manual)
        if edit is None:
            return

        added = []
        if action in (Action.APPEND, Action.PLAY_NEXT, Action.INSERT):
            song = self._manual_copy(song)
            added = [song]
        elif action == Action.MOVE:
            added = queue[edit.start:edit.start + edit.removed]
            moving = added.pop(source - edit.start)
            if edit.promote:
                self._source_order.pop(id(moving), None)
                moving = self._manual_copy(moving)
            added.insert(edit.destination - edit.start, moving)
        elif action == Action.REMOVE:
            self._source_order.pop(id(queue[source]), None)
        elif action == Action.CLEAR and self._source_order:
            self._source_order = {id(item): self._source_order[id(item)]
                                  for item in queue[:first]
                                  if id(item) in self._source_order}

        # Update the manual part before emitting items-changed. Only the
        # intersection with the edited range can have changed membership.
        offset = edit.start - first
        if offset < max(count, edit.manual_count):
            manual_added = max(0, edit.manual_count - offset)
            pending[offset:offset + edit.removed] = added[:manual_added]
        self._manual_queue = pending
        move = ((source - first, edit.destination - first)
                if action == Action.MOVE else None)
        change = (size - first, count, offset, edit.removed, added,
                  edit.manual_count, move)
        self._splice_queue(edit.start, edit.removed, added, edit=change)
        return song

    def play_queue_position(self, position):
        if not 0 <= position < len(self._playlist_model):
            return
        self.stop()
        current = self.props.queue_song
        if current is not None:
            current.props.state = CoreSong.State.PLAYED
        song = self._playlist_model[position]
        self._playlist._position = position
        song.props.state = CoreSong.State.PLAYING
        self._playlist._update_model_recent()
        self.play(song)
        self._queue_changed()

    def _on_transition_cancelled(self, player):
        self._gapless_set = False
        self._pending_song = None

    def _on_repeat_mode_changed(
            self, settings: Gio.Settings, key: str) -> None:
        repeat_mode = settings.get_enum(key)
        self.props.repeat_mode = RepeatMode(repeat_mode)

    def _on_about_to_finish(self, klass):
        if self.props.audiobook is not None:
            return
        if self.props.has_next and not self._gapless_set:
            next_coresong = self._playlist.get_next()
            if next_coresong is None:
                return
            self._log.debug("Song is about to finish, loading the next one.")
            self._pending_song = next_coresong
            new_url = next_coresong.props.url
            self._gapless_set = True
            self._gst_player.props.url = new_url

    def _on_eos(self, klass):
        if self.props.audiobook is not None:
            self.audiobooks.finish()
            return
        if self.props.radio_mode:
            self.stop()
            self.props.radio_status = _(
                'Broadcast ended. Press Play to reconnect.')
            return
        self.stop()
        if self._playlist.next():
            self.play(self.props.current_song)

    def _on_error(self, klass=None):
        self.stop()
        if self.props.audiobook is not None:
            self.props.audiobook_status = _(
                'Unable to play this MP3. Check the file and try again.')
            return
        if self.props.radio_mode:
            self.props.radio_status = _(
                'Unable to connect. Check your connection and try again.')
            return
        self._gapless_set = False

        current_song = self.props.current_song
        if current_song is None:
            return
        current_song.props.validation = CoreSong.Validation.FAILED
        if (self.props.has_next
                and self.props.repeat_mode.loop != RepeatMode.SONG):
            self.next()

    def _on_stream_start(self, klass):
        if self.props.audiobook is not None:
            self.emit('song-changed')
            self._queue_changed()
            return
        if self.props.radio_mode:
            return
        if self._gapless_set and self._pending_song is not None:
            for index, song in enumerate(self._playlist_model):
                if song is self._pending_song:
                    current = self.props.current_song
                    if current is not None:
                        current.props.state = CoreSong.State.PLAYED
                    self._playlist._position = index
                    song.props.state = CoreSong.State.PLAYING
                    self._playlist._update_model_recent()
                    break

        self._gapless_set = False
        self._pending_song = None
        self._time_stamp = int(time.time())

        self.emit("song-changed")
        self._queue_changed()

    def _load(self, coresong):
        self._log.debug("Loading song {}".format(coresong.props.title))
        self._gst_player.props.state = Playback.LOADING
        self._time_stamp = int(time.time())
        self._gst_player.props.url = coresong.props.url

    def play(self, coresong=None):
        """Play a song.

        Start playing a song, a specific CoreSong if supplied and
        available or a song in the playlist decided by the play mode.

        If a song is paused, a subsequent play call without a CoreSong
        supplied will continue playing the paused song.

        :param CoreSong coresong: The CoreSong to play or None.
        """
        if self.props.audiobook is not None:
            if coresong is None and not self._source_pending:
                self.play_audiobook(self.props.audiobook)
                return
            self.audiobooks.leave()
        if self.props.radio_mode:
            if coresong is None and not self._source_pending:
                self.play_radio(self.props.radio_station)
                return
            self._leave_radio()

        if self._source_pending:
            coresong = self._start_source(coresong)
        elif self.props.current_song is None:
            coresong = self._playlist.set_song(coresong)
        if not self._source_pending:
            self._prioritize_manual()

        if (coresong is not None
                and coresong.props.validation == CoreSong.Validation.FAILED
                and self.props.repeat_mode.loop != RepeatMode.SONG):
            self._on_error()
            return

        if coresong is not None:
            self._load(coresong)

        if self.props.current_song is not None:
            self._gst_player.props.state = Playback.PLAYING

    def pause(self):
        """Pause"""
        if self.props.radio_mode:
            self.stop()
            return
        if self.props.audiobook is not None:
            self.audiobooks.save_progress(force=True)
        self._gst_player.props.state = Playback.PAUSED

    def stop(self):
        """Stop"""
        if self.props.audiobook is not None:
            self.audiobooks.save_progress(force=True)
        self._gst_player.props.state = Playback.STOPPED
        self._gapless_set = False
        self._pending_song = None

    def next(self):
        """"Play next song

        Play the next song of the playlist, if any.
        """
        if self.props.audiobook is not None:
            self.set_position(min(self.props.duration - .1,
                                  self.get_position() + 15))
            return
        if self.props.radio_mode:
            return
        self._gst_player.cancel_transition()
        self._on_transition_cancelled(self._gst_player)
        if self._playlist.next():
            self.play(self._playlist.props.current_song)

    def previous(self):
        """Play previous song

        Play the previous song of the playlist, if any.
        """
        if self.props.audiobook is not None:
            self.set_position(self.get_position() - 15)
            return
        if self.props.radio_mode:
            return
        position = self._gst_player.props.position
        self._gst_player.cancel_transition()
        self._on_transition_cancelled(self._gst_player)

        if position < 5 and self._playlist.previous():
            self._gapless_set = False
            self.play(self._playlist.props.current_song)
        else:
            self.set_position(0.0)

    def play_pause(self):
        """Toggle play/pause state"""
        if self.props.radio_mode and self.props.state != Playback.STOPPED:
            self.stop()
        elif self.props.state == Playback.PLAYING:
            self.pause()
        else:
            self.play()

    def _on_clock_tick(self, klass, tick):
        if self.props.audiobook is not None:
            self.audiobooks.save_progress()
            return
        if self.props.radio_mode:
            return
        self._log.debug("Clock tick {}, player at {} seconds".format(
            tick, self._gst_player.props.position))

        current_song = self._playlist.props.current_song
        if current_song is None:
            return

        if tick == 0:
            self._new_clock = True

        if self.props.duration == -1.:
            return

        position = self._gst_player.props.position
        if position > 0:
            percentage = tick / self.props.duration
            if (percentage > 0.5
                    and self._new_clock):
                self._new_clock = False
                current_song.bump_play_count()
                current_song.props.last_played = GLib.DateTime.new_now_utc()

    @GObject.Property(type=object)
    def repeat_mode(self) -> RepeatMode:
        """Gets current repeat mode.

        :returns: current repeat mode
        :rtype: RepeatMode
        """
        return self._repeat

    @repeat_mode.setter  # type: ignore
    def repeat_mode(self, mode):
        if mode == self._repeat:
            return

        previous = self._repeat
        self._repeat = mode
        self._playlist.props.repeat_mode = mode.loop
        self._settings.set_enum("repeat", mode.value)
        # Changing the next-track policy invalidates any native preloading.
        self._gst_player.cancel_transition()
        self._on_transition_cancelled(self._gst_player)
        if previous.shuffled != mode.shuffled:
            self._change_shuffle(mode.shuffled)

    def toggle_shuffle(self):
        mode = self.props.repeat_mode
        self.props.repeat_mode = mode.with_shuffle(not mode.shuffled)

    def cycle_repeat(self):
        mode = self.props.repeat_mode
        following = {RepeatMode.NONE: RepeatMode.ALL,
                     RepeatMode.ALL: RepeatMode.SONG,
                     RepeatMode.SONG: RepeatMode.NONE}
        self.props.repeat_mode = mode.with_loop(following[mode.loop])

    @GObject.Property(type=int, default=0, flags=GObject.ParamFlags.READABLE)
    def position(self):
        """Gets current song index.

        :returns: position of the current song in the playlist.
        :rtype: int
        """
        return self._playlist.props.position

    @GObject.Property(
        type=CoreSong, default=None, flags=GObject.ParamFlags.READABLE)
    def current_song(self):
        """Get the current song.

        :returns: The song being played. None if there is no playlist.
        :rtype: CoreSong
        """
        if self.props.radio_mode or self.props.audiobook is not None:
            return None
        return self.props.queue_song

    def get_position(self):
        """Get player position.

        Player position in seconds.
        :returns: position
        :rtype: float
        """
        return 0. if self.props.radio_mode else self._gst_player.props.position

    # TODO: used by MPRIS
    def set_position(self, position_second):
        """Change GstPlayer position.

        If the position if negative, set it to zero.
        If the position if greater than song duration, do nothing
        :param float position_second: requested position in second
        """
        if self.props.radio_mode:
            return
        if position_second < 0.0:
            position_second = 0.0

        duration_second = self._gst_player.props.duration
        if position_second <= duration_second:
            self._gst_player.seek(position_second)

    def _on_seek_finished(self, klass):
        if self.props.audiobook is not None:
            self.audiobooks.seek_finished()
        self.emit('seek-finished')
