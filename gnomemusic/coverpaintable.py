# Copyright 2022 The GNOME Music developers
#
# GNOME Music is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation; either version 2 of the License, or
# (at your option) any later version.
#
# GNOME Music is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License along
# with GNOME Music; if not, write to the Free Software Foundation, Inc.,
# 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.
#
# The GNOME Music authors hereby grant permission for non-GPL compatible
# GStreamer plugins to be used and distributed together with GStreamer
# and GNOME Music.  This permission is above and beyond the permissions
# granted by the GPL license by which GNOME Music is covered.  If you
# modify this code, you may extend this exception to your version of the
# code, but you are not obligated to do so.  If you do not wish to do so,
# delete this exception statement from your version.

from __future__ import annotations
from typing import Optional, Union
import typing
import weakref

import gi
gi.require_versions({"Gdk": "4.0", "Gtk": "4.0", "Gsk": "4.0"})
from gi.repository import Adw, Gsk, Gtk, GObject, Graphene, Gdk

from gnomemusic.texturecache import TextureCache
from gnomemusic.signals import connect_weak
from gnomemusic.utils import ArtSize, DefaultIconType
if typing.TYPE_CHECKING:
    from gnomemusic.corealbum import CoreAlbum
    from gnomemusic.coreartist import CoreArtist
    from gnomemusic.coresong import CoreSong

if typing.TYPE_CHECKING:
    CoreObject = Union[CoreAlbum, CoreArtist, CoreSong]


