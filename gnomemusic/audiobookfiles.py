# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""Discover local books on demand; watch folder changes without polling."""

import os
from pathlib import Path
import stat
from uuid import uuid4

from gi.repository import Gio, GLib

from gnomemusic.audiobooks import Book, read_json, text


def scan_folder(root, cache, cancellable):
    """Inspect names/stat data, reading only new or changed JSON metadata.

    Audio is never opened. Directory symlinks are not followed; individual
    MP3/JSON symlinks work and resolve to the same existing catalog entry.
    """
    books = {}
    directories = {root.parent}
    updated_cache = {}
    if not root.exists():
        return [], directories, updated_cache

    def failed(error):
        raise error  # Do not erase the catalog after an unreadable directory.

    for directory, subdirs, names in os.walk(root, onerror=failed):
        if cancellable.is_cancelled():
            return None
        subdirs[:] = sorted(
            name for name in subdirs if not name.startswith('.'))
        folder = Path(directory)
        directories.add(folder)
        cover, cover_version = '', ''
        filenames = {name.casefold(): name for name in sorted(names)}
        for name in ('cover.jpg', 'cover.png', 'cover.jpeg'):
            if name not in filenames:
                continue
            candidate = folder / filenames[name]
            try:
                info = candidate.stat()
                if not stat.S_ISREG(info.st_mode):
                    continue
            except OSError:
                continue
            # Use the book folder, including when its MP3 is a symlink.
            cover = str(candidate)
            cover_version = ':'.join(str(value) for value in (
                info.st_dev, info.st_ino, info.st_size,
                info.st_mtime_ns, info.st_ctime_ns))
            break
        audio = {}
        sidecars = []
        for name in sorted(names):
            if name.startswith('.'):
                continue
            path = folder / name
            if path.suffix.lower() == '.mp3' and path.is_file():
                info = path.stat()
                resolved = str(path.resolve())
                audio[path] = Book(
                    uuid4().hex, resolved, path.stem,
                    audio_id=f'{info.st_dev}:{info.st_ino}',
                    cover=cover, cover_version=cover_version)
            elif path.suffix.lower() == '.json' and path.is_file():
                sidecars.append(path)
        by_stem = {path.stem.casefold(): book for path, book in audio.items()}
        by_audio = {book.audio: book for book in audio.values()}
        single = next(iter(audio.values())) if len(audio) == 1 else None
        matches = {}
        for path in sidecars:
            if cancellable.is_cancelled():
                return None
            info = path.stat()
            signature = (info.st_dev, info.st_ino, info.st_size,
                         info.st_mtime_ns, info.st_ctime_ns)
            cached = cache.get(str(path))
            if cached and cached[0] == signature:
                title, audio_name = cached[1:]
            else:
                title, audio_name = '', ''
                try:
                    data = read_json(path)
                    title = text(data.get('title', path.stem), 'title', 512)
                    value = data.get('audioFile', '')
                    if (isinstance(value, str) and len(value) <= 4096
                            and '\x00' not in value
                            and not Path(value).is_absolute()
                            and '://' not in value):
                        audio_name = value
                except (OSError, ValueError, RecursionError):
                    pass  # Broken optional text must not hide playable audio.
            updated_cache[str(path)] = (signature, title, audio_name)
            explicit = (by_audio.get(str((folder / audio_name).resolve()))
                        if audio_name else None)
            candidates = (by_stem.get(path.stem.casefold()), explicit,
                          single if len(sidecars) == 1 else None)
            for priority, book in enumerate(candidates):
                if book is None:
                    continue
                previous = matches.get(book.audio)
                if previous is None or priority < previous[0]:
                    matches[book.audio] = (priority, path, title)
        for book in audio.values():
            if book.audio in matches:
                _, path, title = matches[book.audio]
                # Keep the folder path so relative audioFile links resolve
                # inside the book folder, even when the JSON is a symlink.
                book.transcript = str(path)
                if title:
                    book.title = title
            books.setdefault(book.audio, book)
    return sorted(books.values(), key=lambda b: b.title.casefold()), \
        directories, updated_cache


class FolderLibrary:
    """Watch while the view is open, with one cancellable scan at a time."""

    def __init__(self, root, library, changed, error):
        self.root = Path(root)
        self._library = library
        self._changed = changed
        self._error = error
        self._cache = {}
        self._monitors = {}
        self._job = None
        self._timer = 0
        self._dirty = False
        self._closed = False

    def start(self):
        try:
            self.root.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            self._error(str(error))
            return
        try:
            self._watch({self.root, self.root.parent})
        except GLib.Error as error:
            self._error(str(error))
        self.refresh()

    def refresh(self):
        if self._timer:
            GLib.source_remove(self._timer)
        self._timer = 0
        if self._closed:
            return GLib.SOURCE_REMOVE
        if self._job:
            self._dirty = True
            return GLib.SOURCE_REMOVE
        cancellable = self._job = Gio.Cancellable()
        cache = self._cache.copy()
        result = []

        def worker(task, source, data, cancel):
            try:
                result.append((scan_folder(self.root, cache, cancel), None))
            except (OSError, ValueError, RecursionError) as error:
                result.append((None, str(error)))
            task.return_boolean(True)

        def complete(source, task, data):
            if self._closed or cancellable.is_cancelled():
                return
            self._job = None
            scanned, error = result[0]
            if error:
                self._error(error)
            elif scanned is not None:
                books, directories, updated_cache = scanned
                changed_text = {
                    path for path in self._cache.keys() | updated_cache.keys()
                    if self._cache.get(path) != updated_cache.get(path)}
                self._cache = updated_cache
                try:
                    self._library.reconcile(books)
                    if directories - self._monitors.keys():
                        self._dirty = True
                    self._watch(directories)
                except (OSError, ValueError, GLib.Error) as error:
                    self._error(str(error))
                self._changed(changed_text)
            if self._dirty:
                self._dirty = False
                self.refresh()

        Gio.Task.new(None, cancellable, complete, None).run_in_thread(worker)
        return GLib.SOURCE_REMOVE

    def _watch(self, directories):
        for path in self._monitors.keys() - directories:
            self._monitors.pop(path).cancel()
        for path in directories - self._monitors.keys():
            monitor = Gio.File.new_for_path(str(path)).monitor_directory(
                Gio.FileMonitorFlags.WATCH_MOVES, None)
            monitor.connect('changed', self._on_change, path)
            self._monitors[path] = monitor

    def _on_change(self, monitor, file, other, event, directory):
        if self._closed:
            return
        if directory == self.root.parent and not any(
                candidate and candidate.get_path() == str(self.root)
                for candidate in (file, other)):
            return
        if self._timer:
            GLib.source_remove(self._timer)
        self._timer = GLib.timeout_add(350, self.refresh)

    def close(self):
        self._closed = True
        if self._job:
            self._job.cancel()
            self._job = None
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0
        for monitor in self._monitors.values():
            monitor.cancel()
        self._monitors.clear()
        self._cache.clear()
