# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""Offline audiobook shelf and a virtualized, accent-colored reader."""

from gettext import gettext as _
from pathlib import Path
import weakref

from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk, Pango

from gnomemusic.audiobooks import (
    check_audio_match, format_time, load_transcript)
from gnomemusic.audiobookfiles import FolderLibrary
from gnomemusic.coverpaintable import CoverPaintable
from gnomemusic.utils import ArtSize, DefaultIconType
from gnomemusic.gstplayer import Playback
from gnomemusic.widgets.readerscroll import ReaderScroll


class BookEntry(GObject.GObject):
    def __init__(self, book):
        super().__init__()
        self.book = book


class TextEntry(GObject.GObject):
    def __init__(self, index, segment):
        super().__init__()
        self.index = index
        self.segment = segment


class TextModel(GObject.GObject, Gio.ListModel):
    """Allocate GObjects only for rows GTK actually requests."""

    def __init__(self, transcript):
        super().__init__()
        self.transcript = transcript
        self._items = weakref.WeakValueDictionary()

    def do_get_item_type(self):
        return TextEntry

    def do_get_n_items(self):
        return len(self.transcript.segments)

    def do_get_item(self, position):
        if not 0 <= position < self.do_get_n_items():
            return None
        item = self._items.get(position)
        if item is None:
            item = TextEntry(position, self.transcript.segments[position])
            self._items[position] = item
        return item


