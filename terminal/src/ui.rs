// SPDX-License-Identifier: GPL-2.0-or-later
use crate::app::{App, Row, Tab, TABS};
use ratatui::{
    layout::{Constraint as C, Layout, Rect},
    style::{Color, Style, Stylize},
    text::{Line, Span},
    widgets::{Block, Borders, Cell, Clear, Paragraph, Row as LineRow, Table, TableState},
    Frame,
};

pub fn clock(s: u64) -> String {
    if s >= 3600 {
        format!("{}:{:02}:{:02}", s / 3600, s / 60 % 60, s % 60)
    } else {
        format!("{}:{:02}", s / 60, s % 60)
    }
}

struct Theme {
    accent: Color,
    soft: Color,
    dim: Color,
    selected: Color,
    ink: Color,
}

fn rgb(hex: &str) -> Option<(u8, u8, u8)> {
    let hex = hex.strip_prefix('#')?;
    if hex.len() != 6 {
        return None;
    }
    let n = u32::from_str_radix(hex, 16).ok()?;
    Some(((n >> 16) as u8, (n >> 8) as u8, n as u8))
}

impl Theme {
    fn new(app: &App) -> Self {
        let light = app.light;
        let (r, g, b) = rgb(if light {
            &app.state.light
        } else {
            &app.state.dark
        })
        .unwrap_or((8, 96, 242));
        let blend = |v: u8, base: f32, ratio: f32| (v as f32 * ratio + base * (1. - ratio)) as u8;
        let tone = |base: f32, ratio: f32| {
            Color::Rgb(
                blend(r, base, ratio),
                blend(g, base, ratio),
                blend(b, base, ratio),
            )
        };
        let luma = (r as f32 * 0.2126) + (g as f32 * 0.7152) + (b as f32 * 0.0722);
        let accent = if light {
            tone(0., (130. / luma).min(1.))
        } else {
            tone(255., (103. / (255. - luma)).min(1.))
        };
        Self {
            accent,
            soft: if light {
                Color::Rgb(209, 211, 217)
            } else {
                Color::Rgb(64, 68, 77)
            },
            dim: if light {
                Color::Rgb(93, 98, 111)
            } else {
                Color::Rgb(156, 163, 178)
            },
            selected: if light {
                tone(249., 0.16)
            } else {
                tone(31., 0.27)
            },
            ink: if light {
                Color::Rgb(32, 33, 37)
            } else {
                Color::Rgb(248, 248, 250)
            },
        }
    }
}

pub fn draw(f: &mut Frame, app: &mut App) {
    let area = f.area();
    let c = Theme::new(app);
    if area.width < 34 || area.height < 9 {
        f.render_widget(
            Paragraph::new(" Music   ·   q quit\n Enlarge this terminal"),
            area,
        );
        return;
    }
    let margin = if area.width >= 76 { 2 } else { 1 };
    let inner = Rect::new(margin, 0, area.width - 2 * margin, area.height);
    let tall = area.height >= 16;
    let [top, middle, foot] = Layout::vertical([
        C::Length(if tall { 3 } else { 1 }),
        C::Min(2),
        C::Length(if tall { 5 } else { 3 }),
    ])
    .areas(inner);
    let y = top.y + if tall { 1 } else { 0 };
    let wide = inner.width >= 76 && middle.height >= 11;
    let main = if wide {
        let [nav, main] = Layout::horizontal([C::Length(19), C::Min(1)]).areas(middle);
        f.render_widget(
            Line::from(vec!["♫  ".fg(c.accent), "Music".bold()]),
            Rect::new(nav.x, y, nav.width, 1),
        );
        let mut links = vec![];
        for (i, tab) in TABS.iter().enumerate() {
            if (i == 6 || i == 7) && nav.height >= 12 {
                links.push(Line::default());
            }
            let lit = *tab == app.tab;
            let text = if lit {
                tab.title().fg(c.accent).bold()
            } else {
                Span::raw(tab.title())
            };
            links.push(Line::from(vec![format!(" {}  ", i + 1).fg(c.dim), text]));
        }
        f.render_widget(
            Paragraph::new(links).block(
                Block::default()
                    .borders(Borders::RIGHT)
                    .border_style(c.soft),
            ),
            nav,
        );
        Rect::new(main.x + 2, main.y, main.width - 2, main.height)
    } else {
        middle
    };
    let nav = if wide {
        String::new()
    } else {
        format!("{}  ", app.tab.number() + 1)
    };
    let mut title = vec![nav.fg(c.accent)];
    if app.group.is_some() && main.width >= 64 {
        title.push(format!("{}  /  ", app.tab.title()).fg(c.dim));
    }
    if app.search || !app.query.is_empty() {
        title.push("/ ".fg(c.accent).bold());
        title.push(app.query.clone().bold());
        if app.search {
            title.push("▏".fg(c.accent));
        }
    } else {
        title.push(app.title().bold());
    }
    title.push(format!("   {}", app.rows.len()).fg(c.dim));
    f.render_widget(
        Line::from(title),
        Rect::new(main.x, y, main.width.saturating_sub(6), 1),
    );
    f.render_widget(
        Line::from("? Help".fg(c.dim)).right_aligned(),
        Rect::new(main.x, y, main.width, 1),
    );
    if app.rows.is_empty() {
        let hint = match app.tab {
            _ if !app.query.is_empty() => "No matches. Esc clears the search.",
            Tab::Queue => "Queue a song with a or A.",
            Tab::Audiobooks if !app.state.book_error.is_empty() => &app.state.book_error,
            Tab::Audiobooks => "Place MP3s in ~/Audiobooks.",
            _ if !app.state.indexed => "Tracker unavailable. Radio and audiobooks still work.",
            Tab::Favorites => "Press f on a song to save it here.",
            Tab::Playlists => "No songs in this playlist yet.",
            _ => "Waiting for songs in your Music folder…",
        };
        f.render_widget(
            Paragraph::new(hint).fg(c.dim).wrap(Default::default()),
            main,
        );
    } else {
        table(f, app, main, &c)
    }
    playback(f, app, foot, &c);
    if app.help {
        help(f, area, &c)
    }
}

