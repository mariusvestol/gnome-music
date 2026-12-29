# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""Queue rules on numeric positions, independent of the media and UI models."""

from itertools import product
import unittest
from unittest.mock import patch

from gnomemusic import _native
from gnomemusic.queueorder import Action, Edit, plan, step, _python_plan


class QueueOrderTests(unittest.TestCase):
    def test_protected_prefix_and_stale_positions(self):
        for i in (-1, 0, 1, 8, 2**32 + 2):
            self.assertIsNone(plan(Action.REMOVE, 8, 2, 1, i))
            self.assertIsNone(plan(Action.MOVE, 8, 2, 1, i, 3))
        self.assertIsNone(plan(Action.MOVE, 8, 2, 1, 2, 1))
        self.assertIsNone(plan(Action.MOVE, 8, 2, 1, 2, 9))
        self.assertIsNone(plan(Action.CLEAR, 2, 2, 0))
        self.assertIsNone(plan(Action.APPEND, 2**32 - 1, 1, 1))
        self.assertIsNone(plan(Action.APPEND, 3, 1, 3))

    def test_play_next_append_and_clear(self):
        self.assertEqual(plan(Action.PLAY_NEXT, 8, 2, 3), Edit(2, 0, 2, 4, False))
        self.assertEqual(plan(Action.APPEND, 8, 2, 3), Edit(5, 0, 5, 4, False))
        self.assertEqual(plan(Action.CLEAR, 8, 2, 3), Edit(2, 6, 2, 0, False))
        self.assertEqual(plan(Action.APPEND, 0, 0, 0), Edit(0, 0, 0, 1, False))

    def test_insert_into_either_section_at_the_gap(self):
        self.assertEqual(plan(Action.INSERT, 6, 2, 2, target=4, manual=True),
                         Edit(4, 0, 4, 3, False))
        self.assertEqual(plan(Action.INSERT, 6, 2, 2, target=4, manual=False),
                         Edit(4, 0, 4, 2, False))
        for target, manual in ((1, True), (5, True), (3, False), (7, False)):
            self.assertIsNone(plan(Action.INSERT, 6, 2, 2, target=target,
                                   manual=manual))

    def test_moving_across_gap_preserves_selected_section(self):
        self.assertEqual(plan(Action.MOVE, 6, 2, 2, 5, 2), Edit(2, 4, 2, 3, True))
        self.assertEqual(plan(Action.MOVE, 6, 2, 2, 2, 6), Edit(2, 4, 5, 1, False))
        self.assertIsNone(plan(Action.MOVE, 6, 2, 2, 4, 4))
        self.assertEqual(plan(Action.MOVE, 6, 2, 2, 4, 4, True),
                         Edit(4, 1, 4, 3, True))
        self.assertEqual(plan(Action.MOVE, 6, 2, 2, 3, 3, False),
                         Edit(3, 1, 3, 1, False))

    def test_navigation_boundaries(self):
        for direction in (-1, 1):
            self.assertEqual(step(0, 0, direction, 2), -1)
            self.assertEqual(step(1, 0, direction, 0), -1)
            self.assertEqual(step(1, 0, direction, 2), 0)
            self.assertEqual(step(10, 4, direction, 1), 4)
            self.assertEqual(step(10, 4, direction, 0), 4 + direction)
        self.assertEqual(step(10, 9, 1, 2), 0)
        self.assertEqual(step(10, 0, -1, 2), 9)
        self.assertEqual(step(2**32-1, 0, -1, 2), 2**32-2)

    def test_native_and_python_agree_on_all_small_queues(self):
        if _native.library() is None:
            self.skipTest('Build music-core.so with ./run-local --build-only')
        for n in range(9):
            positions = range(n + 1)
            moves = product(positions, positions, (False, True, None))
            edits = [(op, 0, 0, None)
                     for op in (Action.APPEND, Action.PLAY_NEXT, Action.CLEAR)]
            edits.extend((Action.REMOVE, i, 0, None) for i in positions)
            edits.extend((Action.INSERT, 0, i, manual) for i in positions
                         for manual in (False, True, None))
            edits.extend((Action.MOVE, *move) for move in moves)
            for first in positions:
                for count in range(n - first + 1):
                    for op, i, j, section in edits:
                        args = (op, n, first, count, i, j, section)
                        self.assertEqual(plan(*args), _python_plan(*args), args)

            for position, direction, loop in product(range(n), (-1, 1), range(3)):
                args = (n, position, direction, loop)
                native = step(*args)
                with patch.object(_native, 'library', return_value=None):
                    self.assertEqual(native, step(*args), args)
