# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""Optional C queue and shuffle operations. Load the library on first use."""

from array import array
from functools import lru_cache
import os
from pathlib import Path


@lru_cache(maxsize=1)
def library():
    if os.environ.get('MUSIC_DISABLE_NATIVE') == '1':
        return None

    root = Path(__file__).resolve().parents[1]
    sources = [root / 'native' / name for name in ('freshness.c', 'queue.c')]
    binary = root / '.local-build/music-core.so'
    try:
        built = binary.stat().st_mtime_ns
        if any(built < source.stat().st_mtime_ns for source in sources):
            return None
        import ctypes as c
        if array('I').itemsize != c.sizeof(c.c_uint32):
            return None
        lib = c.CDLL(str(binary))
        doubles = c.POINTER(c.c_double)
        indices = c.POINTER(c.c_uint32)
        lib.music_recency.argtypes = [
            c.c_size_t, doubles, doubles, c.c_double, c.c_double,
            c.c_double, c.c_double]
        lib.music_recency.restype = None
        lib.music_shuffle.argtypes = [
            c.c_uint32, doubles, c.c_uint64, c.c_uint, doubles, c.c_size_t,
            indices, indices]
        lib.music_shuffle.restype = None

        class QueueEdit(c.Structure):
            _fields_ = [(name, c.c_uint32) for name in (
                'start', 'removed', 'destination', 'manual_count', 'promote')]

        lib.QueueEdit = QueueEdit
        lib.music_queue_plan.argtypes = [
            c.c_int, c.c_uint32, c.c_uint32, c.c_uint32, c.c_uint32,
            c.c_uint32, c.c_int, c.POINTER(QueueEdit)]
        lib.music_queue_plan.restype = c.c_int
        lib.music_queue_step.argtypes = [c.c_uint32, c.c_uint32, c.c_int, c.c_int]
        lib.music_queue_step.restype = c.c_int64
        return lib
    except (OSError, ImportError, AttributeError):
        # An unbuilt checkout, a different architecture or an older ABI.
        return None


def penalties(played, started, now, listen_half_life, start_half_life, weight):
    """Consume two private arrays and reuse the first for the scores."""
    import ctypes as c
    n = len(played)
    if (not n or len(started) != n or played.typecode != 'd'
            or started.typecode != 'd'):
        raise ValueError('Expected two nonempty double arrays of the same length')
    library().music_recency(
        n, c.c_double.from_buffer(played), c.c_double.from_buffer(started),
        now, listen_half_life, start_half_life, weight)
    return played


def permutation(scores, seed, attempts, weights):
    import ctypes as c
    if not isinstance(scores, array) or scores.typecode != 'd':
        scores = array('d', scores)
    n = len(scores)
    if not 0 < n <= 0xffffffff or not 1 <= attempts <= 8:
        raise ValueError('Invalid shuffle size or number of attempts')
    # Avoid creating a new ctypes array class for each queue length.
    result = array('I', [0]) * n
    scratch = array('I', [0]) * n
    library().music_shuffle(
        n, c.c_double.from_buffer(scores), seed, attempts,
        (c.c_double * len(weights))(*weights), len(weights),
        c.c_uint32.from_buffer(scratch), c.c_uint32.from_buffer(result))
    return result
