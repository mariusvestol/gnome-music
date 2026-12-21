# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""Versioned snapshots of the live Music models for local front ends."""

from collections import deque

from gi.repository import GLib

from gnomemusic.genres import song_genres
from gnomemusic.gstplayer import Playback
from gnomemusic.radio import NRJ_FRANCE
from gnomemusic.trackerwrapper import TrackerState


def song_row(song):
    p = song.props
    return dict(id=p.grlid, title=p.title or '', artist=p.artist or '',
                album=p.album or '', album_artist=p.album_artist or '',
                genres=list(song_genres(song).values()), favorite=p.favorite,
                number=p.track_number, disc=p.album_disc_number,
                duration=max(0, p.duration))


def playlist_id(playlist):
    return playlist.props.pl_id or playlist.props.tag_text


def index(request, key, count):
    value = request.get(key)
    if type(value) is not int or not 0 <= value < count:
        raise ValueError('Selection changed. Try again.')
    return value


class Controls:
    """Exists only while a terminal is attached. No timer on the audio side."""

    def __init__(self, application, changed):
        self._changed = changed
        self._version = 1
        self._idle = 0
        # One shared, bounded history. Never keep a second queue of CoreSongs.
        self._edits = deque(maxlen=32)
        self._store_changed = True
        self._first = 0
        self._handlers = []
        self._folder = None
        self._book_error = ''
        self._lists = {}
        self._library_revision = self._queue_revision = self._book_revision = 1
        self._tracks = {}
        self._track_ids = None
        self._indexed = False
        self._changes = deque(maxlen=32)
        self._player = application.props.player
        self._settings = application.props.settings
        self._watch(self._player, 'queue-changed', self._queue_changed)
        for signal in ('song-changed', 'seek-finished', 'notify::state',
                       'notify::duration', 'notify::volume', 'notify::muted',
                       'notify::repeat-mode', 'notify::radio-station',
                       'notify::radio-status', 'notify::radio-metadata',
                       'notify::audiobook', 'notify::audiobook-status',
                       'notify::playback-rate'):
            self._watch(self._player, signal, self._invalidate)
        for key in ('equalizer-enabled', 'crossfade-seconds',
                    'accent-color-light', 'accent-color-dark'):
            self._watch(self._settings, 'changed::' + key, self._invalidate)
        self._watch(self._player._gst_player, 'clock-tick', self._clock_tick)
        self._persistent = len(self._handlers)
        self.attach_models(application)

    def _watch(self, obj, signal, callback):
        self._handlers.append((obj, obj.connect(signal, callback)))

    def _disconnect(self, keep):
        while len(self._handlers) > keep:
            obj, handler = self._handlers.pop()
            obj.disconnect(handler)

    def attach_models(self, application):
        self._disconnect(self._persistent)
        self._lists.clear()
        self._app = application
        self._core = application.props.coremodel.props
        self._watch(application.props.coregrilo, 'favorite-changed',
                    self._favorite_changed)
        self._watch(application.props.coregrilo, 'song-updated',
                    self._song_updated)
        self._watch(application.props.coregrilo, 'notify::tracker-available',
                    self._invalidate)
        self._watch(self._core.playlist, 'items-changed', self._store_updated)
        self._first = self._queue_first()
        self._store_changed = False
        self._watch(self._core.songs, 'items-changed', self._songs_changed)
        self._watch(self._core.playlists, 'items-changed', self._playlists_changed)
        self._reset_catalog()

    def close(self):
        self._disconnect(0)
        if self._folder:
            self._folder.close()
        if self._idle:
            GLib.source_remove(self._idle)
            self._idle = 0
        self._changed = None

    def _clock_tick(self, player, tick):
        # The terminal advances time locally. Correct drift using an existing
        # playback tick, never a second timer or a poll while paused.
        if tick and tick % 30 == 0:
            self._invalidate()

    def _invalidate(self, *args):
        self._version += 1
        if self._changed and not self._idle:
            self._idle = GLib.idle_add(self._flush)

    def _flush(self):
        self._idle = 0
        self._changed(self._version)
        return GLib.SOURCE_REMOVE

    def _reset_catalog(self):
        self._indexed = False
        self._track_ids = None
        self._tracks.clear()
        self._changes.clear()
        self._library_revision += 1
        self._invalidate()

    def _record(self, **change):
        self._changes.append(change)
        self._library_revision += 1
        self._invalidate()

    def _favorite_changed(self, source, key, favorite):
        self._record(id=key, favorite=favorite)
        # A client may catch up on an earlier enqueue after starring it.
        for edit in self._edits:
            for row in edit.get('added', ()):
                if row['id'] == key:
                    row['favorite'] = favorite

    def _song_updated(self, source, song):
        key = song.props.grlid
        if not song.props.url or self._tracks.get(key) is not song:
            self._reset_catalog()
        else:
            self._record(track=song_row(song))

    def _songs_changed(self, model, start, removed, added):
        # Large imports, model replacements and ambiguous IDs use a snapshot.
        ids = self._track_ids
        if (ids is None or removed + added > 64
                or len(model) != len(ids) + added - removed):
            self._reset_catalog()
            return
        old = ids[start:start + removed]
        songs = model[start:start + added]
        new = {song.props.grlid: song for song in songs if song.props.url}
        if len(new) != added or any(k in self._tracks and k not in old for k in new):
            self._reset_catalog()
            return
        for key in old:
            del self._tracks[key]
        self._tracks.update(new)
        ids[start:start + removed] = new
        self._record(start=start, removed=old,
                     added=[song_row(s) for s in songs])

    def _playlists_changed(self, *args):
        self._record(playlists=True)

    def _queue_first(self):
        return self._player.props.position + 1 if self._player.props.queue_song else 0

    def _store_updated(self, *args):
        self._store_changed = True

    def _queue_changed(self, *args):
        first = self._queue_first()
        edit = self._player.queue_edit
        if edit and first == self._first:
            size, _, offset, removed, added, _, move = edit
            if move is not None:
                change = dict(size=size, move=move)
            else:
                change = dict(size=size, start=offset, removed=removed,
                              added=[song_row(s) for s in added])
            self._edits.append(change)
        elif not self._store_changed and first > self._first:
            # Next and gapless transitions consume a prefix of Up Next.
            self._edits.append(dict(size=len(self._core.playlist) - self._first,
                                    start=0, removed=first - self._first, added=[]))
        else:
            self._edits.clear()
        self._first = first
        self._store_changed = False
        self._queue_revision += 1
        self._invalidate()

    def _books_changed(self, *args):
        self._book_revision += 1
        self._invalidate()

    def _books_error(self, message):
        self._book_error = message
        self._books_changed()

    def _state(self):
        player = self._player
        p = player.props
        current = p.current_song
        station = p.radio_station
        book = p.audiobook
        metadata = p.radio_metadata
        if station:
            title = metadata.title if metadata else station.name
            artist = metadata.artist if metadata else p.radio_status
            kind, key = 'Radio', station.id
        elif book:
            title, artist = book.title, p.audiobook_status or 'Audiobook'
            kind, key = 'Audiobooks', book.id
        elif current is not None:
            title, artist = current.props.title, current.props.artist
            kind, key = 'Songs', current.props.grlid
        else:
            title, artist, kind, key = '', '', '', ''
        return dict(version=self._version,
            title=title or '', artist=artist or '', kind=kind, id=key,
            favorite=bool(current and current.props.favorite),
            pending=len(self._core.playlist) > 0,
            state=Playback(p.state).name, volume=p.volume, muted=p.muted,
            shuffle=p.repeat_mode.shuffled, repeat=p.repeat_mode.loop.name,
            elapsed=max(0, player.get_position()), duration=max(0, p.duration),
            rate=p.playback_rate,
            equalizer=self._settings.get_boolean('equalizer-enabled'),
            fade=self._settings.get_double('crossfade-seconds'),
            light=self._settings.get_string('accent-color-light'),
            dark=self._settings.get_string('accent-color-dark'),
            indexed=(self._app.props.coregrilo.props.tracker_available
                     == TrackerState.AVAILABLE),
            library=self._library_revision, queue=self._queue_revision,
            books=self._book_revision, book_error=self._book_error)

    def _index_tracks(self):
        if not self._indexed:
            self._tracks = {s.props.grlid: s for s in self._core.songs if s.props.url}
            if len(self._tracks) == len(self._core.songs):
                self._track_ids = list(self._tracks)
            self._indexed = True

    def _catalog(self, since):
        self._index_tracks()
        data = dict(revision=self._library_revision)
        if (type(since) is int and since > 0
                and 0 <= self._library_revision - since <= len(self._changes)):
            count = self._library_revision - since
            changes = list(self._changes)[-count:] if count else []
            data.update(base=since, changes=changes)
            if not any('playlists' in change for change in changes):
                return data
        else:
            keys = self._track_ids if self._track_ids is not None else self._tracks
            data.update(tracks=[song_row(self._tracks[k]) for k in keys],
                        station=dict(id=NRJ_FRANCE.id, title=NRJ_FRANCE.name))
        data['playlists'] = [dict(id=playlist_id(pl), title=pl.props.title or '')
                             for pl in self._core.playlists]
        return data

    def _playlist(self, key):
        pl = next((pl for pl in self._core.playlists if playlist_id(pl) == key), None)
        if pl is None:
            raise ValueError('Playlist unavailable')
        model = pl.props.model
        if key not in self._lists:
            self._lists[key] = model
            self._watch(model, 'items-changed', self._playlists_changed)
            self._watch(pl, 'playlist-loaded', self._playlists_changed)
        return [song.props.grlid for song in model]

    def _books(self):
        controller = self._player.audiobooks
        if not self._folder:
            from gnomemusic.audiobookfiles import FolderLibrary
            self._folder = FolderLibrary(controller.folder, controller.library,
                                         self._books_changed, self._books_error)
            self._folder.start()
        return [dict(id=b.id, title=b.title, duration=max(0, int(b.duration)),
                     position=max(0, int(b.position))) for b in controller.library.books]

    def _queue(self, since):
        first = self._queue_first()
        result = dict(revision=self._queue_revision, first=first,
                      manual=len(self._player.manual_queue_songs()))
        if (type(since) is int and since > 0 and first == self._first
                and not self._store_changed
                and 0 <= self._queue_revision - since <= len(self._edits)):
            count = self._queue_revision - since
            result.update(base=since, edits=list(self._edits)[-count:] if count else [])
        else:
            result['tracks'] = [song_row(s) for s in self._core.playlist[first:]]
        return result

    def _edit_queue(self, op, request):
        player = self._player
        if request.get('revision') != self._queue_revision:
            raise ValueError('Queue changed. Try again.')
        if op == 'clear':
            player.clear_queue()
            return
        first = player.props.position + 1 if player.props.queue_song else 0
        size = len(self._core.playlist)
        pos = index(request, 'index', size)
        if pos < first:
            raise ValueError('That song already started')
        if op == 'jump':
            player.play_queue_position(pos)
        elif op == 'remove':
            player.remove_queue_song(pos)
        elif op == 'promote':
            player.move_queue_song(pos, first, manual=True)
        elif op == 'move':
            target = index(request, 'target', size)
            if target >= first:
                player.move_queue_song(pos, target)

    def handle(self, request):
        if not isinstance(request, dict):
            raise ValueError('Expected a command')
        player, p = self._player, self._player.props
        op = request.get('op')
        key = request.get('id')
        if op == 'catalog':
            return self._catalog(request.get('since'))
        if op == 'queue':
            return self._queue(request.get('since'))
        if op == 'playlist':
            return self._playlist(key)
        if op == 'books':
            return self._books()
        if op in ('add', 'first', 'play', 'star'):
            self._index_tracks()
        if op == 'book':
            book = next((b for b in player.audiobooks.library.books if b.id == key), None)
            if not book:
                raise ValueError('Audiobook unavailable')
            player.play_audiobook(book)
        elif op == 'radio':
            player.play_radio(NRJ_FRANCE)
        elif op in ('clear', 'jump', 'remove', 'move', 'promote'):
            self._edit_queue(op, request)
        elif op == 'play':
            ids = request.get('ids')
            if not isinstance(ids, list) or len(ids) > 50000:
                raise ValueError('Invalid selection')
            selection = index(request, 'index', len(ids))
            if not all(isinstance(i, str) and i in self._tracks for i in ids):
                raise ValueError('Library changed. Try again.')
            player.play_selection([self._tracks[i] for i in ids], selection)
        elif op in ('add', 'first', 'star'):
            song = self._tracks.get(key) if key else p.current_song
            if song is None:
                raise ValueError('Select a local song')
            if op == 'star':
                if not song.props.is_tracker:
                    raise ValueError('This song cannot be starred')
                song.props.favorite = not song.props.favorite
            else:
                player.enqueue(song, play_next=op == 'first')
        elif op in ('volume', 'seek', 'rate'):
            delta = request.get('delta')
            if type(delta) not in (int, float) or not -60 <= delta <= 60:
                raise ValueError('Invalid adjustment')
            if op == 'volume':
                player.set_volume((0 if p.muted else p.volume) + delta)
            elif op == 'seek':
                player.set_position(min(p.duration - .1, player.get_position() + delta))
            elif p.audiobook:
                player.audiobooks.set_speed(max(.5, min(2., p.playback_rate + delta)))
        elif op == 'fade':
            seconds = self._settings.get_double('crossfade-seconds')
            step = index(request, 'step', 2) * 2 - 1
            self._settings.set_double('crossfade-seconds', min(12., max(0., seconds + step)))
        elif op == 'equalizer':
            enabled = self._settings.get_boolean('equalizer-enabled')
            self._settings.set_boolean('equalizer-enabled', not enabled)
        elif op != 'state':
            actions = dict(toggle=player.play_pause, stop=player.stop,
                           resume=player.resume_music, mute=player.toggle_mute,
                           next=player.next, previous=player.previous,
                           shuffle=player.toggle_shuffle, repeat=player.cycle_repeat)
            if op not in actions:
                raise ValueError('Unknown command')
            actions[op]()
        return self._state()
