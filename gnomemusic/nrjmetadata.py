# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""Small, optional NRJ lookups driven by IDs in the existing audio stream.

Owned exclusively by radiometadata. No player references, polling, artwork,
disk cache or helper processes. Any request failure disables this provider
until a new listening session. close() cancels all work and releases HTTP.
"""

import json
import logging
import re
import time

import gi
gi.require_version('Soup', '3.0')
from gi.repository import Gio, GLib, Soup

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
        return (title[:512], artist[:512]), expires
    return None


class NrjMetadata:
    def __init__(self, publish):
        self._publish = publish
        self._session = None
        self._cancel = None
        self._stream = None
        self._body = bytearray()
        self._track = None
        self._last_request = 0.
        self._timer = self._deadline = self._expiry = 0
        self._closed = self._failed = False

    def _remove_timer(self, name):
        source = getattr(self, name)
        setattr(self, name, 0)
        if source:
            GLib.source_remove(source)

    def _cancel_work(self):
        for name in ('_timer', '_deadline', '_expiry'):
            self._remove_timer(name)
        cancel, self._cancel = self._cancel, None
        if cancel:
            cancel.cancel()
        if self._stream:
            self._stream.close_async(GLib.PRIORITY_DEFAULT, None, None)
            self._stream = None
        self._body.clear()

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

    def _timed_out(self):
        self._deadline = 0
        self._fail('request timed out; disabled until next radio start')
        return GLib.SOURCE_REMOVE

    def _fetch(self):
        self._timer = 0
        self._last_request = time.monotonic()
        try:
            if self._session is None:
                self._session = Soup.Session(
                    timeout=4, idle_timeout=5, max_conns=1,
                    user_agent='Music/1.0')
            message = Soup.Message.new('GET', ENDPOINT)
            message.set_flags(Soup.MessageFlags.NO_REDIRECT)
            message.get_request_headers().append('Accept', 'application/json')
            self._cancel = Gio.Cancellable()
            self._deadline = GLib.timeout_add(DEADLINE_MS, self._timed_out)
            self._session.send_async(
                message, GLib.PRIORITY_DEFAULT, self._cancel,
                self._on_response, (self._cancel, message))
        except (GLib.Error, ValueError, RuntimeError) as error:
            self._fail(error)
        return GLib.SOURCE_REMOVE

    def _on_response(self, session, result, request):
        cancel, message = request
        try:
            stream = session.send_finish(result)
            if cancel is not self._cancel:
                stream.close_async(GLib.PRIORITY_DEFAULT, None, None)
                return
            self._stream = stream
            if message.get_status() != 200:
                raise ValueError(f'HTTP {message.get_status()}')
            if message.get_response_headers().get_content_length() > MAX_BYTES:
                raise ValueError('Metadata response too large')
            self._read(cancel)
        except (GLib.Error, ValueError) as error:
            if cancel is self._cancel:
                self._fail(error)

    def _read(self, cancel):
        self._stream.read_bytes_async(
            min(4096, MAX_BYTES + 1 - len(self._body)),
            GLib.PRIORITY_DEFAULT, cancel, self._on_read, cancel)

    def _on_read(self, stream, result, cancel):
        try:
            chunk = stream.read_bytes_finish(result).get_data()
            if cancel is not self._cancel:
                return
            self._body.extend(chunk)
            if len(self._body) > MAX_BYTES:
                raise ValueError('Metadata response too large')
            if chunk:
                self._read(cancel)
                return
            current = parse_current(self._body, self._track, time.time())
            self._cancel_work()
            if current:
                text, expires = current
                self._expiry = GLib.timeout_add(
                    max(1, int(1000 * (expires - time.time()))), self._expire)
                self._publish(text)
            else:
                self._publish(None)
        except (GLib.Error, ValueError, UnicodeError, RecursionError) as error:
            if cancel is self._cancel:
                self._fail(error)

    def _expire(self):
        self._expiry = 0
        self._publish(None)
        return GLib.SOURCE_REMOVE
