// SPDX-License-Identifier: GPL-2.0-or-later
use crate::engine::{Catalog, Engine, Queue, Result, State, Track};
use crossterm::event::{KeyCode as Key, KeyEvent, KeyModifiers as Mods};
use serde_json::{json, Value};
use std::collections::{BTreeMap, HashMap};
use std::time::{Duration, Instant};

#[derive(Clone, Copy, PartialEq, Debug)]
pub enum Tab {
    Songs,
    Albums,
    Artists,
    Genres,
    Playlists,
    Favorites,
    Queue,
    Radio,
    Audiobooks,
}

pub const TABS: [Tab; 9] = [
    Tab::Songs,
    Tab::Albums,
    Tab::Artists,
    Tab::Genres,
    Tab::Playlists,
    Tab::Favorites,
    Tab::Queue,
    Tab::Radio,
    Tab::Audiobooks,
];

impl Tab {
    pub fn title(self) -> &'static str {
        match self {
            Self::Songs => "Songs",
            Self::Albums => "Albums",
            Self::Artists => "Artists",
            Self::Genres => "Genres",
            Self::Playlists => "Playlists",
            Self::Favorites => "Favorites",
            Self::Queue => "Up Next",
            Self::Radio => "Radio",
            Self::Audiobooks => "Audiobooks",
        }
    }
    pub fn number(self) -> usize {
        TABS.iter().position(|&x| x == self).unwrap()
    }
}

#[derive(Clone, Default)]
pub struct Group {
    pub title: String,
    pub artist: String,
    pub id: String,
    pub count: usize,
}

pub enum Row {
    Song(usize),
    Group(Group),
    Queue(usize),
    Book(usize),
    Station,
}

pub struct App {
    pub state: State,
    pub catalog: Catalog,
    pub queue: Queue,
    pub books: Vec<Track>,
    pub tab: Tab,
    pub group: Option<Group>,
    pub rows: Vec<Row>,
    pub cursor: usize,
    pub offset: usize,
    pub query: String,
    pub search: bool,
    pub help: bool,
    pub notice: Option<(String, Instant)>,
    pub light: bool,
    parent: usize,
    playlist: Vec<String>,
    books_revision: u64,
    sampled: Instant,
    next_tick: Option<Instant>,
    queue_library: u64,
}

impl App {
    pub fn new() -> Self {
        let light = std::env::var("COLORFGBG")
            .ok()
            .and_then(|s| s.rsplit(';').next()?.parse::<i32>().ok())
            .is_some_and(|bg| matches!(bg, 7 | 15));
        Self {
            state: State::default(),
            catalog: Catalog::default(),
            queue: Queue::default(),
            books: vec![],
            tab: Tab::Songs,
            group: None,
            rows: vec![],
            cursor: 0,
            offset: 0,
            query: String::new(),
            search: false,
            help: false,
            notice: None,
            light,
            parent: 0,
            playlist: vec![],
            books_revision: 0,
            sampled: Instant::now(),
            next_tick: None,
            queue_library: 0,
        }
    }

    pub fn title(&self) -> &str {
        self.group.as_ref().map_or(self.tab.title(), |g| &g.title)
    }

    pub fn track(&self, row: &Row) -> Option<&Track> {
        match *row {
            Row::Song(i) => self.catalog.tracks.get(i),
            Row::Queue(i) => self.queue.tracks.get(i),
            Row::Book(i) => self.books.get(i),
            Row::Station => Some(&self.catalog.station),
            _ => None,
        }
    }

    pub fn notify(&mut self, text: impl Into<String>) {
        self.notice = Some((text.into(), Instant::now() + Duration::from_secs(3)));
    }

    pub fn deadline(&self) -> Option<Instant> {
        self.next_tick
            .into_iter()
            .chain(self.notice.as_ref().map(|(_, end)| *end))
            .min()
    }

    pub fn tick(&mut self, now: Instant) -> bool {
        let expired = self.notice.as_ref().is_some_and(|(_, end)| now >= *end);
        if expired {
            self.notice = None;
        }
        if self.next_tick.is_none_or(|at| now < at) {
            return expired;
        }
        let rate = if self.state.kind == "Audiobooks" {
            self.state.rate
        } else {
            1.0
        };
        self.state.elapsed += now.duration_since(self.sampled).as_secs_f64() * rate;
        self.sampled = now;
        if self.state.duration > 0. && self.state.elapsed >= self.state.duration {
            self.state.elapsed = self.state.duration;
            self.next_tick = None;
        } else {
            self.next_tick = Some(now + Duration::from_secs(1));
        }
        true
    }

