# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""Station descriptions; importing this module never opens a connection."""

from dataclasses import dataclass


@dataclass(frozen=True)
class RadioStation:
    id: str
    name: str
    url: str


NRJ_FRANCE = RadioStation(
    'nrj_france', 'NRJ France',
    'https://streaming.nrjaudio.fm/oumvmk8fnozc?origine=fluxradios')
