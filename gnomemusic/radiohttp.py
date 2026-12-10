# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""Bounded, cancellable GETs for optional radio text and thumbnails only."""

import gi
gi.require_version('Soup', '3.0')
from gi.repository import Gio, GLib, Soup


class BoundedRequest:
    def __init__(self, session, url, limit, deadline_ms, callback):
        self._session = session
        self._url = url
        self._limit = limit
        self._deadline_ms = deadline_ms
        self._callback = callback
        self._cancel = Gio.Cancellable()
        self._stream = None
        self._body = bytearray()
        self._deadline = 0

    def start(self):
        try:
            message = Soup.Message.new('GET', self._url)
            message.set_flags(Soup.MessageFlags.NO_REDIRECT)
            self._deadline = GLib.timeout_add(
                self._deadline_ms, self._timed_out)
            self._session.send_async(
                message, GLib.PRIORITY_DEFAULT, self._cancel,
                self._on_response, message)
        except (GLib.Error, ValueError, RuntimeError) as error:
            self._finish(None, str(error))

    def close(self):
        self._callback = self._session = None
        self._cancel.cancel()
        if self._deadline:
            GLib.source_remove(self._deadline)
            self._deadline = 0
        if self._stream:
            self._stream.close_async(GLib.PRIORITY_DEFAULT, None, None)
            self._stream = None
        self._body.clear()

    def _finish(self, body, error=None):
        callback = self._callback
        self.close()
        if callback:
            callback(body, error)

    def _timed_out(self):
        self._deadline = 0
        self._finish(None, 'Request timed out')
        return GLib.SOURCE_REMOVE

    def _on_response(self, session, result, message):
        try:
            stream = session.send_finish(result)
            if self._callback is None:
                stream.close_async(GLib.PRIORITY_DEFAULT, None, None)
                return
            self._stream = stream
            if message.get_status() != 200:
                raise ValueError(f'HTTP {message.get_status()}')
            headers = message.get_response_headers()
            if headers.get_content_length() > self._limit:
                raise ValueError('Response too large')
            self._read()
        except (GLib.Error, ValueError) as error:
            self._finish(None, str(error))

    def _read(self):
        self._stream.read_bytes_async(
            min(4096, self._limit + 1 - len(self._body)),
            GLib.PRIORITY_DEFAULT, self._cancel, self._on_read)

    def _on_read(self, stream, result):
        try:
            chunk = stream.read_bytes_finish(result).get_data()
            if self._callback is None:
                return
            self._body.extend(chunk)
            if len(self._body) > self._limit:
                raise ValueError('Response too large')
            if chunk:
                self._read()
            else:
                self._finish(bytes(self._body))
        except (GLib.Error, ValueError) as error:
            self._finish(None, str(error))
