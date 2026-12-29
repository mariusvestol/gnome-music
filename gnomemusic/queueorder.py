# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""Queue edit plans shared by the terminal and the desktop."""

from enum import IntEnum
from typing import NamedTuple

from gnomemusic import _native


class Action(IntEnum):
    # ABI of native/queue.c
    APPEND = 0
    PLAY_NEXT = 1
    MOVE = 2
    REMOVE = 3
    CLEAR = 4
    INSERT = 5


class Edit(NamedTuple):
    start: int
    removed: int
    destination: int
    manual_count: int
    promote: bool


def step(size, current, direction, loop):
    """Select an adjacent occurrence using RepeatMode.loop, or -1 at the end."""
    if (not 0 <= current < size <= 0xffffffff or direction not in (-1, 1)
            or loop not in (0, 1, 2)):
        return -1
    lib = _native.library()
    if lib is not None:
        return lib.music_queue_step(size, current, direction, loop)
    if loop == 1:
        return current
    index = current + direction
    if loop == 2:
        return index % size
    return index if 0 <= index < size else -1


def plan(action, size, first, count, source=0, target=0, manual=None):
    """Return a splice for the editable tail, or None for stale/no-op edits.

    first is the first upcoming position. The gap accepts a drop at size.
    Validate before ctypes can truncate negative or oversized indices.
    """
    if (not 0 <= first <= size <= 0xffffffff or not 0 <= count <= size - first
            or not 0 <= source <= size or not 0 <= target <= size):
        return None
    lib = _native.library()
    if lib is not None:
        result = lib.QueueEdit()
        section = -1 if manual is None else int(manual)
        if lib.music_queue_plan(action, size, first, count, source, target,
                                section, result):
            return Edit(result.start, result.removed, result.destination,
                        result.manual_count, bool(result.promote))
        return None
    return _python_plan(action, size, first, count, source, target, manual)


def _python_plan(action, size, first, count, source, target, manual):
    """Equivalent rules for a checkout without a working C compiler."""
    end = first + count
    if action in (Action.APPEND, Action.PLAY_NEXT):
        position = first if action == Action.PLAY_NEXT else end
        if size < 0xffffffff:
            return Edit(position, 0, position, count + 1, False)
    elif action == Action.INSERT:
        if (size < 0xffffffff and manual is not None
                and (first <= target <= end if manual else end <= target <= size)):
            return Edit(target, 0, target, count + manual, False)
    elif action == Action.CLEAR:
        if size > first:
            return Edit(first, size - first, first, 0, False)
    elif first <= source < size:
        was_manual = source < end
        if action == Action.REMOVE:
            return Edit(source, 1, source, count - was_manual, False)
        if action == Action.MOVE and target >= first:
            if manual is None:
                manual = target < end
            boundary = end - was_manual
            target = min(target, boundary) if manual else max(target, boundary)
            target = min(target, size - 1)
            if target != source or manual != was_manual:
                return Edit(min(source, target), abs(source - target) + 1,
                            target, count - was_manual + manual,
                            manual and not was_manual)
    return None
