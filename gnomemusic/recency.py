# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""Batch CoreSong history for the player and the Less Played shelf."""

from array import array

from gnomemusic import _native
from gnomemusic.freshness import (
    LISTEN_HALF_LIFE, START_HALF_LIFE, START_WEIGHT, recency_penalty)


def recency_scores(played, started, now):
    """Replace a temporary buffer of listen times with recency scores."""
    if len(played) != len(started):
        raise ValueError('Each listen needs a corresponding start time')
    if not played:
        return played
    if _native.library() is not None:
        return _native.penalties(played, started, now, LISTEN_HALF_LIFE,
                                 START_HALF_LIFE, START_WEIGHT)
    for i, (listen, start) in enumerate(zip(played, started)):
        played[i] = recency_penalty(listen, start, now)
    return played


def song_penalties(songs, starts, now):
    """Read each CoreSong once. Keep timestamps local to this operation."""
    played = array('d')
    started = array('d')
    for song in songs:
        stamp = song.last_played
        played.append(stamp.to_unix() if stamp is not None else 0)
        started.append(starts.get(song.url, 0))
    return recency_scores(played, started, now)
