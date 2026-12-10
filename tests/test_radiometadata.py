"""Reject observed broadcast IDs without hiding legitimate music titles."""
import unittest

import gi
gi.require_version('Gst', '1.0')
from gnomemusic.radiometadata import RadioMetadata, radio_metadata


class RadioMetadataTests(unittest.TestCase):
    def test_broadcast_identifiers_fall_back_to_station_name(self):
        for title in ('5624 - 5624', 'nrjaudio_572229 - nrjaudio_572229',
                      'nrjaudio_703757', 'NRJAUDIO_703757 — NRJAUDIO_703757',
                      '572229 - nrjaudio_572229', '', ' \n '):
            with self.subTest(title=title):
                self.assertIsNone(radio_metadata(title))
        self.assertIsNone(radio_metadata('nrjaudio_703757', 'NRJ'))
        self.assertIsNone(radio_metadata('nrjaudio_42 - nrjaudio_42', 'NRJ'))

    def test_real_titles_and_artists_are_preserved(self):
        for title, artist in (('1999', 'Prince'), ('1979', ''),
                              ('Blink-182 - All the Small Things', ''),
                              ('NRJ Music Awards', ''), ('123 - 456', 'Artist'),
                              ('A song about nrjaudio_123', ''),
                              ('Stromae - Santé', '')):
            with self.subTest(title=title):
                self.assertEqual(radio_metadata(title, artist),
                                 RadioMetadata(title, artist))
        self.assertEqual(radio_metadata('Real song', 'nrjaudio_703757'),
                         RadioMetadata('Real song'))
