"""Run the real application without Tracker, then close its only window."""
from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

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
        window.set_default_size(390, 650)
        assert fixture.spin(2, lambda: window._compact_navigation.props.visible)
        assert not window._switcher_bar.props.visible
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
