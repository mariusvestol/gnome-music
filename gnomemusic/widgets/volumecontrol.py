# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""App volume, shown inline or in a compact popover on smaller windows."""

from gettext import gettext as _

from gi.repository import Gtk

from gnomemusic.signals import connect_weak


class VolumeControl(Gtk.Stack):
    def __init__(self, player):
        super().__init__(valign=Gtk.Align.CENTER)
        self._player = player
        self._updating = False
        self._adjustment = Gtk.Adjustment(
            lower=0, upper=100, step_increment=1, page_increment=5)
        self._buttons = []
        self._scales = []

        self.add_named(self._controls(), 'inline')
        self._menu = Gtk.MenuButton(
            css_classes=['flat'], direction=Gtk.ArrowType.UP,
            popover=Gtk.Popover(child=self._controls(vertical=True),
                                position=Gtk.PositionType.TOP, has_arrow=False))
        self._menu.update_property(
            [Gtk.AccessibleProperty.LABEL], [_('Volume')])
        self.add_named(self._menu, 'compact')
        # Let the selected presentation determine the requested width.
        self.props.hhomogeneous = False
        self.props.vhomogeneous = False
        self._adjustment.connect('value-changed', self._on_volume_changed)
        for signal in ('notify::volume', 'notify::muted'):
            connect_weak(player, signal, self._sync)
        self._sync()

    def _controls(self, *, vertical=False):
        orientation = (Gtk.Orientation.VERTICAL if vertical
                       else Gtk.Orientation.HORIZONTAL)
        box = Gtk.Box(orientation=orientation)
        mute = Gtk.Button(css_classes=['flat'], valign=Gtk.Align.CENTER)
        mute.connect('clicked', lambda *_: self._player.toggle_mute())
        self._buttons.append(mute)
        box.append(mute)
        scale = Gtk.Scale(orientation=orientation, adjustment=self._adjustment,
                          draw_value=False, inverted=vertical)
        scale.update_property(
            [Gtk.AccessibleProperty.LABEL], [_('Volume')])
        self._scales.append(scale)
        if vertical:
            scale.set_size_request(-1, 128)
            scale.set_halign(Gtk.Align.CENTER)
            box.prepend(scale)
        else:
            scale.set_size_request(120, -1)
            scale.set_valign(Gtk.Align.CENTER)
            box.append(scale)
        return box

    def mini_controls(self):
        """Share the app volume, level icon and mute state."""
        box = self._controls()
        self._sync()
        return box

    def _on_volume_changed(self, *args):
        if not self._updating:
            self._player.set_volume(self._adjustment.get_value() / 100.)

    def _sync(self, *args):
        value = (0. if self._player.props.muted
                 else self._player.props.volume)
        self._updating = True
        self._adjustment.set_value(value * 100)
        self._updating = False
        level = ('muted' if value == 0 else 'low' if value < .33
                 else 'medium' if value < .67 else 'high')
        icon = 'music-volume-' + level + '-symbolic'
        action = _('Unmute Music') if value == 0 else _('Mute Music')
        for button in self._buttons:
            button.props.icon_name = icon
            button.props.tooltip_text = action
        description = _('Muted') if value == 0 else f'{value:.0%}'
        self._menu.props.icon_name = icon
        self._menu.props.tooltip_text = description
        for scale in self._scales:
            scale.props.tooltip_text = description