    pub fn sync(&mut self, engine: &Engine, command: Value, force: bool) -> Result<bool> {
        let state: State = engine.call(command)?;
        let redraw = force || self.state != state;
        self.state = state;
        self.sampled = Instant::now();
        self.next_tick = (self.state.version != 0
            && self.state.state == "PLAYING"
            && self.state.kind != "Radio")
            .then(|| self.sampled + Duration::from_secs(1));
        let mut rebuild = force;
        if self.catalog.revision != self.state.library {
            let previous = self.catalog.revision;
            let changes = self.catalog.refresh(engine, &mut self.queue)?;
            if !changes.reload_queue && self.queue_library == previous {
                self.queue_library = self.catalog.revision;
            }
            rebuild |= changes.tracks
                || (changes.favorites && self.tab == Tab::Favorites)
                || (changes.playlists && self.tab == Tab::Playlists);
        }
        match self.tab {
            Tab::Queue
                if self.queue.revision != self.state.queue
                    || self.queue_library != self.catalog.revision =>
            {
                if self.queue_library != self.catalog.revision {
                    self.queue = engine.call(json!({"op":"queue"}))?;
                    self.queue_library = self.catalog.revision;
                } else {
                    self.queue.refresh(engine)?;
                }
                rebuild = true;
            }
            Tab::Audiobooks if self.books_revision != self.state.books || force => {
                self.books = engine.call(json!({"op":"books"}))?;
                self.books_revision = self.state.books;
                rebuild = true;
            }
            Tab::Playlists if rebuild => {
                if let Some(group) = &self.group {
                    if self.catalog.playlists.iter().any(|p| p.id == group.id) {
                        self.playlist = engine.call(json!({"op":"playlist","id":group.id}))?;
                    } else {
                        self.group = None;
                    }
                }
            }
            _ => (),
        }
        if rebuild {
            self.rebuild();
        }
        Ok(redraw || rebuild)
    }

    fn rebuild(&mut self) {
        let tracks = &self.catalog.tracks;
        let tab = self.tab;
        let group = self.group.as_ref();
        let mut rows: Vec<Row> = match tab {
            Tab::Queue => (0..self.queue.tracks.len()).map(Row::Queue).collect(),
            Tab::Radio => vec![Row::Station],
            Tab::Audiobooks => (0..self.books.len()).map(Row::Book).collect(),
            Tab::Playlists if group.is_none() => self
                .catalog
                .playlists
                .iter()
                .map(|pl| {
                    Row::Group(Group {
                        title: pl.title.clone(),
                        id: pl.id.clone(),
                        ..Group::default()
                    })
                })
                .collect(),
            Tab::Playlists => {
                let lookup: HashMap<_, _> =
                    tracks.iter().enumerate().map(|(i, t)| (&t.id, i)).collect();
                self.playlist
                    .iter()
                    .filter_map(|id| lookup.get(id).copied().map(Row::Song))
                    .collect()
            }
            Tab::Albums | Tab::Artists | Tab::Genres if group.is_none() => {
                let mut groups = BTreeMap::new();
                let mut count = |title: &str, artist: &str| {
                    let key = (title.to_lowercase(), artist.to_lowercase());
                    let row = groups.entry(key).or_insert_with(|| Group {
                        title: title.to_owned(),
                        artist: artist.to_owned(),
                        ..Group::default()
                    });
                    row.count += 1;
                };
                for t in tracks {
                    match tab {
                        Tab::Albums => count(&t.album, &t.album_artist),
                        Tab::Artists => count(&t.artist, ""),
                        _ if t.genres.is_empty() => count("Uncategorized", ""),
                        _ => {
                            for genre in &t.genres {
                                count(genre, "")
                            }
                        }
                    }
                }
                groups.into_values().map(Row::Group).collect()
            }
            _ => {
                let mut indices: Vec<_> = tracks
                    .iter()
                    .enumerate()
                    .filter(|(_, t)| match (tab, group) {
                        (Tab::Favorites, _) => t.favorite,
                        (Tab::Albums, Some(g)) => {
                            same(&t.album, &g.title) && same(&t.album_artist, &g.artist)
                        }
                        (Tab::Artists, Some(g)) => same(&t.artist, &g.title),
                        (Tab::Genres, Some(g)) => {
                            (t.genres.is_empty() && g.title == "Uncategorized")
                                || t.genres.iter().any(|genre| same(genre, &g.title))
                        }
                        _ => true,
                    })
                    .map(|(i, _)| i)
                    .collect();
                indices.sort_by_cached_key(|&i| {
                    let t = &tracks[i];
                    let order = if tab == Tab::Albums {
                        (t.disc, t.number)
                    } else {
                        (0, 0)
                    };
                    (order, t.title.to_lowercase(), t.artist.to_lowercase())
                });
                indices.into_iter().map(Row::Song).collect()
            }
        };
        if !self.query.is_empty() {
            let query = self.query.to_lowercase();
            rows.retain(|row| {
                let text = match row {
                    Row::Group(g) => format!("{} {}", g.title, g.artist),
                    _ => {
                        let t = self.track(row).unwrap();
                        format!(
                            "{} {} {} {}",
                            t.title,
                            t.artist,
                            t.album,
                            t.genres.join(" ")
                        )
                    }
                }
                .to_lowercase();
                query.split_whitespace().all(|word| text.contains(word))
            });
        }
        self.rows = rows;
        self.cursor = self.cursor.min(self.rows.len().saturating_sub(1));
        self.offset = self.offset.min(self.cursor);
    }

