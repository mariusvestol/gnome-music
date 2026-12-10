# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""One optional NRJ thumbnail. No disk cache, history or own session.

Set ENABLED to False to keep song information without fetching artwork.
The caller owns the resulting texture; close() cancels outstanding work.
"""

import re
import struct

import gi
gi.require_versions({'Gdk': '4.0', 'GdkPixbuf': '2.0'})
from gi.repository import Gdk, GdkPixbuf, Gio, GLib

from gnomemusic.radiohttp import BoundedRequest

ENABLED = True
BASE_URL = 'https://players.nrjaudio.fm/live-metadata/player/img/105x/'
MAX_BYTES = 64 * 1024
MAX_DIMENSION = 256
SIZE = 105
DEADLINE_MS = 5000


def cover_url(filename):
    # API references are filenames, not arbitrary URLs or filesystem paths.
    if (isinstance(filename, str) and len(filename) <= 180
            and re.fullmatch(r'[A-Za-z0-9_-][A-Za-z0-9_.-]*\.(?:jpe?g|png)',
                             filename, re.IGNORECASE)):
        return BASE_URL + filename
    return None


def thumbnail_dimensions(data):
    """Reject large originals before giving compressed pixels to a decoder."""
    if data.startswith(b'\x89PNG\r\n\x1a\n') and data[12:16] == b'IHDR':
        width, height = struct.unpack('>II', data[16:24])
    elif data.startswith(b'\xff\xd8'):
        offset = 2
        while offset + 4 <= len(data):
            if data[offset] != 255:
                raise ValueError('Invalid JPEG marker')
            offset += 1
            while offset < len(data) and data[offset] == 255:
                offset += 1
            marker = data[offset]
            offset += 1
            length = int.from_bytes(data[offset:offset + 2], 'big')
            if length < 2 or offset + length > len(data):
                raise ValueError('Invalid JPEG segment')
            if marker in (0xc0, 0xc1, 0xc2):
                height, width = struct.unpack(
                    '>HH', data[offset + 3:offset + 7])
                break
            offset += length
        else:
            raise ValueError('No JPEG dimensions')
    else:
        raise ValueError('Not a JPEG or PNG thumbnail')
    if not (0 < width <= MAX_DIMENSION and 0 < height <= MAX_DIMENSION):
        raise ValueError('Image is not a thumbnail')
    return width, height


class RadioArt:
    def __init__(self, session, url, publish):
        self._publish = publish
        self._cancel = Gio.Cancellable()
        self._request = BoundedRequest(
            session, url, MAX_BYTES, DEADLINE_MS, self._on_download)

    def start(self):
        self._request.start()

    def close(self):
        self._publish = None
        self._cancel.cancel()
        if self._request:
            self._request.close()
            self._request = None

    def _on_download(self, body, error):
        self._request = None
        if error or self._publish is None:
            return
        try:
            thumbnail_dimensions(body)
            stream = Gio.MemoryInputStream.new_from_bytes(GLib.Bytes.new(body))
            GdkPixbuf.Pixbuf.new_from_stream_at_scale_async(
                stream, SIZE, SIZE, True, self._cancel,
                self._on_decode, stream)
        except (ValueError, IndexError, struct.error, GLib.Error):
            # Image failure never removes text or changes playback.
            pass

    def _on_decode(self, source, result, stream):
        try:
            pixbuf = GdkPixbuf.Pixbuf.new_from_stream_finish(result)
            if self._publish:
                self._publish(Gdk.Texture.new_for_pixbuf(pixbuf))
        except GLib.Error:
            pass
        finally:
            stream.close_async(GLib.PRIORITY_DEFAULT, None, None)
