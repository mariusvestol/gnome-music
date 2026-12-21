# Copyright (c) 2013 Arnel A. Borja <kyoushuu@yahoo.com>
# Copyright (c) 2013 Vadim Rutkovsky <vrutkovs@redhat.com>
# Copyright (c) 2013 Lubosz Sarnecki <lubosz@gmail.com>
# Copyright (c) 2013 Guillaume Quintard <guillaume.quintard@gmail.com>
# Copyright (c) 2013 Felipe Borges <felipe10borges@gmail.com>
# Copyright (c) 2013 Eslam Mostafa <cseslam@gmail.com>
# Copyright (c) 2013 Shivani Poddar <shivani.poddar92@gmail.com>
# Copyright (c) 2013 Sai Suman Prayaga <suman.sai14@gmail.com>
# Copyright (c) 2013 Seif Lotfy <seif@lotfy.com>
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

from typing import Optional
from gettext import gettext as _

from gi.repository import Adw, Gtk, Gio, GLib, Gdk, GObject

from gnomemusic.about import show_about
from gnomemusic.appearance import Appearance
from gnomemusic.coregrilo import CoreGrilo
from gnomemusic.coremodel import CoreModel
from gnomemusic.inhibitsuspend import InhibitSuspend
from gnomemusic.mpris import MPRIS
from gnomemusic.musiclogger import MusicLogger
from gnomemusic.notificationmanager import NotificationManager
from gnomemusic.pauseonsuspend import PauseOnSuspend
from gnomemusic.player import Player
from gnomemusic.search import Search
from gnomemusic.widgets.preferencesdialog import PreferencesDialog
from gnomemusic.window import Window


