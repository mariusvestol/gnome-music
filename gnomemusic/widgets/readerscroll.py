# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""Short, cancellable reader transitions using native frame-clock animation."""

from gi.repository import Adw, Gtk


class ReaderScroll:
    def __init__(self, view, scrolled, rows):
        self._view = view
        self._scrolled = scrolled
        self._rows = rows
        self._adjustment = scrolled.get_vadjustment()
        self._animation = Adw.TimedAnimation.new(
            scrolled, 0., 0., 360,
            Adw.PropertyAnimationTarget.new(self._adjustment, 'value'))
        self._animation.set_easing(Adw.Easing.EASE_OUT_CUBIC)
        self._settle_tick = 0

    def cancel(self):
        """Manual scrolling and hiding must take over immediately."""
        self._animation.pause()
        if self._settle_tick:
            self._view.remove_tick_callback(self._settle_tick)
            self._settle_tick = 0

    def _target(self, position):
        label = self._rows.get(position)
        if label is None or label.get_height() <= 0:
            return None
        valid, bounds = label.compute_bounds(self._scrolled)
        page = self._adjustment.get_page_size()
        if not valid or page <= 0:
            return None
        y = bounds.get_y() + self._adjustment.get_value()
        height = bounds.get_height()
        # Very long passages should begin in view, rather than centering
        # their middle and hiding the opening words.
        target = (y - 16 if height >= page else y + (height - page) / 2)
        return max(self._adjustment.get_lower(), min(
            target, self._adjustment.get_upper() - page))

    def scroll_to(self, position, animate=False):
        self.cancel()
        if position < 0 or not self._view.get_mapped():
            return
        target = self._target(position)
        current = self._adjustment.get_value()
        if (target is not None and animate
                and abs(target - current)
                <= 2 * self._adjustment.get_page_size()):
            if abs(target - current) > .5:
                self._animation.set_value_from(current)
                self._animation.set_value_to(target)
                self._animation.play()
            return
        # Let ListView materialize distant rows first. Its height estimates
        # are not precise enough to center wrapped paragraphs ourselves.
        self._view.scroll_to(position, Gtk.ListScrollFlags.NONE, None)
        attempts = 0

        def settle(widget, clock):
            nonlocal attempts
            attempts += 1
            target = self._target(position)
            if target is not None and attempts > 1:
                self._adjustment.set_value(target)
            if attempts >= 4:
                self._settle_tick = 0
                return False
            return True

        self._settle_tick = self._view.add_tick_callback(settle)
