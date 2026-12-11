# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
"""The audiobook counterpart of the queue, using the loaded chapter list."""

from gettext import gettext as _

from gi.repository import Adw, Gio, GObject, Gtk, Pango

from gnomemusic.widgets.readerscroll import ReaderScroll


class ChapterEntry(GObject.GObject):
    def __init__(self, index, chapter):
        super().__init__()
        self.index = index
        self.chapter = chapter


class ChapterPanel(Gtk.Box):
    def __init__(self, view, window):
        super().__init__(orientation=Gtk.Orientation.VERTICAL,
                         css_classes=['chapter-panel'])
        self._view = view
        self._window = window
        self._chapters = ()
        self._model = self._selection = None
        self._rows = {}
        self._active = -1
        self._reveal_tick = 0

        header = Adw.HeaderBar(show_start_title_buttons=False,
                               show_end_title_buttons=False)
        header.props.title_widget = Adw.WindowTitle(title=_('Chapters'))
        close = Gtk.Button(icon_name='window-close-symbolic',
                           tooltip_text=_('Close Chapters'),
                           css_classes=['flat', 'circular'])
        close.connect('clicked', lambda *_: window.toggle_queue())
        header.pack_end(close)
        self.append(header)

        self._stack = Gtk.Stack(vexpand=True)
        self._empty = Adw.StatusPage(icon_name='view-list-symbolic',
                                     css_classes=['compact'])
        self._stack.add_named(self._empty, 'empty')
        factory = Gtk.SignalListItemFactory()
        factory.connect('setup', self._setup_row)
        factory.connect('bind', self._bind_row)
        factory.connect('unbind', self._unbind_row)
        self._list = Gtk.ListView(factory=factory, single_click_activate=True,
                                  css_classes=['chapter-list'])
        self._list.connect('activate', self._activate)
        scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER, child=self._list)
        self._scroll = ReaderScroll(self._list, scroll, self._rows)
        self._stack.add_named(scroll, 'chapters')
        self.append(self._stack)
        view.connect('chapters-changed', self._refresh)
        view.connect('chapter-changed', self._chapter_changed)
        self.connect('map', self._refresh)
        self.connect('unmap', self._clear)
        window._queue_split.connect('notify::show-sidebar', self._visibility)

    def _is_open(self):
        return (self.get_mapped()
                and self._window._queue_split.props.show_sidebar)

    def _visibility(self, *args):
        # OverlaySplitView can keep its hidden sidebar mapped offscreen.
        if self._is_open():
            self._refresh()
        else:
            self._clear()

    def _setup_row(self, factory, item):
        item.props.child = Gtk.Label(
            xalign=0, ellipsize=Pango.EllipsizeMode.END, hexpand=True,
            css_classes=['chapter-row'])

    def _bind_row(self, factory, item):
        entry = item.props.item
        label = item.props.child
        heading = entry.chapter.level == 'part'
        item.props.activatable = not heading
        item.props.selectable = False
        label.props.label = (entry.chapter.title.upper() if heading
                             else entry.chapter.title)
        label.props.tooltip_text = entry.chapter.title
        if heading:
            label.add_css_class('chapter-heading')
        else:
            label.remove_css_class('chapter-heading')
        self._rows[entry.index] = label
        self._style(entry.index, label)

    def _unbind_row(self, factory, item):
        self._rows.pop(item.props.item.index, None)

    def _style(self, index, label):
        if index == self._active:
            label.add_css_class('current-chapter')
        else:
            label.remove_css_class('current-chapter')

    def _activate(self, widget, index):
        if (not 0 <= index < len(self._chapters)
                or self._chapters[index].level == 'part'):
            return
        self._view.play_chapter(index)
        if self._window._queue_split.props.collapsed:
            self._window.toggle_queue()

    def _refresh(self, *args):
        if not self._is_open():
            return
        chapters = self._view.chapters
        self._clear()
        self._chapters = chapters
        if not chapters:
            self._empty.props.title = (
                _('No Chapters') if self._view.book
                else _('Choose an Audiobook'))
            self._empty.props.description = (
                _('This book has no chapter markers in its JSON file.')
                if self._view.book else _('Open a book to see its chapters.'))
            self._stack.props.visible_child_name = 'empty'
            return
        self._model = Gio.ListStore.new(ChapterEntry)
        self._model.splice(0, 0, [ChapterEntry(i, chapter)
                                  for i, chapter in enumerate(chapters)])
        self._selection = Gtk.NoSelection.new(self._model)
        self._list.props.model = self._selection
        self._stack.props.visible_child_name = 'chapters'
        self._chapter_changed(self._view, self._view.current_chapter)
        self._scroll_to_current()

    def _scroll_to_current(self, *args):
        # A newly shown list needs its first allocation before GTK accepts
        # a distant scroll target. This callback ends after at most 4 frames.
        if self._active < 0 or self._reveal_tick:
            return
        attempts = 0

        def reveal(widget, clock):
            nonlocal attempts
            attempts += 1
            if self._list.get_height() > 0:
                self._scroll.scroll_to(self._active)
                self._reveal_tick = 0
                return False
            if attempts >= 4:
                self._reveal_tick = 0
                return False
            return True

        self._reveal_tick = self._list.add_tick_callback(reveal)

    def _chapter_changed(self, view, index):
        if not self._is_open():
            return
        if (not 0 <= index < len(self._chapters)
                or self._chapters[index].level == 'part'):
            index = -1
        previous, self._active = self._active, index
        for position in (previous, index):
            if position in self._rows:
                self._style(position, self._rows[position])

    def _clear(self, *args):
        if self._reveal_tick:
            self._list.remove_tick_callback(self._reveal_tick)
            self._reveal_tick = 0
        self._scroll.cancel()
        self._list.props.model = None
        if self._selection:
            self._selection.props.model = None
        self._selection = self._model = None
        self._rows.clear()
        self._chapters = ()
        self._active = -1
