"""Local radio fallback art never overrides live art or starts network work."""
import gc
from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import patch
import weakref

import test_queue_audio as fixture
from gi.repository import Gdk, GdkPixbuf, GObject, Gtk
from test_audiobookart import write_cover

from gnomemusic import audiobookart, radiocover as art
from gnomemusic.radio import RadioStation
from gnomemusic.radiometadata import RadioMetadata
from gnomemusic.utils import ArtSize, DefaultIconType


class Player(GObject.Object):
    radio_station = GObject.Property(type=object)
    radio_metadata = GObject.Property(type=object)


class RadioCoverTests(unittest.TestCase):
    def setUp(self):
        fixture.CALLBACK_ERRORS.clear()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.folder_patch = patch.object(art, 'cover_folder', return_value=self.root)
        self.folder_patch.start()
        self.addCleanup(self.folder_patch.stop)
        self.station = RadioStation('test', 'Test Radio', 'https://unused.invalid')
        folder = self.root / self.station.id
        folder.mkdir()
        self.path = folder / 'cover.jpg'
        write_cover(self.path)
        self.player = Player()
        self.box = Gtk.Box()
        self.window = Gtk.Window(child=self.box)
        self.addCleanup(self.window.destroy)

    def tearDown(self):
        self.window.destroy()
        self.assertTrue(fixture.spin(3, lambda:
            not art.RadioCover._queue._async_active_pool
            and not art.RadioCover._queue._async_pool))
        self.assertFalse(fixture.CALLBACK_ERRORS, fixture.CALLBACK_ERRORS)

    def image(self):
        image = Gtk.Image(width_request=74, height_request=74)
        cover = art.RadioCover(image, self.player, ArtSize.SMALL)
        cover.set_station(self.station)
        self.box.append(image)
        return image, cover

    def live(self):
        pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 105, 105)
        pixbuf.fill(0xcc9966ff)
        texture = Gdk.Texture.new_for_pixbuf(pixbuf)
        self.player.props.radio_station = self.station
        self.player.props.radio_metadata = RadioMetadata('Live song', cover=texture)
        return texture

    def test_priority_live_local_icon_and_no_work_while_hidden(self):
        image, cover = self.image()
        with patch.object(audiobookart, 'read_cover', wraps=audiobookart.read_cover) as read:
            fixture.spin(.2)
            read.assert_not_called()
            self.window.present()
            self.assertTrue(fixture.spin(3, lambda: cover._fallback is not None))
            fallback = cover._fallback
            self.assertIs(image.props.paintable._texture, fallback)
            self.assertLessEqual(fallback.get_width(), 74 * image.get_scale_factor())
            live = self.live()
            self.assertIs(image.props.paintable._texture, live)
            self.player.props.radio_metadata = RadioMetadata('Next song')
            self.assertIs(image.props.paintable._texture, fallback)
            self.assertEqual(read.call_count, 1)
            self.window.set_visible(False)
            self.assertIsNone(image.props.paintable._texture)
            self.assertIsNone(cover._fallback)
            self.path.unlink()
            self.window.present()
            fixture.spin(.2)
            self.assertIsNone(image.props.paintable._texture)
            self.assertEqual(image.props.paintable.props.icon_type, DefaultIconType.RADIO)
            self.assertEqual(read.call_count, 1)

    def test_live_image_skips_local_decode_and_broken_file_falls_back(self):
        live = self.live()
        self.path.write_bytes(b'broken image')
        image, cover = self.image()
        with patch.object(audiobookart, 'read_cover', wraps=audiobookart.read_cover) as read:
            self.window.present()
            fixture.spin(.2)
            self.assertIs(image.props.paintable._texture, live)
            read.assert_not_called()
            self.player.props.radio_metadata = None
            self.assertTrue(fixture.spin(3, lambda: read.call_count == 1 and cover._request is None))
            self.assertIsNone(image.props.paintable._texture)
            # Missing/bad covers do not retry on every broadcast notification.
            for n in range(5):
                self.player.props.radio_metadata = RadioMetadata(str(n))
            fixture.spin(.2)
            self.assertEqual(read.call_count, 1)

    def test_reopening_radio_refreshes_cover_in_already_visible_player_bar(self):
        self.path.unlink()
        image, bar = self.image()
        self.window.present()
        fixture.spin(.2)
        self.assertTrue(bar._attempted)
        self.assertIsNone(image.props.paintable._texture)
        # The agent adds a logo while the player bar remains on screen.
        write_cover(self.path)
        card_image = Gtk.Image(width_request=192, height_request=192)
        card = art.RadioCover(card_image, self.player, ArtSize.MEDIUM)
        card.set_station(self.station)
        self.box.append(card_image)
        self.assertTrue(fixture.spin(3, lambda:
            card._fallback is not None and bar._fallback is not None))
        self.assertIs(image.props.paintable._texture, bar._fallback)
        self.assertLessEqual(bar._fallback.get_width(), 74 * image.get_scale_factor())
        self.assertLessEqual(card._fallback.get_width(), 192 * image.get_scale_factor())
        # Reopening the tab also propagates replacement and removal, without
        # polling or remapping the player bar. Live art still takes priority.
        old = bar._fallback
        live = self.live()
        write_cover(self.path, color=0xa83244ff)
        card_image.set_visible(False)
        self.player.props.radio_metadata = None
        card_image.set_visible(True)
        self.assertTrue(fixture.spin(3, lambda:
            bar._fallback is not None and bar._fallback is not old))
        self.player.props.radio_metadata = RadioMetadata('Live song', cover=live)
        self.assertIs(image.props.paintable._texture, live)
        self.path.unlink()
        card_image.set_visible(False)
        self.player.props.radio_metadata = None
        card_image.set_visible(True)
        self.assertTrue(fixture.spin(1, lambda: bar._fallback is None))
        self.assertIsNone(image.props.paintable._texture)

    def test_late_local_result_cannot_replace_live_image_or_another_station(self):
        entered, release = Event(), Event()
        original = audiobookart.read_cover

        def delayed(path, size, cancel):
            entered.set()
            release.wait(3)
            return original(path, size, cancel)

        image, cover = self.image()
        with patch.object(audiobookart, 'read_cover', side_effect=delayed):
            try:
                self.window.present()
                self.assertTrue(fixture.spin(2, entered.is_set))
                request = cover._request
                live = self.live()
                self.assertTrue(request.cancel.is_cancelled())
                release.set()
                self.assertTrue(fixture.spin(3, lambda: not art.RadioCover._queue._async_active_pool))
                self.assertIs(image.props.paintable._texture, live)
                cover.set_station(RadioStation('other', 'Other', 'https://unused.invalid'))
                self.assertIsNone(image.props.paintable._texture)
                self.assertIsNone(cover._fallback)
            finally:
                release.set()

    def test_png_shared_thumbnail_release_and_return_to_other_media(self):
        self.path.unlink()
        write_cover(self.root / 'test/cover.png', 'png')
        image, cover = self.image()
        self.window.present()
        self.assertTrue(fixture.spin(3, lambda: cover._fallback is not None))
        other_image, other = self.image()
        self.assertTrue(fixture.spin(2, lambda: other._fallback is cover._fallback))
        reference = weakref.ref(cover._fallback)
        self.window.set_visible(False)
        gc.collect()
        self.assertIsNone(reference())
        # An inactive radio helper cannot overwrite the music/book cover.
        cover.set_station(None)
        image.set_from_icon_name('folder-music-symbolic')
        self.window.present()
        self.live()
        fixture.spin(.2)
        self.assertEqual(image.props.icon_name, 'folder-music-symbolic')
