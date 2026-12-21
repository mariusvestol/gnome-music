# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""Time real queue edits on an in-memory Gio store without playing audio."""

import gc
import logging
import os
from pathlib import Path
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
from gi.repository import Gio, Grl, Gst
from gnomemusic.coresong import CoreSong
from gnomemusic.headless import Library
from gnomemusic.player import Player


def rss():
    gc.collect()
    lines = Path('/proc/self/smaps_rollup').read_text().splitlines()
    return int(next(line.split()[1] for line in lines if line.startswith('Rss:')))


def measure(size):
    if size < 3:
        raise SystemExit('Supply a song count of at least three.')
    core = Library()
    app = SimpleNamespace(props=SimpleNamespace(
        settings=Gio.Settings.new('org.gnome.Music'), coremodel=core,
        coregrilo=None, log=logging.getLogger('queue')))
    player = core.player = Player(app)
    player._loading_source = True
    for i in range(size):
        media = Grl.Media.audio_new()
        media.set_source('test')
        media.set_id(str(i))
        media.set_title(f'Song {i}')
        media.set_url(f'file:///queue-fixture/{i}.mp3')
        song = CoreSong(app, media)
        song.props.state = CoreSong.State.UNPLAYED
        song.props.validation = CoreSong.Validation.SUCCEEDED
        core.playlist.append(song)
    player._loading_source = False
    current = core.playlist[0]
    current.props.state = CoreSong.State.PLAYING
    before = rss()
    changes = []
    core.playlist.connect('items-changed', lambda model, pos, removed, added:
                          changes.append(removed + added))
    samples = []
    for _ in range(17):
        changes.clear()
        start = time.process_time_ns()
        player.enqueue(song)
        player.enqueue(song, play_next=True)
        player.move_queue_song(2, 1)
        player.remove_queue_song(1)
        player.remove_queue_song(1)
        samples.append((time.process_time_ns() - start) / 1e6)
        assert len(core.playlist) == size and core.playlist[0] is current
        assert not player.manual_queue_songs()
    after = rss()
    print(f'{size} songs  {statistics.median(samples):.3f} ms CPU per five edits  '
          f'{sum(changes)} rows removed + added  RSS {before} -> {after} KiB')
    player.close()


if __name__ == '__main__':
    Grl.init(None)
    Gst.init(None)
    measure(int(sys.argv[1]) if len(sys.argv) > 1 else 1434)
