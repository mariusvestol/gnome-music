# SPDX-License-Identifier: GPL-2.0-or-later WITH GStreamer-exception-2008
from gettext import gettext as _

from gi.repository import Adw, Gdk, Gio, GLib, GObject, Graphene, Gtk

from gnomemusic.widgets.currentsongcontrols import CurrentSongControls
from gnomemusic.widgets.playlistdialog import PlaylistDialog
from gnomemusic.widgets.songinteraction import (
    popup_at_pointer, set_drag_preview, song_contents)
from gnomemusic.widgets.songwidget import SongWidget


class QueueEntry(GObject.GObject):
    def __init__(self, song, manual=False):
        super().__init__()
        self.song = song
        self.manual = manual


class QueuePanel(Gtk.Box):
    """A temporary, editable playback queue, independent of saved playlists."""

    def __init__(self, application, window):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self._app = application
        self._window = window
        self._player = application.props.player
        self._current_song = None
        self._entries = Gio.ListStore.new(QueueEntry)
        self.add_css_class('queue-panel')

        header = Adw.HeaderBar(show_start_title_buttons=False,
                               show_end_title_buttons=False)
        header.props.title_widget = Adw.WindowTitle(title=_('Up Next'))
        close = Gtk.Button(icon_name='window-close-symbolic',
                           tooltip_text=_('Close Queue'))
        close.connect('clicked', lambda *_: window.toggle_queue())
        header.pack_end(close)
        self.append(header)

        self._current_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=8, margin_start=18, margin_end=18,
            margin_top=10, margin_bottom=18)
        self._now_label = Gtk.Label(label=_('Now Playing'), xalign=0)
        self._now_label.add_css_class('heading')
        self._current_box.append(self._now_label)
        self._current = Gtk.Box(spacing=12)
        self._current_contents = Gtk.Box(hexpand=True)
        self._current_controls = CurrentSongControls(application)
        self._current.append(self._current_contents)
        self._current.append(self._current_controls)
        self._current_controls.add_context_menu(self._current)
        self._current_box.append(self._current)
        self.append(self._current_box)

        heading = Gtk.Box(margin_start=18, margin_end=12, margin_bottom=8)
        self._count = Gtk.Label(xalign=0, hexpand=True)
        self._count.add_css_class('dim-label')
        heading.append(self._count)
        self._clear = Gtk.Button(
            label=_('Clear'), tooltip_text=_('Clear Upcoming Songs'))
        self._clear.add_css_class('flat')
        self._clear.connect('clicked', lambda *_: self._player.clear_queue())
        heading.append(self._clear)
        self.append(heading)

        self._stack = Gtk.Stack(vexpand=True)
        empty = Adw.StatusPage(
            icon_name='view-list-symbolic', title=_('Your Queue Is Empty'),
            description=_('Drag a song here or choose Add to Queue.'))
        empty.add_css_class('compact')
        self._stack.add_named(empty, 'empty')
        factory = Gtk.SignalListItemFactory()
        factory.connect('setup', self._setup_row)
        factory.connect('bind', self._bind_row)
        factory.connect('unbind', self._unbind_row)
        self._list = Gtk.ListView(model=Gtk.NoSelection.new(self._entries),
                                  factory=factory, single_click_activate=False)
        self._list.add_css_class('navigation-sidebar')
        self._list.connect('activate', self._activate)
        scrolled = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            vexpand=True, child=self._list)
        self._stack.add_named(scrolled, 'queue')
        self.append(self._stack)

        # One target covers row margins, the manual gap and empty space.
        self._marker = None
        drop = Gtk.DropTarget(actions=Gdk.DragAction.COPY | Gdk.DragAction.MOVE)
        drop.set_gtypes([SongWidget, QueueEntry])
        drop.connect('enter', self._drag_motion)
        drop.connect('motion', self._drag_motion)
        drop.connect('leave', self._clear_marker)
        drop.connect('drop', self._drop)
        self.add_controller(drop)
        self._player.connect('queue-changed', self._refresh)
        self._player.connect('song-changed', self._refresh)
        self._refresh()

    def _position(self, entry):
        # Entries identify occurrences, including duplicates. Looking up the
        # visible entry also rejects a song that has since started playing.
        found, index = self._entries.find(entry)
        if not found:
            return -1
        first = (self._player.props.position + 1
                 if self._player.props.queue_song else 0)
        # Automatic songs have one extra row (the gap) before them.
        return first + index - (not entry.manual)

    def _activate(self, widget, index):
        if self._entries[index].song is not None:
            self._player.play_queue_position(
                self._position(self._entries[index]))

    def _setup_row(self, factory, item):
        row = Gtk.Box(spacing=4, margin_start=6, margin_end=6,
                      margin_top=6, margin_bottom=6)
        item.props.child = row
        item._queue_menu = None
        drag = Gtk.DragSource(actions=Gdk.DragAction.MOVE)

        def prepare(source, x, y):
            entry = item.props.item
            if entry is None or entry.song is None:
                return None
            source.grab_point = (x, y)
            return Gdk.ContentProvider.new_for_value(entry)

        def begin(source, drag):
            # Freeze the actual row before dimming it. The list may reuse
            # this widget if we scroll during the drag.
            image = Gtk.WidgetPaintable.new(row).get_current_image()
            preview = Gtk.Picture(paintable=image, can_shrink=False)
            set_drag_preview(source, drag, preview, *source.grab_point)
            row.props.opacity = 0.35

        def end(*args):
            row.props.opacity = 1

        drag.connect('prepare', prepare)
        drag.connect('drag-begin', begin)
        drag.connect('drag-end', end)
        row.add_controller(drag)
        click = Gtk.GestureClick(button=3)
        click.connect('released', self._right_click, item)
        row.add_controller(click)

    def _bind_row(self, factory, item):
        entry = item.props.item
        row = item.props.child
        row.queue_entry = entry
        boundary = entry.song is None
        item.props.activatable = not boundary
        row.props.margin_top = 0 if boundary else 6
        row.props.margin_bottom = 0 if boundary else 6
        row.props.height_request = 12 if boundary else -1
        row.props.tooltip_text = _('Add to Queue') if boundary else None
        if boundary:
            return
        handle = Gtk.Image(icon_name='list-drag-handle-symbolic')
        handle.add_css_class('dim-label')
        row.append(handle)
        row.append(song_contents(entry.song))
        button = Gtk.MenuButton(icon_name='view-more-symbolic',
                                valign=Gtk.Align.CENTER,
                                tooltip_text=_('Song Options'))
        button.add_css_class('flat')
        menu = Gio.Menu()
        actions = Gio.SimpleActionGroup()
        commands = [
            ('play', _('Play Now'), lambda: self._player.play_queue_position(
                self._position(entry))),
            ('up', _('Move Up'), lambda: self._move(entry, -1)),
            ('down', _('Move Down'), lambda: self._move(entry, 1)),
            ('album', _('Go to Album'),
             lambda: self._window.show_album(entry.song)),
            ('playlist', _('Add to Playlist…'),
             lambda: self._add_playlist(entry.song)),
            ('remove', _('Remove from Queue'),
             lambda: self._player.remove_queue_song(self._position(entry)))
        ]
        for name, label, callback in commands:
            menu.append(label, 'queue.' + name)
            action = Gio.SimpleAction.new(name, None)
            action.connect(
                'activate', self._run_after_menu, button, callback)
            actions.add_action(action)
        row.insert_action_group('queue', actions)
        button.props.menu_model = menu
        row.append(button)
        item._queue_menu = button

    def _run_after_menu(self, action, param, button, callback):
        button.popdown()

        def run():
            # Moving or removing a row can destroy the activating menu.
            callback()
            return GLib.SOURCE_REMOVE

        GLib.idle_add(run)

    def _unbind_row(self, factory, item):
        row = item.props.child
        if self._marker and self._marker[0] is row.get_parent():
            self._clear_marker()
        row.queue_entry = None
        row.props.opacity = 1
        while row.get_first_child() is not None:
            row.remove(row.get_first_child())
        row.insert_action_group('queue', None)
        item._queue_menu = None

    def _right_click(self, gesture, presses, x, y, item):
        if item.props.item and item._queue_menu:
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            popup_at_pointer(item._queue_menu, gesture.get_widget(), x, y)

    def _drop_location(self, x, y):
        widget = self.pick(x, y, Gtk.PickFlags.DEFAULT)
        while widget is not None and widget is not self:
            if widget.get_parent() is self._list:
                row = widget.get_first_child()
                entry = getattr(row, 'queue_entry', None)
                if entry is not None:
                    ok, point = self.compute_point(
                        widget, Graphene.Point().init(x, y))
                    after = (ok and entry.song is not None
                             and point.y > widget.get_height() / 2)
                    return entry, after, widget
                break
            widget = widget.get_parent()
        return None, False, self._stack

    def _drag_motion(self, target, x, y):
        entry, after, widget = self._drop_location(x, y)
        style = ('queue-drop-add' if entry is None else
                 'queue-drop-after' if after else 'queue-drop-before')
        if self._marker != (widget, style):
            self._clear_marker()
            widget.add_css_class(style)
            self._marker = (widget, style)
        formats = target.get_current_drop().get_formats()
        return (Gdk.DragAction.MOVE if formats.contain_gtype(QueueEntry)
                else Gdk.DragAction.COPY)

    def _clear_marker(self, *args):
        if self._marker:
            widget, style = self._marker
            widget.remove_css_class(style)
            self._marker = None

    def _drop(self, target, source, x, y):
        self._clear_marker()
        destination, after, _ = self._drop_location(x, y)
        return self._drop_song(source, destination, after)

    def _drop_song(self, source, destination, after=False):
        library = isinstance(source, SongWidget)
        song = source.props.coresong if library else source.song
        if song is None:
            return False
        if destination is None and not library:
            if not self._entries:
                return False
            destination = self._entries[-1]
            after = True

        def apply():
            # GTK must finish the drop before its rows are recycled. Resolve
            # occurrences again in case playback advanced during the drag.
            if destination is None:
                self._player.enqueue(song)
                return GLib.SOURCE_REMOVE

            position = self._position(destination)
            if position < 0:
                return GLib.SOURCE_REMOVE
            position += after
            if library:
                self._player.enqueue_at(song, position, manual=destination.manual)
            else:
                start = self._position(source)
                if start < 0:
                    return GLib.SOURCE_REMOVE
                # The insertion slot shifts left when removing an earlier row.
                self._player.move_queue_song(
                    start, position - (start < position), manual=destination.manual)
            return GLib.SOURCE_REMOVE

        GLib.idle_add(apply)
        return True

    def _move(self, entry, delta):
        position = self._position(entry)
        self._player.move_queue_song(position, position + delta)

    def _add_playlist(self, song):
        self._dialog = PlaylistDialog(self._app, [song])
        self._dialog.present(self._window)

    def _refresh(self, *args):
        current = self._player.props.queue_song
        change = getattr(self._player, 'queue_edit', None)
        if change is not None and current is self._current_song:
            if self._apply_edit(*change):
                return
        self._now_label.props.label = (
            _('Music on Hold') if (self._player.props.radio_mode
                                   or self._player.props.audiobook is not None)
            else _('Now Playing'))
        if current is not self._current_song:
            while self._current_contents.get_first_child() is not None:
                self._current_contents.remove(
                    self._current_contents.get_first_child())
            self._current_song = current
            if current is not None:
                self._current_contents.append(song_contents(current))
        self._current_box.props.visible = current is not None
        first = self._player.props.position + 1 if current else 0
        upcoming = self._player.queue_songs()[first:]
        manual = self._player.manual_queue_songs()
        manual_ids = {id(song) for song in manual}
        automatic = [song for song in upcoming if id(song) not in manual_ids]
        # A small gap separates the two parts. When the manual part is empty,
        # the same gap at the top remains a drop target for the first addition.
        items = [(song, True) for song in manual]
        if automatic:
            items.append((None, True))
            items.extend((song, False) for song in automatic)
        previous = list(self._entries)

        def same(old, new):
            return old.song is new[0] and old.manual == new[1]

        start = 0
        while (start < min(len(previous), len(items))
                and same(previous[start], items[start])):
            start += 1
        end = 0
        while (end < min(len(previous), len(items)) - start
                and same(previous[-1 - end], items[-1 - end])):
            end += 1
        removed = len(previous) - start - end
        added = items[start:len(items) - end]
        if removed or added:
            self._entries.splice(
                start, removed, [QueueEntry(song, manual)
                                 for song, manual in added])
        self._update_count(len(upcoming))

    def _apply_edit(self, size, old_manual, start, removed, added, manual, move):
        """Map the changed song range onto rows, including the drop gap."""
        old_gap = size > old_manual
        if len(self._entries) != size + old_gap:
            return False
        new_size = size - removed + len(added)
        row = start + (start > old_manual)
        stop = start + removed
        if old_gap and stop >= old_manual:
            stop += 1
        entries = [QueueEntry(song, i < manual)
                   for i, song in enumerate(added, start)]
        if new_size > manual and start <= manual <= start + len(added):
            entries.insert(manual - start, QueueEntry(None, True))
        self._entries.splice(row, stop - row, entries)
        self._update_count(new_size)
        return True

    def _update_count(self, count):
        self._count.props.label = _('%d songs upcoming') % count
        self._clear.props.sensitive = bool(count)
        self._stack.set_visible_child_name('queue' if count else 'empty')
