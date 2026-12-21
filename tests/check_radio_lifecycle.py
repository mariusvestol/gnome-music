"""Run the real application without Tracker, then close its only window."""
from pathlib import Path
import os
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Do not activate network discovery services on the user's desktop.
os.environ['GRL_PLUGIN_LIST'] = 'grl-local-metadata'
import test_queue_audio as fixture
from gi.repository import Gdk, GLib, Gst

from gnomemusic.application import Application
from gnomemusic.gstplayer import Playback
from gnomemusic.radio import RadioStation
from gnomemusic.trackerwrapper import TrackerWrapper
from gnomemusic.utils import View

sys.excepthook = sys.__excepthook__
errors = []

with patch.object(TrackerWrapper, '_setup_host_miner_fs'), \
        patch.object(TrackerWrapper, '_setup_local_db'):
    app = Application('org.gnome.Music.RadioLifecycleTest', 'Test')
app.props.settings.set_boolean('window-maximized', False)
app.props.settings.set_value('window-size', GLib.Variant('ai', [800, 650]))

player = app.props.player
for deck in player._gst_player._decks:
    sink = Gst.ElementFactory.make('fakesink')
    sink.props.sync = True
    deck._player.props.audio_sink = sink


def check():
    window = app.props.window
    try:
        assert window.views[View.ALBUM] is None
        window._status_navpage.emit('radio-requested')
        assert window._stack.props.visible_child_name == 'radio'
        # No library means no search view or playlist widget to dereference.
        window._on_key_press(None, Gdk.KEY_f, 0, Gdk.ModifierType.CONTROL_MASK)
        window._search.props.search_mode_active = True
        assert not window._search.props.search_mode_active
        # Both navigation modes keep the same page, even without Tracker.
        key = 'show-navigation-sidebar'
        assert window._library_split.props.show_sidebar
        assert not window._headerbar._buttons['search'].props.sensitive
        window._sidebar.toggle.emit('clicked')
        assert fixture.spin(2, lambda: window._headerbar.pill.props.child_revealed)
        assert not app.props.settings.get_boolean(key)
        assert window._stack.props.visible_child_name == 'radio'
        window._headerbar.toggle.emit('clicked')
        assert fixture.spin(2, lambda: not window._headerbar.pill.props.child_revealed)
        assert app.props.settings.get_boolean(key)
        window.set_default_size(390, 650)
        assert fixture.spin(2, lambda: window._headerbar.pill.props.child_revealed)
        assert not window._library_split.props.show_sidebar
        window._headerbar.toggle.emit('clicked')
        assert window._library_split.props.show_sidebar
        window._sidebar._rows['radio'].activate()
        assert fixture.spin(2, lambda: not window._library_split.props.show_sidebar)
        assert app.props.settings.get_boolean(key)
        window.views[View.RADIO]._station_card.emit('clicked')
        assert window._stack.props.visible_child_name == 'radio'
        assert window.props.navigation_view.props.visible_page is window._main_navigation_page
        offline = sys.argv[-1] == 'offline'
        if offline:
            assert fixture.spin(6, lambda: player.props.state == Playback.STOPPED)
            assert 'Unable to connect' in player.props.radio_status
            assert player.props.radio_metadata is None
        else:
            assert fixture.spin(6, lambda: player.props.state == Playback.PLAYING)
        assert not window.views[View.RADIO]._resume_button.props.visible
        app.activate_action('mini-player', None)
        mini = app._mini_player
        assert fixture.spin(1, mini.get_mapped)
        assert not mini._timeline.get_visible()
        assert not mini._next.get_visible()
        assert mini._live.get_visible() != offline
        if not offline:
            assert player.props.state == Playback.PLAYING
            assert mini._play.props.icon_name == 'music-stop-symbolic'
        app.activate_action('mini-player', None)
        assert fixture.spin(1, window.get_mapped)
        assert mini.get_application() is None
        volume = window._player_toolbar._volume_control
        volume._menu.popup()
        assert fixture.spin(1, volume._menu.props.popover.get_mapped)
        volume._scales[1].set_value(30)
        assert abs(player.props.volume - .3) < 1e-6
        # Closing with the compact volume popover open must release audio too.
    except Exception as error:
        errors.append(str(error))
        import traceback
        traceback.print_exc()
    finally:
        if app._mini_active():
            app._mini_player.close()
        else:
            window.close()
    return GLib.SOURCE_REMOVE


def activated(*args):
    GLib.timeout_add(1200, check)


app.connect_after('activate', activated)
with patch('gnomemusic.views.radioview.NRJ_FRANCE',
           RadioStation('local', 'Local radio', sys.argv[1])):
    app.run([])
assert not errors, errors
assert player.props.state == Playback.STOPPED
assert player._gst_player._timer == 0
for deck in player._gst_player._decks:
    assert deck._clock_id == 0
    assert deck._player.get_state(0)[1] == Gst.State.NULL
print('Radio application shutdown passed')
