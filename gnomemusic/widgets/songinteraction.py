# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""Shared song previews and pointer interaction for the library and queue."""

from gi.repository import Gdk, Graphene, Gtk, Pango

from gnomemusic.coverpaintable import CoverPaintable
from gnomemusic.utils import ArtSize, DefaultIconType


def popup_at_pointer(button, widget, x, y):
    """Anchor this opening at the click, leaving normal button clicks alone."""
    menu = button.get_popover()
    ok, point = widget.compute_point(
        menu.get_parent(), Graphene.Point().init(x, y))
    if ok:
        rect = Gdk.Rectangle()
        rect.x, rect.y = round(point.x), round(point.y)
        rect.width = rect.height = 1
        menu.set_pointing_to(rect)

        def reset(popover):
            popover.disconnect(handler)
            popover.set_pointing_to(None)

        handler = menu.connect('closed', reset)
    button.popup()


def song_contents(song):
    box = Gtk.Box(spacing=10, hexpand=True)
    cover = Gtk.Image(pixel_size=40)
    cover.set_size_request(40, 40)
    paintable = CoverPaintable.new_for_image(
        cover, ArtSize.SMALL, DefaultIconType.ALBUM)
    paintable.props.coreobject = song
    box.append(cover)
    labels = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,
                     valign=Gtk.Align.CENTER, hexpand=True, spacing=3)
    title = Gtk.Label(
        label=song.props.title, xalign=0,
        ellipsize=Pango.EllipsizeMode.END, max_width_chars=22)
    title.add_css_class('heading')
    artist = Gtk.Label(
        label=song.props.artist, xalign=0,
        ellipsize=Pango.EllipsizeMode.END, max_width_chars=22)
    artist.add_css_class('dim-label')
    artist.add_css_class('caption')
    labels.append(title)
    labels.append(artist)
    box.append(labels)
    return box


def set_drag_preview(source, drag, child, x, y):
    """Keep the grabbed point under the pointer, including the card padding."""
    card = Gtk.Box(css_classes=['song-drag-preview'])
    card.append(child)
    Gtk.DragIcon.get_for_drag(drag).props.child = card
    drag.set_hotspot(round(x) + 8, round(y) + 6)

    # Some GTK backends send Escape to the window instead of cancelling
    # the drag. Intercept it only for this gesture, before search closes.
    window = source.get_widget().get_root()
    keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)

    def on_key(controller, key, code, state):
        if key != Gdk.KEY_Escape:
            return False
        drag.emit('cancel', Gdk.DragCancelReason.USER_CANCELLED)
        return True

    def cleanup(source, *args):
        window.remove_controller(keys)
        source.disconnect(handler)

    keys.connect('key-pressed', on_key)
    window.add_controller(keys)
    handler = source.connect('drag-end', cleanup)
