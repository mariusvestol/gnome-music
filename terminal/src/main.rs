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
use rustix::event::{poll, PollFd, PollFlags, Timespec};
use serde_json::json;
use signal_hook::{
    consts::{SIGHUP, SIGINT, SIGTERM, SIGWINCH},
    flag,
    low_level::pipe,
};
use std::{
    io::{self, IsTerminal, Read},
    os::unix::net::UnixStream,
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
    let (mut wake, writer) = UnixStream::pair()?;
    writer.set_nonblocking(true)?;
    wake.set_nonblocking(true)?;
    for signal in [SIGHUP, SIGTERM, SIGINT] {
        flag::register(signal, stop.clone())?;
        pipe::register(signal, writer.try_clone()?)?;
    }
    pipe::register(SIGWINCH, writer.try_clone()?)?;
    let engine = Engine::connect(writer)?;
    let mut app = App::new();
    app.sync(&engine, json!({"op":"state"}), true)?;
    terminal::enable_raw_mode()?;
    let _screen = Screen;
    execute!(io::stdout(), EnterAlternateScreen)?;
    let mut terminal = Terminal::new(CrosstermBackend::new(io::stdout()))?;
    let mut dirty = true;
    let mut last = Instant::now();
    let stdin = io::stdin();
    while !stop.load(Ordering::Relaxed) {
        let now = Instant::now();
        dirty |= app.tick(now);
        let version = engine.version.load(Ordering::Acquire);
        if version == u64::MAX {
            return Err("Music session ended.".into());
        }
        // An already-running pre-signal engine can finish the current session.
        let legacy = app.state.version == 0;
        let retry = last + Duration::from_millis(750);
        if version > app.state.version || (legacy && now >= retry) {
            dirty |= app.sync(&engine, json!({"op":"state"}), false)?;
            last = Instant::now();
        }
        if dirty {
            terminal.draw(|f| ui::draw(f, &mut app))?;
            dirty = false;
        }
        if event::poll(Duration::ZERO)? {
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
            continue;
        }
        let deadline = app
            .deadline()
            .into_iter()
            .chain(legacy.then_some(retry))
            .min();
        let timeout = deadline
            .map(|t| Timespec::try_from(t.saturating_duration_since(Instant::now())))
            .transpose()?;
        let mut fds = [
            PollFd::new(&stdin, PollFlags::IN),
            PollFd::new(&wake, PollFlags::IN),
        ];
        match poll(&mut fds, timeout.as_ref()) {
            Err(rustix::io::Errno::INTR) => continue,
            Err(err) => return Err(err.into()),
            Ok(_) => (),
        }
        if fds[0].revents().intersects(PollFlags::HUP | PollFlags::ERR) {
            break;
        }
        if fds[1].revents().contains(PollFlags::IN) {
            let mut bytes = [0u8; 256];
            while let Ok(n) = wake.read(&mut bytes) {
                if n == 0 {
                    break;
                }
                dirty |= bytes[..n].contains(&b'X');
            }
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
