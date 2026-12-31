# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""One playback session per user bus. GTK is an optional in-process client."""

import json
import os
import signal
import sys
import traceback

from gi.repository import Gio, GLib

APP_ID = 'org.gnome.Music.Mod'
NAME = APP_ID + '.Engine1'
PATH = '/org/gnome/Music/Mod/Engine1'
INTERFACE = Gio.DBusNodeInfo.new_for_xml(f"""
<node><interface name="{NAME}">
  <method name="Attach"/>
  <signal name="Changed"><arg type="t" name="version"/></signal>
  <method name="Show"><arg type="a{{ss}}" direction="in"/></method>
  <method name="Call">
    <arg type="s" direction="in"/><arg type="s" direction="out"/>
  </method>
</interface></node>""").interfaces[0]
DISPLAY_KEYS = ('DISPLAY', 'WAYLAND_DISPLAY', 'XAUTHORITY', 'XDG_ACTIVATION_TOKEN',
                'DESKTOP_STARTUP_ID')


def _open_display():
    # Importing Adw or Gtk can already open the display. Keep the workaround
    # local to the graphical client, including when the terminal started first.
    import gi
    gi.require_version('Gdk', '4.0')
    from gi.repository import Gdk
    if (os.environ.get('WAYLAND_DISPLAY') and os.environ.get('DISPLAY')
            and not os.environ.get('GDK_BACKEND')
            and Gio.Settings.new('org.gnome.Music').get_boolean('prefer-xwayland')):
        Gdk.set_allowed_backends('x11,*')
    GLib.set_prgname(APP_ID)
    from gi.repository import Gtk
    Gtk.init_check()
    return Gdk.Display.get_default()


class Engine:
    """Watch the actual D-Bus connections, including clients killed with -9."""

    def __init__(self, connection):
        self.connection = connection
        self.desktop_visible = False
        self._clients = {}
        self._loop = GLib.MainLoop()
        self._startup_timer = 0
        self._app = self._shared = self._controls = None
        self._registration = connection.register_object(
            PATH, INTERFACE, self._dispatch, None, None)

    @property
    def has_clients(self):
        return bool(self._clients)

    def _attach(self, sender):
        if sender in self._clients:
            return
        if not self._controls:
            from gnomemusic.controls import Controls
            self._controls = Controls(self._app or self._shared, self._changed)
        self._clients[sender] = Gio.bus_watch_name_on_connection(
            self.connection, sender, Gio.BusNameWatcherFlags.NONE,
            None, self._disconnected)
        if self._startup_timer:
            GLib.source_remove(self._startup_timer)
            self._startup_timer = 0

    def _changed(self, version):
        # Unicast only to attached clients. Never broadcast listening activity.
        for sender in self._clients:
            self.connection.emit_signal(
                sender, PATH, NAME, 'Changed', GLib.Variant('(t)', (version,)))

    def _disconnected(self, connection, sender):
        Gio.bus_unwatch_name(self._clients.pop(sender))
        if not self.has_clients:
            self._controls.close()
            self._controls = None
            if not self.desktop_visible:
                self._stop()

    def _stop(self):
        if self._app:
            self._app.quit()
        else:
            self._loop.quit()
        return GLib.SOURCE_REMOVE

    def _dispatch(self, connection, sender, path, interface, method, args, call):
        try:
            if method == 'Attach':
                self._attach(sender)
            elif method == 'Show':
                if self._app:
                    self._app.activate()
                else:
                    display = args.unpack()[0]
                    for key in DISPLAY_KEYS:
                        if key in display:
                            os.environ[key] = display[key]
                    self.desktop_visible = True
                    self._loop.quit()
            elif method == 'Call' and sender in self._clients:
                request = args.unpack()[0]
                if len(request) > 2_000_000:
                    raise ValueError('Request too large')
                data = self._controls.handle(json.loads(request))
                call.return_value(GLib.Variant('(s)', (json.dumps(
                    data, ensure_ascii=False, allow_nan=False,
                    separators=(',', ':')),)))
                return
            else:
                raise ValueError('Attach to Music first')
            call.return_value(None)
        except (ValueError, KeyError, IndexError, TypeError, OSError) as error:
            call.return_dbus_error(NAME + '.InvalidRequest', str(error))
        except Exception:
            traceback.print_exc()
            call.return_dbus_error(NAME + '.Failed', 'Music could not complete the request')

    def run(self, headless, resources):
        from gi.repository import Gst
        Gst.init(None)
        for sig in (signal.SIGINT, signal.SIGTERM):
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, self._stop)
        if headless:
            from gnomemusic.headless import Headless
            self._shared = Headless(APP_ID)
            self._startup_timer = GLib.timeout_add_seconds(10, self._stop)
            self._loop.run()
        else:
            self.desktop_visible = True

        while self.desktop_visible:
            if self._startup_timer:
                GLib.source_remove(self._startup_timer)
                self._startup_timer = 0
            display = _open_display()
            if display is None:
                self.desktop_visible = False
                if not self.has_clients:
                    print('Music needs a graphical display. Try music in a terminal.',
                          file=sys.stderr)
                    return 1
                self._loop.run()
                continue

            from gi.repository import Adw
            Adw.init()
            print(f'Music display: {display.__gtype__.name}', file=sys.stderr)
            Gio.resources_register(Gio.Resource.load(str(resources)))
            from gnomemusic.application import Application
            self._app = Application(APP_ID, '46.0 + Queue & Audio',
                                    engine=self, shared=self._shared)
            if self._controls:
                self._controls.attach_models(self._app)
            return self._app.run([sys.argv[0]])
        if self._shared:
            self._shared.player.close()
        return 0


def run(headless, resources):
    """Elect a single owner before initializing Tracker or the audio devices."""
    connection = Gio.bus_get_sync(Gio.BusType.SESSION, None)

    def bus(method, args):
        return connection.call_sync(
            'org.freedesktop.DBus', '/org/freedesktop/DBus',
            'org.freedesktop.DBus', method, args, None,
            Gio.DBusCallFlags.NONE, 5000, None).unpack()[0]

    # A second launcher should just present the existing desktop.
    if bus('NameHasOwner', GLib.Variant('(s)', (APP_ID,))):
        if headless:
            print('Restart the existing Music window once to enable the terminal.',
                  file=sys.stderr)
            return 1
        connection.call_sync(APP_ID, '/org/gnome/Music/Mod', 'org.freedesktop.Application',
                             'Activate', GLib.Variant('(a{sv})', ({},)), None,
                             Gio.DBusCallFlags.NONE, 10000, None)
        return 0
    if bus('RequestName', GLib.Variant('(su)', (NAME, 4))) != 1:
        if not headless:
            display = {k: os.environ[k] for k in DISPLAY_KEYS if k in os.environ}
            connection.call_sync(NAME, PATH, NAME, 'Show',
                                 GLib.Variant('(a{ss})', (display,)), None,
                                 Gio.DBusCallFlags.NONE, 15000, None)
        return 0
    return Engine(connection).run(headless, resources)
