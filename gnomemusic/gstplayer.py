# Copyright © 2018 The GNOME Music developers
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
from typing import List, Optional
from enum import IntEnum
import typing

from gettext import gettext as _, ngettext
import gi
gi.require_version('Gst', '1.0')
gi.require_version('GstPbutils', '1.0')
from gi.repository import Gtk, Gio, GLib, GObject, Gst, GstPbutils

from gnomemusic.radiometadata import attach as attach_radio_metadata

if typing.TYPE_CHECKING:
    from gnomemusic.application import Application


class Playback(IntEnum):
    """Playback status enumerator"""
    STOPPED = 0
    LOADING = 1
    PAUSED = 2
    PLAYING = 3


class GstPlayer(GObject.GObject):
    """Contains GStreamer logic for Player

    Handles GStreamer interaction for Player and SmoothScale.
    """
    __gsignals__ = {
        "about-to-finish": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "clock-tick": (GObject.SignalFlags.RUN_FIRST, None, (int, )),
        'eos': (GObject.SignalFlags.RUN_FIRST, None, ()),
        "error": (GObject.SignalFlags.RUN_FIRST, None, ()),
        'seek-finished': (GObject.SignalFlags.RUN_FIRST, None, ()),
        "stream-start": (GObject.SignalFlags.RUN_FIRST, None, ()),
        'radio-metadata': (GObject.SignalFlags.RUN_FIRST, None, (object,))
    }

    def __init__(self, application: Application) -> None:
        """Initialize the GStreamer player

        :param Application application: Application object
        """
        super().__init__()

        Gst.init(None)

        self._application = application
        self._duration = -1.
        self._known_duration = False
        self._log = application.props.log
        self._seek = False
        self._accurate_seek = False
        self._rate = 1.
        self._tempo = None
        self._filter_bin = None
        self._tick = 0
        self._radio = False
        self._radio_metadata_reader = None
        self._radio_playing = False
        self._buffering = False
        self._is_live = False
        self._generation = 0
        self._resume_position = None

        self._clock_id = 0
        self._clock: Optional[Gst.Clock] = None

        self._missing_plugin_messages: List[Gst.Message] = []
        self._settings = application.props.settings
        self._fade_volume = 1.0

        # playbin3 in GStreamer 1.24 can abort in reconfigure_output after
        # an MP3 stream fails to link during a track change. Our two-deck
        # transport does not need its stream-selection API; use playbin's
        # independent decode chains instead (including for preloading).
        self._player = Gst.ElementFactory.make('playbin', 'player')
        Gst.util_set_object_arg(
            self._player, 'flags', 'audio+soft-volume+buffering')
        self._bus = self._player.get_bus()
        self._bus.add_signal_watch()
        self._setup_replaygain()
        for key in ('volume', 'muted'):
            self._settings.connect('changed::' + key, self._update_volume)
        self._update_volume()

        self._settings.connect(
            "changed::replaygain", self._on_replaygain_setting_changed)
        self._on_replaygain_setting_changed(self._settings, 'replaygain')

        self._bus.connect('message::async-done', self._on_async_done)
        self._bus.connect('message::buffering', self._on_buffering)
        self._bus.connect(
            "message::duration-changed", self._on_duration_changed)
        self._bus.connect('message::error', self._on_bus_error)
        self._bus.connect('message::element', self._on_bus_element)
        self._bus.connect('message::eos', self._on_bus_eos)
        self._bus.connect('message::new-clock', self._on_new_clock)
        self._bus.connect("message::state-changed", self._on_state_changed)
        self._bus.connect("message::stream-start", self._on_bus_stream_start)

        self._player.connect("about-to-finish", self._on_about_to_finish)
        self._player.connect('source-setup', self._on_source_setup)

        self._state = Playback.STOPPED

    def _setup_replaygain(self):
        self._equalizer = None
        self._preamp = None
        for key in ('equalizer-enabled', 'equalizer-bands',
                    'equalizer-preamp'):
            self._settings.connect('changed::' + key, self._update_equalizer)

        # Keep a stable filter graph: playbin cannot replace an audio-filter
        # reliably while playing. The limiter stays after the EQ.
        names = ['audioconvert', 'rgvolume', 'volume', 'equalizer-10bands',
                 'rglimiter', 'audioconvert']
        elements = [Gst.ElementFactory.make(name) for name in names]
        if any(element is None for element in elements):
            self._log.warning('Audio effects are unavailable')
            return
        audio_filter = Gst.Bin.new(None)
        for element in elements:
            audio_filter.add(element)
        for left, right in zip(elements, elements[1:]):
            if not left.link(right):
                self._log.warning('Could not link the audio effects')
                return
        audio_filter.add_pad(Gst.GhostPad.new(
            'sink', elements[0].get_static_pad('sink')))
        audio_filter.add_pad(Gst.GhostPad.new(
            'src', elements[-1].get_static_pad('src')))
        self._rg_volume = elements[names.index('rgvolume')]
        # rgvolume exposes its volume element through GstChildProxy. Enforce
        # unity gain while bypassed, including when new track tags arrive.
        self._rg_child = Gst.ChildProxy.get_child_by_index(self._rg_volume, 0)
        self._replaygain_enabled = self._settings.get_boolean('replaygain')
        self._rg_child.connect(
            'notify::volume', self._enforce_replaygain_bypass)
        self._preamp = elements[names.index('volume')]
        self._equalizer = elements[names.index('equalizer-10bands')]
        self._limiter = elements[names.index('rglimiter')]
        self._filter_bin = audio_filter
        self._filter_output = elements[-1]
        self._update_equalizer()
        self._player.set_property('audio-filter', audio_filter)

    def _on_replaygain_setting_changed(self, settings, key):
        self._replaygain_enabled = settings.get_boolean('replaygain')
        if getattr(self, '_rg_child', None) is not None:
            gain = self._rg_volume.get_property('result-gain')
            self._rg_child.props.volume = (
                min(10.0, 10 ** (gain / 20))
                if self._replaygain_enabled else 1.0)
            self._update_equalizer()

    def _enforce_replaygain_bypass(self, child, pspec):
        if not self._replaygain_enabled and child.props.volume != 1.0:
            child.props.volume = 1.0

    def _update_equalizer(self, *args):
        if self._equalizer is None:
            return
        enabled = self._settings.get_boolean('equalizer-enabled')
        self._limiter.props.enabled = enabled or self._replaygain_enabled
        bands = self._settings.get_value('equalizer-bands').unpack()
        for index in range(10):
            gain = bands[index] if enabled and index < len(bands) else 0.0
            self._equalizer.set_property('band' + str(index),
                                         max(-24.0, min(12.0, gain)))
        preamp = (
            self._settings.get_double('equalizer-preamp') if enabled else 0)
        self._preamp.props.volume = 10 ** (preamp / 20)

    def set_fade_volume(self, volume):
        """The fade envelope multiplies, rather than replaces, app volume."""
        self._fade_volume = volume
        self._update_volume()

    def _update_volume(self, *args):
        self._player.props.volume = (
            self._fade_volume * self._settings.get_double('volume'))
        self._player.props.mute = self._settings.get_boolean('muted')

    def set_radio_mode(self, enabled):
        """Configure the existing deck while stopped, without opening a URI."""
        self._radio = enabled
        self._player.props.buffer_size = 256 * 1024 if enabled else -1
        self._player.props.buffer_duration = 4 * Gst.SECOND if enabled else -1
        self.props.duration = -1.

    def _on_source_setup(self, player, source):
        if self._radio:
            for name, value in (('timeout', 10), ('retries', 0),
                                ('keep-alive', False),
                                ('iradio-mode', bool(
                                    self._radio_metadata_reader))):
                if source.find_property(name):
                    source.set_property(name, value)

    def _on_buffering(self, bus, message):
        if not self._radio_playing or self._is_live:
            return
        self._buffering = message.parse_buffering() < 100
        self._player.set_state(
            Gst.State.PAUSED if self._buffering else Gst.State.PLAYING)
        if self._buffering:
            self._state = Playback.LOADING
            self.notify('state')

    def seek_when_ready(self, seconds):
        self._resume_position = (
            seconds if seconds > 0 or self._rate != 1. else None)

    def set_audiobook_mode(self, enabled):
        """Configure a stopped deck; music never retains the tempo filter."""
        self._accurate_seek = enabled
        if enabled and self._tempo is None and self._filter_bin is not None:
            tempo = Gst.ElementFactory.make('scaletempo')
            if tempo is not None:
                self._filter_bin.add(tempo)
                self._limiter.unlink(self._filter_output)
                if (self._limiter.link(tempo)
                        and tempo.link(self._filter_output)):
                    self._tempo = tempo
                else:
                    self._limiter.unlink(tempo)
                    tempo.unlink(self._filter_output)
                    self._filter_bin.remove(tempo)
                    self._limiter.link(self._filter_output)
        elif not enabled:
            self._rate = 1.
            if self._tempo is not None:
                self._limiter.unlink(self._tempo)
                self._tempo.unlink(self._filter_output)
                self._filter_bin.remove(self._tempo)
                self._tempo = None
                self._limiter.link(self._filter_output)

    @property
    def playback_rate(self):
        return self._rate

    def set_playback_rate(self, rate):
        """Apply a pitch-preserving rate at the current media position."""
        if rate != 1. and self._tempo is None:
            return False
        previous = self._rate
        if rate == previous:
            return True
        self._rate = rate
        if (self.props.state in (Playback.PLAYING, Playback.PAUSED)
                and self._resume_position is None):
            position = self.props.position
            if position < 0 or not self.seek(position):
                self._rate = previous
                return False
        return True

    def _emit_for_generation(self, generation, signal, *args):
        # Streaming-thread callbacks may already be queued when Stop runs.
        if generation == self._generation and not self._radio:
            self.emit(signal, *args)
        return GLib.SOURCE_REMOVE

    def _on_about_to_finish(self, klass):
        if not self._radio:
            GLib.idle_add(self._emit_for_generation, self._generation,
                          'about-to-finish')

    def _on_async_done(self, bus, message):
        if self._seek:
            self._seek = False
            self.emit("seek-finished")

        if not self._known_duration:
            self._query_duration()
        if self._resume_position is not None:
            position, self._resume_position = self._resume_position, None
            self.seek(position)

    def _on_duration_changed(self, bus: Gst.Bus, message: Gst.Message) -> None:
        self._query_duration()

    def _query_duration(self) -> None:
        if self._radio:
            return
        self._known_duration, duration = self._player.query_duration(
            Gst.Format.TIME)

        if self._known_duration:
            self.props.duration = duration / Gst.SECOND
            self._log.debug("duration changed: {}".format(self.props.duration))
        else:
            self.props.duration = duration

    def _create_clock_tick(self):
        # A PLAYING message can arrive before the new clock is announced.
        # _on_new_clock starts the ticks when that clock becomes available.
        if self._radio or self._clock_id > 0 or self._clock is None:
            return

        self._clock_id = self._clock.new_periodic_id(
            self._clock.get_time(), 1 * Gst.SECOND)
        self._clock.id_wait_async(self._clock_id, self._on_clock_tick, None)

    def _destroy_clock_tick(self) -> None:
        if (self._clock_id > 0
                and self._clock is not None):
            self._clock.id_unschedule(self._clock_id)
            self._clock_id = 0

    def _on_new_clock(self, bus, message):
        self._destroy_clock_tick()
        self._clock = message.parse_new_clock()
        self._create_clock_tick()

    def _on_clock_tick(self, clock, time, id, data):
        GLib.idle_add(self._emit_for_generation, self._generation,
                      'clock-tick', self._tick)
        self._tick += 1

    def _on_bus_element(self, bus, message):
        if GstPbutils.is_missing_plugin_message(message):
            self._missing_plugin_messages.append(message)

    def _on_bus_stream_start(self, bus, message):
        self._query_duration()
        self._tick = 0
        self.emit("stream-start")

    def _on_state_changed(self, bus, message):
        if message.src != self._player:
            return

        old_state, new_state, _ = message.parse_state_changed()
        self._log.debug(
            "Player state changed: {} -> {}".format(old_state, new_state))

        if new_state == Gst.State.PAUSED:
            self._state = (Playback.LOADING if self._radio_playing
                           else Playback.PAUSED)
            self._destroy_clock_tick()
        elif new_state == Gst.State.PLAYING:
            self._state = (Playback.LOADING if self._buffering
                           else Playback.PLAYING)
            self._create_clock_tick()
        elif new_state == Gst.State.READY:
            self._state = Playback.LOADING
        else:
            self._state = Playback.STOPPED

        self.notify("state")

    def _on_bus_error(self, bus, message):
        if not self._radio and self._is_missing_plugin_message(message):
            self.props.state = Playback.PAUSED
            self._handle_missing_plugins()
            return True

        error, debug = message.parse_error()
        debug = (debug or '').split('\n')
        debug = [('     ') + line.lstrip() for line in debug]
        debug = '\n'.join(debug)
        self._log.warning("URI: {}".format(self.props.url))
        self._log.warning(
            "Error from element {}: {}".format(
                message.src.get_name(), error.message))
        self._log.warning("Debugging info:\n{}".format(debug))

        self.emit("error")
        return True

    def _on_bus_eos(self, bus, message):
        self.emit('eos')

    @GObject.Property(
        type=int, flags=GObject.ParamFlags.READWRITE
        | GObject.ParamFlags.EXPLICIT_NOTIFY)
    def state(self):
        """Current state of the player

        :return: state
        :rtype: Playback (enum)
        """
        return self._state

    @state.setter  # type: ignore
    def state(self, state):
        """Set state of the player

        :param Playback state: The state to set
        """
        if state == Playback.PAUSED:
            self._player.set_state(Gst.State.PAUSED)
        if state == Playback.STOPPED:
            self._generation += 1
            if self._radio_metadata_reader is not None:
                self._radio_metadata_reader.close()
                self._radio_metadata_reader = None
            self._radio_playing = False
            self._buffering = False
            self._is_live = False
            self._resume_position = None
            self._seek = False
            # Changing the state to NULL flushes the pipeline.
            # Thus, the change message never arrives.
            self._player.set_state(Gst.State.NULL)
            self._state = Playback.STOPPED
            self.notify("state")
            self._destroy_clock_tick()
        if state == Playback.LOADING:
            self._generation += 1
            self._known_duration = False
            self._resume_position = None
            self._seek = False
            self.props.duration = -1.
            self._player.set_state(Gst.State.READY)
        if state == Playback.PLAYING:
            if self._radio:
                if self._radio_metadata_reader is None:
                    self._radio_metadata_reader = attach_radio_metadata(
                        self._bus,
                        lambda metadata: self.emit('radio-metadata', metadata),
                        self._player.props.uri)
                self._radio_playing = True
                self._state = Playback.LOADING
                self.notify('state')
            result = self._player.set_state(Gst.State.PLAYING)
            self._is_live = result == Gst.StateChangeReturn.NO_PREROLL

    @GObject.Property
    def url(self):
        """Current url loaded

        :return: url
        :rtype: string
        """
        return self._player.props.current_uri

    @url.setter  # type: ignore
    def url(self, url_):
        """url to load next

        :param string url: url to load
        """
        self._player.set_property('uri', url_)

    @GObject.Property
    def position(self):
        """Current player position

        Player position in seconds
        :return: position
        :rtype: float
        """
        position = self._player.query_position(Gst.Format.TIME)[1] / Gst.SECOND

        return position

    @GObject.Property(
        type=float, flags=GObject.ParamFlags.READWRITE
        | GObject.ParamFlags.EXPLICIT_NOTIFY)
    def duration(self):
        """Total duration of current media

        Total duration in seconds or -1. if not available
        :return: duration
        :rtype: float
        """
        if self._radio or self.props.state == Playback.STOPPED:
            return -1.

        return self._duration

    # Setter provided to trigger a property signal.
    # For internal use only.
    @duration.setter  # type: ignore
    def duration(self, duration):
        """Set duration of current media (internal)

        For internal use only.
        """
        if duration != self._duration:
            self._duration = duration
            self.notify("duration")

    def seek(self, seconds):
        """Seek to position

        :param float seconds: Position in seconds to seek
        """
        # MP3's coarse Xing/Info table can put the *audio* minutes away in
        # a long book even while position queries report the requested time.
        # ACCURATE lets the native parser build/reuse its frame index.
        flags = (Gst.SeekFlags.ACCURATE if self._accurate_seek
                 else Gst.SeekFlags.KEY_UNIT)
        self._seek = self._player.seek(
            self._rate, Gst.Format.TIME, Gst.SeekFlags.FLUSH | flags,
            Gst.SeekType.SET, int(seconds * Gst.SECOND),
            Gst.SeekType.NONE, -1)
        return self._seek

    def _start_plugin_installation(
            self, missing_plugin_messages, confirm_search):
        install_ctx = GstPbutils.InstallPluginsContext.new()
        application_id = self._application.props.application_id
        install_ctx.set_desktop_id(application_id + '.desktop')
        install_ctx.set_confirm_search(confirm_search)

        startup_id = "_TIME{}".format(Gtk.get_current_event_time())
        install_ctx.set_startup_notification_id(startup_id)

        installer_details = []
        get_details = GstPbutils.missing_plugin_message_get_installer_detail
        for message in missing_plugin_messages:
            installer_detail = get_details(message)
            installer_details.append(installer_detail)

        def on_install_done(res):
            # We get the callback too soon, before the installation has
            # actually finished. Do nothing for now.
            pass

        GstPbutils.install_plugins_async(
            installer_details, install_ctx, on_install_done)

    def _show_codec_confirmation_dialog(
            self, install_helper_name, missing_plugin_messages):
        active_window = self._application.props.active_window
        dialog = MissingCodecsDialog(active_window, install_helper_name)

        def on_dialog_response(dialog, response_type):
            if response_type == Gtk.ResponseType.ACCEPT:
                self._start_plugin_installation(missing_plugin_messages, False)

            dialog.destroy()

        descriptions = []
        get_description = GstPbutils.missing_plugin_message_get_description
        for message in missing_plugin_messages:
            description = get_description(message)
            descriptions.append(description)

        dialog.set_codec_names(descriptions)
        dialog.connect('response', on_dialog_response)
        dialog.present()

    def _handle_missing_plugins(self):
        if not self._missing_plugin_messages:
            return

        missing_plugin_messages = self._missing_plugin_messages
        self._missing_plugin_messages = []

        proxy = Gio.DBusProxy.new_sync(
            Gio.bus_get_sync(Gio.BusType.SESSION, None),
            Gio.DBusProxyFlags.NONE, None, 'org.freedesktop.PackageKit',
            '/org/freedesktop/PackageKit',
            'org.freedesktop.PackageKit.Modify2', None)
        prop = Gio.DBusProxy.get_cached_property(proxy, 'DisplayName')
        if prop:
            display_name = prop.get_string()
            if display_name:
                self._show_codec_confirmation_dialog(
                    display_name, missing_plugin_messages)
                return

        # If the above failed, fall back to immediately starting the
        # codec installation.
        self._start_plugin_installation(missing_plugin_messages, True)

    def _is_missing_plugin_message(self, message):
        error, debug = message.parse_error()

        if error.matches(Gst.CoreError.quark(), Gst.CoreError.MISSING_PLUGIN):
            return True

        return False


