# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""A quiet, keyboard-accessible speed menu shown only for audiobooks."""

from gettext import gettext as _

from gi.repository import Gio, GLib, Gtk

from gnomemusic.signals import connect_weak


class AudiobookSpeed(Gtk.MenuButton):
    def __init__(self, player):
        super().__init__(label='1×', visible=False,
                         direction=Gtk.ArrowType.UP,
                         valign=Gtk.Align.CENTER,
                         css_classes=['flat', 'book-speed'])
        self._player = player
        self._action = Gio.SimpleAction.new_stateful(
            'speed', GLib.VariantType.new('d'), GLib.Variant('d', 1.))
        self._action.connect('activate', self._activate)
        group = Gio.SimpleActionGroup()
        group.add_action(self._action)
        self.insert_action_group('book', group)
        choices = Gio.Menu()
        for speed in (.5, .75, 1., 1.25, 1.5, 1.75, 2.):
            item = Gio.MenuItem.new(f'{speed:g}×', None)
            item.set_action_and_target_value(
                'book.speed', GLib.Variant('d', speed))
            choices.append_item(item)
        menu = Gio.Menu()
        menu.append_section(_('Playback Speed'), choices)
        self.props.menu_model = menu
        for signal in ('notify::audiobook', 'notify::playback-rate'):
            connect_weak(player, signal, self._refresh)
        self._refresh()

    def _activate(self, action, value):
        if self._player.props.audiobook is not None:
            self._player.audiobooks.set_speed(value.unpack())

    def _refresh(self, *args):
        self.props.visible = self._player.props.audiobook is not None
        speed = self._player.props.playback_rate
        self.props.label = f'{speed:g}×'
        self.props.tooltip_text = _('Audiobook speed: {}').format(
            self.props.label)
        self._action.set_state(GLib.Variant('d', speed))
