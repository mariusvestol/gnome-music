"""Filesystem discovery uses temporary folders, never the user's library."""
import json
from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

import test_queue_audio as fixture
from gi.repository import Gio

from gnomemusic.audiobookfiles import FolderLibrary, scan_folder
from gnomemusic.audiobooks import BookLibrary, prepare_import


class AudiobookFolderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.folder = self.root / 'Audiobooks'
        self.folder.mkdir()
        self.library = BookLibrary(self.root / 'catalog.json')

    def audio(self, name='Book/book.mp3'):
        path = self.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'No decoding during library discovery')
        return path

    def scan(self, cache=None):
        return scan_folder(self.folder, cache or {}, Gio.Cancellable())

    def test_mp3_optional_named_json_and_explicit_audio_link(self):
        first = self.audio('One/one.mp3')
        second = self.audio('Two/two.MP3')
        self.audio('.hidden/hidden.mp3')
        (self.root / 'music.mp3').touch()
        (first.parent / 'one.json').write_text('{broken')
        other = second.parent / 'sync-full.json'
        other.write_text(json.dumps({'title': 'Second Book', 'audioFile': 'two.MP3'}))
        books, directories, cache = self.scan()
        self.assertEqual(len(books), 2)
        linked = {b.audio: b for b in books}
        self.assertTrue(linked[str(first)].transcript.endswith('one.json'))
        self.assertEqual(linked[str(second)].title, 'Second Book')
        self.assertEqual(linked[str(second)].transcript, str(other))
        self.assertNotIn(self.folder / '.hidden', directories)
        with patch('gnomemusic.audiobookfiles.read_json', side_effect=AssertionError):
            self.scan(cache)  # Unchanged files do not reload full JSON text.

    def test_symlink_migration_and_rename_preserve_book_and_resume(self):
        original = self.root / 'existing.mp3'
        original.touch()
        book, _ = prepare_import(original)
        book.position, book.duration = 300, 1000
        self.library.add(book)
        link = self.folder / 'book.mp3'
        link.symlink_to(original)
        self.library.reconcile(self.scan()[0])
        self.assertIs(self.library.books[0], book)
        self.assertEqual(book.position, 300)
        # Move the actual file and adjust its filesystem link in one refresh.
        moved = self.root / 'renamed.mp3'
        original.rename(moved)
        link.unlink()
        link.symlink_to(moved)
        self.library.reconcile(self.scan()[0])
        self.assertIs(self.library.books[0], book)
        saved = BookLibrary(self.library.path).books[0]
        self.assertEqual((saved.id, saved.position, saved.audio),
                         (book.id, 300, str(moved)))
        link.unlink()
        self.library.reconcile(self.scan()[0])
        self.assertFalse(self.library.books)
        self.assertTrue(moved.exists())

    def test_local_cover_discovery_replacement_and_old_catalog(self):
        original = self.root / 'outside.mp3'
        original.touch()
        linked = self.folder / 'book.mp3'
        linked.symlink_to(original)
        png = self.folder / 'Cover.PNG'
        png.write_bytes(b'No image decoding during discovery')
        self.library.reconcile(self.scan()[0])
        book = self.library.books[0]
        self.assertEqual(book.cover, str(png))
        self.assertEqual(book.audio, str(original))
        self.assertFalse(book.transcript)
        book.position = 42
        self.library.save()
        catalog_before = self.library.path.read_bytes()
        version = book.cover_version
        png.write_bytes(b'Replacement with different bytes')
        self.library.reconcile(self.scan()[0])
        self.assertNotEqual(book.cover_version, version)
        self.assertEqual(book.position, 42)
        self.assertEqual(self.library.path.read_bytes(), catalog_before)
        jpg = self.folder / 'cover.jpg'
        jpg.touch()
        self.library.reconcile(self.scan()[0])
        self.assertEqual(book.cover, str(jpg))
        jpg.unlink()
        png.unlink()
        self.library.reconcile(self.scan()[0])
        self.assertEqual((book.cover, book.cover_version), ('', ''))
        # Catalogs saved before cover support still restore all progress.
        saved = json.loads(self.library.path.read_text())
        self.assertNotIn('cover', saved['books'][0])
        self.assertNotIn('cover_version', saved['books'][0])
        restored = BookLibrary(self.library.path).books[0]
        self.assertEqual(restored.position, 42)
        self.assertEqual(restored.cover, '')

    def watch(self):
        self.changes, self.errors = [], []
        watcher = FolderLibrary(self.folder, self.library,
                                self.changes.append, self.errors.append)
        self.addCleanup(watcher.close)
        watcher.start()
        self.assertTrue(fixture.spin(3, lambda: bool(self.changes)))
        return watcher

    def test_live_add_text_replace_remove_and_rename_then_idle_cleanup(self):
        watcher = self.watch()
        audio = self.audio()
        self.assertTrue(fixture.spin(4, lambda: len(self.library.books) == 1))
        book = self.library.books[0]
        book.position = 42
        sidecar = audio.with_suffix('.json')
        sidecar.write_text(json.dumps({'title': 'With text', 'segments': []}))
        self.assertTrue(fixture.spin(4, lambda: book.title == 'With text'))
        sidecar.write_text(json.dumps({'title': 'Replaced text', 'segments': []}))
        self.assertTrue(fixture.spin(4, lambda: book.title == 'Replaced text'))
        sidecar.unlink()
        self.assertTrue(fixture.spin(4, lambda: book.transcript == ''))
        renamed = audio.with_name('renamed.mp3')
        audio.rename(renamed)
        self.assertTrue(fixture.spin(4, lambda: book.audio == str(renamed)))
        self.assertEqual(book.position, 42)
        self.assertIs(self.library.books[0], book)
        renamed.unlink()
        self.assertTrue(fixture.spin(4, lambda: not self.library.books))
        watcher.close()
        self.assertFalse(watcher._monitors)
        self.assertEqual(watcher._timer, 0)
        self.assertIsNone(watcher._job)
        count = len(self.changes)
        self.audio('Another/book.mp3')
        fixture.spin(.5)
        self.assertEqual(len(self.changes), count)
        self.assertFalse(self.errors, self.errors)

    def test_scan_error_keeps_existing_catalog(self):
        book, _ = prepare_import(self.audio())
        self.library.add(book)
        with patch.object(Path, 'mkdir', side_effect=PermissionError):
            errors = []
            watcher = FolderLibrary(self.folder, self.library, lambda *a: None,
                                    errors.append)
            watcher.start()
            self.assertTrue(errors)
            self.assertIsNone(watcher._job)
            self.assertEqual(self.library.books, [book])
            watcher.close()
        with patch('gnomemusic.audiobookfiles.scan_folder',
                   side_effect=PermissionError('Folder unreadable')):
            errors = []
            watcher = FolderLibrary(self.folder, self.library, lambda *a: None,
                                    errors.append)
            try:
                watcher.start()
                self.assertTrue(fixture.spin(3, lambda: bool(errors)))
                self.assertEqual(self.library.books, [book])
            finally:
                watcher.close()

    def test_close_cancels_inflight_scan_without_late_changes(self):
        entered, release = Event(), Event()
        changes = []
        def delayed(root, cache, cancellable):
            entered.set()
            release.wait(3)
            return ([], {root}, {})
        with patch('gnomemusic.audiobookfiles.scan_folder', side_effect=delayed):
            watcher = FolderLibrary(self.folder, self.library, changes.append,
                                    lambda *a: None)
            try:
                watcher.start()
                self.assertTrue(fixture.spin(2, entered.is_set))
                cancel = watcher._job
                watcher.close()
                self.assertTrue(cancel.is_cancelled())
                release.set()
                fixture.spin(.2)
                self.assertFalse(changes)
                self.assertFalse(watcher._monitors)
            finally:
                release.set()
                watcher.close()