class MissingCodecsDialog(Gtk.MessageDialog):

    def __init__(self, parent_window, install_helper_name):
        super().__init__(
            transient_for=parent_window, modal=True, destroy_with_parent=True,
            message_type=Gtk.MessageType.ERROR, buttons=Gtk.ButtonsType.CANCEL,
            text=_("Unable to play the file"))

        # TRANSLATORS: this is a button to launch a codec installer.
        # {} will be replaced with the software installer's name, e.g.
        # 'Software' in case of gnome-software.
        self.find_button = self.add_button(
            _("_Find in {}").format(install_helper_name),
            Gtk.ResponseType.ACCEPT)
        self.set_default_response(Gtk.ResponseType.ACCEPT)
        Gtk.StyleContext.add_class(
            self.find_button.get_style_context(), 'suggested-action')

    def set_codec_names(self, codec_names):
        n_codecs = len(codec_names)
        if n_codecs == 2:
            # TRANSLATORS: separator for two codecs
            text = _(" and ").join(codec_names)
        else:
            # TRANSLATORS: separator for a list of codecs
            text = _(", ").join(codec_names)
        self.format_secondary_text(ngettext(
            "{} is required to play the file, but is not installed.",
            "{} are required to play the file, but are not installed.",
            n_codecs).format(text))
