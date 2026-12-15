# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""Visible radio artwork: live song, local station image, then radio icon."""

from pathlib import Path
import re
import weakref

from gi.repository import GLib

from gnomemusic.asyncqueue import AsyncQueue
from gnomemusic.audiobookart import CoverRequest
from gnomemusic.coverpaintable import CoverPaintable
from gnomemusic.signals import connect_weak
from gnomemusic.utils import ArtSize, DefaultIconType


def cover_folder():
    return Path(GLib.get_user_data_dir()) / 'gnome-music-mod/radio-covers'


def station_cover_path(station):
    if not station or not re.fullmatch(r'[a-zA-Z0-9_-]+', station.id):
        return None
    folder = cover_folder() / station.id
    for name in ('cover.jpg', 'cover.jpeg', 'cover.png'):
        path = folder / name
        try:
            if path.is_file():
                return path
        except OSError:
            pass
    return None


class RadioCover:
    """Share live textures and load bounded local thumbnails only on demand."""

    _queue = AsyncQueue('Radio station covers', max_async=2)
    _textures: weakref.WeakValueDictionary = weakref.WeakValueDictionary()
    _instances: weakref.WeakSet = weakref.WeakSet()

    def __init__(self, image, player, size=ArtSize.SMALL):
        image._radio_cover = self
        self._image = weakref.ref(image)
        self._player = player
        self._size = size
        self._station = None
        self._source = None
        self._fallback = None
        self._request = None
        self._handler = 0
        self._attempted = False
        self._paintable = CoverPaintable.new_for_image(
            image, size, DefaultIconType.RADIO)
        connect_weak(image, 'map', self._refresh)
        connect_weak(image, 'unmap', self._hide)
        connect_weak(image, 'notify::scale-factor', self._reload)
        connect_weak(player, 'notify::radio-metadata', self._refresh)
        connect_weak(player, 'notify::radio-station', self._refresh)
        self._instances.add(self)

    def set_station(self, station):
        if station == self._station:
            return
        self._hide()
        self._station = station
        self._source = None
        self._refresh()

    def _live_texture(self):
        metadata = self._player.props.radio_metadata
        if (self._station == self._player.props.radio_station
                and metadata is not None):
            return metadata.cover
        return None

    def _cancel_request(self):
        if self._request is not None:
            self._request.cancel.cancel()
            self._queue.queue_remove(self._request)
            self._request.disconnect(self._handler)
            self._request = None
            self._handler = 0
            self._attempted = False

    def _hide(self, *args):
        self._cancel_request()
        self._fallback = None
        self._attempted = False
        self._paintable.set_texture(None)

    def _reload(self, *args):
        self._hide()
        self._refresh()

    def _refresh(self, *args):
        image = self._image()
        if not self._station or image is None or not image.get_mapped():
            return
        self._render()
        if self._live_texture() is not None:
            self._cancel_request()
            return
        if self._attempted:
            return
        self._attempted = True
        path = station_cover_path(self._station)
        try:
            source = (str(path), path.stat().st_mtime_ns) if path else None
        except OSError:
            source = None
        self._publish_source(source)
        if source is None:
            return
        size = min(384, self._size.width * image.get_scale_factor())
        self._key = (*source, size)
        texture = self._textures.get(self._key)
        if texture is not None:
            self._fallback = texture
            self._render()
            return
        self._request = CoverRequest()
        self._handler = connect_weak(
            self._request, 'finished', self._on_ready)
        self._queue.queue(self._request, str(path), size)

    def _publish_source(self, source):
        # A reopened card can discover a logo added while the player bar was
        # already visible. Invalidate that bar's earlier miss (or old image),
        # without a filesystem watcher, polling or sharing full-size images.
        self._source = source
        peers = [cover for cover in self._instances
                 if cover is not self and cover._player is self._player
                 and cover._station == self._station
                 and cover._source != source]
        for cover in peers:
            cover._source = source
            cover._cancel_request()
            cover._fallback = None
            cover._attempted = False
        for cover in peers:
            cover._refresh()

    def _on_ready(self, request, texture):
        if request is not self._request:
            return
        request.disconnect(self._handler)
        self._request = None
        self._handler = 0
        self._fallback = texture
        if texture is not None:
            self._textures[self._key] = texture
        self._render()

    def _render(self):
        image = self._image()
        if self._station and image is not None and image.get_mapped():
            image.props.paintable = self._paintable
            image.props.pixel_size = self._size.width
            self._paintable.set_texture(self._live_texture() or self._fallback)
