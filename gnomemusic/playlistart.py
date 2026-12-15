# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""App-owned, bounded playlist thumbnails; no changes to original images."""

from pathlib import Path
from uuid import uuid4

from gi.repository import Adw, Gio, GLib, GObject, Gtk

from gnomemusic.audiobookart import read_cover
from gnomemusic.coverpaintable import CoverPaintable
from gnomemusic.librarybrowse import LibraryBrowse
from gnomemusic.signals import connect_weak
from gnomemusic.utils import ArtSize, DefaultIconType

BUILTIN_COVERS = {
    'MOST_PLAYED': 'most-played',
    'NEVER_PLAYED': 'never-played',
    'RECENTLY_PLAYED': 'recently-played',
    'RECENTLY_ADDED': 'recently-added',
    'FAVORITES': 'favorites',
    'INSUFFICIENT_TAGGED': 'insufficient-tagged',
}


def cover_folder():
    return Path(GLib.get_user_data_dir()) / 'gnome-music-mod/playlist-covers'


def custom_cover_uri(settings, playlist):
    return settings.get_value('playlist-covers').unpack().get(
        LibraryBrowse.playlist_key(playlist))


def cover_uri(settings, playlist, dark=False):
    custom = custom_cover_uri(settings, playlist)
    if custom:
        return custom
    name = BUILTIN_COVERS.get(playlist.props.tag_text)
    if playlist.props.is_smart and name:
        mode = 'dark' if dark else 'light'
        return f'resource:///org/gnome/Music/covers/{name}-{mode}.svg'
    return 'generic'


def _remove_owned(uri):
    if not uri or uri == 'generic':
        return
    path = Gio.File.new_for_uri(uri).get_path()
    if path and Path(path).parent == cover_folder():
        Path(path).unlink(missing_ok=True)


def set_cover(settings, playlist, uri):
    saved = settings.get_value('playlist-covers').unpack()
    key = LibraryBrowse.playlist_key(playlist)
    previous = saved.pop(key, None)
    if uri:
        saved[key] = uri
    if not settings.set_value('playlist-covers', GLib.Variant('a{ss}', saved)):
        raise OSError('Could not save playlist cover')
    if previous != uri:
        try:
            _remove_owned(previous)
        except OSError:
            pass


def import_cover(settings, playlist, path, callback):
    """Decode and save off the UI thread, then publish on the main loop."""
    cancel = Gio.Cancellable()
    result = []

    def worker(task, source, data, cancellable):
        target = None
        try:
            pixbuf = read_cover(path, 512, cancellable)
            if pixbuf is None or cancellable.is_cancelled():
                raise ValueError('Unreadable or oversized image')
            width, height = pixbuf.get_width(), pixbuf.get_height()
            side = min(width, height)
            square = pixbuf.new_subpixbuf(
                (width - side) // 2, (height - side) // 2, side, side)
            folder = cover_folder()
            folder.mkdir(parents=True, exist_ok=True)
            target = folder / (uuid4().hex + '.png')
            square.savev(str(target), 'png', [], [])
            result.append(target.as_uri())
        except (OSError, ValueError, GLib.Error):
            if target is not None:
                target.unlink(missing_ok=True)
        finally:
            task.return_boolean(True)

    def complete(source, task, data):
        uri = result.pop() if result else None
        success = False
        if uri:
            try:
                if not cancel.is_cancelled():
                    set_cover(settings, playlist, uri)
                    success = True
                else:
                    _remove_owned(uri)
            except (OSError, GLib.Error):
                _remove_owned(uri)
        callback(success)

    Gio.Task.new(None, cancel, complete, None).run_in_thread(worker)
    return cancel


class _Artwork(GObject.Object):
    thumbnail = GObject.Property(type=str, default='generic')


class BuiltinCover(Gtk.Image):
    """Theme-aware local artwork, decoded only while it is visible."""

    def __init__(self, name, size=ArtSize.MEDIUM):
        super().__init__(width_request=size.width, height_request=size.height)
        self._name = name
        self._art = _Artwork()
        self._style = Adw.StyleManager.get_default()
        self._size = size
        CoverPaintable.new_for_image(self, size, DefaultIconType.PLAYLIST)
        connect_weak(self._style, 'notify::dark', self._refresh)

    def set_art_size(self, size):
        if size == self._size:
            return
        self._size = size
        self.set_size_request(size.width, size.height)
        CoverPaintable.new_for_image(self, size, DefaultIconType.PLAYLIST)
        self._refresh()

    def _cover_uri(self):
        mode = 'dark' if self._style.props.dark else 'light'
        return f'resource:///org/gnome/Music/covers/{self._name}-{mode}.svg'

    def do_map(self):
        Gtk.Image.do_map(self)
        self._refresh()

    def do_unmap(self):
        self.props.paintable.props.coreobject = None
        Gtk.Image.do_unmap(self)

    def _refresh(self, *args):
        if self.get_mapped():
            uri = self._cover_uri()
            if uri != self._art.props.thumbnail:
                # Cancel an old decode before publishing a replacement or
                # placeholder, so a late result cannot restore removed art.
                self.props.paintable.props.coreobject = None
                self._art.props.thumbnail = uri
            self.props.paintable.props.coreobject = self._art


class PlaylistCover(BuiltinCover):
    def __init__(self, settings, playlist, size=ArtSize.MEDIUM):
        self._settings = settings
        self._playlist = playlist
        super().__init__(None, size)
        connect_weak(settings, 'changed::playlist-covers', self._refresh)

    def _cover_uri(self):
        return cover_uri(
            self._settings, self._playlist, self._style.props.dark)
