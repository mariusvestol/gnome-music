# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""Small, local recency scores shared by shuffle and library discovery."""

import random
import time

from gnomemusic import _native


def remember_start(settings, url):
    """Keep one start time per URL in the same bounded local history."""
    from gi.repository import GLib
    history = dict(settings.get_value('recently-played').unpack())
    history[url] = int(time.time())
    recent = sorted(history.items(), key=lambda item: item[1], reverse=True)[:100]
    settings.set_value('recently-played', GLib.Variant('a(sx)', recent))
    return dict(recent)


LISTEN_HALF_LIFE = 3 * 86400
START_HALF_LIFE = 6 * 3600
START_WEIGHT = 0.15
SHUFFLE_CANDIDATES = 8
# Concentrate on the opening of a session; later tracks remain fully shuffled.
_EARLY_WEIGHTS = tuple(2 ** (-index / 8) for index in range(64))


def recency_penalty(last_played=0, last_started=0, now=None):
    """Return 0..1: confirmed listens matter more than briefly starting a song.

    Missing history is neutral. Future timestamps (e.g. a changed system
    clock) are treated as recent, without producing unbounded scores.
    """
    if now is None:
        now = time.time()

    def decay(stamp, half_life):
        if not stamp or stamp <= 0:
            return 0.
        return 2 ** (-max(0., now - stamp) / half_life)

    return max(decay(last_played, LISTEN_HALF_LIFE),
               START_WEIGHT * decay(last_started, START_HALF_LIFE))


def song_penalty(song, starts, now):
    played = song.props.last_played
    return recency_penalty(
        played.to_unix() if played is not None else 0,
        starts.get(song.props.url, 0), now)


def album_score(heard_fraction, recent_mean):
    """Favor unexplored albums, with a modest, per-track recency penalty."""
    return heard_fraction + 0.35 * recent_mean


def fresh_shuffle(songs, penalties, rng=None):
    """Choose a fresh opening from random permutations, retaining every entry.

    Only references and scores are shuffled. Reuse one candidate buffer and
    keep the best so far; never retain all eight candidates or copy media.
    Equal or old scores need just one shuffle. No history is written here.
    """
    if len(songs) != len(penalties):
        raise ValueError('Each shuffle entry needs a recency score')
    if len(songs) < 2:
        return list(songs)
    # Comparing eight minima would give arbitrarily tiny old scores the same
    # influence as recent ones. Reduce the selection pressure as history ages;
    # brief starts also need fewer candidates than confirmed recent listens.
    strongest = max(penalties)
    count = (1 if min(penalties) == strongest else
             1 + round((SHUFFLE_CANDIDATES - 1) * strongest))
    # Preserve caller-provided RNG semantics (including custom shuffle()).
    if rng is None and len(songs) <= 0xffffffff and _native.library() is not None:
        order = _native.permutation(penalties, random.getrandbits(64), count,
                                    _EARLY_WEIGHTS)
        return [songs[i] for i in order]

    rng = rng if rng is not None else random
    candidate = list(zip(songs, penalties))
    best = []
    best_score = float('inf')
    for _ in range(count):
        rng.shuffle(candidate)
        score = sum(weight * entry[1]
                    for weight, entry in zip(_EARLY_WEIGHTS, candidate))
        if score < best_score:
            best_score = score
            best = candidate.copy()
    return [song for song, _ in best]
