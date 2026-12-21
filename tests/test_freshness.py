"""Offline freshness scoring and bounded, non-destructive shuffle selection."""
from array import array
from collections import Counter
import os
import random
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from gnomemusic import _native
from gnomemusic.freshness import (
    LISTEN_HALF_LIFE, START_HALF_LIFE, START_WEIGHT, album_score,
    fresh_shuffle, recency_penalty, song_penalty)
from gnomemusic.recency import recency_scores, song_penalties


class FreshnessTests(unittest.TestCase):
    def test_recency_fades_and_starts_are_weaker_than_listens(self):
        now = 2_000_000_000
        self.assertEqual(recency_penalty(now=now), 0)
        self.assertEqual(recency_penalty(now, now=now), 1)
        self.assertEqual(recency_penalty(last_started=now, now=now), START_WEIGHT)
        self.assertAlmostEqual(recency_penalty(now-LISTEN_HALF_LIFE, now=now), .5)
        self.assertAlmostEqual(recency_penalty(last_started=now-START_HALF_LIFE,
                                              now=now), START_WEIGHT / 2)
        self.assertLess(recency_penalty(now-30*86400, now=now), .002)
        self.assertEqual(recency_penalty(now+86400, now=now), 1)
        self.assertEqual(recency_penalty(-1, -1, now=now), 0)

    def test_song_score_combines_existing_confirmed_history_and_url_starts(self):
        now = 2_000_000_000
        song = SimpleNamespace(props=SimpleNamespace(
            url='file:///song', last_played=None))
        starts = {'file:///song': now}
        self.assertEqual(song_penalty(song, starts, now), START_WEIGHT)
        song.props.last_played = SimpleNamespace(to_unix=lambda: now)
        self.assertEqual(song_penalty(song, starts, now), 1)
        self.assertEqual(starts, {'file:///song': now})

    def test_shuffle_preserves_every_occurrence_without_mutating_input(self):
        first, second = object(), object()
        songs = [first, second, first]
        for seed in range(10):
            result = fresh_shuffle(songs, [1, 0, 1], random.Random(seed))
            self.assertEqual(Counter(map(id, result)), Counter(map(id, songs)))
        self.assertEqual(songs, [first, second, first])
        self.assertEqual(fresh_shuffle([], []), [])
        self.assertEqual(fresh_shuffle([first], [1]), [first])

    def test_selection_reduces_recent_tracks_in_opening_without_excluding_them(self):
        songs = list(range(60))
        penalties = [1.] * 20 + [0.] * 40
        selected_recent = random_recent = 0
        for seed in range(100):
            plain = songs.copy()
            random.Random(seed).shuffle(plain)
            fresh = fresh_shuffle(songs, penalties, random.Random(seed))
            random_recent += sum(song < 20 for song in plain[:8])
            selected_recent += sum(song < 20 for song in fresh[:8])
            self.assertEqual(sorted(fresh), songs)
        self.assertLess(selected_recent, random_recent * .7)

    def test_unknown_history_stays_random_and_new_runs_do_not_reuse_order(self):
        songs = list(range(33))
        rng = random.Random(120)
        orders = [tuple(fresh_shuffle(songs, [0.] * 33, rng)) for _ in range(6)]
        self.assertEqual(len(set(orders)), 6)
        self.assertTrue(all(sorted(order) == songs for order in orders))

    def test_old_history_loses_its_bias_and_brief_starts_have_less_effect(self):
        now = 2_000_000_000
        songs = list(range(60))
        recent = recency_penalty(now, now=now)
        brief = recency_penalty(last_started=now, now=now)
        old = recency_penalty(now-30*86400, now=now)
        opening_counts = []
        for penalty in (recent, brief, old):
            count = 0
            for seed in range(100):
                result = fresh_shuffle(songs, [penalty]*20 + [0.]*40,
                                       random.Random(seed))
                count += sum(song < 20 for song in result[:8])
                if penalty == old:
                    plain = songs.copy()
                    random.Random(seed).shuffle(plain)
                    self.assertEqual(result, plain)
            opening_counts.append(count)
        self.assertLess(opening_counts[0], opening_counts[1])
        self.assertLess(opening_counts[1], opening_counts[2])

    def test_equal_scores_need_one_candidate_and_mixed_scores_are_bounded(self):
        class CountingRandom(random.Random):
            calls = 0

            def shuffle(self, values):
                self.calls += 1
                super().shuffle(values)

        rng = CountingRandom(42)
        fresh_shuffle(list(range(20)), [0.] * 20, rng)
        self.assertEqual(rng.calls, 1)
        fresh_shuffle(list(range(20)), [0., 1.] * 10, rng)
        self.assertEqual(rng.calls, 9)

    def test_album_recency_is_averaged_over_available_tracks(self):
        # One recent listen out of ten does not hide nine unexplored tracks.
        self.assertLess(album_score(.1, .1), album_score(.5, 0))
        # Similar coverage favors the album that has had time away.
        self.assertLess(album_score(.6, 0), album_score(.5, .5))

    def test_native_disabled_or_missing_uses_python(self):
        self.addCleanup(_native.library.cache_clear)
        for reason, flag, error in [('disabled', '1', AssertionError),
                                    ('missing', '0', FileNotFoundError)]:
            with self.subTest(reason=reason), \
                    patch.dict(os.environ, MUSIC_DISABLE_NATIVE=flag), \
                    patch('gnomemusic._native.Path.stat', side_effect=error):
                _native.library.cache_clear()
                self.assertIsNone(_native.library())
                scores = recency_scores(array('d', [0, 1]), array('d', [1, 0]), 1)
                self.assertEqual(list(scores), [START_WEIGHT, 1.])
                self.assertCountEqual(fresh_shuffle(['a', 'b'], scores), ['a', 'b'])

    def test_score_and_shuffle_reject_mismatched_inputs(self):
        with self.assertRaises(ValueError):
            recency_scores(array('d', [123]), array('d'), 500)
        with self.assertRaises(ValueError):
            fresh_shuffle([1], [])