fn table(f: &mut Frame, app: &mut App, area: Rect, c: &Theme) {
    let album = area.width >= 94;
    let artist = area.width >= 51;
    let mut widths = vec![C::Length(2), C::Fill(4)];
    if artist {
        widths.push(C::Fill(3));
    }
    if album {
        widths.push(C::Fill(3));
    }
    widths.extend([C::Length(2), C::Length(8)]);
    let h = area.height as usize;
    if app.cursor >= app.offset + h {
        app.offset = app.cursor + 1 - h;
    }
    app.offset = app
        .offset
        .min(app.cursor)
        .min(app.rows.len().saturating_sub(h));
    // Only format what's visible, even when navigating very large libraries.
    let visible = app.rows.iter().skip(app.offset).take(h);
    let lines = visible.enumerate().map(|(n, row)| {
        let selected = n + app.offset == app.cursor;
        let muted = if selected { c.ink } else { c.dim };
        let (mark, title, by, record, star, tail) = match row {
            Row::Group(g) => (
                "›",
                g.title.as_str(),
                g.artist.as_str(),
                "",
                "",
                if g.count > 0 {
                    g.count.to_string()
                } else {
                    "›".to_owned()
                },
            ),
            _ => {
                let t = app.track(row).unwrap();
                let active =
                    t.id == app.state.id && !t.id.is_empty() && !matches!(row, Row::Queue(_));
                let symbol = match row {
                    Row::Queue(i) if *i < app.queue.manual => "•",
                    _ if active && app.state.state == "PLAYING" => "▶",
                    _ if active => "Ⅱ",
                    _ => " ",
                };
                let info = match row {
                    Row::Station => "LIVE".to_owned(),
                    Row::Book(_) if t.position > 0 => clock(t.position),
                    _ if t.duration > 0 => clock(t.duration),
                    _ => String::new(),
                };
                (
                    symbol,
                    t.title.as_str(),
                    t.artist.as_str(),
                    t.album.as_str(),
                    if t.favorite { "★" } else { "" },
                    info,
                )
            }
        };
        let mut cells = vec![Cell::from(mark.fg(c.accent)), Cell::from(title)];
        if artist {
            cells.push(Cell::from(by.fg(muted)));
        }
        if album {
            cells.push(Cell::from(record.fg(muted)));
        }
        cells.push(Cell::from(star.fg(c.accent)));
        cells.push(Cell::from(Line::from(tail.fg(muted)).right_aligned()));
        LineRow::new(cells)
    });
    let table = Table::new(lines, widths)
        .column_spacing(1)
        .row_highlight_style(Style::new().bg(c.selected).fg(c.ink).bold());
    f.render_stateful_widget(
        table,
        area,
        &mut TableState::default().with_selected(Some(app.cursor - app.offset)),
    );
}

