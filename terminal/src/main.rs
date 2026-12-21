// SPDX-License-Identifier: GPL-2.0-or-later
mod app;
mod engine;
mod ui;

use app::{Action, App};
use crossterm::{
    event::{self, Event, KeyEventKind},
    execute,
    terminal::{self, EnterAlternateScreen, LeaveAlternateScreen},
};
use engine::{Engine, Result};
use ratatui::{backend::CrosstermBackend, Terminal};
use serde_json::json;
use signal_hook::{
    consts::{SIGHUP, SIGINT, SIGTERM},
    flag,
};
use std::{
    io::{self, IsTerminal},
    sync::{
        atomic::{AtomicBool, Ordering},
        Arc,
    },
    time::{Duration, Instant},
};

struct Screen;

impl Drop for Screen {
    fn drop(&mut self) {
        let _ = execute!(io::stdout(), LeaveAlternateScreen, crossterm::cursor::Show);
        let _ = terminal::disable_raw_mode();
    }
}

fn run() -> Result<()> {
    if std::env::args_os().len() > 1 {
        println!("music   Interactive Music player\n\nRun music in a terminal. Press ? for shortcuts, q to quit.");
        return Ok(());
    }
    if !io::stdin().is_terminal() || !io::stdout().is_terminal() {
        return Err("Open music in an interactive terminal.".into());
    }
    let stop = Arc::new(AtomicBool::new(false));
    for signal in [SIGHUP, SIGTERM, SIGINT] {
        flag::register(signal, stop.clone())?;
    }
    let engine = Engine::connect()?;
    let mut app = App::new();
    app.sync(&engine, json!({"op":"state"}), true)?;
    terminal::enable_raw_mode()?;
    let _screen = Screen;
    execute!(io::stdout(), EnterAlternateScreen)?;
    let mut terminal = Terminal::new(CrosstermBackend::new(io::stdout()))?;
    let mut dirty = true;
    let mut last = Instant::now();
    while !stop.load(Ordering::Relaxed) {
        if dirty {
            terminal.draw(|f| ui::draw(f, &mut app))?;
            dirty = false;
        }
        let interval = Duration::from_millis(750);
        if event::poll(interval.saturating_sub(last.elapsed()))? {
            let action = match event::read()? {
                Event::Key(key) if key.kind != KeyEventKind::Release => {
                    app.key(key, terminal.size()?.height as usize)
                }
                Event::Resize(..) => Action::Draw,
                _ => continue,
            };
            dirty = true;
            match action {
                Action::Quit => break,
                Action::Draw => (),
                Action::Refresh => {
                    app.sync(&engine, json!({"op":"state"}), true)?;
                }
                Action::Command(cmd) => {
                    let refresh = cmd["op"] == "state";
                    if let Err(error) = app.sync(&engine, cmd, refresh) {
                        app.notify(error.to_string());
                    }
                }
            }
        }
        if last.elapsed() >= interval {
            dirty |= app.sync(&engine, json!({"op":"state"}), false)?;
            last = Instant::now();
        }
    }
    Ok(())
}

fn main() {
    if let Err(error) = run() {
        eprintln!("Music: {error}");
        std::process::exit(1)
    }
}
