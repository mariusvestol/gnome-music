# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""Live library groupings; these models never own the playback queue."""

from collections import defaultdict
from gettext import gettext as _
import re
import time
import unicodedata

from gi.repository import Gio, GLib, GObject

from gnomemusic.corealbum import CoreAlbum
from gnomemusic.coresong import CoreSong
from gnomemusic.signals import connect_weak, weak_callback


def normalized(text):
    return unicodedata.normalize('NFKC', ' '.join(text.split())).casefold()


def song_genres(song):
    # Semicolons support multiple labels stored in a single Genre field.
    # Slashes and commas can belong to names (e.g. R&B/Soul), so keep them.
    result = {}
    for value in song.props.genres or ():
        for part in re.split(r'[;\x1f]', value or ''):
            name = ' '.join(part.split())
            if name:
                result.setdefault(normalized(name), name)
    return result


def sync_store(store, items):
    """Retain unchanged objects and avoid needless view rebuilds."""
    previous = list(store)
    start = 0
    while (start < min(len(previous), len(items))
           and previous[start] is items[start]):
        start += 1
    end = 0
    while (end < min(len(previous), len(items)) - start
           and previous[-end - 1] is items[-end - 1]):
        end += 1
    removed = len(previous) - start - end
    added = items[start:len(items) - end if end else len(items)]
    if removed or added:
        store.splice(start, removed, added)


class Genre(GObject.Object):
    name = GObject.Property(type=str)
    count = GObject.Property(type=int, default=0)

    def __init__(self, key, name, songs=None):
        super().__init__(name=name)
        self.key = key
        self.songs = (songs if songs is not None
                      else Gio.ListStore.new(CoreSong))


class LibraryBrowse(GObject.Object):
    __gsignals__ = {
        'changed': (GObject.SignalFlags.RUN_FIRST, None, ())}

    def __init__(self, application):
        super().__init__()
        self._core = application.props.coremodel
        self._player = application.props.player
        self._settings = application.props.settings
        self._pending = 0
        self.refreshing = False
        self._watches = {}
        self._history = dict(
            self._settings.get_value('recently-played').unpack())
        self.genres = Gio.ListStore.new(Genre)
        self.recent_albums = Gio.ListStore.new(CoreAlbum)
        self._groups = {
            None: Genre(None, _('All Genres'), self._core.props.songs)}
        self._handlers = []
        for model in (self._core.props.songs, self._core.props.albums_sort):
            self._handlers.append((model, connect_weak(
                model, 'items-changed', self._schedule)))
        self._handlers.append((self._player, connect_weak(
            self._player, 'song-changed', self._song_played)))
        self.refresh()

    def _schedule(self, *args):
        if not self._pending:
            self._pending = GLib.timeout_add(100, weak_callback(self.refresh))

    def _metadata_changed(self, song, spec):
        if spec.name in ('genres', 'album', 'album-artist', 'artist',
                         'last-played', 'media'):
            self._schedule()

    def _song_played(self, *args):
        song = self._player.props.current_song
        if song is None or not song.props.url:
            return
        self._history[song.props.url] = int(time.time())
        history = sorted(self._history.items(), key=lambda item: item[1],
                         reverse=True)[:100]
        self._history = dict(history)
        self._settings.set_value(
            'recently-played', GLib.Variant('a(sx)', history))
        self._schedule()

    def refresh(self):
        self._pending = 0
        self.refreshing = True
        songs = list(self._core.props.songs)
        ids = {id(song) for song in songs}
        for key in set(self._watches) - ids:
            song, handler = self._watches.pop(key)
            song.disconnect(handler)
        for song in songs:
            if id(song) not in self._watches:
                self._watches[id(song)] = (song, connect_weak(
                    song, 'notify', self._metadata_changed))

        grouped = defaultdict(list)
        labels = {}
        for song in songs:
            genres = song_genres(song) or {'': _('Uncategorized')}
            for key, label in genres.items():
                grouped[key].append(song)
                labels.setdefault(key, label)
        self._groups[None].props.count = len(songs)
        for key, group in list(self._groups.items()):
            if key is not None and key not in grouped:
                sync_store(group.songs, [])
                del self._groups[key]
        for key, members in grouped.items():
            if key not in self._groups:
                self._groups[key] = Genre(key, labels[key])
            group = self._groups[key]
            group.props.name = labels[key]
            group.props.count = len(members)
            sync_store(group.songs, members)
        groups = [self._groups[None]] + [self._groups[key] for key in sorted(
            grouped, key=lambda key: (key == '', key))]
        sync_store(self.genres, groups)

        albums = list(self._core.props.albums_sort)
        by_key = {}
        by_title = defaultdict(list)
        for album in albums:
            title = normalized(album.props.title)
            by_key[(title, normalized(album.props.artist))] = album
            by_title[title].append(album)
        recent = {}
        for song in songs:
            stamp = self._history.get(song.props.url, 0)
            played = song.props.last_played
            if played is not None:
                stamp = max(stamp, played.to_unix())
            if not stamp:
                continue
            title = normalized(song.props.album)
            artist = normalized(song.props.album_artist or song.props.artist)
            album = by_key.get((title, artist))
            if album is None and len(by_title[title]) == 1:
                album = by_title[title][0]
            if album is not None:
                old = recent.get(id(album), (0, album))
                recent[id(album)] = (max(stamp, old[0]), album)
        ordered = sorted(
            recent.values(), key=lambda item: item[0], reverse=True)
        sync_store(self.recent_albums, [album for _, album in ordered[:12]])
        self.refreshing = False
        self.emit('changed')
        return GLib.SOURCE_REMOVE

    def close(self):
        if self._pending:
            GLib.source_remove(self._pending)
            self._pending = 0
        for source, handler in self._handlers + list(self._watches.values()):
            if source.handler_is_connected(handler):
                source.disconnect(handler)
        self._handlers.clear()
        self._watches.clear()
