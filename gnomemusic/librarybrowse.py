# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""Live library groupings; these models never own the playback queue."""

from collections import defaultdict
from gettext import gettext as _
from hashlib import blake2b
from heapq import nsmallest
import json
from os import urandom
import re
import time
import unicodedata

from gi.repository import Gio, GLib, GObject

from gnomemusic.corealbum import CoreAlbum
from gnomemusic.coreartist import CoreArtist
from gnomemusic.coresong import CoreSong
from gnomemusic.freshness import START_WEIGHT, album_score, recency_penalty
from gnomemusic.grilowrappers.grltrackerplaylists import Playlist
from gnomemusic.signals import connect_weak, weak_callback


def normalized(text):
    return unicodedata.normalize('NFKC', ' '.join(text.split())).casefold()


def genre_labels(values):
    # Semicolons support multiple labels stored in a single Genre field.
    # Slashes and commas can belong to names (e.g. R&B/Soul), so keep them.
    result = {}
    for value in values:
        for part in re.split(r'[;\x1f]', value or ''):
            name = ' '.join(part.split())
            if name:
                key = normalized(name)
                if key in ('fransk', 'french', 'français'):
                    key, name = 'fransk', 'French'
                result.setdefault(key, name)
    return result


def song_genres(song):
    return genre_labels(song.props.genres or ())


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
        for key in ('playlist-genres', 'custom-genres',
                    'favorite-albums', 'favorite-genres'):
            self._handlers.append((self._settings, connect_weak(
                self._settings, 'changed::' + key, self._schedule)))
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
        if not self._pending:
            self._pending = GLib.timeout_add(100, weak_callback(self.refresh))

    def _metadata_changed(self, song, spec):
        if spec.name in ('genres', 'album', 'album-artist', 'artist',
                         'last-played', 'play-count', 'media', 'favorite'):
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
            album for album in albums if self.album_key(album) in favorites])
        by_key = {}
        by_title = defaultdict(list)
        for album in albums:
            title = normalized(album.props.title)
            by_key[(title, normalized(album.props.artist))] = album
            by_title[title].append(album)

        def album_for(song):
            title = normalized(song.props.album)
            artist = normalized(song.props.album_artist or song.props.artist)
            album = by_key.get((title, artist))
            if album is None and len(by_title[title]) == 1:
                album = by_title[title][0]
            return album

        song_albums = {id(song): album_for(song) for song in songs}
        artists = list(self._core.props.artists_sort)
        for group in self.genres:
            member_albums = {id(song_albums[id(song)]) for song in group.songs
                             if song_albums.get(id(song)) is not None}
            artist_names = set()
            for song in group.songs:
                artist_names.add(normalized(song.props.artist))
                artist_names.add(normalized(song.props.album_artist))
            sync_store(group.albums, [
                a for a in albums if id(a) in member_albums])
            sync_store(group.artists, [
                a for a in artists if normalized(a.props.artist)
                in artist_names])

        recent = {}
        totals = defaultdict(int)
        heard = defaultdict(float)
        plays = defaultdict(float)
        recency = defaultdict(float)
        now = time.time()
        for song in songs:
            started = self._history.get(song.props.url, 0)
            stamp = started
            played = song.props.last_played
            if played is not None:
                stamp = max(stamp, played.to_unix())
            album = song_albums[id(song)]
            if album is not None:
                key = id(album)
                confirmed = song.props.play_count > 0 or played is not None
                # A quick start/skip is weaker than a registered listen. Keep
                # Recently Played's existing start-based history unchanged.
                coverage = 1. if confirmed else START_WEIGHT if started else 0.
                count = max(song.props.play_count, coverage)
                totals[key] += 1
                heard[key] += coverage
                plays[key] += count
                recency[key] += recency_penalty(
                    played.to_unix() if played is not None else 0,
                    started, now)
            if stamp and album is not None:
                old = recent.get(id(album), (0, album))
                recent[id(album)] = (max(stamp, old[0]), album)
        ordered = sorted(
            recent.values(), key=lambda item: item[0], reverse=True)
        sync_store(self.recent_albums, [album for _, album in ordered[:12]])

        def discovery_rank(album):
            key = id(album)
            identity = '{}\0{}'.format(
                normalized(album.props.title), normalized(album.props.artist))
            tie = blake2b(identity.encode(), key=self._discovery_seed,
                          digest_size=8).digest()
            # Compare coverage and plays per available track so a long album
            # is not penalized just for having more tracks than a single.
            score = album_score(heard[key] / totals[key],
                                recency[key] / totals[key])
            return score, plays[key] / totals[key], tie

        # Use the already loaded song metadata, never open every album's lazy
        # disc model. Albums with no indexed tracks are not candidates yet.
        sync_store(self.discovery_albums, nsmallest(
            8, (album for album in albums if totals[id(album)]),
            key=discovery_rank))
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
