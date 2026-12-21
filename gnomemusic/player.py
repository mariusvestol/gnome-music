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

    def has_next(self):
        """Test if there is a song after the current one.

        :return: True if there is a song. False otherwise.
        :rtype: bool
        """
        if self._model.get_n_items() == 0:
            return False
        if (self.props.repeat_mode == RepeatMode.SONG
                or self.props.repeat_mode == RepeatMode.ALL
                or self.props.position < self._model.get_n_items() - 1):
            return True

        return False

    def has_previous(self):
        """Test if there is a song before the current one.

        :return: True if there is a song. False otherwise.
        :rtype: bool
        """
        if self._model.get_n_items() == 0:
            return False
        if (self.props.repeat_mode == RepeatMode.SONG
                or self.props.repeat_mode == RepeatMode.ALL
                or (self.props.position <= self._model.get_n_items() - 1
                    and self.props.position > 0)):
            return True

        return False

    def get_next(self):
        """Get the next song in the playlist.

        :return: The next CoreSong or None.
        :rtype: CoreSong
        """
        if not self.has_next():
            return None

        if self.props.repeat_mode == RepeatMode.SONG:
            next_position = self.props.position
        elif (self.props.repeat_mode == RepeatMode.ALL
                and self.props.position == self._model.get_n_items() - 1):
            next_position = 0
        else:
            next_position = self.props.position + 1

        return self._model[next_position]

    def next(self):
        """Go to the next song in the playlist.

        :return: True if the operation succeeded. False otherwise.
        :rtype: bool
        """
        if not self.has_next():
            return False

        if self.props.repeat_mode == RepeatMode.SONG:
            next_position = self.props.position
        elif (self.props.repeat_mode == RepeatMode.ALL
                and self.props.position == self._model.get_n_items() - 1):
            next_position = 0
        else:
            next_position = self.props.position + 1

        self._model[self.props.position].props.state = CoreSong.State.PLAYED
        self._position = next_position

        next_song = self._model[next_position]
        if next_song.props.validation == CoreSong.Validation.FAILED:
            return self.next()

        self._update_model_recent()
        next_song.props.state = CoreSong.State.PLAYING
        self._validate_next_song()
        return True

    def previous(self):
        """Go to the previous song in the playlist.

        :return: True if the operation succeeded. False otherwise.
        :rtype: bool
        """
        if not self.has_previous():
            return False

        if self.props.repeat_mode == RepeatMode.SONG:
            previous_position = self.props.position
        elif (self.props.repeat_mode == RepeatMode.ALL
                and self.props.position == 0):
            previous_position = self._model.get_n_items() - 1
        else:
            previous_position = self.props.position - 1

        self._model[self.props.position].props.state = CoreSong.State.PLAYED
        self._position = previous_position

        previous_song = self._model[previous_position]
        if previous_song.props.validation == CoreSong.Validation.FAILED:
            return self.previous()

        self._update_model_recent()
        self._model[previous_position].props.state = CoreSong.State.PLAYING
        self._validate_previous_song()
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
            self._validate_next_song()
            self._update_model_recent()
            return song

        # Prefer the exact queue occurrence when the same track appears twice.
        exact = any(coresong is song for coresong in self._model)
        for idx, coresong in enumerate(self._model):
            if coresong is song or (not exact and coresong == song):
                coresong.props.state = CoreSong.State.PLAYING
                self._position = idx
                self._validate_song(coresong)
                self._validate_next_song()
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

    def _validate_next_song(self):
        if self.props.repeat_mode == RepeatMode.SONG:
            return

        current_position = self.props.position
        next_position = current_position + 1
        if next_position == self._model.get_n_items():
            if self.props.repeat_mode != RepeatMode.ALL:
                return
            next_position = 0

        self._validate_song(self._model[next_position])

    def _validate_previous_song(self):
        if self.props.repeat_mode == RepeatMode.SONG:
            return

        current_position = self.props.position
        previous_position = current_position - 1
        if previous_position < 0:
            if self.props.repeat_mode != RepeatMode.ALL:
                return
            previous_position = self._model.get_n_items() - 1

        self._validate_song(self._model[previous_position])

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
        self._settings.connect("changed::repeat", self._on_repeat_mode_changed)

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
        self.stop()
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

    def _queue_changed(self):
        if not self._loading_source and not self._source_pending:
            self._manual_queue = self.manual_queue_songs()
        self.notify('has-next')
        self.notify('has-previous')
        self.emit('queue-changed')

    def queue_songs(self):
        return list(self._playlist_model)

    def manual_queue_songs(self):
        """Pending user choices, identified by occurrence rather than track."""
        if self._loading_source or self._source_pending:
            return list(self._manual_queue)
        first = self.props.position + 1 if self.props.queue_song else 0
        manual = {id(song) for song in self._manual_queue}
        return [song for song in self.queue_songs()[first:]
                if id(song) in manual]

    def _on_source_loading(self, core):
        self._manual_queue = self.manual_queue_songs()
        self._loading_source = True
        self._source_pending = True
        self._source_order.clear()
        if not self.props.radio_mode and self.props.audiobook is None:
            self.stop()

    def _on_source_loaded(self, core, playlist_type):
        self._loading_source = False
        # Keep pending choices visible until play() knows the selected track.
        # Queue edits detach the live source, so it cannot overwrite this tail.
        if self._manual_queue:
            manual = {id(song) for song in self._manual_queue}
            source = [song for song in self.queue_songs()
                      if id(song) not in manual]
            self._replace_queue(source + self._manual_queue)
        else:
            self._queue_changed()

    def _start_source(self, requested):
        manual = {id(song) for song in self._manual_queue}
        source = [song for song in self.queue_songs()
                  if id(song) not in manual]
        if not source and not self._manual_queue:
            return None
        if self.props.repeat_mode.shuffled:
            # A library Play starts a fresh, complete pass. Queue activation,
            # pause/resume and Next never enter this path.
            self._source_order = {id(song): i for i, song in enumerate(source)}
            position = next((i for i, song in enumerate(source)
                             if song is requested), None)
            if (position is None and requested is not None
                    and id(requested) not in manual):
                position = next((i for i, song in enumerate(source)
                                 if song == requested), None)
            if position is not None:
                selected = source.pop(position)
                remaining = self._fresh_order(source)
                songs = [selected] + self._manual_queue + remaining
            elif requested is None and source:
                remaining = self._fresh_order(source)
                selected = remaining.pop(0)
                songs = [selected] + self._manual_queue + remaining
            elif requested is None or id(requested) in manual:
                songs = self._manual_queue + self._fresh_order(source)
                selected = requested or (songs[0] if songs else None)
            else:
                return None
            self._replace_queue(songs)
            selected = self._playlist.set_song(selected)
            # Do not consume pending manual choices using the old queue's
            # position while the replacement and selection are in progress.
            self._source_pending = False
            self._queue_changed()
            return selected
        if requested is None and source:
            requested = source[0]
        if requested is None and self._manual_queue:
            requested = self._manual_queue[0]
        selected = self._playlist.set_song(requested)
        if selected is None:
            return None
        self._source_pending = False
        if self._manual_queue:
            if id(selected) in manual:
                songs = self._manual_queue + source
            else:
                position = next(i for i, song in enumerate(source)
                                if song is selected) + 1
                songs = (source[:position] + self._manual_queue
                         + source[position:])
            self._replace_queue(songs)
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
        songs = self.queue_songs()
        first = self.props.position + 1 if self.props.queue_song else 0
        manual = self.manual_queue_songs()
        if not manual:
            return
        ids = {id(song) for song in manual}
        ordered = songs[:first] + manual + [
            song for song in songs[first:] if id(song) not in ids]
        if any(old is not new for old, new in zip(songs, ordered)):
            self._replace_queue(ordered)

    def _replace_queue(self, songs):
        """Commit the visible order without modifying the library source."""
        current = self.props.queue_song
        self._app.props.coremodel.detach_playback_queue()
        self._editing_queue = True
        try:
            if hasattr(self._playlist_model, "set_sorter"):
                self._playlist_model.set_sorter(None)
            queue = self._app.props.coremodel.props.playlist
            queue.splice(0, queue.get_n_items(), songs)
            ids = {id(song) for song in songs}
            self._source_order = {key: rank for key, rank in
                                  self._source_order.items() if key in ids}
            if current is not None:
                self._playlist._position = next(
                    (i for i, song in enumerate(songs) if song is current), 0)
                self._playlist._update_model_recent()
        finally:
            self._editing_queue = False
        if self._gapless_set:
            # A preloaded song must follow edits made at the end of a track.
            self._gst_player.cancel_transition()
            self._on_transition_cancelled(self._gst_player)
        self._queue_changed()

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
        songs = self.queue_songs()
        queued = self._manual_copy(song)
        first = self.props.position + 1 if self.props.queue_song else 0
        self._manual_queue = self.manual_queue_songs()
        position = first if play_next else first + len(self._manual_queue)
        self._manual_queue.insert(0 if play_next else len(self._manual_queue),
                                  queued)
        songs.insert(position, queued)
        self._replace_queue(songs)
        return queued

    def move_queue_song(self, source, target, manual=None):
        songs = self.queue_songs()
        first = self.props.position + 1 if self.props.queue_song else 0
        if not (first <= source < len(songs)
                and first <= target <= len(songs)):
            return
        self._manual_queue = self.manual_queue_songs()
        manual_ids = {id(song) for song in self._manual_queue}
        if manual is None:
            manual = target < len(songs) and id(songs[target]) in manual_ids
        song = songs.pop(source)
        was_manual = id(song) in manual_ids
        manual_ids.discard(id(song))
        boundary = first + len(manual_ids)
        if manual:
            target = min(target, boundary)
            if not was_manual:
                song = self._manual_copy(song)
            manual_ids.add(id(song))
        else:
            target = max(target, boundary)
        songs.insert(target, song)
        self._manual_queue = [item for item in songs
                              if id(item) in manual_ids]
        self._replace_queue(songs)

    def remove_queue_song(self, position):
        songs = self.queue_songs()
        first = self.props.position + 1 if self.props.queue_song else 0
        if first <= position < len(songs):
            removed = songs.pop(position)
            self._manual_queue = [song for song in self._manual_queue
                                  if song is not removed]
            self._replace_queue(songs)

    def clear_queue(self):
        first = self.props.position + 1 if self.props.queue_song else 0
        self._manual_queue.clear()
        self._replace_queue(self.queue_songs()[:first])

    def play_queue_position(self, position):
        songs = self.queue_songs()
        if not 0 <= position < len(songs):
            return
        self.stop()
        for song in songs:
            if song.props.state == CoreSong.State.PLAYING:
                song.props.state = CoreSong.State.PLAYED
        song = songs[position]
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
            self._log.debug("Song is about to finish, loading the next one.")
            next_coresong = self._playlist.get_next()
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
        if (self.has_next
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

        if (position < 5
                and self._playlist.has_previous()):
            self._playlist.previous()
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
