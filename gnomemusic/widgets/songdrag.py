# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""Move songs within the Music window without a native drag surface."""

from gi.repository import Gdk, GLib, Graphene, Gtk

from gnomemusic.signals import connect_weak, weak_callback
from gnomemusic.widgets.queuepanel import QueuePanel
from gnomemusic.widgets.songinteraction import song_contents
from gnomemusic.widgets.songwidget import SongWidget


class SongDragOverlay(Gtk.Overlay):
    """One gesture for the list, queue, and the space between them."""

    __gtype_name__ = 'SongDragOverlay'

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._preview = None
        self._source = self._row = self._target = None
        self._scroll_id = 0
        self._gesture = Gtk.GestureDrag(
            button=Gdk.BUTTON_PRIMARY,
            propagation_phase=Gtk.PropagationPhase.CAPTURE)
        for signal, callback in (('drag-begin', self._begin),
                                 ('drag-update', self._update),
                                 ('drag-end', self._end),
                                 ('cancel', self._reset)):
            connect_weak(self._gesture, signal, callback)
        self.add_controller(self._gesture)
        connect_weak(self, 'unmap', self._reset)

    def _begin(self, gesture, x, y):
        picked = self.pick(x, y, Gtk.PickFlags.DEFAULT)
        while picked and picked is not self:
            if isinstance(picked, (Gtk.Button, Gtk.MenuButton, Gtk.Popover)):
                break
            if isinstance(picked, SongWidget):
                self._source = self._row = picked
                break
            entry = getattr(picked, 'queue_entry', None)
            if entry is not None and entry.song is not None:
                self._row, self._source = picked, entry
                break
            picked = picked.get_parent()
        if self._source is None:
            gesture.set_state(Gtk.EventSequenceState.DENIED)
            return
        self._start = x, y

    def _update(self, gesture, dx, dy):
        if self._source is None:
            return
        x, y = self._start
        if self._preview is None:
            if not self.drag_check_threshold(0, 0, int(dx), int(dy)):
                return
            ok, point = self.compute_point(
                self._row, Graphene.Point().init(x, y))
            if not ok or not gesture.set_state(Gtk.EventSequenceState.CLAIMED):
                self._reset()
                return
            self._show_preview(point.x, point.y)
        self._move(x + dx, y + dy)

    def _show_preview(self, x, y):
        # GTK 4.14 can dispatch a Wayland frame callback after destroying
        # a drag icon. Keep the preview in the existing window throughout.
        if isinstance(self._source, SongWidget):
            child = song_contents(self._source.props.coresong)
            child.props.width_request = 272
            x, y = min(x, 240), min(y, 40)
        else:
            image = Gtk.WidgetPaintable.new(self._row).get_current_image()
            child = Gtk.Picture(paintable=image, can_shrink=False)
            self._row.props.opacity = 0.35
        self._offset = x + 8, y + 6
        self._preview = Gtk.Box(css_classes=['song-drag-preview'])
        self._preview.append(child)
        self._layer = Gtk.Fixed(can_target=False, overflow=Gtk.Overflow.HIDDEN)
        self._layer.put(self._preview, 0, 0)
        self.add_overlay(self._layer)
        self._keys = Gtk.EventControllerKey(
            propagation_phase=Gtk.PropagationPhase.CAPTURE)
        self._keys.connect('key-pressed', weak_callback(self._key))
        self.get_root().add_controller(self._keys)

    def _key(self, controller, key, code, state):
        if key != Gdk.KEY_Escape:
            return False
        self._reset()
        return True

    def _move(self, x, y):
        self._pointer = x, y
        self._layer.move(self._preview, x - self._offset[0], y - self._offset[1])
        picked = self._locate_target(x, y)
        self._auto_scroll(picked, x, y)

    def _locate_target(self, x, y):
        picked = self.pick(x, y, Gtk.PickFlags.DEFAULT)
        panel = picked.get_ancestor(QueuePanel) if picked else None
        row = picked.get_ancestor(SongWidget) if picked else None
        if row is not None and not row.can_reorder_from(self._source):
            row = None
        target = panel or row
        if self._target is not target:
            self._clear_target()
            self._target = target
            if row:
                row.add_css_class('playlist-drop')
        if panel:
            _, point = self.compute_point(panel, Graphene.Point().init(x, y))
            self._slot = panel.mark_drop(point.x, point.y)
        return picked if target else None

    def _auto_scroll(self, picked, x, y):
        view = picked.get_ancestor(Gtk.ScrolledWindow) if picked else None
        if view:
            _, point = self.compute_point(view, Graphene.Point().init(x, y))
            speed = max(0, point.y - view.get_height() + 32) - max(0, 32 - point.y)
            if speed:
                self._scroll = view.get_vadjustment(), speed * .45
                if not self._scroll_id:
                    self._scroll_id = self.add_tick_callback(self._tick)
                return
        self._stop_scroll()

    def _tick(self, widget, clock):
        # Rows move under a stationary pointer while scrolling. Keep the
        # insertion line on the row that would receive a drop right now.
        self._locate_target(*self._pointer)
        adjustment, speed = self._scroll
        before = adjustment.get_value()
        adjustment.set_value(before + speed)
        if adjustment.get_value() == before:
            self._scroll_id = 0
            self._scroll = None
            return GLib.SOURCE_REMOVE
        return GLib.SOURCE_CONTINUE

    def _stop_scroll(self):
        if self._scroll_id:
            self.remove_tick_callback(self._scroll_id)
            self._scroll_id = 0
            self._scroll = None

    def _end(self, gesture, dx, dy):
        if self._preview is not None:
            self._move(self._start[0] + dx, self._start[1] + dy)
            source, target = self._source, self._target
            if isinstance(target, QueuePanel):
                target._drop_song(source, *self._slot)
            elif target is not None:
                GLib.idle_add(target.reorder_from, source)
        self._reset()

    def _clear_target(self):
        if isinstance(self._target, QueuePanel):
            self._target.clear_marker()
        elif self._target is not None:
            self._target.remove_css_class('playlist-drop')
        self._target = self._slot = None

    def _reset(self, *args):
        self._stop_scroll()
        self._clear_target()
        if self._preview is not None:
            window = self._keys.get_widget()
            if window is not None:
                window.remove_controller(self._keys)
            self.remove_overlay(self._layer)
            self._keys = self._layer = self._preview = None
            if not isinstance(self._source, SongWidget):
                self._row.props.opacity = 1
        self._source = self._row = None
