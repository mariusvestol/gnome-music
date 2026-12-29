// SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
// One contiguous queue: [history + current][manual][automatic].
// Return a minimal edit in absolute row coordinates. No retained objects,
// allocation or mutation of the live model. See gnomemusic/queueorder.py.
#include <stdint.h>

enum action { APPEND, PLAY_NEXT, MOVE, REMOVE, CLEAR, INSERT };
enum section { INFER = -1, AUTOMATIC, MANUAL };
enum loop { NO_REPEAT, REPEAT_ONE, REPEAT_ALL };

// The same rule drives button availability, preloading and navigation.
// Use a signed result so that -1 cannot collide with a valid row.
int64_t music_queue_step(uint32_t size, uint32_t current, int direction, int loop)
{
    if (current >= size || (direction != 1 && direction != -1)
            || loop < NO_REPEAT || loop > REPEAT_ALL)
        return -1;
    if (loop == REPEAT_ONE)
        return current;
    int64_t next = (int64_t)current + direction;
    if (next >= 0 && next < size)
        return next;
    if (loop == REPEAT_ALL)
        return direction == 1 ? 0 : size - 1;
    return -1;
}

struct edit {
    uint32_t start;
    uint32_t removed;
    uint32_t destination;
    uint32_t manual_count;
    uint32_t promote;
};

int music_queue_plan(int action, uint32_t size, uint32_t first,
                     uint32_t manual, uint32_t source, uint32_t target,
                     int section, struct edit *out)
{
    if (!out || first > size || manual > size - first)
        return 0;

    uint32_t end = first + manual;
    switch (action) {
    case INSERT:
        // Either side of the gap can refer to the same absolute position.
        if (size == UINT32_MAX || target < first || target > size
                || section < AUTOMATIC || section > MANUAL
                || (section == MANUAL ? target > end : target < end))
            return 0;
        *out = (struct edit){target, 0, target, manual + (section == MANUAL), 0};
        return 1;
    case APPEND:
    case PLAY_NEXT: {
        if (size == UINT32_MAX)
            return 0;
        uint32_t at = action == PLAY_NEXT ? first : end;
        *out = (struct edit){at, 0, at, manual + 1, 0};
        return 1;
    }
    case CLEAR:
        if (size == first)
            return 0;
        *out = (struct edit){first, size - first, first, 0, 0};
        return 1;
    case REMOVE:
        if (source < first || source >= size)
            return 0;
        *out = (struct edit){source, 1, source, manual - (source < end), 0};
        return 1;
    case MOVE: {
        if (source < first || source >= size || target < first || target > size
                || section < INFER || section > MANUAL)
            return 0;
        uint32_t was_manual = source < end;
        uint32_t to_manual = section == INFER ? target < end : section == MANUAL;
        // Removing the source shifts the boundary before insertion.
        uint32_t boundary = end - was_manual;
        if ((to_manual && target > boundary) || (!to_manual && target < boundary))
            target = boundary;
        if (target == size)
            target--;
        if (target == source && was_manual == to_manual)
            return 0;
        uint32_t lo = source < target ? source : target;
        uint32_t hi = source > target ? source : target;
        *out = (struct edit){lo, hi - lo + 1, target,
                            manual - was_manual + to_manual,
                            to_manual && !was_manual};
        return 1;
    }
    default:
        return 0;
    }
}
