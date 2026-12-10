# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""Station descriptions; importing this module never opens a connection."""

from dataclasses import dataclass
import re


@dataclass(frozen=True)
class RadioMetadata:
    title: str
    artist: str = ''

    @property
    def display(self):
        return ' — '.join(filter(None, (self.artist, self.title)))


def radio_metadata(title, artist=''):
    """Bound broadcast text and ignore the numeric IDs NRJ sometimes sends.

    Keep combined ICY titles intact; the stream does not guarantee an
    artist/title separator. Never follow URLs or interpret text as markup.
    """
    def clean(value):
        return ' '.join(''.join(
            c if c.isprintable() else ' ' for c in (value or '')[:512]
        ).split())

    title, artist = clean(title), clean(artist)
    if not title or (not artist and re.fullmatch(r'\d+\s*[-–—]\s*\d+', title)):
        return None
    return RadioMetadata(title, artist)


@dataclass(frozen=True)
class RadioStation:
    id: str
    name: str
    url: str


NRJ_FRANCE = RadioStation(
    'nrj_france', 'NRJ France',
    'https://streaming.nrjaudio.fm/oumvmk8fnozc?origine=fluxradios')