class Application(Adw.Application):

    def __init__(self, application_id, version, engine=None, shared=None):
        super().__init__(
            application_id=application_id,
            flags=Gio.ApplicationFlags.FLAGS_NONE)
        self.props.resource_base_path = "/org/gnome/Music"
        GLib.set_application_name(_("Music"))
        GLib.set_prgname(application_id)
        GLib.setenv("PULSE_PROP_media.role", "music", True)

        self._version = version
        self._window = None
        self._mini_player = None

        self._engine = engine
        self._mpris = shared.mpris if shared else None
        self._log = shared.log if shared else MusicLogger()
        self._search = Search()
        if shared:
            self._notificationmanager = shared.notificationmanager
            self._notificationmanager.attach_desktop(self)
            self._coremodel = CoreModel(self, shared.coremodel)
            self._coregrilo = shared.coregrilo
            self._settings = shared.settings
            self._player = shared.player
            self._player.disconnect(shared.history_handler)
            self._player.attach_desktop(self)
            self._coregrilo.attach_desktop(self)
        else:
            self._notificationmanager = NotificationManager(self)
            self._coremodel = CoreModel(self)
            self._coregrilo = CoreGrilo(self)
            self._settings = Gio.Settings.new('org.gnome.Music')
            self._player = Player(self)
            PauseOnSuspend(self._player)
        InhibitSuspend(self)

    @GObject.Property(
        type=CoreGrilo, default=None, flags=GObject.ParamFlags.READABLE)
    def coregrilo(self):
        """Get application-wide CoreGrilo instance.

        :returns: The grilo wrapper
        :rtype: CoreGrilo
        """
        return self._coregrilo

    @GObject.Property(
        type=MusicLogger, default=None, flags=GObject.ParamFlags.READABLE)
    def log(self):
        """Get application-wide logging facility.

        :returns: the logger
        :rtype: MusicLogger
        """
        return self._log

    @GObject.Property(
        type=Player, default=None, flags=GObject.ParamFlags.READABLE)
    def player(self):
        """Get application-wide music player.

        :returns: the player
        :rtype: Player
        """
        return self._player

    @GObject.Property(
        type=Gio.Settings, flags=GObject.ParamFlags.READABLE)
    def settings(self):
        """Get application-wide settings.

        :returns: settings
        :rtype: Gio.settings
        """
        return self._settings

    @GObject.Property(
        type=CoreModel, flags=GObject.ParamFlags.READABLE)
    def coremodel(self):
        """Get class providing all listmodels.

        :returns: List model provider class
        :rtype: CoreModel
        """
        return self._coremodel

    @GObject.Property(type=Window, flags=GObject.ParamFlags.READABLE)
    def window(self):
        """Get main window.

        :returns: Main window.
        :rtype: Window
        """
        return self._window

    @GObject.Property(
        type=Search, flags=GObject.ParamFlags.READABLE)
    def search(self):
        """Get class providing search logic.

        :returns: List model provider class
        :rtype: Search
        """
        return self._search

    @GObject.Property(
        type=NotificationManager, flags=GObject.ParamFlags.READABLE)
    def notificationmanager(self):
        """Get notification manager

        :returns: notification manager
        :rtype: NotificationManager
        """
        return self._notificationmanager

    def report_missing_plugins(self, messages):
        from gnomemusic.widgets.missingcodecs import CodecInstaller
        CodecInstaller(self, messages).show()

    def _set_actions(self):
        action_entries = [
            ("about", self._about, None),
            ("queue", self._toggle_queue, ("app.queue", ["<Ctrl>j"])),
            ("mini-player", self._toggle_mini_player,
                ("app.mini-player", ["<Ctrl>m"])),
            ("sound", self._preferences_dialog, None),
            ("preferences", self._preferences_dialog,
                ("app.preferences", ["<Ctrl>comma"])),
            ("help", self._help, ("app.help", ["F1"])),
            ("quit", self._quit, ("app.quit", ["<Ctrl>Q"]))
        ]

        for action, callback, accel in action_entries:
            simple_action = Gio.SimpleAction.new(action, None)
            simple_action.connect('activate', callback)
            self.add_action(simple_action)
            if accel is not None:
                self.set_accels_for_action(*accel)

        self._player.connect("song-changed", self._sync_mini_action)
        self._player.connect("queue-changed", self._sync_mini_action)
        self._sync_mini_action()

    def _sync_mini_action(self, *args):
        player = self._player.props
        self.lookup_action("mini-player").set_enabled(
            self._mini_active() or player.current_song is not None
            or player.radio_mode or player.audiobook is not None)

    def _mini_active(self):
        return self._mini_player is not None and self._mini_player.get_visible()

    def _toggle_mini_player(self, *args):
        if self._mini_active():
            self._show_main()
            return
        if self._window is None or self._window.get_visible_dialog():
            return
        if self._mini_player is None:
            from gnomemusic.widgets.miniplayer import MiniPlayer
            self._mini_player = MiniPlayer(self._window)
        self._mini_player.open(self)
        self._window.set_visible(False)

    def _show_main(self):
        if self._mini_active():
            self._mini_player.dismiss()
            self._sync_mini_action()
        self._window.present()

    def _toggle_queue(self, action, param):
        if self._mini_active():
            self._show_main()
            self._window._queue_split.props.show_sidebar = True
            return
        self._window.toggle_queue()

    def _help(self, action: Gio.Action, param: Optional[GLib.Variant]) -> None:

        def show_uri_cb(parent: Gtk.Window, result: Gio.AsyncResult) -> None:
            try:
                Gtk.show_uri_full_finish(parent, result)
            except GLib.Error:
                self._log.message("Help handler not available.")

        Gtk.show_uri_full(
            self._window, "help:gnome-music", Gdk.CURRENT_TIME, None,
            show_uri_cb)

    def _preferences_dialog(
            self, action: Gio.SimpleAction,
            param_type: GLib.VariantType) -> None:
        if self._mini_active():
            self._show_main()
        pref_dialog = PreferencesDialog(self)
        pref_dialog.present(self._window)

    def _about(self, action, param):
        show_about(self.props.application_id, self._version, self._window)

    def do_startup(self):
        Adw.Application.do_startup(self)
        self._appearance = Appearance(self._settings, self._log)
        self._set_actions()

    def do_shutdown(self):
        if self._mini_player:
            if self._mini_active():
                self._mini_player.dismiss()
            self._mini_player.destroy()
        self._player.close()
        if self._window and self._window._library_browse:
            self._window._library_browse.close()
        self._appearance.close()
        Adw.Application.do_shutdown(self)

    def _close_desktop(self, *args):
        if self._engine and self._engine.has_clients:
            if self._mini_active():
                self._mini_player.dismiss()
            self._window.set_visible(False)
            self._engine.desktop_visible = False
            return True
        return False

    def _quit(self, action=None, param=None):
        if self._close_desktop():
            return
        if self._mini_active():
            self._mini_player.dismiss()
        self._player.stop()
        self._window.destroy()

    def do_activate(self):
        if self._engine:
            self._engine.desktop_visible = True
        if not self._window:
            self._window = Window(self)
            self._window.connect("close-request", self._close_desktop)
            self.notify("window")
            icon = self.props.application_id
            if icon == 'org.gnome.Music.Mod':
                icon = 'org.gnome.Music'
            self._window.set_default_icon_name(icon)
            if self.props.application_id == "org.gnome.Music.Devel":
                self._window.get_style_context().add_class('devel')
            if self._mpris is None:
                self._mpris = MPRIS(self)
            else:
                self._mpris.attach_desktop(self)
            if (self._player.props.current_song is not None
                    or self._player.props.radio_mode
                    or self._player.props.audiobook is not None):
                self._player.emit("song-changed")
                self._player.emit("queue-changed")
                self._player.notify("state")

        self._show_main()
