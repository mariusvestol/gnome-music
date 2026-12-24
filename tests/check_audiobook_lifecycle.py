"""Exercise the actual window with no Tracker, music library or network."""
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
# Do not activate network discovery services on the user's desktop.
os.environ['GRL_PLUGIN_LIST'] = 'grl-local-metadata'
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
    'chapters': [{'start': 0, 'title': 'Part One', 'level': 'part'},
                 {'start': 0, 'title': 'Chapter One'},
                 {'start': 2, 'title': 'Chapter Two'},
                 {'start': 8, 'title': 'Chapter Three'}],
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
        assert window._chapter_panel is None
        queue = window._sidebar_stack.get_child_by_name('queue')
        window._status_navpage.emit('audiobooks-requested')
        view = window.views[View.AUDIOBOOK]
        assert window._stack.props.visible_child_name == 'audiobooks'
        panel = window._chapter_panel
        assert window._sidebar_stack.props.visible_child is panel
        assert window._player_toolbar._queue_button.props.tooltip_text == 'Chapters'
        window.toggle_queue()
        assert fixture.spin(2, panel.get_mapped)
        assert panel._stack.props.visible_child_name == 'empty'
        assert fixture.spin(4, lambda: len(player.audiobooks.library.books) == 1)
        view.open_book(player.audiobooks.library.books[0])
        assert fixture.spin(4, lambda: view._transcript is not None)
        assert view._book.title == 'Lifecycle Book'
        player.play_pause()
        assert fixture.spin(3, lambda: player.props.state == Playback.PLAYING)
        player.set_position(3)
        assert fixture.spin(3, lambda: player.get_position() >= 2.9)
        assert fixture.spin(1, lambda: view._active == 1)
        transcript = view.transcript
        app.activate_action('mini-player', None)
        mini = app._mini_player
        assert fixture.spin(1, mini.get_mapped)
        assert not window.get_mapped()
        assert view._timer == 0 and view.transcript is None
        assert mini._transcript is transcript
        assert mini._speed.get_visible() and not mini._star.get_visible()
        mini._text_button.set_active(True)
        assert fixture.spin(1, lambda: mini._subtitle.get_label() == 'Chapter Two')
        assert mini._passage.get_label() == 'The second passage.'
        assert player.props.state == Playback.PLAYING
        mini._key(None, Gdk.KEY_Escape, 0, 0)
        assert fixture.spin(2, lambda: view.transcript and panel._model)
        assert mini._transcript is None and mini._progress_handler is None
        assert not mini.get_visible() and mini.get_application() is None
        assert app.get_windows() == [window]
        assert player.props.state == Playback.PLAYING
        assert panel._model.get_n_items() == 4
        assert fixture.spin(1, lambda: panel._active == 2 and 2 in panel._rows)
        assert panel._rows[0].props.label == 'PART ONE'
        assert panel._rows[0].has_css_class('chapter-heading')
        assert panel._rows[2].has_css_class('current-chapter')
        # Part headings do not seek. Chapter rows use the normal precise seek.
        panel._list.emit('activate', 0)
        assert player.get_position() >= 2.9
        panel._list.emit('activate', 3)
        assert fixture.spin(2, lambda: player.get_position() >= 7.9)
        assert fixture.spin(1, lambda: panel._active == 3)
        assert not panel._rows[2].has_css_class('current-chapter')
        assert panel._rows[3].has_css_class('current-chapter')
        player.pause()
        window.toggle_queue()
        assert fixture.spin(2, lambda: panel._model is None)
        assert panel._model is None and not panel._rows
        window.toggle_queue()
        assert fixture.spin(2, lambda: panel.get_mapped() and panel._active == 3)
        window._on_key_press(None, Gdk.KEY_f, 0, Gdk.ModifierType.CONTROL_MASK)
        assert not window._search.props.search_mode_active
        window.set_default_size(390, 650)
        assert fixture.spin(2, lambda: window._headerbar.pill.props.child_revealed)
        assert not window._library_split.props.show_sidebar
        assert fixture.spin(2, lambda: view.get_width() <= 390), view.get_width()
        assert window._queue_split.props.collapsed
        if not window._queue_split.props.show_sidebar:
            window.toggle_queue()
        assert fixture.spin(2, lambda: panel._model is not None)
        panel._list.emit('activate', 2)
        assert not window._queue_split.props.show_sidebar
        assert fixture.spin(2, lambda: 1.9 <= player.get_position() < 3)
        assert fixture.spin(2, lambda: player.get_position() >= 2.9)
        # The reader releases its content when switching tabs, while audio
        # and the saved position continue independently.
        window._show_radio()
        assert window._sidebar_stack.props.visible_child is queue
        assert window._player_toolbar._queue_button.props.tooltip_text == 'Queue'
        assert panel._model is None
        assert view._transcript is None and view._timer == 0
        assert player.props.state == Playback.PLAYING
        window._show_audiobooks()
        assert fixture.spin(3, lambda: view._transcript is not None)
        window.toggle_queue()
        assert fixture.spin(2, lambda: panel.get_mapped() and panel._active == 2)
        # Returning to the shelf clears chapter content without stopping audio.
        view._back()
        assert panel._model is None
        assert panel._stack.props.visible_child_name == 'empty'
        assert player.props.state == Playback.PLAYING
        assert panel._empty.props.title == 'Choose an Audiobook'
        # An MP3 without chapter metadata remains playable.
        book = player.audiobooks.library.books[0]
        book.transcript = ''
        view.open_book(book)
        assert panel._empty.props.title == 'No Chapters'
        assert panel._model is None
        app.activate_action('mini-player', None)
        assert fixture.spin(1, mini.get_mapped)
        assert not mini._text_button.get_visible()
        assert not mini._passage.get_visible()
        assert mini._job is None
        assert not fixture.CALLBACK_ERRORS, fixture.CALLBACK_ERRORS
    except Exception:
        import traceback
        errors.append(traceback.format_exc())
    finally:
        if app._mini_active():
            app._mini_player.close()
        else:
            window.close()
    return GLib.SOURCE_REMOVE


app.connect_after('activate', lambda *_: GLib.timeout_add(1200, check))
# A fresh account may not have an XDG music directory yet.
with patch.object(GLib, 'get_user_special_dir', return_value=None):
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
