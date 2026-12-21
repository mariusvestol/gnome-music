# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""Small, optional NRJ lookups driven by IDs in the existing audio stream.

Owned exclusively by radiometadata. No player references, polling,
disk cache or helper processes. An info request failure disables this provider
until a new listening session. close() cancels all work and releases HTTP.
"""

from dataclasses import replace
import json
import logging
import re
import time

import gi
gi.require_version('Soup', '3.0')
from gi.repository import GLib, Soup

from gnomemusic.radiohttp import BoundedRequest
from gnomemusic.radiometadata import radio_metadata

ENDPOINT = ('https://players.nrjaudio.fm/wr_api/live/fr?ver=2&fmt=json'
            '&act=get_cur&id_wr=158&cp=utf8')
MIN_INTERVAL = 15
SETTLE_MS = 1000
DEADLINE_MS = 5000
MAX_BYTES = 16384


def broadcast_id(value):
    """Normalize technical IDs, never send the user's music to the API."""
    if not isinstance(value, str) or len(value) > 512:
        return None
    part = r'(?:nrjaudio_)?[0-9]+'
    match = re.fullmatch(
        rf'\s*({part})\s*[-–—]\s*({part})\s*', value, re.IGNORECASE)
    return '-'.join(match.groups()).lower() if match else None


def parse_current(payload, track, now):
    """Only display fresh information matching the ID heard in this stream.

SINGLE and SONG are observed music types. NRJAUDIODEFAULT may describe a
programme; its advertising claim is not an artist. Station branding needs
no extra label. Unknown types and mismatches fall back to the station name.
"""
    data = json.loads(payload)
    if not isinstance(data, dict) or not isinstance(data.get('itms'), list):
        raise ValueError('Invalid NRJ metadata envelope')
    for item in data['itms'][:32]:
        if not isinstance(item, dict):
            raise ValueError('Invalid NRJ metadata item')
        if (item.get('id_plst') != 158
                or broadcast_id(item.get('sg')) != track):
            continue
        stamp, duration = item.get('ts'), item.get('t_dur')
        if (type(stamp) is not int or type(duration) is not int
                or not 0 < duration <= 3600000):
            raise ValueError('Invalid NRJ metadata timing')
        if not 0 < stamp <= now + 10:
            return None
        # ICY tags arrive with buffered audio, slightly behind the API.
        expires = stamp + duration / 1000 + 15
        if expires <= now:
            return None
        title, artist = item.get('tit'), item.get('art', '')
        if not isinstance(title, str) or not isinstance(artist, str):
            raise ValueError('Invalid NRJ metadata text')
        kind = item.get('type')
        if kind == 'NRJAUDIODEFAULT':
            if title.strip().casefold() == 'nrj':
                return None
            artist = ''
        elif kind not in ('SINGLE', 'SONG'):
            return None
        metadata = radio_metadata(title, artist)
        return (metadata, expires, item.get('cov')) if metadata else None
    return None


class NrjMetadata:
    def __init__(self, publish, want_art=lambda: True):
        self._want_art = want_art
        self._publish = publish
        self._session = None
        self._request = None
        self._art = None
        self._current = None
        self._track = None
        self._last_request = 0.
        self._timer = self._expiry = 0
        self._closed = self._failed = False

    def _remove_timer(self, name):
        source = getattr(self, name)
        setattr(self, name, 0)
        if source:
            GLib.source_remove(source)

    def _cancel_work(self):
        for name in ('_timer', '_expiry'):
            self._remove_timer(name)
        if self._request:
            self._request.close()
            self._request = None
        if self._art:
            self._art.close()
            self._art = None
        self._current = None

    def close(self):
        self._closed = True
        self._cancel_work()
        if self._session:
            self._session.abort()
            self._session = None
        self._track = self._publish = None

    def set_track(self, track):
        if self._closed or self._failed or track == self._track:
            return
        self._cancel_work()
        self._track = track
        if track:
            delay = max(SETTLE_MS, int(1000 * (
                self._last_request + MIN_INTERVAL - time.monotonic())))
            self._timer = GLib.timeout_add(delay, self._fetch)

    def _fail(self, reason):
        self._failed = True
        self._cancel_work()
        if self._session:
            self._session.abort()
            self._session = None
        logging.getLogger(__name__).debug('NRJ song information: %s', reason)
        if not self._closed:
            self._publish(None)

    def _fetch(self):
        self._timer = 0
        self._last_request = time.monotonic()
        try:
            if self._session is None:
                self._session = Soup.Session(
                    timeout=4, idle_timeout=5, max_conns=1,
                    user_agent='Music/1.0')
            self._request = BoundedRequest(
                self._session, ENDPOINT, MAX_BYTES, DEADLINE_MS,
                self._on_response)
            self._request.start()
        except (GLib.Error, ValueError, RuntimeError) as error:
            self._fail(error)
        return GLib.SOURCE_REMOVE

    def _on_response(self, body, error):
        self._request = None
        if error:
            self._fail(error)
            return
        try:
            current = parse_current(body, self._track, time.time())
            self._cancel_work()
            if current:
                metadata, expires, cover = current
                self._current = metadata
                self._expiry = GLib.timeout_add(
                    max(1, int(1000 * (expires - time.time()))), self._expire)
                self._publish(metadata)
                # Text is ready before this optional request starts. Both
                # requests reuse one session, including its HTTPS connection.
                if (cover and not self._closed and self._current is metadata
                        and self._want_art()):
                    from gnomemusic import radioart
                    url = radioart.cover_url(cover)
                    if radioart.ENABLED and url:
                        self._load_cover(url, radioart.RadioArt)
            else:
                self._publish(None)
        except (GLib.Error, ValueError, UnicodeError, RecursionError) as error:
            self._fail(error)

    def _load_cover(self, url, loader):
        try:
            self._art = loader(self._session, url, self._on_cover)
            self._art.start()
        except (GLib.Error, ValueError, RuntimeError):
            if self._art:
                self._art.close()
                self._art = None

    def _on_cover(self, texture):
        if self._current is not None and not self._closed:
            self._current = replace(self._current, cover=texture)
            self._publish(self._current)

    def _expire(self):
        self._expiry = 0
        self._cancel_work()
        self._publish(None)
        return GLib.SOURCE_REMOVE
