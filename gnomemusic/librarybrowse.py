# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""Live library groupings; these models never own the playback queue."""

from array import array
from bisect import bisect_left
from collections import defaultdict
from gettext import gettext as _
from hashlib import blake2b
from heapq import nsmallest
import json
from os import urandom
import time

from gi.repository import Gio, GLib, GObject

from gnomemusic.corealbum import CoreAlbum
from gnomemusic.coreartist import CoreArtist
from gnomemusic.coresong import CoreSong
from gnomemusic.freshness import START_WEIGHT, album_score, remember_start
from gnomemusic.genres import genre_labels, normalized, song_genres
from gnomemusic.grilowrappers.grltrackerplaylists import Playlist
from gnomemusic.recency import recency_scores
from gnomemusic.signals import connect_weak, weak_callback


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
        self.albums = Gio.ListStore.new(CoreAlbum)
        self.artists = Gio.ListStore.new(CoreArtist)
        self.playlists = Gio.ListStore.new(Playlist)


class _Watch:
    """Keep history inputs alongside the existing signal connection."""

    __slots__ = ('song', 'handler', 'rank', 'album', 'url', 'played', 'count')

    def __init__(self, song, handler, rank, album):
        self.song = song
        self.handler = handler
        self.rank = rank
        self.album = album
        self.read_history()

    def read_history(self):
        self.url = self.song.url
        self.count = self.song.play_count
        stamp = self.song.last_played
        self.played = stamp.to_unix() if stamp is not None else 0


