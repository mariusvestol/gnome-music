# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""Integration tests with a private bus, fake output and six silent tracks."""

import json
import os
from pathlib import Path
import pty
import select
import shutil
import subprocess
import sys
import tempfile
import termios
import time
import unittest
import wave

ROOT = Path(__file__).resolve().parents[1]
BINARY = ROOT / 'terminal/target/release/music'
PYTHON = '/usr/bin/python3'
CONFIG = """<busconfig>
  <type>session</type>
  <listen>unix:tmpdir=/tmp</listen>
  <policy context="default">
    <allow send_destination="*"/>
    <allow receive_sender="*"/>
    <allow own="*"/>
  </policy>
</busconfig>"""


def eventually(condition, seconds=8):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return
        time.sleep(.04)
    raise AssertionError(f'Timed out waiting for {condition}')


def host():
    """Start the real launcher, replacing only the sound hardware."""
    import gi
    gi.require_versions({'Gst': '1.0', 'Grl': '0.3', 'Tracker': '3.0'})
    from gi.repository import Gst
    from gnomemusic.gstplayer import GstPlayer
    from gnomemusic.controls import Controls
    import runpy

    handle = Controls.handle
    def record(self, request):
        with (Path.home() / 'commands').open('a') as trace:
            print(request['op'], file=trace)
        return handle(self, request)
    Controls.handle = record

    original = GstPlayer.__init__

    def silent(self, *args):
        original(self, *args)
        sink = Gst.ElementFactory.make('fakesink')
        sink.props.sync = True
        self._player.props.audio_sink = sink

    GstPlayer.__init__ = silent
    runpy.run_path(str(ROOT / 'run-local'), run_name='__main__')


def miner(bus):
    """Serve only fixture URIs in the session's Tracker graph."""
    from gi.repository import Tracker
    db = Tracker.SparqlConnection.new(
        Tracker.SparqlConnectionFlags.NONE, None,
        Tracker.sparql_get_ontology_nepomuk(), None)
    endpoint = Tracker.EndpointDBus.new(db, bus, None, None)
    for i in range(6):
        path = Path.home() / 'Music' / f'{i}.wav'
        with wave.open(str(path), 'w') as audio:
            audio.setparams((1, 2, 8000, 0, 'NONE', ''))
            audio.writeframes(bytes(8000 * 2 * 30))
        db.update(f"""
            INSERT DATA {{ GRAPH tracker:Audio {{
              <urn:artist> a nmm:Artist ; nmm:artistName 'London' .
              <urn:album> a nmm:MusicAlbum ; nie:title 'First edition' .
              <{path.as_uri()}> a nfo:FileDataObject .
              <urn:track{i}> a nmm:MusicPiece ; nie:title 'Day {i}' ;
                nie:isStoredAs <{path.as_uri()}> ; nmm:artist <urn:artist> ;
                nmm:musicAlbum <urn:album> ; nfo:duration 30 ;
                nmm:trackNumber {i+1} .
            }} }}
        """, None)
    # GStreamer recognizes the silent WAV by its contents.
    shutil.copyfile(path, Path.home() / 'Audiobooks' / 'Reader.mp3')
    return endpoint


