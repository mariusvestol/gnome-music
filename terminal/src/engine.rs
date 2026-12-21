// SPDX-License-Identifier: GPL-2.0-or-later
use futures_lite::StreamExt;
use serde::de::DeserializeOwned;
use serde::Deserialize;
use serde_json::Value;
use std::env;
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::os::unix::net::UnixStream;
use std::os::unix::{fs::OpenOptionsExt, process::CommandExt};
use std::process::{Command, Stdio};
use std::sync::{
    atomic::{AtomicU64, Ordering},
    Arc,
};
use std::time::{Duration, Instant};
use zbus::blocking::{fdo::DBusProxy, Connection, MessageIterator};
use zbus::{message::Type, MatchRule, Task};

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

// Decode a snapshot directly into its vectors without buffering every song
// in an intermediate serde representation to distinguish the two replies.
#[derive(Deserialize)]
struct CatalogReply {
    revision: u64,
    base: Option<u64>,
    changes: Option<Vec<LibraryEdit>>,
    tracks: Option<Vec<Track>>,
    playlists: Option<Vec<Track>>,
    station: Option<Track>,
}

#[derive(Deserialize)]
#[serde(untagged)]
enum LibraryEdit {
    Star {
        id: String,
        favorite: bool,
    },
    Replace {
        track: Track,
    },
    Splice {
        start: usize,
        removed: Vec<String>,
        added: Vec<Track>,
    },
    Lists {
        playlists: bool,
    },
}

#[derive(Default)]
pub struct LibraryChanges {
    pub tracks: bool,
    pub favorites: bool,
    pub playlists: bool,
    pub reload_queue: bool,
}

impl Catalog {
    pub fn refresh(&mut self, engine: &Engine, queue: &mut Queue) -> Result<LibraryChanges> {
        let reply = engine.call(serde_json::json!({"op":"catalog","since":self.revision}))?;
        if let Some(changes) = self.apply(reply, queue) {
            return Ok(changes);
        }
        *self = engine.call(serde_json::json!({"op":"catalog"}))?;
        Ok(LibraryChanges::snapshot())
    }

    fn apply(&mut self, reply: CatalogReply, queue: &mut Queue) -> Option<LibraryChanges> {
        let Some(base) = reply.base else {
            *self = Catalog {
                revision: reply.revision,
                tracks: reply.tracks?,
                playlists: reply.playlists?,
                station: reply.station?,
            };
            return Some(LibraryChanges::snapshot());
        };
        let edits = reply.changes?;
        if base != self.revision || reply.revision.checked_sub(base)? != edits.len() as u64 {
            return None;
        }
        // Validate the complete batch before modifying indices in filtered
        // views. Only insertions/removals need a temporary list of IDs.
        let mut ids: Option<Vec<&str>> = None;
        for edit in &edits {
            match edit {
                LibraryEdit::Splice {
                    start,
                    removed,
                    added,
                } => {
                    let keys = ids
                        .get_or_insert_with(|| self.tracks.iter().map(|t| t.id.as_str()).collect());
                    let end = start.checked_add(removed.len())?;
                    if keys.get(*start..end)? != removed.as_slice() {
                        return None;
                    }
                    keys.splice(*start..end, added.iter().map(|t| t.id.as_str()));
                }
                LibraryEdit::Replace { track } => {
                    let found = match &ids {
                        Some(keys) => keys.contains(&track.id.as_str()),
                        None => self.tracks.iter().any(|t| t.id == track.id),
                    };
                    if !found {
                        return None;
                    }
                }
                LibraryEdit::Lists { playlists } if !playlists || reply.playlists.is_none() => {
                    return None
                }
                _ => (),
            }
        }
        let mut changed = LibraryChanges::default();
        for edit in edits {
            match edit {
                LibraryEdit::Star { id, favorite } => {
                    if let Some(song) = self.tracks.iter_mut().find(|song| song.id == id) {
                        song.favorite = favorite;
                    }
                    for song in queue.tracks.iter_mut().filter(|song| song.id == id) {
                        song.favorite = favorite;
                    }
                    changed.favorites = true;
                }
                LibraryEdit::Replace { track } => {
                    let row = self.tracks.iter_mut().find(|song| song.id == track.id)?;
                    *row = track;
                    changed.tracks = true;
                    changed.reload_queue = true;
                }
                LibraryEdit::Splice {
                    start,
                    removed,
                    added,
                } => {
                    self.tracks.splice(start..start + removed.len(), added);
                    changed.tracks = true;
                }
                LibraryEdit::Lists { .. } => changed.playlists = true,
            }
        }
        if let Some(lists) = reply.playlists {
            self.playlists = lists;
        }
        self.revision = reply.revision;
        Some(changed)
    }
}

