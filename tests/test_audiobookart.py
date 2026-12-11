"""Local covers remain bounded, cancellable and independent of playback."""
import gc
import os
from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import patch
import weakref

import test_queue_audio as fixture
from gi.repository import GdkPixbuf, Gio, GLib, Gtk

from gnomemusic import audiobookart as art
from gnomemusic.audiobooks import Book


def write_cover(path, kind='jpeg', width=1000, height=1000, color=0x395b73ff):
    pixbuf = GdkPixbuf.Pixbuf.new(
        GdkPixbuf.Colorspace.RGB, False, 8, width, height)
    pixbuf.fill(color)
    pixbuf.savev(str(path), kind, [], [])


class AudiobookArtTests(unittest.TestCase):
    def setUp(self):
        fixture.CALLBACK_ERRORS.clear()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / 'cover.jpg'
        write_cover(self.path)
        self.book = Book('book', str(self.root / 'book.mp3'), 'Book',
                         cover=str(self.path), cover_version='1')
        self.box = Gtk.Box()
        self.host = Gtk.Window(child=self.box)
        self.addCleanup(self.host.destroy)

    def tearDown(self):
        self.host.destroy()
        self.assertTrue(fixture.spin(3, lambda:
            not art.BookCover._queue._async_active_pool
            and not art.BookCover._queue._async_pool))
        self.assertFalse(fixture.CALLBACK_ERRORS, fixture.CALLBACK_ERRORS)

    def image(self):
        image = Gtk.Image(width_request=74, height_request=74)
        cover = art.BookCover(image)
        cover.set_book(self.book)
        self.box.append(image)
        return image, cover

    def test_jpeg_png_resize_and_invalid_input_fallback(self):
        cancel = Gio.Cancellable()
        for suffix, kind in (('.jpg', 'jpeg'), ('.png', 'png')):
            path = self.root / ('image' + suffix)
            write_cover(path, kind, 1200, 800)
            image = art.read_cover(str(path), 74, cancel)
            self.assertEqual((image.get_width(), image.get_height()), (74, 49))
            with patch.object(art, 'MAX_PIXELS', 10):
                self.assertIsNone(art.read_cover(str(path), 74, cancel))
            with patch.object(art, 'MAX_BYTES', 1):
                self.assertIsNone(art.read_cover(str(path), 74, cancel))
        self.path.write_bytes(b'broken image')
        self.assertIsNone(art.read_cover(str(self.path), 74, cancel))
        self.path.unlink()
        self.assertIsNone(art.read_cover(str(self.path), 74, cancel))
        os.mkfifo(self.path)
        self.assertIsNone(art.read_cover(str(self.path), 74, cancel))

    def test_images_load_on_map_share_thumbnail_and_release_when_hidden(self):
        image, cover = self.image()
        self.assertIsNone(cover._request)
        self.host.present()
        self.assertTrue(fixture.spin(3, lambda: cover._texture is not None))
        texture = cover._texture
        self.assertLessEqual(texture.get_width(), 74 * image.get_scale_factor())
        other_image, other = self.image()
        self.assertTrue(fixture.spin(2, lambda: other._texture is texture))
        reference = weakref.ref(texture)
        del texture
        self.host.set_visible(False)
        self.assertIsNone(cover._texture)
        self.assertIsNone(other._texture)
        gc.collect()
        self.assertIsNone(reference())
        self.assertEqual(image.props.icon_name, 'audio-x-generic-symbolic')
        self.host.present()
        self.assertTrue(fixture.spin(3, lambda: cover._texture is not None))

    def test_old_load_cannot_overwrite_new_book_or_survive_hide(self):
        entered, release = Event(), Event()
        original = art.read_cover

        def delayed(path, size, cancel):
            entered.set()
            release.wait(3)
            return original(path, size, cancel)

        image, cover = self.image()
        with patch.object(art, 'read_cover', side_effect=delayed):
            try:
                self.host.present()
                self.assertTrue(fixture.spin(2, entered.is_set))
                request = cover._request
                cover.set_book(Book('next', self.book.audio, 'Without cover'))
                self.assertTrue(request.cancel.is_cancelled())
                release.set()
                self.assertTrue(fixture.spin(3, lambda:
                    not art.BookCover._queue._async_active_pool))
                self.assertIsNone(cover._texture)
                self.assertEqual(image.props.icon_name, 'audio-x-generic-symbolic')
                entered.clear()
                release.clear()
                cover.set_book(self.book)
                self.assertTrue(fixture.spin(2, entered.is_set))
                request = cover._request
                self.host.set_visible(False)
                self.assertTrue(request.cancel.is_cancelled())
            finally:
                release.set()

    def test_at_most_two_decoders_and_pending_work_is_cancelled(self):
        entered, release = [], Event()
        def delayed(path, size, cancel):
            entered.append(path)
            release.wait(3)
            return None

        with patch.object(art, 'read_cover', side_effect=delayed):
            try:
                covers = [self.image()[1] for _ in range(20)]
                self.host.present()
                self.assertTrue(fixture.spin(2, lambda: len(entered) == 2))
                fixture.spin(.15)
                self.assertEqual(len(entered), 2)
                self.host.set_visible(False)
                self.assertFalse(art.BookCover._queue._async_pool)
                self.assertTrue(all(c._request is None for c in covers))
            finally:
                release.set()

    def test_decoder_failure_finishes_and_does_not_block_next_cover(self):
        image, cover = self.image()
        with patch.object(art, 'read_cover', side_effect=GLib.Error('No decoder')):
            self.host.present()
            self.assertTrue(fixture.spin(2, lambda: cover._loaded))
            self.assertIsNone(cover._texture)
            self.assertIsNone(cover._request)
        self.book.cover_version = '2'
        cover.set_book(self.book)
        self.assertTrue(fixture.spin(3, lambda: cover._texture is not None))
