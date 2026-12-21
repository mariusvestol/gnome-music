# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""The playback and library models needed before a desktop window exists."""

from gi.repository import Gio

from gnomemusic.coregrilo import CoreGrilo
from gnomemusic.coresong import CoreSong
from gnomemusic.freshness import remember_start
from gnomemusic.grilowrappers.grltrackerplaylists import Playlist
from gnomemusic.mpris import MPRIS
from gnomemusic.musiclogger import MusicLogger
from gnomemusic.notificationmanager import NotificationManager
from gnomemusic.pauseonsuspend import PauseOnSuspend
from gnomemusic.player import Player, PlayerPlaylist


class Library:
    """The desktop wraps these same stores in filters and sorted views."""

    recent_playlist = user_playlists_filter = None

    def __init__(self):
        self.songs = Gio.ListStore.new(CoreSong)
        self.playlists = Gio.ListStore.new(Playlist)
        self.playlist = self.playlist_sort = Gio.ListStore.new(CoreSong)
        self._selection = None

    @property
    def props(self):
        return self

    def detach_playback_queue(self):
        self._selection = None

    @property
    def active_core_object(self):
        return self._selection

    @active_core_object.setter
    def active_core_object(self, snapshot):
        self.player._on_source_loading(self)
        self._selection = snapshot
        self.playlist.splice(0, len(self.playlist), list(snapshot))
        self.player._on_source_loaded(self, PlayerPlaylist.Type.SNAPSHOT)


class Headless:
    window = None
    want_art = False

    def __init__(self, application_id):
        self.application_id = application_id
        self.log = MusicLogger()
        self.notificationmanager = NotificationManager(None)
        self.coremodel = Library()
        self.settings = Gio.Settings.new('org.gnome.Music')
        self.coregrilo = CoreGrilo(self, desktop=False)
        self.player = self.coremodel.player = Player(self)
        self.history_handler = self.player.connect('song-changed', self._remember)
        PauseOnSuspend(self.player)
        self.mpris = MPRIS(self)

    def _remember(self, player):
        song = player.props.current_song
        if song is not None and song.props.url:
            remember_start(self.settings, song.props.url)

    @property
    def props(self):
        return self

    def report_missing_plugins(self, messages):
        self.log.warning("Missing an audio codec. Open Music to install it.")
