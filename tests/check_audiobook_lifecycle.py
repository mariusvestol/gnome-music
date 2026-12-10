"""Exercise the actual window with no Tracker, music library or network."""
import json
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import test_queue_audio as fixture
from gi.repository import Gdk, GLib, Gst

from gnomemusic.application import Application
from gnomemusic.audiobookplayer import AudiobookPlayer
from gnomemusic.audiobooks import BookLibrary
from gnomemusic.gstplayer import Playback
from gnomemusic.trackerwrapper import TrackerWrapper
from gnomemusic.utils import View


def report(*error):
    fixture.CALLBACK_ERRORS.append(error)
    sys.__excepthook__(*error)


sys.excepthook = report
temp = tempfile.TemporaryDirectory()
root = Path(temp.name)
folder = root / 'books'
folder.mkdir()
audio = folder / 'book.mp3'
audio.symlink_to(Path(sys.argv[1]))
sidecar = folder / 'text.json'
sidecar.write_text(json.dumps({
    'title': 'Lifecycle Book', 'audioFile': 'book.mp3',
    'segments': [{'start': 0, 'text': 'A chapter to listen to.'},
                 {'start': 2, 'text': 'The second passage.'}]}))
with patch.object(TrackerWrapper, '_setup_host_miner_fs'), \
        patch.object(TrackerWrapper, '_setup_local_db'):
    app = Application('org.gnome.Music.AudiobookLifecycleTest', 'Test')
app.props.settings.set_boolean('window-maximized', False)
app.props.settings.set_value('window-size', GLib.Variant('ai', [900, 650]))
player = app.props.player
player._audiobooks = AudiobookPlayer(player, root / 'catalog.json', folder)
for deck in player._gst_player._decks:
    sink = Gst.ElementFactory.make('fakesink')
    sink.props.sync = True
    deck._player.props.audio_sink = sink
errors = []


def check():
    window = app.props.window
    try:
        assert window.views[View.ALBUM] is None
        window._status_navpage.emit('audiobooks-requested')
        view = window.views[View.AUDIOBOOK]
        assert window._stack.props.visible_child_name == 'audiobooks'
        assert fixture.spin(4, lambda: len(player.audiobooks.library.books) == 1)
        view.open_book(player.audiobooks.library.books[0])
        assert fixture.spin(4, lambda: view._transcript is not None)
        assert view._book.title == 'Lifecycle Book'
        player.play_pause()
        assert fixture.spin(3, lambda: player.props.state == Playback.PLAYING)
        player.set_position(3)
        assert fixture.spin(3, lambda: player.get_position() >= 2.9)
        assert fixture.spin(1, lambda: view._active == 1)
        window._on_key_press(None, Gdk.KEY_f, 0, Gdk.ModifierType.CONTROL_MASK)
        assert not window._search.props.search_mode_active
        window.set_default_size(390, 650)
        assert fixture.spin(2, lambda: window._compact_navigation.props.visible)
        assert fixture.spin(2, lambda: view.get_width() <= 390), view.get_width()
        # The reader releases its content when switching tabs, while audio
        # and the saved position continue independently.
        window._show_radio()
        assert view._transcript is None and view._timer == 0
        assert player.props.state == Playback.PLAYING
        window._show_audiobooks()
        assert fixture.spin(3, lambda: view._transcript is not None)
        assert not fixture.CALLBACK_ERRORS, fixture.CALLBACK_ERRORS
    except Exception:
        import traceback
        errors.append(traceback.format_exc())
    finally:
        window.close()
    return GLib.SOURCE_REMOVE


app.connect_after('activate', lambda *_: GLib.timeout_add(1200, check))
app.run([])
assert not errors, errors
assert not fixture.CALLBACK_ERRORS, fixture.CALLBACK_ERRORS
assert player.props.state == Playback.STOPPED
assert player._gst_player._timer == 0
assert app.props.window.views[View.AUDIOBOOK]._timer == 0
assert BookLibrary(root / 'catalog.json').books[0].position >= 2.9
for deck in player._gst_player._decks:
    assert deck._clock_id == 0
    assert deck._player.get_state(0)[1] == Gst.State.NULL
temp.cleanup()
print('Audiobook application shutdown passed')