fn playback(f: &mut Frame, app: &App, area: Rect, c: &Theme) {
    let state = &app.state;
    let tall = area.height > 3;
    let y = area.y + u16::from(tall);
    if tall {
        f.render_widget(
            Block::default().borders(Borders::TOP).border_style(c.soft),
            area,
        );
    }
    // The footer shows what Space does. The track list marks the current state.
    let (icon, action) = match (state.kind.as_str(), state.state.as_str()) {
        ("Radio", "PLAYING") => ("■", "Stop"),
        (_, "PLAYING") => ("Ⅱ", "Pause"),
        ("Radio", "LOADING") => ("…", "Stop"),
        (_, "LOADING") => ("…", "Play"),
        _ => ("▶", "Play"),
    };
    let title = if state.title.is_empty() {
        "Music"
    } else {
        &state.title
    };
    let mut right = vec![];
    if state.kind == "Audiobooks" {
        right.push(format!("{:.1}×   ", state.rate).fg(c.accent));
    } else if area.width >= 60 {
        if state.shuffle {
            right.push("Shuffle   ".fg(c.accent));
        }
        if state.repeat != "NONE" {
            right.push(
                if state.repeat == "SONG" {
                    "Repeat 1   "
                } else {
                    "Repeat   "
                }
                .fg(c.accent),
            );
        }
        if state.equalizer {
            right.push("EQ   ".fg(c.accent));
        }
        if state.fade > 0.0 && area.width >= 73 {
            right.push(format!("Fade {:.1}s   ", state.fade).fg(c.accent));
        }
    }
    right.push(
        if state.muted {
            "Muted".to_owned()
        } else {
            format!("Vol {:.0}%", 100. * state.volume)
        }
        .fg(c.dim),
    );
    let info = Line::from(right);
    let width = area.width.saturating_sub(info.width() as u16 + 1);
    let mut current = vec![format!("{icon}  ").fg(c.accent), title.bold()];
    if state.favorite {
        current.push(" ★".fg(c.accent));
    }
    if !state.artist.is_empty() {
        current.push(format!("  {}", state.artist).fg(c.dim));
    }
    f.render_widget(Line::from(current), Rect::new(area.x, y, width, 1));
    f.render_widget(info.right_aligned(), Rect::new(area.x, y, area.width, 1));
    let now = if state.kind == "Radio" {
        "LIVE".into()
    } else {
        clock(state.elapsed as u64)
    };
    let end = if state.kind == "Radio" {
        "NRJ France".into()
    } else {
        clock(state.duration as u64)
    };
    let length = (area.width as usize)
        .saturating_sub(now.len() + end.len() + 4)
        .max(1);
    let pos = if state.kind == "Radio" || state.duration <= 0. {
        0
    } else {
        ((state.elapsed / state.duration).clamp(0., 1.) * (length - 1) as f64).round() as usize
    };
    f.render_widget(
        Line::from(vec![
            now.fg(c.dim),
            "  ".into(),
            "━".repeat(pos).fg(c.accent),
            "●".fg(c.accent),
            "─".repeat(length - pos - 1).fg(c.soft),
            "  ".into(),
            end.fg(c.dim),
        ]),
        Rect::new(area.x, y + 1, area.width, 1),
    );
    let shortcuts;
    let hint = if let Some((msg, _)) = &app.notice {
        msg.as_str()
    } else if app.search {
        "Enter  Keep filter    Esc  Clear"
    } else if app.tab == Tab::Queue && area.width < 70 {
        "• Manual   J/K Move   d Remove"
    } else if app.tab == Tab::Queue {
        "•  Manual    J/K  Move    P  Play next    d  Remove    u  Resume music"
    } else if app.tab == Tab::Audiobooks && area.width < 66 {
        "[ ] Speed   ← → Seek   u Music"
    } else if app.tab == Tab::Audiobooks {
        "Enter  Resume book    [ ]  Speed    ← →  Seek    u  Resume music"
    } else if area.width >= 73 {
        shortcuts = format!(
            "Tab  Browse    /  Search    ↵  Open    Space  {action:5}   a  Queue    q  Quit"
        );
        &shortcuts
    } else {
        "Tab  Browse   /  Search   q  Quit"
    };
    f.render_widget(
        Line::from(hint.fg(if app.notice.is_some() {
            c.accent
        } else {
            c.dim
        })),
        Rect::new(area.x, area.bottom() - 1, area.width, 1),
    );
}

fn help(f: &mut Frame, area: Rect, c: &Theme) {
    let lines = [
        "1–9   Library sections       Tab / h l   Cycle",
        "↑ ↓   Move      Enter   Open / play     Esc   Back",
        "/     Filter this view       f / F   Star row / current",
        "Space Play / pause           x   Stop      q   Quit",
        "p n   Previous / next        ← →   Seek 10s",
        "+ –   Volume                 m   Mute      e   EQ",
        "s r   Shuffle / repeat       < >   Crossfade ±1s",
        "a A   Add / play next        7   Up Next",
        "J K   Move queued song       P   Promote to first",
        "d C   Remove / clear upcoming songs",
        "[ ]   Book speed             u   Return to music",
        "t     Light / dark palette   ?   Close help",
    ];
    let w = area.width.min(61);
    let h = area.height.min(16);
    let rect = Rect::new((area.width - w) / 2, (area.height - h) / 2, w, h);
    f.render_widget(Clear, rect);
    f.render_widget(
        Paragraph::new(lines.map(Line::from).to_vec()).block(
            Block::bordered()
                .title(" Music   /   Keyboard ")
                .border_style(c.accent)
                .padding(ratatui::widgets::Padding::uniform(1)),
        ),
        rect,
    );
}
