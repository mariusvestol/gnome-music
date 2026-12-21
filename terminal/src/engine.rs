// SPDX-License-Identifier: GPL-2.0-or-later
use serde::de::DeserializeOwned;
use serde::Deserialize;
use serde_json::Value;
use std::env;
use std::fs::{self, OpenOptions};
use std::os::unix::{fs::OpenOptionsExt, process::CommandExt};
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};
use zbus::blocking::{fdo::DBusProxy, Connection};

pub type Result<T> = std::result::Result<T, Box<dyn std::error::Error>>;
const NAME: &str = "org.gnome.Music.Mod.Engine1";
const PATH: &str = "/org/gnome/Music/Mod/Engine1";
const APP: &str = "org.gnome.Music.Mod";

#[derive(Deserialize, Default, Clone)]
#[serde(default)]
pub struct Track {
    pub id: String,
    pub title: String,
    pub artist: String,
    pub album: String,
    pub album_artist: String,
    pub genres: Vec<String>,
    pub favorite: bool,
    pub number: i32,
    pub disc: i32,
    pub position: u64,
    pub duration: u64,
}

#[derive(Deserialize, Default)]
pub struct Catalog {
    pub revision: u64,
    pub tracks: Vec<Track>,
    pub playlists: Vec<Track>,
    pub station: Track,
}

#[derive(Deserialize, Default)]
pub struct Queue {
    pub revision: u64,
    pub first: usize,
    pub manual: usize,
    pub tracks: Vec<Track>,
}

#[derive(Deserialize, Default, PartialEq)]
pub struct State {
    pub title: String,
    pub artist: String,
    pub kind: String,
    pub id: String,
    pub favorite: bool,
    pub state: String,
    pub volume: f64,
    pub muted: bool,
    pub pending: bool,
    pub shuffle: bool,
    pub repeat: String,
    pub elapsed: f64,
    pub duration: f64,
    pub rate: f64,
    pub equalizer: bool,
    pub fade: f64,
    pub light: String,
    pub dark: String,
    pub indexed: bool,
    pub library: u64,
    pub queue: u64,
    pub books: u64,
    pub book_error: String,
}

pub struct Engine {
    bus: Connection,
    // Pin to a single owner. Never apply edits to a restarted session.
    owner: String,
}

impl Engine {
    pub fn connect() -> Result<Self> {
        let bus = Connection::session()?;
        let proxy = DBusProxy::new(&bus)?;
        let name = NAME.try_into()?;
        if !proxy.name_has_owner(name)? {
            if proxy.name_has_owner(APP.try_into()?)? {
                return Err("Close the older Music window once, then run music again.".into());
            }
            // Installed via symlink, so moving the repository needs no rebuild.
            let exe = env::current_exe()?;
            let root = exe.ancestors().nth(4).ok_or("Cannot locate Music")?;
            let launcher = root.join("run-local");
            if !launcher.is_file() {
                return Err("Cannot find run-local. Run ./install-terminal.sh again.".into());
            }
            let state = env::var_os("XDG_STATE_HOME")
                .map(std::path::PathBuf::from)
                .unwrap_or(
                    env::home_dir()
                        .ok_or("HOME unavailable")?
                        .join(".local/state"),
                )
                .join("gnome-music-mod");
            fs::create_dir_all(&state)?;
            let log = state.join("terminal.log");
            let file = OpenOptions::new()
                .create(true)
                .truncate(true)
                .write(true)
                .mode(0o600)
                .custom_flags(libc::O_NOFOLLOW)
                .open(&log)?;
            let mut cmd = Command::new("/usr/bin/python3");
            cmd.arg(launcher)
                .arg("--engine")
                .current_dir(root)
                .stdin(Stdio::null())
                .stdout(Stdio::null())
                .stderr(file);
            // Losing this terminal must not signal the engine or a second client.
            unsafe {
                cmd.pre_exec(|| {
                    if libc::setsid() == -1 {
                        return Err(std::io::Error::last_os_error());
                    }
                    Ok(())
                });
            }
            let mut child = cmd.spawn()?;
            let deadline = Instant::now() + Duration::from_secs(12);
            while !proxy.name_has_owner(NAME.try_into()?)? {
                if Instant::now() >= deadline || child.try_wait()?.is_some() {
                    return Err(format!("Music could not start. See {}", log.display()).into());
                }
                std::thread::sleep(Duration::from_millis(50));
            }
        }
        let owner = proxy.get_name_owner(NAME.try_into()?)?.to_string();
        bus.call_method(Some(owner.as_str()), PATH, Some(NAME), "Attach", &())?;
        Ok(Self { bus, owner })
    }

    pub fn call<T: DeserializeOwned>(&self, command: Value) -> Result<T> {
        let message = self.bus.call_method(
            Some(self.owner.as_str()),
            PATH,
            Some(NAME),
            "Call",
            &(command.to_string(),),
        )?;
        let body = message.body();
        let json: &str = body.deserialize()?;
        Ok(serde_json::from_str(json)?)
    }
}
