# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""Local audiobook records and the optional, offline read-along format.

This module has no GTK, audio, network or background-service dependencies.
Audio and transcripts stay in the folders the listener chose.
"""

from bisect import bisect_right
from dataclasses import asdict, dataclass
import json
import math
import os
from pathlib import Path
import stat
import tempfile
from uuid import uuid4


MAX_JSON_BYTES = 16 * 1024 * 1024
MAX_SEGMENTS = 100_000


def format_time(seconds: float) -> str:
    """Use hours for long books, and minutes for shorter positions."""
    hours, remainder = divmod(max(0, int(seconds)), 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return f'{hours}:{minutes:02d}:{seconds:02d}'
    return f'{minutes}:{seconds:02d}'


def read_json(path: Path, limit: int = MAX_JSON_BYTES) -> dict:
    """Read a bounded regular file, never a device or named pipe."""
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb', buffering=0) as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise ValueError('JSON must be a regular file of at most 16 MiB.')
        data = stream.read(min(info.st_size + 1, limit + 1))
    if len(data) > limit:
        raise ValueError('JSON file is too large.')
    value = json.loads(data)
    if not isinstance(value, dict):
        raise ValueError('JSON must contain an object.')
    return value


def timestamp(value: object) -> float:
    """Accept finite, nonnegative seconds (not booleans or numeric strings)."""
    if (isinstance(value, bool) or not isinstance(value, (float, int))
            or value < 0 or value > 100 * 365 * 24 * 3600
            or not math.isfinite(value)):
        raise ValueError('Timestamps must be finite, nonnegative seconds.')
    return float(value)


def text(value: object, field: str, limit: int = 16384) -> str:
    if (not isinstance(value, str) or not value.strip()
            or len(value) > limit or '\x00' in value):
        raise ValueError('Invalid ' + field + '.')
    value.encode('utf-8')
    return value.strip()


@dataclass(frozen=True, slots=True)
class Segment:
    start: float
    text: str


@dataclass(frozen=True, slots=True)
class Chapter:
    start: float
    title: str
    level: str = 'chapter'


@dataclass(frozen=True)
class Transcript:
    title: str
    audio_file: str
    chapters: tuple[Chapter, ...]
    segments: tuple[Segment, ...]
    starts: tuple[float, ...]

    def segment_at(self, seconds: float) -> int:
        """Find the current segment in logarithmic time; -1 before speech."""
        return bisect_right(self.starts, seconds) - 1

    def chapter_at(self, seconds: float) -> int:
        return bisect_right(
            [chapter.start for chapter in self.chapters], seconds) - 1


def load_transcript(path: Path) -> Transcript:
    """Read the existing JSON without transcribing or processing audio."""
    data = read_json(path)
    title = text(data.get('title', path.stem), 'title', 512)
    audio = data.get('audioFile', '')
    if not isinstance(audio, str) or len(audio) > 4096 or '\x00' in audio:
        raise ValueError('Invalid audioFile.')
    segments = data.get('segments', [])
    chapters = data.get('chapters', [])
    if not isinstance(segments, list) or len(segments) > MAX_SEGMENTS:
        raise ValueError('Invalid or oversized segments list.')
    if not isinstance(chapters, list) or len(chapters) > 2000:
        raise ValueError('Invalid or oversized chapters list.')
    parsed_segments: list[Segment] = []
    parsed_chapters: list[Chapter] = []
    for entries, is_chapter in (
            (segments, False), (chapters, True)):
        previous = -1.
        for entry in entries:
            if not isinstance(entry, dict):
                raise ValueError('Each entry must be an object.')
            start = timestamp(entry.get('start'))
            if start < previous:
                raise ValueError('Entries must be ordered by start time.')
            previous = start
            if is_chapter:
                level = entry.get('level', 'chapter')
                if level not in ('part', 'chapter'):
                    raise ValueError('Chapter level must be part or chapter.')
                parsed_chapters.append(Chapter(
                    start, text(entry.get('title'), 'chapter title', 512),
                    level))
            else:
                parsed_segments.append(Segment(
                    start, text(entry.get('text'), 'text')))
    return Transcript(title, audio, tuple(parsed_chapters),
                      tuple(parsed_segments),
                      tuple(segment.start for segment in parsed_segments))


@dataclass
class Book:
    id: str
    audio: str
    title: str
    transcript: str = ''
    position: float = 0.
    duration: float = 0.
    finished: bool = False
    audio_id: str = ''
    cover: str = ''
    cover_version: str = ''

    @property
    def uri(self) -> str:
        return Path(self.audio).as_uri()


def prepare_import(path: Path) -> tuple[Book, str]:
    """Resolve one MP3 or JSON. A broken sidecar never rejects valid audio."""
    path = path.expanduser().resolve()
    transcript = None
    warning = ''
    sidecar = ''
    if path.suffix.lower() == '.json':
        transcript = load_transcript(path)
        audio_name = transcript.audio_file
        if (not audio_name or Path(audio_name).is_absolute()
                or '://' in audio_name):
            raise ValueError('audioFile must name a relative local MP3 file.')
        audio = (path.parent / audio_name).resolve()
        sidecar = str(path)
    else:
        audio = path
        candidate = audio.with_suffix('.json')
        if candidate.is_file():
            sidecar = str(candidate)
            try:
                transcript = load_transcript(candidate)
                check_audio_match(audio, candidate, transcript)
            except (OSError, ValueError, RecursionError) as error:
                warning = str(error)
                transcript = None
    if audio.suffix.lower() != '.mp3' or not audio.is_file():
        raise ValueError('The MP3 file could not be found.')
    return Book(uuid4().hex, str(audio),
                transcript.title if transcript else audio.stem,
                sidecar), warning


def check_audio_match(audio: Path, path: Path, transcript: Transcript) -> None:
    """Reject a sidecar that explicitly refers to a different recording."""
    if transcript.audio_file:
        linked = (path.parent / transcript.audio_file).resolve()
        if linked != audio.resolve():
            raise ValueError('This JSON refers to a different MP3 file.')


class BookLibrary:
    """Small persistent catalog; opening it never loads book text or audio."""

    def __init__(self, path: Path):
        self.path = path
        self.books: list[Book] = []
        if not path.exists():
            return
        data = read_json(path)
        if data.get('version') != 1 or not isinstance(data.get('books'), list):
            raise ValueError('Invalid audiobook catalog.')
        for item in data['books']:
            if not isinstance(item, dict):
                continue
            try:
                book = Book(**item)
                text(book.id, 'book ID', 64)
                text(book.title, 'book title', 512)
                if not Path(book.audio).is_absolute():
                    continue
                if not isinstance(book.transcript, str):
                    continue
                if not isinstance(book.audio_id, str):
                    continue
                if (not isinstance(book.cover, str)
                        or (book.cover and not Path(book.cover).is_absolute())
                        or not isinstance(book.cover_version, str)):
                    book.cover = book.cover_version = ''
                timestamp(book.position)
                timestamp(book.duration)
                if not isinstance(book.finished, bool):
                    continue
            except (TypeError, ValueError):
                continue
            self.books.append(book)

    def add(self, book: Book) -> Book:
        existing = next((b for b in self.books if b.audio == book.audio), None)
        if existing:
            if book.transcript:
                existing.transcript = book.transcript
                existing.title = book.title
            book = existing
        else:
            self.books.append(book)
        self.save()
        return book

    def remove(self, book: Book) -> None:
        """Forget a catalog entry; never delete the listener's files."""
        self.books.remove(book)
        self.save()

    def reconcile(self, discovered: list[Book]) -> None:
        """Follow the folder, preserving live books and listening history."""
        before = self._records()
        by_path = {book.audio: book for book in self.books}
        by_id = {book.audio_id: book for book in self.books if book.audio_id}
        books = []
        for found in discovered:
            book = by_path.get(found.audio) or by_id.get(found.audio_id)
            if book is None:
                book = found
            else:
                book.audio = found.audio
                book.audio_id = found.audio_id
                book.title = found.title
                book.transcript = found.transcript
                book.cover = found.cover
                book.cover_version = found.cover_version
            books.append(book)
        self.books = books
        if before != self._records():
            self.save()

    def _records(self):
        # Covers are derived from the folder, not listening history. Keep
        # the catalog compatible with earlier versions and avoid writing
        # progress to disk just because an optional image was replaced.
        return [{key: value for key, value in asdict(book).items()
                 if key not in ('cover', 'cover_version')}
                for book in self.books]

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        pending = None
        try:
            with tempfile.NamedTemporaryFile(
                    mode='w', encoding='utf-8', dir=self.path.parent,
                    delete=False) as output:
                pending = Path(output.name)
                json.dump(
                    {'version': 1, 'books': self._records()},
                    output, ensure_ascii=False, allow_nan=False)
            pending.replace(self.path)
        finally:
            if pending is not None:
                pending.unlink(missing_ok=True)
