"""Radio thumbnails stay bounded, optional and independent of text/audio."""
from contextlib import ExitStack
import gc
import struct
import unittest
from unittest.mock import patch
import weakref

from gnomemusic import nrjmetadata as nrj, radioart
from gi.repository import GdkPixbuf
from test_nrjmetadata import metadata_server, payload, spin


def thumbnail(kind='jpeg', size=105):
    pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, size, size)
    pixbuf.fill(0x395b73ff)
    return pixbuf.save_to_bufferv(kind, [], [])[1]


class RadioArtTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.server = self.stack.enter_context(metadata_server())
        self.server.data = payload(cov='cover.jpg')
        self.server.art_data = thumbnail()
        base = self.server.url.rsplit('/', 1)[0] + '/art/'
        for target, name, value in ((nrj, 'ENDPOINT', self.server.url),
                                    (nrj, 'SETTLE_MS', 5),
                                    (nrj, 'MIN_INTERVAL', .03),
                                    (radioart, 'BASE_URL', base)):
            self.stack.enter_context(patch.object(target, name, value))
        self.values = []
        self.reader = nrj.NrjMetadata(self.values.append)
        self.addCleanup(lambda: self.reader.close())

    def start(self):
        self.reader.set_track('5645-5645')
        self.assertTrue(spin(2, lambda: len(self.values) > 0))
        self.assertEqual(self.values[0].artist, 'VIANNEY')

    def test_small_image_is_fetched_once_and_released_on_close(self):
        self.start()
        self.assertTrue(spin(2, lambda: self.values[-1].cover is not None))
        cover = self.values[-1].cover
        self.assertEqual((cover.get_width(), cover.get_height()), (105, 105))
        self.assertEqual([p for p, _ in self.server.requests], ['/current', '/art/cover.jpg'])
        self.reader.set_track('5645-5645')
        spin(.1)
        self.assertEqual(len(self.server.requests), 2)
        weak = weakref.ref(cover)
        del cover
        self.values.clear()
        self.reader.close()
        spin(.05)
        gc.collect()
        self.assertIsNone(weak())
        self.assertIsNone(self.reader._art)
        self.assertIsNone(self.reader._current)
        self.assertIsNone(self.reader._session)

    def test_image_failures_preserve_text_and_allow_next_track(self):
        for mode in ('http', 'invalid', 'large-download', 'large-dimensions',
                     'slow-headers', 'slow-body', 'redirect'):
            with self.subTest(mode=mode), patch.object(radioart, 'DEADLINE_MS', 100):
                self.reader.close()
                self.reader = nrj.NrjMetadata(self.values.append)
                self.server.requests.clear()
                self.server.release.clear()
                self.server.art_status = 503 if mode == 'http' else (302 if mode == 'redirect' else 200)
                self.server.art_slow_headers = mode == 'slow-headers'
                self.server.art_slow_body = mode == 'slow-body'
                self.server.art_data = {'invalid': b'not an image',
                    'large-download': b'x' * (radioart.MAX_BYTES + 1),
                    'large-dimensions': thumbnail('png', 512)}.get(mode, thumbnail())
                self.values.clear()
                self.start()
                self.assertTrue(spin(2, lambda: len(self.server.requests) == 2))
                spin(.2)
                self.assertFalse(self.reader._failed)
                self.assertEqual(self.values[-1].artist, 'VIANNEY')
                self.assertIsNone(self.values[-1].cover)
                self.server.release.set()
                self.server.art_slow_headers = self.server.art_slow_body = False
                self.server.art_status = 200
                self.server.art_data = thumbnail()
                self.server.data = payload(track='123-456', cov='next.jpg')
                self.reader.set_track('123-456')
                self.assertTrue(spin(2, lambda: self.values[-1].cover is not None))
                self.server.data = payload(cov='cover.jpg')
        self.reader.close()

    def test_disabled_or_invalid_reference_does_not_download(self):
        cases = [(False, 'cover.jpg'), (True, 'https://elsewhere/image.jpg'),
                 (True, '../large.jpg'), (True, 'nested/image.png'), (True, None)]
        for enabled, reference in cases:
            with self.subTest(reference=reference, enabled=enabled), \
                    patch.object(radioart, 'ENABLED', enabled):
                self.reader.close()
                self.reader = nrj.NrjMetadata(self.values.append)
                self.values.clear()
                self.server.requests.clear()
                self.server.data = payload(cov=reference)
                self.start()
                spin(.1)
                self.assertEqual([p for p, _ in self.server.requests], ['/current'])
                self.assertIsNone(self.values[-1].cover)
        self.reader.close()

    def test_pending_image_cannot_publish_after_track_change_or_stop(self):
        for stop in (False, True):
            with self.subTest(stop=stop):
                self.reader.close()
                self.reader = nrj.NrjMetadata(self.values.append)
                self.values.clear()
                self.server.requests.clear()
                self.server.release.clear()
                self.server.art_slow_body = True
                self.start()
                self.assertTrue(spin(2, lambda: len(self.server.requests) == 2))
                if stop:
                    self.reader.close()
                else:
                    self.reader.set_track(None)
                self.server.release.set()
                spin(.15)
                self.assertEqual(len(self.values), 1)
                self.assertIsNone(self.values[0].cover)
                self.assertIsNone(self.reader._current)
                self.assertIsNone(self.reader._art)
        self.reader.close()

    def test_dimensions_are_checked_before_decoding(self):
        for kind in ('jpeg', 'png'):
            self.assertEqual(radioart.thumbnail_dimensions(thumbnail(kind)), (105, 105))
            with self.assertRaises(ValueError):
                radioart.thumbnail_dimensions(thumbnail(kind, 512))
        # A compressed image with an enormous advertised size never reaches
        # GdkPixbuf, even if the complete download is only a few dozen bytes.
        header = b'\x89PNG\r\n\x1a\n' + b'\0\0\0\rIHDR' + struct.pack('>II', 1000000, 1000000)
        with self.assertRaises(ValueError):
            radioart.thumbnail_dimensions(header)