impl LibraryChanges {
    fn snapshot() -> Self {
        Self {
            tracks: true,
            playlists: true,
            reload_queue: true,
            ..Self::default()
        }
    }
}

#[derive(Deserialize, Default)]
pub struct Queue {
    pub revision: u64,
    pub first: usize,
    pub manual: usize,
    pub tracks: Vec<Track>,
}

#[derive(Deserialize)]
#[serde(untagged)]
enum Edit {
    Move {
        size: usize,
        #[serde(rename = "move")]
        indices: [usize; 2],
    },
    Splice {
        size: usize,
        start: usize,
        removed: usize,
        added: Vec<Track>,
    },
}

#[derive(Deserialize)]
#[serde(untagged)]
enum Update {
    Snapshot(Queue),
    Changes {
        base: u64,
        revision: u64,
        first: usize,
        manual: usize,
        edits: Vec<Edit>,
    },
}

impl Queue {
    fn apply(&mut self, update: Update) -> bool {
        let Update::Changes {
            base,
            revision,
            first,
            manual,
            edits,
        } = update
        else {
            if let Update::Snapshot(queue) = update {
                *self = queue;
            }
            return true;
        };
        if base != self.revision || revision.checked_sub(base) != Some(edits.len() as u64) {
            return false;
        }
        // Check the entire batch before changing any row. An old selection
        // must never turn into an edit of the wrong occurrence.
        let mut len = self.tracks.len();
        for edit in &edits {
            match *edit {
                Edit::Move {
                    size,
                    indices: [from, to],
                } if size == len && from < len && to < len => (),
                Edit::Splice {
                    size,
                    start,
                    removed,
                    ref added,
                } if size == len && start <= len && removed <= len - start => {
                    len = len - removed + added.len();
                }
                _ => return false,
            }
        }
        if manual > len {
            return false;
        }
        for edit in edits {
            match edit {
                Edit::Move {
                    indices: [from, to],
                    ..
                } => {
                    let row = self.tracks.remove(from);
                    self.tracks.insert(to, row);
                }
                Edit::Splice {
                    start,
                    removed,
                    added,
                    ..
                } => {
                    self.tracks.splice(start..start + removed, added);
                }
            }
        }
        self.revision = revision;
        self.first = first;
        self.manual = manual;
        true
    }

    pub fn refresh(&mut self, engine: &Engine) -> Result<()> {
        let update = engine.call(serde_json::json!({"op":"queue", "since":self.revision}))?;
        if !self.apply(update) {
            *self = engine.call(serde_json::json!({"op":"queue"}))?;
        }
        Ok(())
    }
}

#[derive(Deserialize, Default, PartialEq)]
pub struct State {
    #[serde(default)]
    pub version: u64,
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
    _watch: Task<()>,
    pub version: Arc<AtomicU64>,
    bus: Connection,
    // Pin to a single owner. Never apply edits to a restarted session.
    owner: String,
}