def scenario(desktop_first):
    import gi
    gi.require_version('Tracker', '3.0')
    from gi.repository import Gio, GLib
    from gnomemusic.engine import NAME, PATH, APP_ID

    def new_bus():
        return Gio.DBusConnection.new_for_address_sync(
            os.environ['DBUS_SESSION_BUS_ADDRESS'],
            Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT |
            Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION, None, None)

    # The Tracker endpoint requires a main loop in its own process.
    if sys.argv[-1] == 'miner':
        bus = new_bus()
        endpoint = miner(bus)
        Gio.bus_own_name_on_connection(
            bus, 'org.freedesktop.Tracker3.Miner.Files',
            Gio.BusNameOwnerFlags.NONE, None, None)
        GLib.MainLoop().run()
        del endpoint
        return

    bus = new_bus()

    def owns(name):
        return bus.call_sync(
            'org.freedesktop.DBus', '/org/freedesktop/DBus',
            'org.freedesktop.DBus', 'NameHasOwner', GLib.Variant('(s)', (name,)),
            None, Gio.DBusCallFlags.NONE, 4000, None).unpack()[0]

    def engine(client, method, params=None):
        return client.call_sync(NAME, PATH, NAME, method, params, None,
                                Gio.DBusCallFlags.NONE, 5000, None).unpack()

    def call(op='state', **args):
        body = GLib.Variant('(s)', (json.dumps(dict(op=op, **args)),))
        return json.loads(engine(client, 'Call', body)[0])

    def close_window():
        bus.call_sync(APP_ID, '/org/gnome/Music/Mod', 'org.gtk.Actions',
                      'Activate', GLib.Variant('(sava{sv})', ('quit', [], {})),
                      None, Gio.DBusCallFlags.NONE, 5000, None)
        time.sleep(.15)

    def run_terminal():
        master, slave = pty.openpty()
        termios.tcsetwinsize(slave, (24, 100))
        try:
            p = subprocess.Popen([BINARY], stdin=slave, stdout=slave, stderr=slave)
        finally:
            os.close(slave)
        try:
            output = bytearray()

            def rendered():
                if select.select([master], [], [], .1)[0]:
                    output.extend(os.read(master, 32768))
                return b'Day' in output

            eventually(rendered)
            os.write(master, b'm')
            eventually(lambda: call()['muted'])
            # Changes from a different client must wake the TUI without input.
            output.clear()
            def received(text):
                rendered()
                return text.encode() in output

            call('toggle')
            eventually(lambda: received('▶'))
            eventually(lambda: call()['state'] == 'PAUSED')
            os.write(master, b'7')
            eventually(lambda: received('Up Next'))
            trace = Path.home() / 'commands'
            time.sleep(.25)
            baseline = trace.read_text()
            time.sleep(1.7)
            assert trace.read_text() == baseline, 'unexpected requests while paused'
            # Star a queued song from a different client. The live terminal
            # must repaint its row without downloading the queue again.
            output.clear()
            call('star', id=ids[4])
            eventually(lambda: received('★'))
            requests = trace.read_text()[len(baseline):].splitlines()
            assert 'catalog' in requests and 'queue' not in requests, requests
            output.clear()
            call('clear', revision=call()['queue'])
            eventually(lambda: received('Queue a song'))
            output.clear()
            call('first', id=ids[4])
            eventually(lambda: received('Day 4'))
            output.clear()
            call('toggle')
            eventually(lambda: received('Ⅱ'))
            eventually(lambda: call()['state'] == 'PLAYING')
            return p, master
        except BaseException:
            p.kill()
            p.wait()
            os.close(master)
            raise

    server = subprocess.Popen([PYTHON, __file__, 'miner'])
    app = tui = None
    try:
        eventually(lambda: owns('org.freedesktop.Tracker3.Miner.Files'))
        env = dict(os.environ)
        args = [PYTHON, __file__, 'host']
        if not desktop_first:
            env.pop('DISPLAY', None)
            env.pop('WAYLAND_DISPLAY', None)
            args.append('--engine')
        app = subprocess.Popen(args, env=env)
        eventually(lambda: owns(NAME))
        client = new_bus()
        engine(client, 'Attach')
        eventually(lambda: len(call('catalog')['tracks']) == 6)
        assert owns('org.mpris.MediaPlayer2.' + APP_ID)
        if not desktop_first:
            assert 'libgtk-4' not in Path(f'/proc/{app.pid}/maps').read_text()
        tracks = sorted(call('catalog')['tracks'], key=lambda t: t['title'])
        ids = [s['id'] for s in tracks]
        call('play', ids=ids, index=1)
        eventually(lambda: call()['elapsed'] > .1)
        call('add', id=ids[4])
        call('first', id=ids[5])
        old = call('queue')
        assert old['manual'] == 2
        assert [t['id'] for t in old['tracks'][:2]] == [ids[5], ids[4]]
        first = old['first']
        call('move', revision=old['revision'], index=first, target=first+1)
        moved = call('queue')
        delta = call('queue', since=old['revision'])
        assert 'tracks' not in delta and delta['base'] == old['revision']
        assert delta['edits'] == [{'size': len(old['tracks']), 'move': [0, 1]}]
        assert [t['id'] for t in moved['tracks'][:2]] == [ids[4], ids[5]]
        call('promote', revision=moved['revision'], index=first+2)
        promoted = call('queue')
        assert promoted['manual'] == 3
        assert promoted['tracks'][0]['id'] == ids[2]
        call('remove', revision=promoted['revision'], index=first)
        batch = call('queue', since=moved['revision'])
        assert [e.get('move') for e in batch['edits']] == [[2, 0], None]
        assert batch['edits'][1]['removed'] == 1
        call('play', ids=ids[:4], index=0)
        eventually(lambda: call()['elapsed'] > .1)
        assert call('queue')['manual'] == 2
        assert 'tracks' in call('queue', since=old['revision'])
        assert [t['id'] for t in call('queue')['tracks'][:2]] == [ids[4], ids[5]]
        try:
            call('remove', revision=old['revision'], index=old['first'])
        except GLib.Error as error:
            assert 'Queue changed' in str(error)
        else:
            raise AssertionError('stale edits must fail')
        before_star = call('catalog')['revision']
        call('star', id=ids[0])
        changes = call('catalog', since=before_star)
        assert 'tracks' not in changes and changes['base'] == before_star
        assert {'id': ids[0], 'favorite': True} in changes['changes']
        assert call('catalog', since=changes['revision'])['changes'] == []
        assert 'tracks' in call('catalog', since=changes['revision'] + 100)
        assert call()['favorite']
        assert call('catalog')['tracks']
        assert call('volume', delta=-.15)['volume'] < .9
        assert call('shuffle')['shuffle']
        assert call('repeat')['repeat'] == 'ALL'
        assert call('equalizer')['equalizer']
        assert call('fade', step=1)['fade'] == 1
        assert call('queue')['manual'] == 2
        call('books')
        eventually(lambda: len(call('books')) == 1)
        call('book', id=call('books')[0]['id'])
        eventually(lambda: call()['kind'] == 'Audiobooks' and call()['elapsed'] > .1)
        call('resume')
        eventually(lambda: call()['id'] == ids[0] and call()['elapsed'] > .3)
        before = call()
        if os.environ.get('DISPLAY'):
            subprocess.run([ROOT / 'run-local'], check=True, timeout=10)
            eventually(lambda: owns(APP_ID))
            time.sleep(.45)
            after = call()
            assert after['elapsed'] >= before['elapsed']
            assert after['id'] == before['id'] and after['favorite']
            assert call('queue')['manual'] == 2
        if BINARY.is_file():
            tui, master = run_terminal()
        if os.environ.get('DISPLAY'):
            close_window()
        assert call()['state'] == 'PLAYING'
        client.close_sync(None)
        if tui:
            time.sleep(.2)
            assert owns(NAME)
            if desktop_first:
                tui.kill()
            else:
                os.write(master, b'q')
            tui.wait(timeout=4)
            if not desktop_first:
                assert tui.returncode == 0
        assert app.wait(timeout=5) == 0
        assert not owns(NAME)
    finally:
        if tui:
            if tui.poll() is None:
                tui.kill()
                tui.wait()
            os.close(master)
        if app and app.poll() is None:
            app.terminate()
            app.wait(timeout=4)
        server.terminate()
        server.wait(timeout=4)