class AudiobooksView(Adw.Bin):
    __gsignals__ = {
        'chapters-changed': (GObject.SignalFlags.RUN_FIRST, None, ()),
        'chapter-changed': (GObject.SignalFlags.RUN_FIRST, None, (int,))
    }

    title = GObject.Property(type=str, default=_('Audiobooks'))
    icon_name = GObject.Property(type=str, default='audio-x-generic-symbolic')

    def __init__(self, application):
        super().__init__(name='audiobooks')
        self._app = application
        self._player = application.props.player
        self._book = None
        self._transcript = None
        self._model = None
        self._selection = None
        self._rows = {}
        self._active = -1
        self._chapter = -1
        self._text_notice = ''
        self._timer = 0
        self._job = None
        self._job_serial = 0
        self._built = False
        self._folder_library = None
        self._stack = Gtk.Stack()
        self.props.child = self._stack
        self.connect('map', self._on_map)
        self.connect('unmap', self._on_unmap)
        for signal in ('notify::state', 'notify::duration',
                       'notify::audiobook-status', 'song-changed',
                       'seek-finished', 'queue-changed'):
            self._player.connect(signal, self._refresh)

    def _ensure_ui(self):
        if not self._built:
            self._build_shelf()
            self._build_reader()
            self._built = True

    def _button(self, icon, tooltip, callback):
        button = Gtk.Button(icon_name=icon, tooltip_text=tooltip,
                            valign=Gtk.Align.CENTER)
        button.connect('clicked', callback)
        return button

    def _build_shelf(self):
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24,
                       margin_top=32, margin_bottom=32,
                       margin_start=24, margin_end=24)
        header = Gtk.Box(spacing=12)
        header.append(Gtk.Label(label=_('Audiobooks'), xalign=0,
                                hexpand=True, css_classes=['title-1']))
        body.append(header)
        self._books = Gio.ListStore.new(BookEntry)
        factory = Gtk.SignalListItemFactory()
        factory.connect('bind', self._bind_book)
        factory.connect('unbind', lambda _, item: item.set_child(None))
        self._shelf = Gtk.GridView(
            model=Gtk.NoSelection.new(self._books), factory=factory,
            min_columns=1, max_columns=5, css_classes=['audiobook-shelf'])
        self._shelf_scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True,
            child=self._shelf)
        body.append(self._shelf_scroll)
        self._empty = Adw.StatusPage(
            title=_('A Little Time for a Book'),
            icon_name='audio-x-generic-symbolic',
            description=_('Place MP3 files in your Audiobooks folder. '
                          'An optional JSON beside each book adds chapters '
                          'and text that follows along.'))
        body.append(self._empty)
        self._resume = Gtk.Button(
            label=_('Resume Music'), halign=Gtk.Align.START)
        self._resume.connect('clicked', lambda *_: self._player.resume_music())
        body.append(self._resume)
        self._stack.add_named(
            Adw.Clamp(maximum_size=1200, child=body), 'shelf')

    def _build_reader(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                       margin_start=18, margin_end=18,
                       margin_top=12, margin_bottom=12)
        navigation = Gtk.Box(spacing=8)
        navigation.append(self._button(
            'go-previous-symbolic', _('All Audiobooks'), self._back))
        self._heading = Gtk.Label(xalign=0, hexpand=True,
                                  ellipsize=Pango.EllipsizeMode.END,
                                  css_classes=['title-2'])
        navigation.append(self._heading)
        self._follow = Gtk.ToggleButton(
            label=_('Follow Playback'), active=True, valign=Gtk.Align.CENTER,
            css_classes=['flat'])
        self._follow.connect('toggled', self._follow_changed)
        navigation.append(self._follow)
        page.append(navigation)
        self._notice = Gtk.Label(wrap=True, xalign=0, visible=False,
                                 css_classes=['dim-label'])
        page.append(self._notice)
        self._reader_stack = Gtk.Stack(vexpand=True)
        self._text_empty = Adw.StatusPage(
            title=_('Just Listen'), icon_name='audio-x-generic-symbolic',
            description=_('This book plays without text. '
                          'Place a JSON beside the MP3 to follow along.'))
        self._reader_stack.add_named(self._text_empty, 'empty')
        factory = Gtk.SignalListItemFactory()
        factory.connect('setup', self._setup_text)
        factory.connect('bind', self._bind_text)
        factory.connect('unbind', self._unbind_text)
        self._text = Gtk.ListView(factory=factory, single_click_activate=True,
                                  css_classes=['audiobook-reader'])
        self._text.connect('activate', self._activate_text)
        scrolled = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER, child=self._text)
        self._reader_scroll = ReaderScroll(self._text, scrolled, self._rows)
        self._text_attributes = Pango.AttrList()
        self._text_attributes.insert(Pango.attr_line_height_new(1.28))
        # Manual browsing suspends automatic scrolling, not highlighting.
        scroll = Gtk.EventControllerScroll(
            flags=Gtk.EventControllerScrollFlags.VERTICAL,
            propagation_phase=Gtk.PropagationPhase.CAPTURE)
        scroll.connect('scroll', self._manual_scroll)
        scrolled.add_controller(scroll)
        key = Gtk.EventControllerKey(
            propagation_phase=Gtk.PropagationPhase.CAPTURE)
        key.connect('key-pressed', self._reader_key)
        self._text.add_controller(key)
        click = Gtk.GestureClick(
            propagation_phase=Gtk.PropagationPhase.CAPTURE)
        click.connect('pressed', lambda *_: self._follow.set_active(False))
        scrolled.get_vscrollbar().add_controller(click)
        self._reader_stack.add_named(scrolled, 'text')
        page.append(self._reader_stack)
        self._stack.add_named(
            Adw.Clamp(maximum_size=900, child=page), 'reader')

    def _bind_book(self, factory, item):
        from gnomemusic.audiobookart import BookCover

        book = item.props.item.book
        subtitle = (_('Finished') if book.finished else
                    _('Continue from {}').format(format_time(book.position))
                    if book.position > 0 else _('Ready to Listen'))
        button = Gtk.Button(
            css_classes=['home-album', 'flat'], halign=Gtk.Align.CENTER,
            valign=Gtk.Align.START, tooltip_text=book.title)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        size = ArtSize.MEDIUM
        image = Gtk.Image(width_request=size.width, height_request=size.height,
                          halign=Gtk.Align.CENTER)
        frame = CoverPaintable.new_for_image(image, size, DefaultIconType.BOOK)
        BookCover(image, size.width, frame=frame).set_book(book)
        content.append(image)
        content.append(Gtk.Label(
            label=book.title, xalign=0, max_width_chars=22,
            ellipsize=Pango.EllipsizeMode.END, css_classes=['heading']))
        content.append(Gtk.Label(
            label=subtitle, xalign=0, max_width_chars=22,
            ellipsize=Pango.EllipsizeMode.END, css_classes=['dim-label']))
        button.props.child = content
        button.connect('clicked', lambda *_: self.open_book(book))
        item.props.child = button

    def _shelf_refresh(self):
        try:
            books = self._player.audiobooks.library.books
        except (OSError, ValueError, RecursionError) as error:
            self._toast(str(error))
            return
        self._books.splice(
            0, self._books.get_n_items(), [BookEntry(book) for book in books])
        self._empty.props.visible = not books
        self._shelf_scroll.props.visible = bool(books)

    def _toast(self, message):
        self._app.props.window.show_toast(message)

    def _run_job(self, work, done):
        self._cancel_job()
        self._job = Gio.Cancellable()
        serial = self._job_serial
        result = []

        def worker(task, source, data, cancellable):
            try:
                value = work()
                result.append((value, None))
            except (OSError, ValueError, RecursionError) as error:
                result.append((None, str(error)))
            task.return_boolean(True)

        def complete(source, task, data):
            if serial != self._job_serial:
                return
            self._job = None
            value, error = result[0]
            done(value, error)

        task = Gio.Task.new(None, self._job, complete, None)
        task.run_in_thread(worker)

    def _cancel_job(self):
        self._job_serial += 1
        if self._job:
            self._job.cancel()
            self._job = None

    def open_book(self, book, *, select=True):
        self._ensure_ui()
        self._release_text()
        self._book = book
        self._text_path = book.transcript
        self.emit('chapters-changed')
        self._heading.props.label = book.title
        self._heading.props.tooltip_text = book.title
        self._stack.props.visible_child_name = 'reader'
        self._update_notice('')
        self._text_empty.props.title = _('Just Listen')
        self._text_empty.props.description = _(
            'This book plays without text. '
            'Place a JSON beside the MP3 to follow along.')
        if select:
            self._player.audiobooks.select(book)
        if book.transcript:
            self._load_text(Path(book.transcript))
        self._refresh()

    def _load_text(self, path):
        book = self._book
        self._update_notice(_('Loading text…'))

        def work():
            transcript = load_transcript(path)
            check_audio_match(Path(book.audio), path, transcript)
            return transcript

        def done(transcript, error):
            if self._book is not book:
                return
            self._update_notice(
                _('Text unavailable. You can still listen. ') + error
                if error else '')
            if error:
                return
            self._set_transcript(transcript)

        self._run_job(work, done)

    def _set_transcript(self, transcript):
        self._transcript = transcript
        self._model = TextModel(transcript)
        self._selection = Gtk.NoSelection.new(self._model)
        self._text.props.model = self._selection
        self._follow.props.visible = bool(transcript.segments)
        self._reader_stack.props.visible_child_name = (
            'text' if transcript.segments else 'empty')
        self._active = self._chapter = -1
        self._follow.props.active = True
        self._refresh()
        self.emit('chapters-changed')

    def _setup_text(self, factory, item):
        item.props.child = Gtk.Label(
            wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, xalign=0,
            margin_start=20, margin_end=20, margin_top=12, margin_bottom=12,
            attributes=self._text_attributes,
            css_classes=['audiobook-text'])

    def _bind_text(self, factory, item):
        entry = item.props.item
        label = item.props.child
        label.props.label = entry.segment.text
        self._rows[entry.index] = label
        self._style_row(entry.index, label)

    def _unbind_text(self, factory, item):
        self._rows.pop(item.props.item.index, None)

    def _style_row(self, index, label):
        if index == self._active:
            label.add_css_class('current-passage')
        else:
            label.remove_css_class('current-passage')
        if self._active >= 0 and abs(index - self._active) == 1:
            label.add_css_class('near-passage')
        else:
            label.remove_css_class('near-passage')

    def _activate_text(self, view, index):
        if self._transcript and index < len(self._transcript.segments):
            self._play_at(self._transcript.segments[index].start)

    @property
    def book(self):
        return self._book

    @property
    def chapters(self):
        return self._transcript.chapters if self._transcript else ()

    @property
    def current_chapter(self):
        return self._chapter

    def play_chapter(self, index):
        if 0 <= index < len(self.chapters):
            chapter = self.chapters[index]
            if chapter.level != 'part':
                self._play_at(chapter.start)

    def _play_at(self, position):
        self._player.play_audiobook(self._book, position)
        self._follow.props.active = True

    def _manual_scroll(self, *args):
        self._follow.props.active = False
        return False

    def _reader_key(self, controller, keyval, *args):
        if keyval in (Gdk.KEY_Up, Gdk.KEY_Down, Gdk.KEY_Page_Up,
                      Gdk.KEY_Page_Down, Gdk.KEY_Home, Gdk.KEY_End):
            self._follow.props.active = False
        return False

    def _follow_changed(self, *args):
        if self._follow.props.active:
            self._scroll_to_active(animate=True)
        else:
            self._reader_scroll.cancel()

    def _scroll_to_active(self, animate=False):
        if self._active >= 0 and self.get_mapped():
            self._reader_scroll.scroll_to(self._active, animate)

    def _refresh(self, *args):
        if not self.get_mapped() or not self._built:
            return
        self._resume.props.visible = (
            self._player.props.audiobook is not None
            and self._player.props.queue_song is not None)
        if self._book is None:
            return
        selected = self._player.props.audiobook is self._book
        playing = selected and self._player.props.state == Playback.PLAYING
        self._update_notice()
        self._update_position()
        if playing and self._transcript is not None and not self._timer:
            self._timer = GLib.timeout_add(200, self._tick)
        elif not playing:
            self._stop_timer()

    def _update_notice(self, text=None):
        if text is not None:
            self._text_notice = text
        status = (self._player.props.audiobook_status
                  if self._player.props.audiobook is self._book else '')
        self._notice.props.label = '\n'.join(
            filter(None, (status, self._text_notice)))
        self._notice.props.visible = bool(self._notice.props.label)

    def _tick(self):
        self._update_position()
        return GLib.SOURCE_CONTINUE

    def _update_position(self):
        if self._book is None or self._transcript is None:
            return
        active = (self._player.props.audiobook is self._book
                  and self._player.props.state in (Playback.PLAYING,
                                                   Playback.PAUSED))
        position = (max(0., self._player.get_position()) if active
                    else self._book.position)
        index = self._transcript.segment_at(position)
        if index != self._active:
            previous, self._active = self._active, index
            for row in {previous - 1, previous, previous + 1,
                        index - 1, index, index + 1}:
                if row in self._rows:
                    self._style_row(row, self._rows[row])
            if self._follow.props.active:
                self._scroll_to_active(
                    animate=active and previous >= 0
                    and abs(index - previous) <= 2)
        chapter = self._transcript.chapter_at(position)
        if chapter != self._chapter:
            self._chapter = chapter
            self.emit('chapter-changed', chapter)

    def _stop_timer(self):
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0

    def _release_text(self):
        if not self._built:
            return
        self._cancel_job()
        self._stop_timer()
        self._reader_scroll.cancel()
        self._text.props.model = None
        if self._selection:
            self._selection.props.model = None
        self._selection = None
        self._model = self._transcript = None
        self._rows.clear()
        self._active = self._chapter = -1
        self._follow.props.visible = False
        self._reader_stack.props.visible_child_name = 'empty'
        self.emit('chapters-changed')

    def _back(self, *args):
        self._book = None
        self._release_text()
        self._stack.props.visible_child_name = 'shelf'
        self._shelf_refresh()
        self._refresh()

    def _files_changed(self, changed_text):
        self._shelf_refresh()
        library = self._player.audiobooks.library
        if self._player.props.audiobook in library.books:
            self._player.emit('song-changed')
        if self._book is None:
            return
        if self._book not in library.books:
            if self._player.props.audiobook is self._book:
                self._player.audiobooks.leave()
                self._player.emit('song-changed')
                self._player._queue_changed()
            self._back()
            return
        self._heading.props.label = self._book.title
        self._heading.props.tooltip_text = self._book.title
        if (self._book.transcript in changed_text
                or self._book.transcript != getattr(self, '_text_path', '')):
            self.open_book(self._book, select=False)

    def _on_map(self, *args):
        try:
            controller = self._player.audiobooks
        except (OSError, ValueError, RecursionError) as error:
            self._toast(str(error))
            return
        self._ensure_ui()
        if self._folder_library is None:
            self._folder_library = FolderLibrary(
                controller.folder, controller.library,
                self._files_changed, self._toast)
            self._folder_library.start()
        if self._book and self._player.props.audiobook is self._book:
            self.open_book(self._book, select=False)
        else:
            self._back()

    def _on_unmap(self, *args):
        if self._folder_library:
            self._folder_library.close()
            self._folder_library = None
        self._release_text()