    fn reset(&mut self) {
        self.cursor = 0;
        self.offset = 0;
        self.query.clear();
        self.search = false;
        self.notice = None;
    }

    fn select(&mut self, tab: Tab) {
        self.tab = tab;
        self.group = None;
        self.playlist.clear();
        self.reset();
        self.rebuild();
    }

    fn queue_command(&self, op: &str, delta: isize) -> Option<Value> {
        if self.tab != Tab::Queue || !self.query.is_empty() {
            return None;
        }
        let Row::Queue(i) = *self.rows.get(self.cursor)? else {
            return None;
        };
        let first = self.queue.first;
        let target = i.checked_add_signed(delta)?;
        if target >= self.queue.tracks.len() {
            return None;
        }
        Some(json!({"op":op,"revision":self.queue.revision,"index":first+i,"target":first+target}))
    }

    fn open(&mut self) -> Option<Value> {
        match self.rows.get(self.cursor)? {
            Row::Group(g) => {
                self.group = Some(g.clone());
                self.parent = self.cursor;
                self.reset();
                self.rebuild();
                Some(json!({"op":"state"}))
            }
            Row::Song(_) => {
                let ids: Vec<_> = self
                    .rows
                    .iter()
                    .filter_map(|r| self.track(r).map(|t| &t.id))
                    .collect();
                Some(json!({"op":"play","index":self.cursor,"ids":ids}))
            }
            Row::Station => Some(json!({"op":"radio"})),
            Row::Book(i) => Some(json!({"op":"book","id":self.books[*i].id})),
            Row::Queue(i) => {
                Some(json!({"op":"jump","index":self.queue.first+i,"revision":self.queue.revision}))
            }
        }
    }

