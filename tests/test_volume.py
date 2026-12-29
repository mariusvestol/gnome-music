"""Check audible gain, transitions, UI/MPRIS and persisted app volume."""
from array import array
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock
import wave

import test_queue_audio as fixture
from gi.repository import Gst, Gtk

from gnomemusic.gstplayer import Playback
from gnomemusic.mpris import MPRIS
from gnomemusic.widgets.volumecontrol import VolumeControl


class VolumeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.QueueAudioTests.setUpClass.__func__(cls)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    setUp = fixture.QueueAudioTests.setUp
    start = fixture.QueueAudioTests.start

    def tearDown(self):
        self.player.close()
        fixture.spin(.08)
        self.assertEqual(fixture.CALLBACK_ERRORS, [])

    def test_reused_decks_release_only_their_own_pulse_route(self):
        if not Gst.ElementFactory.find('pulsesink'):
            self.skipTest('PulseAudio plugin unavailable')
        audio = self.player._gst_player
        first, second = audio._decks
        for deck in audio._decks:
            sink = Gst.ElementFactory.make('pulsesink')
            sink.props.device = 'previous-output'
            deck._player.props.audio_sink = sink

        # A deck that finishes a fade may stay idle across an output change.
        # No playback or audio server is required to exercise the cache.
        first.props.state = Playback.STOPPED
        self.assertIsNone(first._player.props.audio_sink.props.device)
        self.assertEqual(second._player.props.audio_sink.props.device,
                         'previous-output')
        # Skipping manually reuses the active deck via READY, without NULL.
        second.props.state = Playback.LOADING
        self.assertIsNone(second._player.props.audio_sink.props.device)

    def test_other_audio_backends_keep_their_device(self):
        sink = Gst.ElementFactory.make('alsasink')
        if sink is None:
            self.skipTest('ALSA plugin unavailable')
        sink.props.device = 'custom-device'
        deck = self.player._gst_player._active
        deck._player.props.audio_sink = sink
        deck.props.state = Playback.STOPPED
        self.assertEqual(sink.props.device, 'custom-device')

    def test_volume_and_mute_change_actual_audio_samples(self):
        path = Path(self.temp.name) / 'long.wav'
        with wave.open(str(Path(self.temp.name) / '0.wav'), 'rb') as source:
            params = source.getparams()
            data = source.readframes(source.getnframes())
        with wave.open(str(path), 'wb') as output:
            output.setparams(params)
            output.writeframes(data * 4)
        self.songs[0].props.media.set_url(path.as_uri())
        self.songs[0].props.url = path.as_uri()
        self.songs[0].props.duration = 12
        sink = Gst.parse_bin_from_description(
            'audioconvert ! audio/x-raw,format=F32LE ! '
            'fakesink name=measure sync=true signal-handoffs=true', True)
        levels = []

        def measure(element, buffer, pad):
            samples = array('f', buffer.extract_dup(0, buffer.get_size()))
            if samples:
                levels.append(math.sqrt(sum(x*x for x in samples) / len(samples)))

        sink.get_by_name('measure').connect('handoff', measure)
        self.player._gst_player._active._player.props.audio_sink = sink
        self.start()
        self.assertTrue(fixture.spin(2, lambda: len(levels) >= 3))
        baseline = sum(levels[-3:]) / 3
        self.assertGreater(baseline, 0)
        self.player.set_volume(.25)
        self.assertTrue(fixture.spin(2, lambda: abs(levels[-1] / baseline - .25) < .02))
        self.player.toggle_mute()
        self.assertTrue(fixture.spin(2, lambda: levels[-1] == 0))
        self.player.toggle_mute()
        self.assertTrue(fixture.spin(2, lambda: abs(levels[-1] / baseline - .25) < .02))
        self.assertAlmostEqual(self.player.props.volume, .25)

    def test_crossfade_changes_and_skips_preserve_master_volume(self):
        self.player.set_volume(.4)
        self.app.props.settings.set_double('crossfade-seconds', 1.2)
        self.start()
        audio = self.player._gst_player
        self.assertTrue(fixture.spin(3, lambda: audio._outgoing is not None))
        fixture.spin(.12)
        self.player.pause()
        fixture.spin(.1)
        gains = [deck._player.props.volume for deck in audio._decks]
        self.assertAlmostEqual(math.hypot(*gains), .4)
        self.assertTrue(all(0 < value < .4 for value in gains))
        self.player.set_volume(.2)
        for deck, gain in zip(audio._decks, gains):
            self.assertAlmostEqual(deck._player.props.volume, gain / 2)
        self.player.toggle_mute()
        self.assertTrue(all(deck._player.props.mute for deck in audio._decks))
        self.player.next()
        self.assertIsNone(audio._outgoing)
        self.assertAlmostEqual(audio._active._player.props.volume, .2)
        self.assertTrue(audio._active._player.props.mute)
        self.player.toggle_mute()
        self.assertFalse(audio._active._player.props.mute)
        self.assertAlmostEqual(audio._active._player.props.volume, .2)

    def test_equal_power_curve_and_resume(self):
        self.app.props.settings.set_double('crossfade-seconds', 1.4)
        self.start()
        audio = self.player._gst_player
        old, new = (d._player for d in audio._decks)
        self.assertTrue(fixture.spin(3, lambda: audio._outgoing is not None
                                     and new.props.volume >= .35))
        self.player.pause()
        self.assertTrue(fixture.spin(1, lambda: audio.props.state == Playback.PAUSED))
        paused = new.props.volume
        fixture.spin(.15)
        self.assertEqual(new.props.volume, paused)
        self.player.play()
        # The gain is the sine of progress. Using it directly as elapsed
        # time would jump forward on the first tick after resuming.
        self.assertTrue(fixture.spin(.5, lambda: new.props.volume > paused))
        self.assertLess(new.props.volume - paused, .1)
        for target in (.5, math.sqrt(.5), .9):
            self.assertTrue(fixture.spin(1, lambda: new.props.volume >= target))
            self.assertAlmostEqual(math.hypot(old.props.volume, new.props.volume),
                                   1., places=6)
            if target == math.sqrt(.5):
                self.assertAlmostEqual(old.props.volume, target, delta=.05)
        self.assertTrue(fixture.spin(1, lambda: new.props.volume == 1.))
        self.assertEqual(self.player.props.position, 1)

    def test_early_end_finishes_the_incoming_fade_without_a_jump(self):
        self.player.set_volume(.6)
        self.app.props.settings.set_double('crossfade-seconds', 1.4)
        self.start()
        audio = self.player._gst_player
        old, new = audio._decks
        self.assertTrue(fixture.spin(3, lambda: audio._outgoing is old
                                     and new._player.props.volume >= .1))
        before = new._player.props.volume
        changes = []
        new._player.connect('notify::volume',
                            lambda p, _: changes.append(p.props.volume))
        old.emit('eos')
        self.assertIsNone(audio._outgoing)
        self.assertEqual(old.props.state, Playback.STOPPED)
        self.assertEqual(new._player.props.volume, before)
        self.assertTrue(fixture.spin(.4, lambda: new._player.props.volume >= .59999))
        self.assertTrue(any(before < value < .55 for value in changes))
        self.assertEqual(changes, sorted(changes))
        self.assertAlmostEqual(new._player.props.volume, .6)
        self.assertEqual(self.player.props.position, 1)

    def test_gapless_advance_preserves_volume(self):
        self.player.set_volume(.3)
        self.start()
        self.assertTrue(fixture.spin(4, lambda: self.player.props.position == 1))
        self.assertAlmostEqual(self.player._gst_player._active._player.props.volume, .3)
        self.player.stop()
        self.player.play()
        self.assertAlmostEqual(self.player._gst_player._active._player.props.volume, .3)

    def test_volume_popover_has_vertical_slider_above_mute(self):
        controls = VolumeControl(self.player)
        popover = controls._menu.props.popover
        slider = controls._scales[1]
        self.assertEqual(slider.get_orientation(), Gtk.Orientation.VERTICAL)
        self.assertTrue(slider.get_inverted())
        self.assertEqual(list(popover.get_child()), [slider, controls._buttons[1]])
        controls.mini_controls()
        for scale in (controls._scales[0], controls._scales[2]):
            self.assertEqual(scale.get_orientation(), Gtk.Orientation.HORIZONTAL)
            self.assertFalse(scale.get_inverted())

    def test_inline_popover_and_mpris_share_volume_and_restore_after_mute(self):
        controls = VolumeControl(self.player)
        host = Gtk.Window(child=controls)
        mpris = MPRIS.__new__(MPRIS)
        mpris._player = self.player
        mpris._properties_changed = Mock()
        for signal in ('notify::volume', 'notify::muted'):
            self.player.connect(signal, mpris._on_volume_changed)
        interface = MPRIS.MEDIA_PLAYER2_PLAYER_IFACE
        try:
            host.present()
            fixture.spin(.1)
            controls._scales[0].set_value(37)
            self.assertAlmostEqual(self.player.props.volume, .37)
            controls._buttons[0].emit('clicked')
            self.assertTrue(self.player.props.muted)
            self.assertEqual(mpris._get_volume(), 0)
            self.assertEqual(controls._scales[1].get_value(), 0)
            controls.props.visible_child_name = 'compact'
            controls._menu.popup()
            fixture.spin(.1)
            self.assertTrue(controls._menu.props.popover.get_mapped())
            controls._buttons[1].emit('clicked')
            self.assertEqual(controls._scales[1].get_value(), 37)
            controls._scales[1].set_value(0)
            self.assertTrue(self.player.props.muted)
            self.assertAlmostEqual(self.player.props.volume, .37)
            mpris._set(interface, 'Volume', .61)
            self.assertEqual(controls._scales[0].get_value(), 61)
            self.assertFalse(self.player.props.muted)
            self.assertAlmostEqual(mpris._get_volume(), .61)
            emitted = mpris._properties_changed.call_args.args[1]['Volume']
            self.assertAlmostEqual(emitted.unpack(), .61)
            for requested, expected in ((1.5, 1.), (-1., 0.)):
                mpris._set(interface, 'Volume', requested)
                self.assertEqual(mpris._get_volume(), expected)
            controls.props.visible_child_name = 'inline'
            fixture.spin(.3)
            self.assertFalse(controls._menu.props.popover.get_mapped())
        finally:
            controls._menu.popdown()
            fixture.spin(.25)
            host.destroy()

    def test_volume_and_mute_survive_restart_before_audio_starts(self):
        code = '''
import gi
gi.require_version('Gst', '1.0')
from gi.repository import Gio, Gst
from types import SimpleNamespace
from gnomemusic.gstplayer import GstPlayer
Gst.init(None)
settings = Gio.Settings.new('org.gnome.Music')
'''
        with tempfile.TemporaryDirectory() as config:
            env = dict(os.environ, GSETTINGS_BACKEND='keyfile', XDG_CONFIG_HOME=config)
            write = code + '''
settings.set_double('volume', .28)
settings.set_boolean('muted', True)
Gio.Settings.sync()
'''
            read = code + '''
import logging
app = SimpleNamespace(props=SimpleNamespace(settings=settings, log=logging.getLogger('test')))
deck = GstPlayer(app)
assert abs(deck._player.props.volume - .28) < 1e-6
assert deck._player.props.mute
assert deck._player.get_state(0)[1] == Gst.State.NULL
deck._player.set_state(Gst.State.NULL)
'''
            for script in (write, read):
                result = subprocess.run([sys.executable, '-c', script], env=env,
                                        capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode, 0, result.stderr)