class NativeFreshnessTests(unittest.TestCase):
    def setUp(self):
        if _native.library() is None:
            self.skipTest('Build the optional library with ./run-local --build-only')

    def test_batched_scores_match_python_for_clock_skew_and_old_history(self):
        now = 2_000_000_000.125
        values = [-1, 0, 1, now - 30 * 86400, now - LISTEN_HALF_LIFE,
                  now - START_HALF_LIFE, now - 0.5, now, now + 86400]
        pairs = [(a, b) for a in values for b in values]
        played, started = (array('d', values) for values in zip(*pairs))
        result = recency_scores(played, started, now)
        self.assertIs(result, played)
        self.assertEqual(list(started), [b for _, b in pairs])
        for (a, b), actual in zip(pairs, result):
            self.assertAlmostEqual(actual, recency_penalty(a, b, now), places=14)

    def test_player_uses_native_scores_and_keeps_duplicate_occurrences(self):
        song = SimpleNamespace(url='file:///a', last_played=None)
        other = SimpleNamespace(url='file:///b', last_played=SimpleNamespace(
            to_unix=lambda: 500))
        songs = [song, other, song]
        starts = {song.url: 500}
        with patch.object(_native, 'penalties', wraps=_native.penalties) as scores, \
                patch.object(_native, 'permutation', wraps=_native.permutation) as mix:
            penalties = song_penalties(songs, starts, 500)
            self.assertEqual(list(penalties), [START_WEIGHT, 1., START_WEIGHT])
            order = fresh_shuffle(songs, penalties)
            self.assertEqual(Counter(map(id, songs)), Counter(map(id, order)))
            self.assertEqual(songs, [song, other, song])
            scores.assert_called_once()
            self.assertEqual(mix.call_args.args[2], 8)
            fresh_shuffle(songs, [1.] * 3)
            self.assertEqual(mix.call_args.args[2], 1)
            fresh_shuffle(songs, [0., 0.001, 0.])
            self.assertEqual(mix.call_args.args[2], 1)

    def test_shuffle_boundaries_and_repeated_calls(self):
        for n in [2, 3, 33, 63, 64, 65, 1434, 10000]:
            with self.subTest(n=n):
                songs = list(range(n))
                with patch('gnomemusic.freshness.random.getrandbits', return_value=0):
                    result = fresh_shuffle(songs, [0.] * n)
                    self.assertEqual(result, fresh_shuffle(songs, [0.] * n))
                self.assertEqual(sorted(result), songs)

    def test_native_selection_favors_fresh_openings_without_exclusion(self):
        songs = list(range(60))
        counts = []
        for penalty in [0., START_WEIGHT, 1.]:
            orders = set()
            with patch('gnomemusic.freshness.random.getrandbits', side_effect=range(100)):
                for _ in range(100):
                    order = fresh_shuffle(songs, [penalty] * 20 + [0.] * 40)
                    self.assertEqual(sorted(order), songs)
                    orders.add(tuple(order))
            self.assertEqual(len(orders), 100)
            counts.append(sum(i < 20 for order in orders for i in order[:8]))
        self.assertGreater(counts[0], counts[1])
        self.assertGreater(counts[1], counts[2])
        self.assertLess(counts[2], .7 * counts[0])