    pub fn key(&mut self, key: KeyEvent, height: usize) -> Action {
        use Action::*;
        let code = key.code;
        if code == Key::Char('c') && key.modifiers.contains(Mods::CONTROL) {
            return Quit;
        }
        if self.help {
            self.help = false;
            return Draw;
        }
        if self.search {
            match code {
                Key::Esc => {
                    self.query.clear();
                    self.search = false;
                }
                Key::Enter => {
                    self.search = false;
                    return Draw;
                }
                Key::Backspace => {
                    self.query.pop();
                }
                Key::Char(c) if !c.is_control() && self.query.len() < 256 => self.query.push(c),
                _ => return Draw,
            }
            self.cursor = 0;
            self.offset = 0;
            self.rebuild();
            return Draw;
        }
        let last = self.rows.len().saturating_sub(1);
        let page = height.saturating_sub(10).max(1);
        let command = match code {
            Key::Char('q') => return Quit,
            Key::Char('?') => {
                self.help = true;
                return Draw;
            }
            Key::Char('t') => {
                self.light = !self.light;
                return Draw;
            }
            Key::Char('/') => {
                self.search = true;
                return Draw;
            }
            Key::Esc | Key::Backspace => {
                if !self.query.is_empty() {
                    self.reset();
                } else if self.group.take().is_some() {
                    self.reset();
                    self.cursor = self.parent;
                }
                self.rebuild();
                return Draw;
            }
            Key::Char(c @ '1'..='9') => {
                self.select(TABS[c as usize - '1' as usize]);
                return Refresh;
            }
            Key::Tab | Key::BackTab | Key::Char('h' | 'l') => {
                let forward = matches!(code, Key::Tab | Key::Char('l'));
                let i = (self.tab.number() + if forward { 1 } else { TABS.len() - 1 }) % TABS.len();
                self.select(TABS[i]);
                return Refresh;
            }
            Key::Down | Key::Char('j') => {
                self.cursor = (self.cursor + 1).min(last);
                return Draw;
            }
            Key::Up | Key::Char('k') => {
                self.cursor = self.cursor.saturating_sub(1);
                return Draw;
            }
            Key::Home | Key::Char('g') => {
                self.cursor = 0;
                return Draw;
            }
            Key::End | Key::Char('G') => {
                self.cursor = last;
                return Draw;
            }
            Key::PageDown => {
                self.cursor = (self.cursor + page).min(last);
                return Draw;
            }
            Key::PageUp => {
                self.cursor = self.cursor.saturating_sub(page);
                return Draw;
            }
            Key::Enter => self.open(),
            Key::Char(' ')
                if self.state.kind.is_empty() && !self.state.pending && self.tab != Tab::Queue =>
            {
                self.open()
            }
            Key::Char(' ') => Some(json!({"op":"toggle"})),
            Key::Char('n') => Some(json!({"op":"next"})),
            Key::Char('p') => Some(json!({"op":"previous"})),
            Key::Char('x') => Some(json!({"op":"stop"})),
            Key::Char('u') => Some(json!({"op":"resume"})),
            Key::Right | Key::Left => {
                Some(json!({"op":"seek","delta":if code==Key::Right {10}else{-10}}))
            }
            Key::Char('+' | '=' | '-') => {
                Some(json!({"op":"volume","delta":if code==Key::Char('-') {-0.05} else {0.05}}))
            }
            Key::Char('[' | ']') => {
                Some(json!({"op":"rate","delta":if code==Key::Char('[') {-0.1} else {0.1}}))
            }
            Key::Char('m') => Some(json!({"op":"mute"})),
            Key::Char('s') => Some(json!({"op":"shuffle"})),
            Key::Char('r') => Some(json!({"op":"repeat"})),
            Key::Char('<' | '>') => {
                Some(json!({"op":"fade","step":usize::from(code==Key::Char('>'))}))
            }
            Key::Char('e') => Some(json!({"op":"equalizer"})),
            Key::Char('F') => Some(json!({"op":"star"})),
            Key::Char(c @ ('a' | 'A' | 'f')) => {
                let row = self.rows.get(self.cursor);
                if !matches!(row, Some(Row::Song(_) | Row::Queue(_))) {
                    return Draw;
                }
                let id = self.track(row.unwrap()).unwrap().id.clone();
                let op = match c {
                    'a' => "add",
                    'A' => "first",
                    _ => "star",
                };
                if c != 'f' {
                    self.notify(if c == 'a' {
                        "Added to queue"
                    } else {
                        "Playing next"
                    });
                }
                Some(json!({"op":op,"id":id}))
            }
            Key::Char('d') | Key::Delete => self.queue_command("remove", 0),
            Key::Char('P') => {
                let cmd = self.queue_command("promote", 0);
                if cmd.is_some() {
                    self.cursor = 0
                }
                cmd
            }
            Key::Char('J' | 'K') => {
                let delta = if code == Key::Char('J') { 1 } else { -1 };
                let cmd = self.queue_command("move", delta);
                if cmd.is_some() {
                    self.cursor = self.cursor.saturating_add_signed(delta);
                }
                cmd
            }
            Key::Char('C') if self.tab == Tab::Queue && self.query.is_empty() => {
                Some(json!({"op":"clear","revision":self.queue.revision}))
            }
            _ => None,
        };
        command.map_or(Draw, Command)
    }
}

fn same(a: &str, b: &str) -> bool {
    a == b || a.to_lowercase() == b.to_lowercase()
}

pub enum Action {
    Draw,
    Refresh,
    Command(Value),
    Quit,
}

#[cfg(test)]
mod tests {
    use super::*;
    use ratatui::{backend::TestBackend, Terminal};

    fn library() -> App {
        let mut app = App::new();
        for (id, title, artist, number) in [
            ("a", "Été", "Luc", 1),
            ("b", "Air", "Léa", 1),
            ("c", "Belle", "Luc", 2),
        ] {
            app.catalog.tracks.push(Track {
                id: id.into(),
                title: title.into(),
                artist: artist.into(),
                album_artist: artist.into(),
                album: "Live".into(),
                number,
                genres: vec!["French".into()],
                ..Track::default()
            });
        }
        app.rebuild();
        app
    }

