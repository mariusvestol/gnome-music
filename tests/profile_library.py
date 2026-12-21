# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""Profile library setup and edits in a fresh process with synthetic songs.

Run ./run-local --build-only first. The desktop case needs a display. Neither
case uses Tracker, real files, listening history, or the audio device.
"""
import gc
import json
import logging
import os
from pathlib import Path
from statistics import median
import sys
import time
from types import SimpleNamespace

start = time.perf_counter()
cpu_start = time.process_time()
root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
os.environ.update(GSETTINGS_BACKEND='memory',
                  GSETTINGS_SCHEMA_DIR=str(root / '.local-build'))
mode = sys.argv[1] if len(sys.argv) > 1 else 'desktop'
desktop = mode == 'desktop'
count = int(sys.argv[2]) if len(sys.argv) > 2 else 1500
if mode not in ('desktop', 'terminal') or count < 10:
    raise SystemExit('Expected desktop or terminal and at least ten songs')

import gi
gi.require_versions({'Grl': '0.3', 'Gst': '1.0', 'Tracker': '3.0'})
from gi.repository import Gio, GLib, GObject, Grl, Gst
Gst.init(None)
Grl.init(None)
if desktop:
    gi.require_versions({'Adw': '1', 'Gtk': '4.0'})
    from gi.repository import Adw
    Adw.init()
    Gio.resources_register(Gio.Resource.load(
        str(root / '.local-build/org.gnome.Music.gresource')))
    from gnomemusic.corealbum import CoreAlbum
    from gnomemusic.coreartist import CoreArtist
    from gnomemusic.coremodel import CoreModel
    from gnomemusic.librarybrowse import LibraryBrowse
    from gnomemusic.search import Search
    from gnomemusic.views.homeview import HomeView
else:
    from gnomemusic.controls import Controls
    from gnomemusic.headless import Library
from gnomemusic.coregrilo import CoreGrilo
from gnomemusic.coresong import CoreSong
from gnomemusic.player import Player


class LocalGrilo(CoreGrilo):
    def __init__(self):
        GObject.Object.__init__(self)
        self._tracker_wrapper = SimpleNamespace(update_tag=lambda *_: None)


def rss():
    gc.collect()
    lines = Path('/proc/self/smaps_rollup').read_text().splitlines()
    return int(next(line.split()[1] for line in lines if line.startswith('Rss:')))


def catalog(revision):
    data = controls.handle(dict(op='catalog', since=revision))
    return data['revision'], len(json.dumps(
        data, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode())


def settle():
    # Include debounced work in CPU time without busy-waiting for the timer.
    context = GLib.MainContext.default()
    while context.pending() or (desktop and library._pending):
        context.iteration(True)


app = SimpleNamespace(props=SimpleNamespace(
    settings=Gio.Settings.new('org.gnome.Music'), coregrilo=LocalGrilo(),
    window=None, log=logging.getLogger('profile'), search=Search() if desktop else None))
core = app.props.coremodel = CoreModel(app) if desktop else Library()
player = app.props.player = Player(app)
if desktop:
    songs = Gio.ListStore.new(CoreSong)
    albums = Gio.ListStore.new(CoreAlbum)
    artists = Gio.ListStore.new(CoreArtist)
    core.props.songs_proxy.append(songs)
    core.props.albums_proxy.append(albums)
    core.props.artists_proxy.append(artists)
else:
    songs = core.songs
for i in range(count):
    media = Grl.Media.audio_new()
    media.set_source('grl-tracker3-source')
    media.set_id(str(i))
    media.set_url(f'file:///fixture/{i}.mp3')
    media.set_title(f'Song {i:05}')
    media.set_album(f'Album {i // 5}')
    media.set_artist(f'Artist {i // 10}')
    media.set_genre(f'Genre {i % 20}')
    songs.append(CoreSong(app, media))
    if desktop and i % 5 == 0:
        album_media = Grl.Media.container_new()
        album_media.set_title(media.get_album())
        album_media.set_artist(media.get_artist())
        album = CoreAlbum(app, album_media)
        album._thumbnail = 'generic'
        albums.append(album)
        if i % 10 == 0:
            artist = CoreArtist(app, album_media)
            artist._thumbnail = 'generic'
            artists.append(artist)

if desktop:
    library = LibraryBrowse(app)
    home = HomeView(app, library)
    model = core.props.playlist
else:
    controls = Controls(app, lambda *_: None)
    revision, initial = catalog(0)
settle()
results = dict(mode=mode, songs=count,
               setup_ms=round(1000 * (time.perf_counter() - start), 1),
               setup_cpu_ms=round(1000 * (time.process_time() - cpu_start), 1),
               rss_kib=rss())
times = []
for i in range(8):
    song = songs[i]
    before = time.process_time_ns()
    song.props.favorite = True
    settle()
    if desktop:
        assert len(library.favorite_songs) == i + 1
    else:
        assert revision != controls._library_revision
        revision, size = catalog(revision)
    times.append((time.process_time_ns() - before) / 1e6)
results['star_cpu_ms'] = round(median(times), 3)
if desktop:
    times = []
    for i in range(8):
        song = songs[i * (count // 8)]
        model.splice(0, len(model), [song])
        song.props.state = CoreSong.State.PLAYING
        before = time.process_time_ns()
        player.emit('song-changed')
        settle()
        assert len(library.recent_albums)
        times.append((time.process_time_ns() - before) / 1e6)
    results['start_song_cpu_ms'] = round(median(times), 3)
    library.close()
else:
    results.update(initial_bytes=initial, star_bytes=size)
    controls.close()
player.close()
print(json.dumps(results))
