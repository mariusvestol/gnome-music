# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""Short, cancellable reader transitions using native frame-clock animation."""

from gi.repository import Adw, Gtk


class ReaderScroll:
    def __init__(self, view, scrolled, rows):
        self._view = view
        self._scrolled = scrolled
        self._rows = rows
        self._adjustment = scrolled.get_vadjustment()
        self._position = -1
        self._offset = 0.
        self._animation = Adw.TimedAnimation.new(
            scrolled, 0., 1., 360,
            Adw.CallbackAnimationTarget.new(self._animate))
        self._animation.set_easing(Adw.Easing.EASE_OUT_CUBIC)
        self._animation.connect('done', self._animation_done)
        self._settle_tick = 0

    def cancel(self):
        """Manual scrolling and hiding must take over immediately."""
        self._animation.pause()
        self._position = -1
        if self._settle_tick:
            self._view.remove_tick_callback(self._settle_tick)
            self._settle_tick = 0

    def _target(self, position):
        label = self._rows.get(position)
        # ListView keeps old allocations on cached, unmapped rows. Those
        # coordinates do not describe text currently drawn on screen.
        if (label is None or not label.get_mapped()
                or label.get_height() <= 0):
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

    def _animate(self, progress):
        if self._position < 0:
            return
        target = self._target(self._position)
        if target is None:
            self.scroll_to(self._position)
            return
        # GTK revises the scroll origin as it measures wrapped rows. Animate
        # the remaining distance to the actual line, not a stale absolute
        # adjustment value that can send us to an entirely different passage.
        self._adjustment.set_value(target - self._offset * (1 - progress))

    def _animation_done(self, *args):
        if self._position >= 0:
            self._settle(self._position)

    def scroll_to(self, position, animate=False):
        self.cancel()
        if position < 0 or not self._view.get_mapped():
            return
        self._position = position
        target = self._target(position)
        current = self._adjustment.get_value()
        if (target is not None and animate
                and abs(target - current)
                <= 2 * self._adjustment.get_page_size()):
            if abs(target - current) > .5:
                self._offset = target - current
                self._animation.reset()
                self._animation.play()
            return
        # Let ListView materialize distant rows first. Its height estimates
        # are not precise enough to center wrapped paragraphs ourselves.
        self._view.scroll_to(position, Gtk.ListScrollFlags.NONE, None)
        self._settle(position)

    def _settle(self, position):
        if self._settle_tick:
            self._view.remove_tick_callback(self._settle_tick)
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
