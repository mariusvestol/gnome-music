# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""Small, cancellable local covers, owned by their visible widgets."""

import os
from pathlib import Path
import stat
import weakref

import gi
gi.require_versions({'Gdk': '4.0', 'GdkPixbuf': '2.0', 'Gsk': '4.0'})
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, GObject, Graphene, Gsk

from gnomemusic.asyncqueue import AsyncQueue
from gnomemusic.signals import connect_weak

MAX_BYTES = 8 * 1024 * 1024
MAX_PIXELS = 36_000_000
MAX_DIMENSION = 12_000


def read_cover(path, size, cancel):
    """Decode directly to a thumbnail off the UI thread, with bounded input."""
    kind = 'png' if Path(path).suffix.lower() == '.png' else 'jpeg'
    loader = GdkPixbuf.PixbufLoader.new_with_type(kind)
    invalid = False

    def prepared(loader, width, height):
        nonlocal invalid
        invalid = (width <= 0 or height <= 0
                   or max(width, height) > MAX_DIMENSION
                   or width * height > MAX_PIXELS)
        ratio = min(1., size / max(1, width, height))
        loader.set_size(1 if invalid else max(1, round(width * ratio)),
                        1 if invalid else max(1, round(height * ratio)))

    loader.connect('size-prepared', prepared)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
                return None
            total = 0
            while not cancel.is_cancelled():
                chunk = stream.read(64 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_BYTES:
                    return None
                loader.write(chunk)
                if invalid:
                    return None
            loader.close()
            if not cancel.is_cancelled():
                pixbuf = loader.get_pixbuf()
                if pixbuf:
                    return pixbuf.apply_embedded_orientation()
    except (OSError, ValueError, GLib.Error):
        pass
    finally:
        try:
            loader.close()
        except GLib.Error:
            pass
    return None


class CoverRequest(GObject.GObject):
    __gsignals__ = {
        'finished': (GObject.SignalFlags.RUN_FIRST, None, (object,))}

    def __init__(self):
        super().__init__()
        self.cancel = Gio.Cancellable()

    def start(self, path, size):
        result = []

        def worker(task, source, data, cancel):
            try:
                result.append(read_cover(path, size, cancel))
            except (OSError, ValueError, GLib.Error):
                result.append(None)
            finally:
                task.return_boolean(True)

        def complete(source, task, data):
            pixbuf = result.pop() if result else None
            texture = (Gdk.Texture.new_for_pixbuf(pixbuf)
                       if pixbuf and not self.cancel.is_cancelled() else None)
            self.emit('finished', texture)

        Gio.Task.new(None, self.cancel, complete, None).run_in_thread(worker)


class BookCoverPaintable(GObject.GObject, Gdk.Paintable):
    """Round the thumbnail with the same corners as small album covers."""

    def __init__(self, texture, size):
        super().__init__()
        self._texture = texture
        self._size = size

    def do_snapshot(self, snapshot, width, height):
        scale = min(width / self._texture.get_width(),
                    height / self._texture.get_height())
        w = self._texture.get_width() * scale
        h = self._texture.get_height() * scale
        rect = Graphene.Rect().init((width - w) / 2, (height - h) / 2, w, h)
        rounded = Gsk.RoundedRect()
        rounded.init_from_rect(rect, 4.5)
        snapshot.push_rounded_clip(rounded)
        snapshot.append_scaled_texture(
            self._texture, Gsk.ScalingFilter.TRILINEAR, rect)
        snapshot.pop()

    def do_get_flags(self):
        return Gdk.PaintableFlags.SIZE | Gdk.PaintableFlags.CONTENTS

    def do_get_intrinsic_width(self):
        return self._size

    def do_get_intrinsic_height(self):
        return self._size


class BookCover:
    """Attach to an image without retaining hidden textures or polling."""

    _queue = AsyncQueue('Audiobook covers', max_async=2)
    _textures: weakref.WeakValueDictionary[
        tuple[str, str, int], Gdk.Texture] = weakref.WeakValueDictionary()

    def __init__(self, image, size=74, *, frame=None):
        image._audiobook_cover = self
        self._image = weakref.ref(image)
        self._size = size
        self._frame = frame
        self._source = None
        self._request = None
        self._handler = 0
        self._texture = None
        self._paintable = None
        self._loaded = False
        connect_weak(image, 'map', self._load)
        connect_weak(image, 'unmap', self._hide)
        connect_weak(image, 'notify::scale-factor', self._reload)

    def set_book(self, book):
        source = (book.cover, book.cover_version) if book else None
        if source == self._source:
            return
        self._hide()
        self._source = source
        if source is not None:
            self._placeholder()
            self._load()

    def _placeholder(self):
        image = self._image()
        if image is not None:
            if self._frame is not None:
                self._frame.set_texture(None)
                image.props.paintable = self._frame
                image.props.pixel_size = self._size
            else:
                image.set_from_icon_name('audio-x-generic-symbolic')
                image.props.pixel_size = 36
        self._texture = None
        self._paintable = None

    def _hide(self, *args):
        if self._request:
            self._request.cancel.cancel()
            self._queue.queue_remove(self._request)
            self._request.disconnect(self._handler)
            self._request = None
            self._handler = 0
        self._loaded = False
        if self._source is not None:
            self._placeholder()

    def _reload(self, *args):
        self._hide()
        self._load()

    def _load(self, *args):
        image = self._image()
        if (image is None or not image.get_mapped() or not self._source
                or not self._source[0] or self._loaded or self._request):
            return
        size = min(296, self._size * image.get_scale_factor())
        self._key = (*self._source, size)
        texture = self._textures.get(self._key)
        if texture is not None:
            self._show(texture)
            return
        self._request = CoverRequest()
        self._handler = connect_weak(
            self._request, 'finished', self._on_ready)
        self._queue.queue(self._request, self._source[0], size)

    def _on_ready(self, request, texture):
        if request is not self._request:
            return
        request.disconnect(self._handler)
        self._request = None
        self._handler = 0
        if texture is not None:
            self._textures[self._key] = texture
        self._show(texture)

    def _show(self, texture):
        self._loaded = True
        self._texture = texture
        if self._frame is not None:
            self._frame.set_texture(texture)
            self._paintable = self._frame
        else:
            self._paintable = (BookCoverPaintable(texture, self._size)
                               if texture is not None else None)
        image = self._image()
        if image is not None and self._paintable is not None:
            image.set_from_paintable(self._paintable)
            image.props.pixel_size = self._size
