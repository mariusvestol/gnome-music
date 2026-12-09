# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""Colorful genre tiles using artwork from the local library."""

from gettext import ngettext
import zlib

from gi.repository import GObject, Graphene, Gsk, Gtk, Pango

from gnomemusic.coverpaintable import CoverPaintable
from gnomemusic.signals import connect_weak
from gnomemusic.utils import ArtSize, DefaultIconType


def genre_tone(group):
    return 'genre-tone-{}'.format(zlib.crc32((group.key or '').encode()) % 10)


class GenreCard(Gtk.Button):
    def __init__(self, group, activate):
        super().__init__(css_classes=['genre-card', genre_tone(group)],
                         width_request=170, height_request=172,
                         overflow=Gtk.Overflow.HIDDEN)
        self._group = group
        overlay = Gtk.Overlay()
        words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                        margin_top=16, margin_bottom=16,
                        margin_start=16, margin_end=16)
        title = Gtk.Label(xalign=0, yalign=0, wrap=True, lines=2,
                          ellipsize=Pango.EllipsizeMode.END,
                          max_width_chars=16,
                          css_classes=['genre-card-title'], vexpand=True)
        group.bind_property('name', title, 'label',
                            GObject.BindingFlags.SYNC_CREATE)
        words.append(title)
        self._count = Gtk.Label(xalign=0, halign=Gtk.Align.START,
                                css_classes=['genre-card-count'])
        words.append(self._count)
        overlay.props.child = words
        cover = Gtk.Image(width_request=74, height_request=74, pixel_size=74)
        self._paintable = CoverPaintable.new_for_image(
            cover, ArtSize.SMALL, DefaultIconType.ALBUM)
        artwork = Gtk.Fixed(width_request=80, height_request=80,
                            halign=Gtk.Align.END, valign=Gtk.Align.END,
                            can_target=False)
        artwork.put(cover, 0, 0)
        point = Graphene.Point().init(14, 10)
        artwork.set_child_transform(
            cover, Gsk.Transform.new().translate(point).rotate(18))
        overlay.add_overlay(artwork)
        overlay.set_measure_overlay(artwork, False)
        self.props.child = overlay
        connect_weak(group, 'notify::count', self._refresh)
        for model in (group.albums, group.playlists):
            connect_weak(model, 'items-changed', self._refresh)
        self.connect('clicked', lambda *_: activate(group))
        self._refresh()

    def _refresh(self, *args):
        songs = self._group.props.count
        playlists = len(self._group.playlists)
        if songs or not playlists:
            text = ngettext('%d song', '%d songs', songs) % songs
        else:
            text = ngettext(
                '%d playlist', '%d playlists', playlists) % playlists
        self._count.props.label = text
        self._paintable.props.coreobject = self._group.albums.get_item(0)
        self.props.tooltip_text = self._group.props.name
