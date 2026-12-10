# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""Offline audiobook shelf and a virtualized, accent-colored reader."""

from gettext import gettext as _
from pathlib import Path
import weakref

from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk, Pango

from gnomemusic.audiobooks import (
    check_audio_match, format_time, load_transcript, prepare_import)
from gnomemusic.gstplayer import Playback
from gnomemusic.widgets.readerscroll import ReaderScroll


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
        self._chapter_names = None
        self._rows = {}
        self._active = -1
        self._chapter = -1
        self._text_notice = ''
        self._timer = 0
        self._job = None
        self._job_serial = 0
        self._updating_chapter = False
        self._built = False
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
        self._add = self._button(
            'list-add-symbolic', _('Add Audiobook'), self._choose_import)
        self._add.add_css_class('suggested-action')
        header.append(self._add)
        body.append(header)
        body.append(Gtk.Label(
            label=_('Your books, at your pace.'), xalign=0,
            css_classes=['dim-label']))
        self._shelf = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE,
                                  css_classes=['boxed-list'])
        body.append(self._shelf)
        self._empty = Adw.StatusPage(
            title=_('A Little Time for a Book'),
            icon_name='audio-x-generic-symbolic',
            description=_('Add an MP3 to start listening. An optional JSON '
                          'file adds chapters and text that follows along.'))
        body.append(self._empty)
        self._resume = Gtk.Button(
            label=_('Resume Music'), halign=Gtk.Align.START)
        self._resume.connect('clicked', lambda *_: self._player.resume_music())
        body.append(self._resume)
        self._stack.add_named(Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            child=Adw.Clamp(maximum_size=1000, child=body)), 'shelf')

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
        self._attach = self._button(
            'document-open-symbolic', _('Add or Replace Text (JSON)'),
            self._choose_transcript)
        navigation.append(self._attach)
        options = Gtk.MenuButton(icon_name='view-more-symbolic',
                                 tooltip_text=_('Book Options'))
        menu = Gio.Menu()
        menu.append(_('Remove from Audiobooks'), 'book.remove')
        action = Gio.SimpleAction.new('remove', None)
        action.connect('activate', self._remove_book)
        group = Gio.SimpleActionGroup()
        group.add_action(action)
        self.insert_action_group('book', group)
        options.props.menu_model = menu
        navigation.append(options)
        page.append(navigation)
        self._chapters = Gtk.DropDown(enable_search=True, hexpand=True,
                                      tooltip_text=_('Choose Chapter'))
        self._chapters.connect('notify::selected', self._select_chapter)
        page.append(self._chapters)
        controls = Gtk.Box(spacing=12, halign=Gtk.Align.CENTER)
        controls.append(self._button(
            'media-seek-backward-symbolic', _('Back 15 Seconds'),
            lambda *_: self._skip(-15)))
        self._play = self._button(
            'media-playback-start-symbolic', _('Play'), self._toggle)
        self._play.add_css_class('suggested-action')
        self._play.add_css_class('circular')
        controls.append(self._play)
        controls.append(self._button(
            'media-seek-forward-symbolic', _('Forward 15 Seconds'),
            lambda *_: self._skip(15)))
        page.append(controls)
        self._position = Gtk.Label(css_classes=['dim-label', 'caption'])
        page.append(self._position)
        self._notice = Gtk.Label(wrap=True, xalign=0, visible=False,
                                 css_classes=['dim-label'])
        page.append(self._notice)
        self._reader_stack = Gtk.Stack(vexpand=True)
        self._text_empty = Adw.StatusPage(
            title=_('Just Listen'), icon_name='audio-x-generic-symbolic',
            description=_('This book plays without text. '
                          'Add a JSON file whenever you like.'))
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
        self._follow = Gtk.ToggleButton(
            label=_('Follow Playback'), active=True, halign=Gtk.Align.CENTER,
            css_classes=['accent', 'pill'])
        self._follow.connect('toggled', self._follow_changed)
        page.append(self._follow)
        self._stack.add_named(
            Adw.Clamp(maximum_size=900, child=page), 'reader')

    def _shelf_refresh(self):
        try:
            books = self._player.audiobooks.library.books
        except (OSError, ValueError, RecursionError) as error:
            self._toast(str(error))
            return
        while self._shelf.get_first_child():
            self._shelf.remove(self._shelf.get_first_child())
        for book in books:
            subtitle = (_('Finished') if book.finished else
                        _('Continue from {}').format(
                            format_time(book.position))
                        if book.position > 0 else _('Ready to Listen'))
            row = Adw.ActionRow(title=book.title, subtitle=subtitle,
                                use_markup=False, activatable=True)
            row.add_prefix(Gtk.Image(icon_name='audio-x-generic-symbolic',
                                     pixel_size=32, margin_end=8))
            row.add_suffix(Gtk.Image(icon_name='go-next-symbolic'))
            row.connect('activated', lambda _, b=book: self.open_book(b))
            self._shelf.append(row)
        self._empty.props.visible = not books
        self._shelf.props.visible = bool(books)

    def _toast(self, message):
        self._app.props.window.show_toast(message)

    def _file_dialog(self, title, patterns, callback):
        file_filter = Gtk.FileFilter(name=title)
        for pattern in patterns:
            file_filter.add_pattern(pattern)
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(file_filter)
        dialog = Gtk.FileDialog(title=title, filters=filters)

        def selected(dialog, result):
            try:
                file = dialog.open_finish(result)
                path = file.get_path()
                if path is None:
                    self._toast(_('Choose a local file.'))
                    return
                callback(Path(path))
            except GLib.Error:
                pass  # Dismissing the native chooser is not an import error.

        dialog.open(self.get_root(), None, selected)

    def _choose_import(self, *args):
        self._file_dialog(
            _('Add Audiobook'), ['*.mp3', '*.MP3', '*.json', '*.JSON'],
            self.import_file)

    def _run_job(self, work, done):
        self._cancel_job()
        self._job = Gio.Cancellable()
        serial = self._job_serial
        result = []
        self._add.props.sensitive = False
        self._attach.props.sensitive = False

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
            self._add.props.sensitive = True
            self._attach.props.sensitive = True
            value, error = result[0]
            done(value, error)

        task = Gio.Task.new(None, self._job, complete, None)
        task.run_in_thread(worker)

    def _cancel_job(self):
        self._job_serial += 1
        if self._job:
            self._job.cancel()
            self._job = None
        self._add.props.sensitive = True
        self._attach.props.sensitive = True

    def import_file(self, path):
        """Import one local MP3 or the reader project's existing JSON."""
        self._ensure_ui()

        def done(result, error):
            if error:
                self._toast(error)
                return
            book, warning = result
            try:
                book = self._player.audiobooks.library.add(book)
            except (OSError, ValueError) as error:
                self._toast(str(error))
                return
            self.open_book(book)
            if warning:
                self._toast(_('Book added. Text could not be loaded.'))

        self._run_job(lambda: prepare_import(path), done)

    def open_book(self, book):
        self._ensure_ui()
        self._release_text()
        self._book = book
        self._heading.props.label = book.title
        self._heading.props.tooltip_text = book.title
        self._stack.props.visible_child_name = 'reader'
        self._update_notice('')
        self._text_empty.props.title = _('Just Listen')
        self._text_empty.props.description = _(
            'This book plays without text. Add a JSON file whenever you like.')
        if book.transcript:
            self._load_text(Path(book.transcript), attach=False)
        self._refresh()

    def _choose_transcript(self, *args):
        book = self._book

        def selected(path):
            if self._book is book:
                self._load_text(path, attach=True)

        self._file_dialog(_('Add Text (JSON)'), ['*.json', '*.JSON'], selected)

    def _load_text(self, path, attach):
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
            if attach:
                book.transcript = str(path.resolve())
                book.title = transcript.title
                self._heading.props.label = book.title
                try:
                    self._player.audiobooks.library.save()
                except (OSError, ValueError) as error:
                    self._toast(str(error))
                if self._player.props.audiobook is book:
                    self._player.emit('song-changed')
            self._set_transcript(transcript)

        self._run_job(work, done)

    def _set_transcript(self, transcript):
        self._transcript = transcript
        self._model = TextModel(transcript)
        self._selection = Gtk.NoSelection.new(self._model)
        self._text.props.model = self._selection
        self._updating_chapter = True
        self._chapter_names = Gtk.StringList.new([
            ('    ' if c.level == 'chapter' else '') + c.title
            for c in transcript.chapters])
        self._chapters.props.model = self._chapter_names
        self._chapters.props.selected = (
            0 if transcript.chapters else Gtk.INVALID_LIST_POSITION)
        self._updating_chapter = False
        self._chapters.props.visible = bool(transcript.chapters)
        self._follow.props.visible = bool(transcript.segments)
        self._reader_stack.props.visible_child_name = (
            'text' if transcript.segments else 'empty')
        self._active = self._chapter = -1
        self._follow.props.active = True
        self._refresh()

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

    def _select_chapter(self, *args):
        if self._updating_chapter or self._transcript is None:
            return
        index = self._chapters.props.selected
        if index < len(self._transcript.chapters):
            self._play_at(self._transcript.chapters[index].start)

    def _play_at(self, position):
        self._player.play_audiobook(self._book, position)
        self._follow.props.active = True

    def _toggle(self, *args):
        if (self._player.props.audiobook is self._book
                and self._player.props.state == Playback.PLAYING):
            self._player.pause()
        else:
            self._player.play_audiobook(self._book)

    def _skip(self, seconds):
        position = self._book.position
        if self._player.props.audiobook is self._book:
            position = max(0., self._player.get_position())
        target = max(0., position + seconds)
        if self._book.duration > 0:
            target = min(target, max(0., self._book.duration - .1))
        self._play_at(target)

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
        self._play.props.icon_name = (
            'media-playback-pause-symbolic' if playing
            else 'media-playback-start-symbolic')
        self._play.props.tooltip_text = _('Pause') if playing else _('Play')
        self._update_notice()
        self._update_position()
        if playing and not self._timer:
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
        if self._book is None:
            return
        active = (self._player.props.audiobook is self._book
                  and self._player.props.state in (Playback.PLAYING,
                                                   Playback.PAUSED))
        position = (max(0., self._player.get_position()) if active
                    else self._book.position)
        duration = (self._player.props.duration if active
                    else self._book.duration)
        self._position.props.label = ' / '.join(
            format_time(value) for value in (position, duration)
            if value >= 0)
        if self._transcript is None:
            return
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
            self._updating_chapter = True
            self._chapters.props.selected = (
                chapter if chapter >= 0 else Gtk.INVALID_LIST_POSITION)
            self._updating_chapter = False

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
        self._chapters.props.model = None
        self._chapter_names = None
        self._chapters.props.visible = False
        self._follow.props.visible = False
        self._reader_stack.props.visible_child_name = 'empty'

    def _back(self, *args):
        self._release_text()
        self._book = None
        self._stack.props.visible_child_name = 'shelf'
        self._shelf_refresh()
        self._refresh()

    def _remove_book(self, *args):
        book = self._book
        if book is None:
            return
        if self._player.props.audiobook is book:
            self._player.audiobooks.leave()
            self._player.emit('song-changed')
            self._player._queue_changed()
        try:
            self._player.audiobooks.library.remove(book)
        except OSError as error:
            self._toast(str(error))
        self._back()

    def _on_map(self, *args):
        self._ensure_ui()
        if self._book:
            self.open_book(self._book)
        else:
            self._shelf_refresh()
            self._refresh()

    def _on_unmap(self, *args):
        self._release_text()