class TerminalTests(unittest.TestCase):
    def check_session(self, order):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            for folder in ('Music', 'Audiobooks', '.config'):
                (home / folder).mkdir()
            (home / '.config/user-dirs.dirs').write_text('XDG_MUSIC_DIR="$HOME/Music"\n')
            config = home / 'bus.conf'
            config.write_text(CONFIG)
            env = dict(os.environ, PYTHONPATH=str(ROOT), HOME=tmp,
                       GSETTINGS_BACKEND='memory', GTK_A11Y='none',
                       XDG_CONFIG_HOME=tmp+'/.config', XDG_DATA_HOME=tmp+'/.local/share',
                       XDG_CACHE_HOME=tmp+'/.cache', XDG_STATE_HOME=tmp+'/.local/state',
                       GCOV_PREFIX=tmp+'/gcov', TERM='xterm-256color')
            result = subprocess.run(
                ['dbus-run-session', f'--config-file={config}', '--', PYTHON,
                 __file__, order], cwd=ROOT, env=env, timeout=45,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertNotIn('Traceback', result.stdout)

    def test_terminal_first(self):
        self.check_session('headless')

    @unittest.skipUnless(os.environ.get('DISPLAY'), 'needs a test display')
    def test_desktop_first(self):
        self.check_session('desktop')


if __name__ == '__main__':
    if 'host' in sys.argv:
        host()
    elif sys.argv[-1] in ('headless', 'desktop', 'miner'):
        scenario(sys.argv[-1] == 'desktop')
    else:
        unittest.main()
