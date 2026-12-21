# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""Measure shuffle including CoreSong history reads, without user data or audio."""

import gc
import os
from pathlib import Path
import random
import statistics
import sys
import time
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ['GSETTINGS_SCHEMA_DIR'] = str(ROOT / '.local-build')
os.environ['GSETTINGS_BACKEND'] = 'memory'

import gi
gi.require_versions({'Grl': '0.3', 'Gst': '1.0', 'Tracker': '3.0'})
from gi.repository import Gio, GLib, Grl, Gst
from gnomemusic import _native
from gnomemusic.coresong import CoreSong
from gnomemusic.player import Player


def fixture(size):
    app = SimpleNamespace(props=SimpleNamespace(coregrilo=None))
    settings = Gio.Settings.new('org.gnome.Music')
    now = int(time.time())
    songs, starts = [], []
    for i in range(size):
        media = Grl.Media.audio_new()
        media.set_source('test')
        media.set_id(str(i))
        media.set_title(f'Song {i}')
        media.set_artist(f'Artist {i % 30}')
        media.set_album(f'Album {i // 8}')
        url = f'file:///shuffle-fixture/{i:08d}.mp3'
        media.set_url(url)
        if i % 3 == 0:
            media.set_last_played(GLib.DateTime.new_from_unix_utc(now - i * 1500))
            media.set_play_count(1 + i % 8)
        if i < 100:
            starts.append((url, now - i * 80))
        songs.append(CoreSong(app, media))
    settings.set_value('recently-played', GLib.Variant('a(sx)', starts))
    return SimpleNamespace(_settings=settings), songs


def rss():
    gc.collect()
    lines = Path('/proc/self/smaps_rollup').read_text().splitlines()
    return int(next(line.split()[1] for line in lines if line.startswith('Rss:')))


def measure(size):
    if size < 2:
        raise SystemExit('Supply a song count of at least two.')
    player, songs = fixture(size)
    random.seed(13)
    before = rss()
    order = Player._fresh_order(player, songs)
    assert sorted(map(id, order)) == sorted(map(id, songs))
    del order
    samples = []
    loops = max(1, 4000 // size)
    for _ in range(17):
        start = time.process_time_ns()
        for _ in range(loops):
            Player._fresh_order(player, songs)
        samples.append((time.process_time_ns() - start) / loops / 1e6)
    after = rss()
    backend = 'C' if _native.library() else 'Python'
    print(f'{backend}  {size} songs  {statistics.median(samples):.3f} ms CPU  '
          f'RSS {before} -> {after} KiB')


if __name__ == '__main__':
    Grl.init(None)
    Gst.init(None)
    measure(int(sys.argv[1]) if len(sys.argv) > 1 else 1434)
