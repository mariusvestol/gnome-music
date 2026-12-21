# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""Optional main-context GStreamer controls. PyGObject owns the decks."""
from functools import lru_cache
import os
from pathlib import Path


@lru_cache(maxsize=1)
def library():
    if os.environ.get('MUSIC_DISABLE_NATIVE') == '1':
        return None
    root = Path(__file__).resolve().parents[1]
    binary = root / '.local-build/music-audio.so'
    try:
        if binary.stat().st_mtime_ns < (root / 'native/audio.c').stat().st_mtime_ns:
            return None
        import ctypes as c
        pointer = c.pythonapi.PyCapsule_GetPointer
        pointer.argtypes = [c.py_object, c.c_char_p]
        pointer.restype = c.c_void_p

        class Object:
            @staticmethod
            def from_param(obj):
                if obj is None:
                    return None
                return c.c_void_p(pointer(obj.__gpointer__, None))

        lib = c.CDLL(str(binary))
        for method, result, args in (
                ('volume', None, [Object, c.c_double, c.c_int]),
                ('fade', None, [Object, c.c_double]),
                ('eq', None, [Object, Object, Object, Object]),
                ('position', c.c_double, [Object]),
                ('seek', c.c_int, [Object, c.c_double, c.c_double, c.c_int]),
                ('watch', c.c_uint, [Object, Object, Object, c.c_double, c.c_double])):
            function = getattr(lib, 'music_audio_' + method)
            function.argtypes = args
            function.restype = result
            setattr(lib, method, function)
        return lib
    except (OSError, ImportError, AttributeError):
        return None
