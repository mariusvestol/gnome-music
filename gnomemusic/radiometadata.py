# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""Optional broadcast text; never owns or changes audio playback.

Set ENABLED to False to disable this feature independently of radio audio.
Only attach() and the returned reader's close() are used by the transport.
"""

from dataclasses import dataclass
import re

import gi
gi.require_version('Gst', '1.0')
from gi.repository import Gst

from gnomemusic.radio import NRJ_FRANCE

ENABLED = True


@dataclass(frozen=True)
class RadioMetadata:
    title: str
    artist: str = ''
    cover: object = None

    @property
    def display(self):
        return ' — '.join(filter(None, (self.artist, self.title)))


def radio_metadata(title, artist=''):
    """Return bounded plain text, or None for NRJ's technical identifiers.

    Keep combined ICY titles intact: their artist/title separator is not
    guaranteed. A title containing numbers or NRJ is not itself an ID.
    """
    def clean(value):
        return ' '.join(''.join(
            c if c.isprintable() else ' ' for c in (value or '')[:512]
        ).split())

    def is_id(value):
        return bool(re.fullmatch(r'nrjaudio_[0-9]+', value, re.IGNORECASE))

    title, artist = clean(title), clean(artist)
    if not title or is_id(title):
        return None
    parts = re.split(r'\s*[-–—]\s*', title)
    if (len(parts) == 2 and all(p.isdecimal() or is_id(p) for p in parts)
            and (not artist or any(is_id(p) for p in parts))):
        return None
    return RadioMetadata(title, '' if is_id(artist) else artist)


def attach(bus, publish, url='', want_art=lambda: True):
    """Observe the existing audio bus only when this feature is enabled."""
    return _MetadataReader(bus, publish, url, want_art) if ENABLED else None


class _MetadataReader:
    def __init__(self, bus, publish, url, want_art):
        self._want_art = want_art
        self._bus = bus
        self._publish = publish
        self._last_raw = None
        self._nrj = url == NRJ_FRANCE.url
        self._lookup = None
        self._handler = bus.connect('message::tag', self._on_tag)

    def close(self):
        """Detach synchronously and release the last title and callback."""
        handler, self._handler = self._handler, 0
        if handler:
            self._bus.disconnect(handler)
        if self._lookup is not None:
            self._lookup.close()
            self._lookup = None
        self._last_raw = self._publish = None

    def _on_lookup(self, metadata):
        if self._handler:
            self._publish(metadata)

    def _on_tag(self, bus, message):
        if not self._handler:
            return
        tags = message.parse_tag()
        if not tags.get_tag_size(Gst.TAG_TITLE):
            # An empty ICY title removes TITLE from the merged audio tags.
            # Station headers and unrelated tag lists do not clear it.
            if (tags.get_scope() != Gst.TagScope.STREAM
                    or not tags.get_tag_size(Gst.TAG_AUDIO_CODEC)):
                return
        _, title = tags.get_string(Gst.TAG_TITLE)
        _, artist = tags.get_string(Gst.TAG_ARTIST)
        raw = ((title or '')[:512], (artist or '')[:512])
        # Codec/bitrate messages can repeat the same title many times.
        if raw != self._last_raw:
            self._last_raw = raw
            metadata = radio_metadata(*raw)
            self._publish(metadata)
            if self._nrj:
                # The provider is optional and lazy: local music, other
                # stations and real inline titles need no HTTP client.
                from gnomemusic.nrjmetadata import NrjMetadata, broadcast_id
                track = broadcast_id(raw[0]) if metadata is None else None
                if track and self._lookup is None:
                    self._lookup = NrjMetadata(self._on_lookup, self._want_art)
                if self._lookup is not None:
                    self._lookup.set_track(track)