class CoverPaintable(GObject.GObject, Gdk.Paintable):
    """An album/artist cover or placeholder

    Provides the full looks. Rounded corners for albums and round for
    artists.
    """

    __gtype_name__ = "CoverPaintable"

    @classmethod
    def new_for_image(
            cls, image: Gtk.Image, art_size: ArtSize,
            icon_type: DefaultIconType) -> CoverPaintable:
        """Keep the Python paintable alive for exactly the image's lifetime."""
        paintable = cls(image, art_size, icon_type)
        image._music_cover = paintable
        image.props.paintable = paintable
        return paintable

    def __init__(
            self, widget: Gtk.Widget, art_size: ArtSize,
            icon_type: DefaultIconType) -> None:
        """Initiliaze CoverPaintable

        :param Gtk.Widget widget: Widget using the cover
        :param ArtSize art_size: Size of the cover
        :param DefaultIconType icon_type: Type of cover
        """
        super().__init__()

        self._art_size = art_size
        self._coreobject: Optional[CoreObject] = None
        self._icon_theme = Gtk.IconTheme.get_for_display(widget.get_display())
        self._icon_type = icon_type
        self._style_manager = Adw.StyleManager.get_default()
        self._texture = None
        self._texture_cache = TextureCache()
        self._thumbnail_id = 0
        self._widget = weakref.ref(widget)

        connect_weak(
            self._style_manager, "notify::dark", self._on_dark_changed)
        connect_weak(self._texture_cache, "texture", self._on_texture_cache)
        connect_weak(widget, "notify::scale-factor", self._on_scale_changed)
        weakref.finalize(
            self, self._texture_cache.clear_pending_lookup_callback)

    def do_snapshot(self, snapshot: Gtk.Snapshot, w: int, h: int) -> None:
        if self._icon_type == DefaultIconType.ARTIST:
            radius = 90.0
        elif self._art_size == ArtSize.SIDEBAR:
            radius = 3.5
        elif self._art_size in (ArtSize.PLAYER, ArtSize.XSMALL):
            radius = 6.0
        elif self._art_size == ArtSize.SMALL:
            radius = 4.5
        else:
            radius = 9.0

        w_s = w
        h_s = h
        if self._texture is not None:
            ratio = self._texture.get_height() / self._texture.get_width()
            # Scale down the image according to the biggest axis
            if ratio > 1:
                w = int(w / ratio)
            else:
                h = int(h * ratio)

        rect = Graphene.Rect().init((w_s - w) / 2, (h_s - h) / 2, w, h)
        rounded_rect = Gsk.RoundedRect()
        rounded_rect.init_from_rect(rect, radius)
        snapshot.push_rounded_clip(rounded_rect)

        if self._texture is not None:
            snapshot.append_scaled_texture(
                self._texture, Gsk.ScalingFilter.TRILINEAR, rect)
        else:
            sidebar = self._art_size == ArtSize.SIDEBAR
            i_s = .65 if sidebar else 1 / 3
            widget = self._widget()
            icon_pt = self._icon_theme.lookup_icon(
                'music-nav-songs-symbolic' if sidebar else self._icon_type.value,
                None, w * i_s,
                widget.props.scale_factor if widget is not None else 1, 0, 0)

            bg_color = Gdk.RGBA()
            bg_color.parse("rgba(95%, 95%, 95%, 1)")
            if self._style_manager.props.dark:
                bg_color.parse("rgba(30%, 30%, 30%, 1)")

            if sidebar:
                bg_color.parse('#838b9c')
            snapshot.append_color(bg_color, Graphene.Rect().init(0, 0, w, h))
            snapshot.translate(
                Graphene.Point().init(
                    (w / 2) - (w * (i_s / 2)), (h / 2) - (h * (i_s / 2))))
            snapshot.push_opacity(0.7)
            if ((sidebar or self._icon_type == DefaultIconType.RADIO)
                    and widget is not None
                    and isinstance(icon_pt, Gtk.SymbolicPaintable)):
                fg_color = widget.get_color()
                if sidebar:
                    fg_color.parse('#ffffff')
                icon_pt.snapshot_symbolic(
                    snapshot, w * i_s, h * i_s, [fg_color])
            else:
                icon_pt.snapshot(snapshot, w * i_s, h * i_s)
            snapshot.pop()

        snapshot.pop()

    def _on_dark_changed(
            self, style_manager: Adw.StyleManager,
            pspec: GObject.ParamSpecBoolean) -> None:
        if self._texture is not None:
            return

        self.invalidate_contents()

    @GObject.Property(type=object, default=None)
    def coreobject(self) -> Optional[CoreObject]:
        """Get the current core object in use

        :returns: The corrent coreobject
        :rtype: Union[CoreAlbum, CoreArtist, CoreSong] or None
        """
        return self._coreobject

    @coreobject.setter  # type: ignore
    def coreobject(self, coreobject: Optional[CoreObject]) -> None:
        """Update the coreobject used for CoverPaintable

        :param Union[CoreAlbum, CoreArtist, CoreSong] coreobject:
            The coreobject to set
        """
        if coreobject is self._coreobject:
            return

        self._texture_cache.clear_pending_lookup_callback()

        if self._texture:
            self._texture = None
            self.invalidate_contents()

        if self._thumbnail_id != 0:
            self._coreobject.disconnect(self._thumbnail_id)
            self._thumbnail_id = 0

        self._coreobject = coreobject
        if coreobject is None:
            return
        self._thumbnail_id = connect_weak(
            coreobject, "notify::thumbnail", self._on_thumbnail_changed)

        if self._coreobject.props.thumbnail is not None:
            self._on_thumbnail_changed(self._coreobject, None)

    def _on_thumbnail_changed(
            self, coreobject: CoreObject,
            uri: GObject.ParamSpecString) -> None:
        thumbnail_uri = coreobject.props.thumbnail

        if thumbnail_uri == "generic":
            self._texture = None
            self.invalidate_contents()
            return

        widget = self._widget()
        scale = widget.props.scale_factor if widget is not None else 1
        size = max(self._art_size.width, self._art_size.height) * scale
        self._texture_cache.lookup(thumbnail_uri, size)

    def _on_scale_changed(self, widget, pspec):
        if self._coreobject is not None:
            self._on_thumbnail_changed(self._coreobject, None)

    def _on_texture_cache(
            self, texture_cache: TextureCache, texture: Gdk.Texture) -> None:
        self.set_texture(texture)

    def set_texture(self, texture: Optional[Gdk.Texture]) -> None:
        """Display an already decoded image, or the default icon for None."""
        if texture == self._texture:
            return

        self._texture = texture
        self.invalidate_contents()

    @GObject.Property(type=object, flags=GObject.ParamFlags.READWRITE)
    def icon_type(self) -> DefaultIconType:
        """Icon type of the cover

        :returns: The type of the default icon
        :rtype: DefaultIconType
        """
        return self._icon_type

    @icon_type.setter  # type: ignore
    def icon_type(self, value: DefaultIconType) -> None:
        """Set the cover icon type

        :param DefaultIconType value: The default icon type for the
            cover
        """
        self._icon_type = value

        self.invalidate_contents()

    def do_get_flags(self) -> Gdk.PaintableFlags:
        return Gdk.PaintableFlags.SIZE

    def do_get_intrinsic_height(self) -> int:
        return self._art_size.height

    def do_get_intrinsic_width(self) -> int:
        return self._art_size.width
