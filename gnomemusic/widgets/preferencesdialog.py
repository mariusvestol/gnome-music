# Copyright 2024 The GNOME Music developers
#
# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008

from __future__ import annotations
import typing

from gi.repository import Gio, Gtk, Adw

from gnomemusic.player import RepeatMode
from gnomemusic.signals import connect_weak
from gnomemusic.widgets.appearancepage import AppearancePage
from gnomemusic.widgets.soundpage import SoundPage

if typing.TYPE_CHECKING:
    from gnomemusic.application import Application


@Gtk.Template(resource_path='/org/gnome/Music/ui/PreferencesDialog.ui')
class PreferencesDialog(Adw.PreferencesDialog):
    """Main menu preferences dialog
    """

    __gtype_name__ = "PreferencesDialog"

    _inhibit_suspend_row = Gtk.Template.Child()
    _shuffle_row = Gtk.Template.Child()
    _repeatmode_row = Gtk.Template.Child()
    _replay_gain_row = Gtk.Template.Child()
    _playback_page = Gtk.Template.Child()

    def __init__(self, application: Application) -> None:
        """Initialize the application settings dialog.

        :param Application application: Application object
        """
        super().__init__()

        self._settings = application.props.settings

        # Keep the existing playback controls in the unified settings dialog.
        self.remove(self._playback_page)
        self.add(AppearancePage(self._settings))
        self.add(SoundPage(application))
        self.add(self._playback_page)
        self.set_visible_page_name('appearance')

        self._sync_modes()
        self._repeatmode_row.connect("notify::selected", self._change_mode)
        self._shuffle_row.connect("notify::active", self._change_mode)
        connect_weak(self._settings, "changed::repeat", self._sync_modes)

        self._settings.bind(
            "replaygain", self._replay_gain_row, "active",
            Gio.SettingsBindFlags.DEFAULT)

        self._settings.bind(
            "inhibit-suspend", self._inhibit_suspend_row, "active",
            Gio.SettingsBindFlags.DEFAULT)

    def _sync_modes(self, *args):
        mode = RepeatMode(self._settings.get_enum("repeat"))
        self._repeatmode_row.props.selected = mode.loop.value
        self._shuffle_row.props.active = mode.shuffled

    def _change_mode(self, row, param):
        mode = RepeatMode(self._settings.get_enum("repeat"))
        if row is self._shuffle_row:
            mode = mode.with_shuffle(row.props.active)
        else:
            mode = mode.with_loop(RepeatMode(row.props.selected))
        if mode.value != self._settings.get_enum("repeat"):
            self._settings.set_enum("repeat", mode.value)