class LibraryBrowse(GObject.Object):
    __gsignals__ = {
        'changed': (GObject.SignalFlags.RUN_FIRST, None, ()),
        'history-changed': (GObject.SignalFlags.RUN_FIRST, None, ()),
        'favorites-changed': (GObject.SignalFlags.RUN_FIRST, None, ())}

    def __init__(self, application):
        super().__init__()
        self._core = application.props.coremodel
        self._player = application.props.player
        self._settings = application.props.settings
        self._pending = 0
        self._rebuild = False
        self._history_changed = False
        self._last_url = None
        self._stars = set()
        self.refreshing = False
        self._watches = {}
        self._history = dict(
            self._settings.get_value('recently-played').unpack())
        self.genres = Gio.ListStore.new(Genre)
        self.recent_albums = Gio.ListStore.new(CoreAlbum)
        self.discovery_albums = Gio.ListStore.new(CoreAlbum)
        self.favorite_songs = Gio.ListStore.new(CoreSong)
        self.favorite_albums = Gio.ListStore.new(CoreAlbum)
        self.favorite_genres = Gio.ListStore.new(Genre)
        # Vary equally unplayed albums between launches, but keep their order
        # stable during metadata updates and while moving between views.
        self._discovery_seed = urandom(16)
        self._groups = {
            None: Genre(None, _('All Genres'), self._core.props.songs)}
        self._handlers = []
        for model in (self._core.props.songs, self._core.props.albums_sort,
                      self._core.props.artists_sort,
                      self._core.props.playlists_sort):
            self._handlers.append((model, connect_weak(
                model, 'items-changed', self._schedule)))
        self._handlers.append((self._player, connect_weak(
            self._player, 'song-changed', self._song_played)))
        for key in ('playlist-genres', 'custom-genres'):
            self._handlers.append((self._settings, connect_weak(
                self._settings, 'changed::' + key, self._schedule)))
        for key in ('favorite-albums', 'favorite-genres'):
            self._handlers.append((self._settings, connect_weak(
                self._settings, 'changed::' + key, self._favorites_changed)))
        self.refresh()

    @staticmethod
    def album_key(album):
        # Tracker IDs can change after a reindex; metadata remains stable.
        return json.dumps([normalized(album.props.artist),
                           normalized(album.props.title)], ensure_ascii=False)

    def is_favorite_album(self, album):
        return self.album_key(album) in self._settings.get_strv(
            'favorite-albums')

    def set_favorite_album(self, album, favorite):
        self._set_favorite('favorite-albums', self.album_key(album), favorite)

    def is_favorite_genre(self, group):
        return group.key in self._settings.get_strv('favorite-genres')

    def set_favorite_genre(self, group, favorite):
        if group.key is not None:
            self._set_favorite('favorite-genres', group.key, favorite)

    def _set_favorite(self, setting, key, favorite):
        values = set(self._settings.get_strv(setting))
        if favorite:
            values.add(key)
        else:
            values.discard(key)
        self._settings.set_strv(setting, sorted(values))

    @staticmethod
    def playlist_key(playlist):
        return playlist.props.pl_id or (
            'smart:' + (playlist.props.tag_text or ''))

    def playlist_genres(self, playlist):
        saved = self._settings.get_value('playlist-genres').unpack()
        return list(genre_labels(saved.get(self.playlist_key(playlist), []))
                    .values())

    def set_playlist_genres(self, playlist, labels):
        saved = self._settings.get_value('playlist-genres').unpack()
        key = self.playlist_key(playlist)
        labels = list(genre_labels(labels).values())
        if labels:
            saved[key] = labels
        else:
            saved.pop(key, None)
        self._settings.set_value(
            'playlist-genres', GLib.Variant('a{sas}', saved))

    def get_genre(self, key):
        return self._groups.get(key)

    def matching_genres(self, query):
        query = normalized(query)
        if not query:
            return []
        return [group for group in self.genres if group.key is not None
                and (query in normalized(group.props.name)
                     or (group.key == 'fransk'
                         and any(query in alias for alias in
                                 ('fransk', 'français'))))]

    def _schedule(self, *args):
        self._rebuild = True
        self._queue_update()

    def _queue_update(self):
        if not self._pending:
            self._pending = GLib.timeout_add(100, weak_callback(self._flush))

    def _flush(self):
        self._pending = 0
        if self._rebuild:
            return self.refresh()
        stars, self._stars = self._stars, set()
        for key in stars:
            watch = self._watches[key]
            song = watch.song
            # Keep the same order as the source even for duplicate titles.
            items = self.favorite_songs
            pos = bisect_left(items, watch.rank,
                              key=lambda s: self._watches[id(s)].rank)
            present = pos < len(items) and items[pos] is song
            if song.favorite and not present:
                items.insert(pos, song)
            elif present and not song.favorite:
                items.remove(pos)
        if self._history_changed:
            self._history_changed = False
            self._refresh_history()
            self.emit('history-changed')
        return GLib.SOURCE_REMOVE

    def _favorites_changed(self, settings, key):
        favorites = set(settings.get_strv(key))
        if key == 'favorite-genres':
            sync_store(self.favorite_genres, [
                group for group in self.genres if group.key in favorites])
        else:
            sync_store(self.favorite_albums, [
                album for album in self._core.props.albums_sort
                if self.album_key(album) in favorites])
        self.emit('favorites-changed')

    def _metadata_changed(self, song, spec):
        if spec.name == 'favorite':
            self._stars.add(id(song))
            self._queue_update()
        elif spec.name in ('last-played', 'play-count', 'url'):
            self._watches[id(song)].read_history()
            self._history_changed = True
            self._queue_update()
        elif spec.name in ('genres', 'album', 'album-artist', 'artist',
                           'title', 'track-number', 'album-disc-number'):
            self._schedule()

    def _song_played(self, *args):
        song = self._player.props.current_song
        if song is None or not song.props.url:
            return
        self._history = remember_start(self._settings, song.props.url)
        self._history_changed = True
        self._queue_update()

    def refresh(self):
        if self._pending:
            GLib.source_remove(self._pending)
            self._pending = 0
        self._rebuild = self._history_changed = False
        self._stars.clear()
        self.refreshing = True
        songs = list(self._core.props.songs)
        ids = {id(song) for song in songs}
        for key in set(self._watches) - ids:
            watch = self._watches.pop(key)
            watch.song.disconnect(watch.handler)

        grouped = defaultdict(list)
        labels = genre_labels(self._settings.get_strv('custom-genres'))
        for key in labels:
            grouped[key] = []
        tagged_playlists = defaultdict(list)
        saved = self._settings.get_value('playlist-genres').unpack()
        for playlist in self._core.props.playlists_sort:
            tags = genre_labels(saved.get(self.playlist_key(playlist), []))
            for key, name in tags.items():
                labels.setdefault(key, name)
                grouped.setdefault(key, [])
                tagged_playlists[key].append(playlist)
        for song in songs:
            genres = song_genres(song) or {'': _('Uncategorized')}
            for key, label in genres.items():
                grouped[key].append(song)
                labels.setdefault(key, label)
        self._groups[None].props.count = len(songs)
        for key, group in list(self._groups.items()):
            if key is not None and key not in grouped:
                sync_store(group.songs, [])
                for model in (group.albums, group.artists, group.playlists):
                    sync_store(model, [])
                del self._groups[key]
        for key, members in grouped.items():
            if key not in self._groups:
                self._groups[key] = Genre(key, labels[key])
            group = self._groups[key]
            group.props.name = labels[key]
            group.props.count = len(members)
            sync_store(group.songs, members)
            sync_store(group.playlists, tagged_playlists[key])
        groups = [self._groups[None]] + [self._groups[key] for key in sorted(
            grouped, key=lambda key: (key == '', key))]
        sync_store(self.genres, groups)
        favorites = set(self._settings.get_strv('favorite-genres'))
        sync_store(self.favorite_genres, [
            group for group in groups if group.key in favorites])
        sync_store(self.favorite_songs, [s for s in songs if s.props.favorite])

        albums = list(self._core.props.albums_sort)
        favorites = set(self._settings.get_strv('favorite-albums'))
        sync_store(self.favorite_albums, [
            album for album in albums
            if favorites and self.album_key(album) in favorites])
        by_key = {}
        by_title = defaultdict(list)
        self._albums = {}
        for album in albums:
            title, artist = normalized(album.title), normalized(album.artist)
            by_key[(title, artist)] = album
            by_title[title].append(album)
            identity = f'{title}\0{artist}'
            tie = blake2b(identity.encode(), key=self._discovery_seed,
                          digest_size=8).digest()
            self._albums[id(album)] = (album, tie)

        def album_for(song, artist):
            title = normalized(song.album)
            album = by_key.get((title, artist))
            if album is None and len(by_title[title]) == 1:
                album = by_title[title][0]
            return album

        # Reuse the existing subscription table for ranks and album lookup.
        names = {}
        for rank, song in enumerate(songs):
            watch = self._watches.get(id(song))
            handler = watch.handler if watch else connect_weak(
                song, 'notify', self._metadata_changed)
            artist = normalized(song.artist)
            album_artist = normalized(song.album_artist) or artist
            names[id(song)] = (artist, album_artist)
            self._watches[id(song)] = _Watch(
                song, handler, rank, album_for(song, album_artist))

        # Read and normalize each artist just once per refresh. Reusing the
        # sorted list also preserves duplicate artist names and display order.
        artists = [(artist, normalized(artist.artist))
                   for artist in self._core.props.artists_sort]
        for group in groups:
            member_albums = set()
            artist_names = set()
            members = songs if group.key is None else grouped[group.key]
            for song in members:
                member_albums.add(id(self._watches[id(song)].album))
                artist_names.update(names[id(song)])
            sync_store(group.albums, [
                a for a in albums if id(a) in member_albums])
            sync_store(group.artists, [
                a for a, name in artists if name in artist_names])

        self._refresh_history()
        self.refreshing = False
        self.emit('changed')
        return GLib.SOURCE_REMOVE

    def _refresh_history(self):
        recent = {}
        totals = defaultdict(int)
        heard = defaultdict(float)
        plays = defaultdict(float)
        album_keys = []
        listens = array('d')
        starts = array('d')
        now = time.time()
        current = self._player.props.current_song
        current_url = current.url if current is not None else None
        for watch in self._watches.values():
            album = watch.album
            if album is None:
                continue
            # The playback queue may share the Grilo media with a library
            # song. Its last-played tag can change before Tracker echoes it.
            if watch.url == self._last_url or watch.url == current_url:
                watch.read_history()
            key = id(album)
            started = self._history.get(watch.url, 0)
            stamp = watch.played
            count = watch.count
            confirmed = count > 0 or stamp != 0
            # A quick start/skip is weaker than a registered listen.
            coverage = 1. if confirmed else START_WEIGHT if started else 0.
            totals[key] += 1
            heard[key] += coverage
            plays[key] += max(count, coverage)
            latest = max(stamp, started)
            if latest:
                album_keys.append(key)
                listens.append(stamp)
                starts.append(started)
                old = recent.get(key, (0, album))
                recent[key] = (max(latest, old[0]), album)
        self._last_url = current_url
        recency = defaultdict(float)
        for key, penalty in zip(album_keys, recency_scores(listens, starts, now)):
            recency[key] += penalty
        ordered = sorted(
            recent.values(), key=lambda item: item[0], reverse=True)
        sync_store(self.recent_albums, [album for _, album in ordered[:12]])

        def discovery_rank(key):
            # Compare coverage and plays per available track so a long album
            # is not penalized just for having more tracks than a single.
            score = album_score(heard[key] / totals[key],
                                recency[key] / totals[key])
            return score, plays[key] / totals[key], self._albums[key][1]

        # Use the already loaded song metadata, never open every album's lazy
        # disc model. Albums with no indexed tracks are not candidates yet.
        keys = nsmallest(8, totals, key=discovery_rank)
        sync_store(self.discovery_albums, [self._albums[key][0] for key in keys])

    def close(self):
        if self._pending:
            GLib.source_remove(self._pending)
            self._pending = 0
        for source, handler in self._handlers:
            if source.handler_is_connected(handler):
                source.disconnect(handler)
        for watch in self._watches.values():
            watch.song.disconnect(watch.handler)
        self._handlers.clear()
        self._watches.clear()
        self._albums.clear()
        self._stars.clear()