    #[test]
    fn same_title_different_artists_and_track_order() {
        let mut a = library();
        a.select(Tab::Albums);
        assert_eq!(a.rows.len(), 2);
        a.open();
        assert_eq!(a.open().unwrap()["ids"], json!(["a", "c"]));
    }

    #[test]
    fn filtering_only_plays_visible_songs() {
        let mut a = library();
        a.query = "luc ét".into();
        a.rebuild();
        assert_eq!(
            a.open().unwrap(),
            json!({"op":"play","ids":["a"],"index":0})
        );
        a.select(Tab::Playlists);
        a.playlist = vec!["a".into(), "c".into(), "a".into()];
        a.group = Some(Group::default());
        a.rebuild();
        a.cursor = 2;
        assert_eq!(
            a.open().unwrap(),
            json!({"op":"play","ids":["a","c","a"],"index":2})
        );
    }

    #[test]
    fn edits_use_occurrence_and_queue_revision() {
        let mut a = library();
        a.queue = Queue {
            revision: 4,
            first: 5,
            manual: 1,
            tracks: vec![a.catalog.tracks[0].clone(); 2],
        };
        a.select(Tab::Queue);
        a.cursor = 1;
        assert_eq!(
            a.queue_command("move", -1).unwrap(),
            json!({"op":"move","index":6,"target":5,"revision":4})
        );
        assert!(a.queue_command("move", 1).is_none());
        a.query = "Été".into();
        assert!(a.queue_command("remove", 0).is_none());
        assert_eq!(a.open().unwrap()["index"], 6);
    }

    #[test]
    fn playback_bar_shows_the_space_action() {
        let mut app = library();
        app.state.title = "Été".into();
        for (width, height) in [(34, 9), (77, 19)] {
            let mut terminal = Terminal::new(TestBackend::new(width, height)).unwrap();
            for (kind, state, icon, action) in [
                ("Songs", "PLAYING", "Ⅱ", "Pause"),
                ("Songs", "PAUSED", "▶", "Play"),
                ("Songs", "STOPPED", "▶", "Play"),
                ("Audiobooks", "PLAYING", "Ⅱ", "Pause"),
                ("Radio", "PLAYING", "■", "Stop"),
                ("Radio", "STOPPED", "▶", "Play"),
            ] {
                app.state.kind = kind.into();
                app.state.state = state.into();
                let frame = terminal.draw(|f| crate::ui::draw(f, &mut app)).unwrap();
                let x = if width >= 76 { 2 } else { 1 };
                let y = height - if height >= 16 { 4 } else { 3 };
                assert_eq!(frame.buffer[(x, y)].symbol(), icon, "{kind} {state}");
                if width == 77 {
                    let hint: String = (0..width)
                        .map(|i| frame.buffer[(i, height - 1)].symbol())
                        .collect();
                    assert!(hint.contains(&format!("Space  {action}")));
                    assert!(hint.trim_end().ends_with("q  Quit"));
                }
            }
        }
    }

    #[test]
    fn filtered_track_and_footer_show_the_same_action() {
        let mut app = library();
        app.query = "Luc".into();
        app.rebuild();
        app.state.id = "c".into();
        app.state.kind = "Songs".into();
        let mut terminal = Terminal::new(TestBackend::new(100, 20)).unwrap();
        for (state, icon) in [("PLAYING", "Ⅱ"), ("PAUSED", "▶"), ("LOADING", "…")] {
            app.state.state = state.into();
            let frame = terminal.draw(|f| crate::ui::draw(f, &mut app)).unwrap();
            assert_eq!(frame.buffer[(23, 3)].symbol(), icon);
            assert_eq!(frame.buffer[(23, 4)].symbol(), " ");
            assert_eq!(frame.buffer[(2, 16)].symbol(), icon);
        }
    }

    #[test]
    fn narrow_wide_and_resize() {
        let mut a = library();
        a.state.duration = 42_000.;
        a.state.elapsed = 38_000.;
        a.state.title = "A".repeat(200);
        for width in [16, 34, 44, 76, 80, 130] {
            for height in [4, 9, 15, 16, 22] {
                let mut terminal = Terminal::new(TestBackend::new(width, height)).unwrap();
                for tab in TABS {
                    a.select(tab);
                    for help in [false, true] {
                        a.help = help;
                        terminal.draw(|f| crate::ui::draw(f, &mut a)).unwrap();
                    }
                }
            }
        }
        assert_eq!(crate::ui::clock(37_800), "10:30:00");
    }
}