impl Engine {
    pub fn connect(mut wake: UnixStream) -> Result<Self> {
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
        // Subscribe before the snapshot. Use zbus's existing executor, so a
        // sleeping terminal needs neither a polling loop nor a reader thread.
        let rule = MatchRule::builder()
            .msg_type(Type::Signal)
            .sender(owner.as_str())?
            .path(PATH)?
            .interface(NAME)?
            .member("Changed")?
            .build();
        let mut changes = MessageIterator::for_match_rule(rule, &bus, Some(16))?.into_inner();
        let rule = MatchRule::builder()
            .msg_type(Type::Signal)
            .sender("org.freedesktop.DBus")?
            .interface("org.freedesktop.DBus")?
            .member("NameOwnerChanged")?
            .add_arg(owner.as_str())?
            .build();
        let mut lost = MessageIterator::for_match_rule(rule, &bus, Some(2))?.into_inner();
        let version = Arc::new(AtomicU64::new(0));
        let latest = version.clone();
        let watch = bus.inner().executor().spawn(
            async move {
                futures_lite::future::or(
                    async {
                        while let Some(Ok(msg)) = changes.next().await {
                            if let Ok(n) = msg.body().deserialize::<u64>() {
                                latest.store(n, Ordering::Release);
                                // A full pipe already guarantees a wakeup.
                                let _ = wake.write(b"c");
                            }
                        }
                    },
                    async {
                        lost.next().await;
                    },
                )
                .await;
                latest.store(u64::MAX, Ordering::Release);
                let _ = wake.write(b"x");
            },
            "Music changes",
        );
        bus.call_method(Some(owner.as_str()), PATH, Some(NAME), "Attach", &())?;
        Ok(Self {
            bus,
            owner,
            version,
            _watch: watch,
        })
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

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn favorite_edits_update_every_queue_copy_without_reloading_tracks() {
        let mut catalog = Catalog::default();
        let mut queue = Queue::default();
        let decode = |v| serde_json::from_value::<CatalogReply>(v).unwrap();
        let full = decode(json!({"revision":1, "tracks":[{"id":"a"},{"id":"b"}],
                                     "station":{}, "playlists":[]}));
        assert!(catalog.apply(full, &mut queue).unwrap().reload_queue);
        queue.tracks = vec![catalog.tracks[0].clone(); 2];
        let star = decode(json!({"base":1, "revision":2,
                                  "changes":[{"id":"a","favorite":true}]}));
        let changed = catalog.apply(star, &mut queue).unwrap();
        assert!(changed.favorites && !changed.tracks && !changed.reload_queue);
        assert!(queue.tracks.iter().all(|t| t.favorite));
        assert!(catalog.tracks[0].favorite && !catalog.tracks[1].favorite);
    }

    #[test]
    fn catalog_edits_validate_all_rows_before_applying_a_batch() {
        let mut catalog = Catalog::default();
        let mut queue = Queue::default();
        let decode = |v| serde_json::from_value::<CatalogReply>(v).unwrap();
        let mut batch = json!({"revision":4, "base":0,
            "changes":[{"start":0,"removed":[],"added":[{"id":"a"},{"id":"b"}]},
                       {"track":{"id":"b","title":"Updated"}},
                       {"start":0,"removed":["wrong"],"added":[]},
                       {"playlists":true}],
            "playlists":[{"id":"list"}]});
        assert!(catalog.apply(decode(batch.clone()), &mut queue).is_none());
        assert!(catalog.tracks.is_empty() && catalog.playlists.is_empty());
        batch["changes"][2]["removed"] = json!(["a"]);
        let changed = catalog.apply(decode(batch.clone()), &mut queue).unwrap();
        assert!(changed.tracks && changed.playlists && changed.reload_queue);
        assert_eq!(catalog.tracks.len(), 1);
        assert_eq!(catalog.tracks[0].title, "Updated");
        assert_eq!(catalog.playlists[0].id, "list");
        assert!(catalog.apply(decode(batch), &mut queue).is_none());
    }

    #[test]
    fn edit_batches_are_atomic_and_keep_occurrences() {
        let mut queue = Queue::default();
        let decode = |v| serde_json::from_value::<Update>(v).unwrap();
        assert!(queue.apply(decode(json!({
            "revision": 8, "first": 1, "manual": 0,
            "tracks": [{"id":"a","title":"one"}, {"id":"a","title":"two"}]
        }))));
        let mut batch = json!({
            "base":8, "revision":10, "first":1, "manual":1, "edits":[
                {"size":2,"move":[1,0]},
                {"size":2,"start":2,"removed":1,"added":[]}
            ]
        });
        assert!(!queue.apply(decode(batch.clone())));
        assert_eq!(queue.tracks[0].title, "one");
        batch["edits"][1]["start"] = json!(1);
        assert!(queue.apply(decode(batch.clone())));
        assert_eq!(queue.tracks.len(), 1);
        assert_eq!(queue.tracks[0].title, "two");
        assert!(!queue.apply(decode(batch)));
        assert_eq!((queue.revision, queue.manual), (10, 1));
    }
}
