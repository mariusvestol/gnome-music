Music is the GNOME music playing application.

## Local queue and audio variant

This local variant is based on GNOME Music 46.0 for Ubuntu 24.04. It keeps
the existing GTK/libadwaita interface and adds:

- Use the **sidebar** for Search, Home, Audiobooks, Radio and the full
  library. Your playlists appear below Favorite Songs. Click the arrow beside
  Library for Favorite Albums and Favorite Genres.
  Hide the sidebar to show Home, Audiobooks, Radio and Search at the top.
  The leftmost button opens the sidebar again. Music remembers your choice for wide
  windows. Narrow windows use a temporary slide-out panel.
- **Home** shows your playlists, recently played albums,
  genre shortcuts and **Less Played** albums. This row favors albums with
  no played tracks and those where you have heard a small share of your
  available tracks. Recently heard tracks add a modest penalty averaged
  across the album, so one recent song does not hide an otherwise unheard
  album. Brief starts count less than registered listens; fewer plays per
  track break ties. Equally ranked albums vary between launches and stay
  in a stable order while browsing; the selection updates as you listen.
  **Recently Played** continues to show your latest starts. It uses local
  metadata, without network requests or extra background timers.
  Listening history stays
  local and survives restarts; existing Tracker play history is included.
- **Library**: separate Favorite Songs, Playlists, Favorite Albums and
  Favorite Genres collections. Star songs as before; star an album or genre
  on its detail page to save it independently. Album favorites use the album
  title and artist rather than temporary index IDs. Choices stay local and
  survive restarts without changing audio files.
  Favorite Songs has its own theme-aware cover and a centered song list,
  with sorting and the usual song actions. Long lists remain virtualized.
  Playlists use an album-style cover grid and detail page. Click the cover or
  choose **… → Change Image** to pick a local JPEG/PNG (up to 8 MiB and
  36 megapixels). Music saves a square thumbnail up to 512 pixels in
  `~/.local/share/gnome-music-mod/playlist-covers`; the original is untouched.
  Automatic playlists have built-in vector covers in matching light/dark
  palettes. They load locally at display size, using the existing artwork
  cache; no downloads or background jobs are needed. A chosen image takes
  priority. **Remove Image** restores the built-in cover (or the placeholder
  for a custom playlist). Covers and genre labels stay
  with a playlist when it is renamed. Use **+** in Library → Playlists to
  create a playlist, and **… → Genres** to choose multiple genre labels.
  Home's **Discover Artists → See All**, **Less Played → See All** and
  **Explore Genres → See All** open the complete collections.
- **Audiobooks**: local MP3 books with per-book resume, 15-second skips and
  optional JSON chapters and synchronized text. The shelf shows album-style
  cover cards with titles and listening progress; click one to open the reader.
  The reader uses your chosen
  light/dark accent color. Available from Audiobooks (Alt+4), including when
  the music library is empty or Tracker is unavailable. See the guide below.
- **Genres**: colorful rounded cards open collections of albums, circular
  artist cards, songs and labeled playlists. Genres also appear in the main
  search alongside albums, artists and songs. Use See All to browse a full
  collection or sort its songs by title, artist or album.
  Collections use the standard Genre metadata in your music files.
  New or changed tags appear after
  Tracker indexes them. Empty tags appear under Uncategorized; multiple
  genre values and semicolon-separated labels are supported. Names such as
  R&B/Soul stay intact. Music does not assign or rewrite genre tags.
  A playlist's **… → Genres** menu lets you choose several genres or add your
  own. Labels are saved locally by playlist ID, survive renaming/restarts,
  and do not change the playlist's songs. **French** is always available;
  Fransk and Français tags are grouped under the same category. Empty
  categories explain how to add content instead of inventing recommendations.
  Double-click a song, use Play, or use the usual song menu. Changing genre,
  sorting or retagging files leaves the playing queue intact. Alt+1 through
  Alt+4 open Home, Library, Radio and Audiobooks respectively.
- **Radio**: listen to NRJ France from Radio (Alt+3), or from
  **Listen to Radio** when the library is empty or Tracker is unavailable.
  Stations appear as album-style cards. Click a cover to start listening
  directly, and stop using the player bar. Clicking an already playing
  station keeps it playing; simply opening Radio never connects.
  Covers have rounded corners. Both the card and player bar prefer the live
  song image, then a saved station cover, then the radio icon. Station covers
  are local files, with no image picker or additional network requests.
  Play connects to the live broadcast; Stop disconnects. Pause on a media
  key also disconnects, and Play rejoins the current broadcast.
  **Resume Music** returns to the previous local song and position, with
  the queue preserved. Choosing a local song also stops the radio.
  The existing equalizer works on radio; seeking, repeat and crossfade
  apply to local songs only. Connection errors require a manual retry.
  Radio uses the existing GStreamer audio deck, a network buffer limited
  to 256 KiB / four seconds, and no disk cache, external player, server,
  background service, metadata polling or automatic reconnect loop.
  There is no radio connection before Play, after Stop, or after quitting.
  Song information appears in the radio view, player bar and desktop media
  controls. NRJ's technical stream IDs trigger a small asynchronous lookup
  from NRJ's own metadata service, at most once every 15 seconds; repeated
  IDs do not poll. Titles are shown only when they match the broadcast ID.
  NRJ may provide a programme name instead of a song, or no information.
  Missing information falls back to the station name. A failed, malformed
  or timed-out lookup disables further lookups until radio playback is
  restarted, without stopping or reconnecting the audio stream. Requests
  have a five-second deadline and a 16 KiB response limit. An optional small
  cover from NRJ appears in the radio view and player bar. Both views share
  the same texture; only the current cover is retained, with no image history
  or disk cache. Image downloads reuse the info session, have a five-second
  deadline and 64 KiB limit, and decode asynchronously to at most 105 × 105
  pixels. Large originals are rejected before decoding. Image failures keep
  the saved station cover (or radio icon) without affecting text or audio.
  There are no API keys,
  third-party metadata services or new dependencies.
  Network errors stop the radio without changing the local queue; local
  playback works offline and Resume Music remains available.
  Decoding, TLS and audio output still need some CPU and memory while live;
  the buffer limit is not a cap on the application's total memory.
- **MiniPlayer**: choose the small window icon next to the star, the main menu
  item or Ctrl+M during playback. Drag the artwork or title to move the window.
  Right-click there for the desktop window menu (Alt+Space on GNOME), including
  Always on Top where available. Hover over or focus the speaker to adjust
  volume, or click it to mute. The arrow, Escape and Ctrl+M return to Music.
  Closing the MiniPlayer quits Music. Both windows share one playback engine,
  queue, volume and seek bar. Radio uses live artwork and the station fallback.
  Audiobooks offer chapter names, speed, 15-second skips and an optional
  current passage when a timed transcript is available.
- **Up Next** opens with the list button or Ctrl+J. Drag songs from search
  or your library onto the insertion line, or drop in empty space to append
  to the manual queue. Drag a queued row to reorder it or press Escape to
  cancel the drag. The row menu also lets you move or remove a song.
  A small gap separates your choices from the album
  or playlist's remaining tracks. **Add to Queue** appends to the manual part;
  **Play Next** inserts at its front. Drag a track onto the gap or a manual
  row to move it into that part, or back below the gap to make it automatic.
  Starting another album or playlist plays the selected track immediately,
  keeps pending manual choices next, and replaces the automatic remainder.
  Played, skipped, removed and cleared manual entries are not carried over.
  Double-click a queued song to play it. Queue edits do not modify saved
  playlists or turn shuffle off.
- **Shuffle**: starting an album or playlist makes a new shuffle of the
  whole collection. If you choose a song, it plays first and every other
  track remains upcoming. Pending manual choices stay ahead of the automatic
  remainder in your chosen order. Pause/resume, Next, queue edits and jumping
  to a song in Up Next keep the existing order. Turning shuffle on during
  playback mixes the automatic remainder; turning it off restores that
  remainder's source order, preserving the current song and manual choices.
  The two buttons around playback control shuffle (Ctrl+S) and repeat
  (Ctrl+R) independently. Repeat cycles through off, all, one and back to
  off. Changing repeat preserves the order of the current mix. With repeat
  off a shuffled pass stops at its end. Both settings survive restarts.
  The mix gently favors songs you have not heard recently by choosing among
  up to eight random orders, without removing songs or ranking them
  deterministically.
  History is shared across albums and playlists. Registered listens have a
  three-day half-life; brief starts have a smaller, six-hour effect. Without
  differing or recent history scores, one ordinary shuffle is enough.
  Less Played uses the same recency scores alongside listening coverage.
  This is a small local implementation inspired by
  [Spotify's freshness approach](https://engineering.atspotify.com/2025/11/shuffle-making-random-feel-more-human),
  using existing metadata and bounded recent-start history. It runs when
  needed, with no network requests, new services or background timers.
- **Song menus**: right-click a song for Play Next, Add to Queue, Go to Album,
  Add to Playlist, or Star. The menu opens at the pointer. The three-dot
  button opens it next to the button. **Add to Playlist** starts with no
  selections. Click any row to check or uncheck it, then click **Add** to
  send the songs to every checked playlist. **Create** checks a new list
  alongside your other choices.
  The currently playing song has a star and a three-dot menu in both the
  player bar and the queue's Now Playing section. Click the cover in the
  player bar to open the current album. Right-click the cover or title for
  the song menu. Star changes stay in sync with the library.
- **Sound**: a ten-band equalizer with presets, automatic headroom and a
  limiter, plus optional equal-power crossfade from 1–12 seconds. Zero
  disables overlap. The two tracks each reach about 71% gain at the
  midpoint to keep the combined level steady for unrelated songs of similar
  loudness. If the first song ends early, the next one fades up to your
  chosen volume over at most 200 ms. Short songs use at most half their
  duration for the transition. Pause controls both tracks. Seeking or
  skipping ends the active transition.
- **Volume**: click the speaker on the right to open the vertical slider.
  Drag up to raise the volume. The button below mutes Music. Volume and mute are
  saved between launches, work on both local songs and radio, and stay in
  effect through crossfades. Unmuting restores the previous level. Other
  apps and system volume are unaffected; MPRIS clients can also adjust it.
  Volume uses the existing audio pipeline, with no added service or timer.
- **Window buttons**: use the installed WhiteSur artwork when available,
  including inactive, hover and maximized states, in light and dark mode.
  Standard GTK window actions and the system button layout are retained.

Install on Ubuntu 24.04 as your regular user:

```sh
git clone --branch main https://github.com/mariusvestol/gnome-music.git
cd gnome-music
./install.sh
```

`install.sh` installs missing Ubuntu runtime packages with sudo, builds local
resources and adds **Music** to the application menu. Existing dependencies
are left installed; no Meson or system-wide Music build is required. Run
`./run-local` to launch directly, or `./run-local --install` when the runtime
is already available. Keep this checkout, as the menu launcher points to it.
The installer also installs app icons and retains available translations and
help. The Ubuntu GNOME Music app itself is not required.

The published custom version lives on **main**. To update this checkout:

```sh
git pull --ff-only
./install.sh
```

[Dotfiles](https://github.com/mariusvestol/dotfiles) runs `./install.sh --with-terminal`
from a separate managed checkout during setup and updates.
Keep runtime dependencies and install logic in this repo so Music updates do
not require matching dotfiles edits. Reopen Music after an update to load it.
Repeated installs repair missing resources or launchers. A changed existing
launcher is backed up under `$XDG_STATE_HOME/gnome-music-mod/backups/`
(normally `~/.local/state/gnome-music-mod/backups/`).

The application uses its own ID and settings path, `/org/gnome/Music/Mod/`.
It shares the music library and saved playlists with GNOME Music. The queue
is temporary and lasts for the current app session; sound settings persist.

## Native playback, queue, shuffle and listening history

The desktop and terminal share a small C library for queue edits, navigation,
freshness scoring and shuffle. The library calculates which rows to change
and where the manual queue ends. The player and queue panel update just the
affected rows. Python keeps track of individual copies of each song, so
adding a song twice still gives you two independent entries. The library
keeps no queue of its own and runs inside the player process.

Less Played uses the same time decay as shuffle. Only the random order varies
between the C and Python implementations.

With a C11 compiler (`cc`) and standard C headers available, `./install.sh`,
`./install-terminal.sh` and `./run-local --build-only` build
`.local-build/music-core.so`. With `pkg-config`, `libgstreamer1.0-dev` and
`libglib2.0-dev` installed on Ubuntu, the same commands also build
`.local-build/music-audio.so`. Regular launches never compile C.

The audio module controls seeking, playback rate, EQ, volume and crossfade
on the existing GStreamer players. Python still manages the session, chooses
tracks and handles playback events. A GLib timer sleeps between position
checks and adjusts gain every 8–40 ms only during fades. Pausing,
stopping, playing radio or listening to a book removes the transition timer.
Neither library starts a background service.

Each library loads independently. If one is missing, incompatible or older
than its source, Music uses Python for those operations. After updating,
rebuild and close all Music windows and terminal clients once to load the
new code. This ends the current session and discards its temporary queue.

Set `MUSIC_DISABLE_NATIVE=1` when launching the first client to force Python
for that session. Compare the two paths locally with synthetic song metadata.
The benchmarks report median CPU time and process RSS in KiB without playing
audio. The queue benchmark times two additions, one move and two removals
as a group. It also counts the rows removed and added in the player model.

```sh
./run-local --build-only
/usr/bin/python3 tests/profile_shuffle.py 1434
MUSIC_DISABLE_NATIVE=1 /usr/bin/python3 tests/profile_shuffle.py 1434
/usr/bin/python3 tests/profile_queue.py 1434
MUSIC_DISABLE_NATIVE=1 /usr/bin/python3 tests/profile_queue.py 1434
```

## Music in a terminal

On Ubuntu 24.04, run `./install.sh --with-terminal` to install both interfaces,
the C compiler and the development headers for GStreamer and GLib.
The installer uses an existing Rust and Cargo 1.88 or newer, or installs
Ubuntu's versioned `cargo-1.91` package without changing your default Rust.
If the desktop app and build tools are already installed, you can also run

```sh
./install-terminal.sh
music
```

The installer links `~/.local/bin/music` to this checkout's release binary.
Keep the checkout in place and include `~/.local/bin` in your PATH. Run the
installer again after pulling terminal changes. The build uses Cargo.lock.
No Rust tools or network connection are needed to play local music afterwards.

Start either interface first. Opening the other joins the same session, including
the current position, manual queue, shuffle, repeat, favorites and sound settings.
Closing one interface leaves playback running for the others. Closing the last
one stops playback and discards the temporary queue. The player also notices
when a terminal disconnects unexpectedly. There is no login service or autostart.

| Keys | Action |
| --- | --- |
| `1`–`9` | Songs, albums, artists, genres, playlists, favorites, queue, radio, audiobooks |
| `Tab` / `Shift+Tab`, `h` / `l` | Switch sections |
| `↑` / `↓`, `j` / `k`, `PgUp` / `PgDn`, `g` / `G` | Move through a list |
| `/`, `Enter`, `Esc` | Filter the current list, keep the filter, clear it or go back |
| `Enter` | Open a collection or play from the selected row in the visible list |
| `Space`, `x`, `p` / `n` | Play or pause, stop, previous or next |
| `←` / `→`, `+` / `-`, `m` | Seek ten seconds, change Music volume, mute |
| `a` / `A` | Append to the manual queue or play next |
| `7`, then `J` / `K`, `P`, `d`, `C` | Move down or up, promote to first, remove, clear upcoming songs |
| `f` / `F` | Star the highlighted song or the song playing now |
| `s`, `r`, `e`, `<` / `>` | Shuffle, cycle repeat, toggle the saved EQ, adjust crossfade by one second |
| `[` / `]`, `u` | Change audiobook speed, return from radio or a book to the local queue |
| `t`, `?`, `q` | Switch between light and dark accent palettes, show help, close this terminal client |

A dot marks manual entries in **Up Next**. Clear the filter with Esc before
reordering or removing entries. Starting another collection preserves those
manual entries. To play a full album, clear any active search inside it first.
For synchronized book text, chapter navigation, playlist editing and detailed
EQ settings, open the desktop window.

### How the two interfaces share playback

The Rust front end uses Ratatui and the user's D-Bus session. The first launcher
claims `org.gnome.Music.Mod.Engine1`. The owner runs one Python/GStreamer player,
the existing Grilo/Tracker library and the MPRIS media controls. A terminal-only
start does not load GTK or need a graphical display. Opening Music later loads
GTK in that process and wraps the existing stores in desktop views. Closing the
window while a terminal remains hides it, so GTK stays in memory until the last
client exits. The desktop and engine share a process and a crash can affect both.

If the Music window stops responding or loses its Wayland connection, you can
try Xwayland for Music alone. Run `./run-local --build-only` from this checkout,
then `gsettings --schemadir .local-build set org.gnome.Music prefer-xwayland true`.
Restart Music after closing both interfaces. With both displays available,
Music tries X11 first and falls back to Wayland. An explicit `GDK_BACKEND`
still takes precedence. To restore the desktop default, run
`gsettings --schemadir .local-build reset org.gnome.Music prefer-xwayland`
and restart Music.

Music notifies attached terminals over D-Bus when something changes. While a
song or book plays, the terminal advances the clock locally and resynchronizes
on changes, seeks and every 30 playback ticks. Paused sessions need no polling.
An older engine already running when you update retains its 750 ms polling
interval until the next session.

After the first catalog snapshot, starring a song sends its ID and favorite
status. The terminal updates every copy in Up Next. Small song insertions,
removals and metadata changes travel as individual edits. Playlist changes
can refresh playlist data independently of the song catalog. Up Next sends
only changed rows or move indices for ordinary edits. The engine retains up
to 32 recent changes per model while a terminal is attached. A large import,
model replacement or missed history can trigger a fresh snapshot.
Stale commands cannot modify the new queue. The terminal only requests
audiobooks when you open their section. Local library browsing requires your
normal Tracker index and session bus. Radio needs internet and starts on demand.
For startup errors after a terminal launch see
`$XDG_STATE_HOME/gnome-music-mod/terminal.log`, normally
`~/.local/state/gnome-music-mod/terminal.log`.

## Audiobooks: adding books and synchronized text

An **MP3 is sufficient**. JSON is optional and can be added later; no PDF,
cover image, transcription service, server or internet connection is required.
This version treats one MP3 as one book. Chapters are positions within that
recording, so playback naturally continues from one chapter to the next.

Manage books through **`~/Audiobooks`**, separately from `~/Music`.
There are no import, attach or remove buttons in Music:

1. Create a folder for a book and place its MP3 there. An MP3 alone works.
2. Add an optional JSON beside it. Matching names (`book.mp3` / `book.json`)
   work, or JSON can name the MP3 using `audioFile` (for example,
   `sync-full.json` pointing to `lever-cbr.mp3`). A folder containing exactly
   one MP3 and one JSON also forms a pair; an explicit `audioFile` must still
   refer to that MP3.
3. Open **Audiobooks**. Music discovers files and follows additions, changes,
   renames and removals while this section is open. Changes made while it is
   closed are picked up next time you open it.
4. Select a book to prepare it in the bottom player, then press **Play**.
   Playback controls and the timer live in that shared player. The reader
   shows synchronized text; the queue button opens **Chapters** in this section.

Subfolders are supported. Hidden folders and directory symlinks are skipped;
individual MP3/JSON symlinks work without copying or changing the originals.
To remove a book, move its MP3 or book folder outside `~/Audiobooks`, or delete
it in the file manager. Renames/moves within the library retain listening
progress when the file keeps its filesystem identity. Removing a book from
this folder also removes its saved catalog entry.

```text
~/Audiobooks/
  My Book/
    book.mp3
    book.json      (optional)
    cover.jpg      (optional; cover.png also works)
```

Place **`cover.jpg` or `cover.png` beside the MP3** to show a cover in the
audiobook shelf and bottom player, with or without JSON. `cover.jpeg` also works;
names are case-insensitive, with JPG preferred if several are present. A cover
applies to the books directly in that folder, including linked MP3 files.
Adding, replacing or removing it updates the artwork while Audiobooks is open;
otherwise changes appear next time you open that section.

Covers stay local. Music decodes small thumbnails off the UI thread, with at
most two loads at once, and releases them when their widgets are hidden.
Missing, unreadable or invalid images use the standard icon and never prevent
audio playback. Images are limited to 8 MiB, 36 megapixels and 12,000 pixels per
side. No image downloads, disk thumbnail cache or background service is added.

Example `book.json` (UTF-8):

```json
{
  "title": "My Book",
  "language": "en",
  "audioFile": "book.mp3",
  "chapters": [
    {"title": "Part One", "level": "part", "start": 0.0},
    {"title": "Chapter 1", "level": "chapter", "start": 0.0},
    {"title": "Chapter 2", "level": "chapter", "start": 315.5}
  ],
  "segments": [
    {"id": "seg-000001", "start": 1.2, "text": "The first sentence."},
    {"id": "seg-000002", "start": 4.8, "text": "The next sentence."}
  ]
}
```

- `start` is a finite, nonnegative number of **seconds from the beginning
  of this MP3**, not a chapter-relative offset. Entries must be in time order.
  Timings must match the exact recording, including introductions or silence.
- Each segment has `start` and plain `text`. Music highlights the segment
  from its start until the next segment begins; this is sentence/passage
  synchronization, not generated word-by-word timing. Click a passage to
  jump to it. Before the first timestamp, no passage is highlighted.
- `chapters` and `segments` may each be omitted or empty. Chapters have
  `title` and `start`, with optional `level` (`chapter` or `part`). Existing
  `segmentIndex`, segment `id` and `language` fields are accepted but are
  not needed for playback. `audioFile` is optional for matching filenames
  or a folder with one MP3/JSON pair. If supplied, it must refer to that MP3.
- JSON is validated before use (16 MiB, 100,000 passages and 2,000 chapter
  markers maximum). Missing or invalid text displays a message and leaves
  audio available. Music does not generate timestamps or run speech models.

The **Chapters** sidebar groups chapters under part headings and highlights
the current chapter using your accent color. Opening it brings the current
chapter into view. Click a chapter to jump to it; in a narrow window the panel
closes after choosing. This uses the already loaded JSON, with no extra polling.
Outside Audiobooks, the same button opens the music queue again.

Use the chapter sidebar to jump between chapters, the player bar to seek,
and the skip buttons to move 15 seconds. Scrolling through the text manually
pauses automatic scrolling; **Follow Playback**, beside the book title,
brings you back. Text uses Music's current accent, adjusted for readability,
with separate light/dark settings. Larger text fades between nearby passages,
with smooth following for short advances and direct jumps to distant passages.
Hover emphasizes
the words without a background block. System animation preferences are
respected; scrolling manually cancels the current movement.

The small **1×** menu beside the player controls sets audiobook speed from
**0.5× to 2×**. The choice is saved between books and app launches. Speech
keeps its pitch, and text, chapters and saved positions continue to use the
original MP3 timeline. Changing speed while paused keeps playback paused.
Music and radio return to normal speed. The native GStreamer tempo filter
is created only for the audiobook deck and removed when leaving audiobook
playback; there are no additional timers, services or runtime packages.

Books use GStreamer's accurate seeking for resume, chapters and the seek bar.
Approximate MP3 seeking can play the wrong audio while reporting the requested
time, even in a constant-bitrate file with a coarse Xing/Info table. The first
long jump may briefly build a native frame index; subsequent jumps reuse it.
No MP3 conversion, timestamp changes or additional background process is needed.

Position is saved locally on pause, seek, switching sources and normal exit,
and at most every 15 seconds during continuous playback. A crash may lose
those last few seconds. Finished books start from the beginning on Play.
The catalog is `$XDG_DATA_HOME/gnome-music-mod/audiobooks.json` (normally
`~/.local/share/gnome-music-mod/audiobooks.json`). It contains paths and
progress, not copies of audio or text. Adding or replacing JSON updates the
text association without duplicating the book or resetting progress.

Audiobooks share Music's GStreamer deck, equalizer, volume and media controls.
The music queue is preserved; **Resume Music** returns to it. Crossfade,
shuffle and music play counts do not apply to books. Transcript JSON is read
on demand off the UI thread. GTK creates only the text rows it needs. Text
and reader update timers are released when leaving the reader. Folder discovery
runs off the UI thread and inspects filenames/stat data, without decoding MP3s.
Only new or changed JSON metadata is read. Native filesystem notifications
trigger debounced updates; there is no periodic folder polling. Folder watches
and pending work are cancelled when leaving Audiobooks. There is no network
request, separate player, background service or new runtime dependency.
Closing Music stops playback and all updates.

Implementation is separated into `audiobooks.py` (format/catalog),
`audiobookfiles.py` (folder discovery/monitoring),
`audiobookplayer.py` (resume and transport integration) and
`views/audiobooksview.py` (shelf/import/reader).

## Local radio station covers

An agent can add a cover without changing code or using the app. Place a
JPEG or PNG in the station's folder under
`~/.local/share/gnome-music-mod/radio-covers/<station-id>/` (or the equivalent
`$XDG_DATA_HOME` location). For NRJ France:

```text
~/.local/share/gnome-music-mod/radio-covers/nrj_france/cover.jpg
```

The station ID is defined in `gnomemusic/radio.py`. Supported filenames, in
priority order, are `cover.jpg`, `cover.jpeg`, and `cover.png`. Use one of
these files, ideally a square image. Restart Music after adding or replacing
it, or leave and reopen Radio while no live song image is displayed. When
the card discovers a new or changed station cover, the player bar updates too.
The app does not watch the folder or poll for changes.

Live song artwork always takes priority. When it is missing or a download
fails, the saved station cover appears; an absent or unreadable local file
falls back to the radio icon. Stop also restores the station cover. There
are no changes to the source image, and no cover editor in Music.

Local images use the same bounded decoder as audiobook covers (up to 8 MiB,
36 megapixels, and 12,000 pixels on either edge). Decoding runs off the UI
thread, only for visible covers that need a fallback, with thumbnails up to
384 pixels. Hidden widgets cancel pending work and release their images.
No extra API calls, permanent file monitors, or background services are used.

## Verification

Verification (uses synthesized WAV/MP3 files and silent GStreamer sinks;
the radio tests use ffmpeg and a local HTTP fixture, not public stations):

```sh
./run-local --build-only
/usr/bin/python3 -m unittest discover -s tests -v
```

The GTK tests need a display; an Xvfb display can be used in headless setups.
No music files or saved playlists are changed by the tests.

To test the terminal, build the release binary and run the tests in a graphical
session or under Xvfb. The integration tests use a private D-Bus session,
temporary Tracker data and silent audio sinks. Both startup orders and an
abrupt terminal disconnect are exercised when the binary and display are present.

```sh
cargo test --manifest-path terminal/Cargo.toml --locked --release
cargo build --manifest-path terminal/Cargo.toml --locked --release
/usr/bin/python3 -m unittest discover -s tests -p 'test_terminal.py' -v
```

Radio song information is an optional module: `gnomemusic/radiometadata.py`.
Set its `ENABLED` constant to `False` and reopen Music to disable it, including
the ICY request header, event listener and separate NRJ info requests. Its
lazy `gnomemusic/nrjmetadata.py` provider uses the existing libsoup library;
only the metadata reader owns it. Neither module controls audio playback.
The reader is created only when radio playback starts and detached on Stop,
switching to local music or quitting. Pending requests and timers are cancelled
and the HTTP session released. The views fall back to the station name when
`Player.radio_metadata` is empty. Radio audio, volume and local music work with
the feature disabled or its endpoint unreachable. There is no metadata polling
or background service. The first-party endpoint is
`https://players.nrjaudio.fm/wr_api/live/fr?ver=2&fmt=json&act=get_cur&id_wr=158&cp=utf8`.

Radio covers are separately optional in `gnomemusic/radioart.py`: set its
`ENABLED` to `False` and reopen Music to keep text without image requests.
The provider accepts only image filenames from NRJ and builds a URL under
`https://players.nrjaudio.fm/live-metadata/player/img/105x/`; it follows no
redirects. Only JPEG/PNG thumbnails with dimensions up to 256 × 256 are
accepted. Track changes, Stop and shutdown cancel pending requests/decoding
and release the current texture. The metadata provider owns the image loader;
neither can change playback. `radiohttp.py` supplies the shared bounded GET
implementation, using the existing libsoup session and no extra process.

Local library artwork is decoded at the size used by the view, including the display's
HiDPI scale, and the shared texture cache is limited to 64 MiB. At most four
images decode simultaneously. Removed covers, song rows and album views
release their subscriptions and image data; queue edits retain unchanged
rows. These limits apply to artwork, not to the app's total memory usage.

For a memory benchmark with your library, run
`/usr/bin/python3 tests/profile_memory.py` on an isolated display. It reports
RSS, live covers and cached texture bytes before and after 80 queue edits,
then waits for image loading to finish. It uses temporary settings and does
not play audio or change music files or playlists.

To measure updates with an isolated, synthetic library, build with
`./run-local --build-only`, then run each command in a fresh process.

```sh
/usr/bin/python3 tests/profile_library.py desktop 1500
/usr/bin/python3 tests/profile_library.py terminal 1500
```

The desktop case builds the GTK library models and Home view on a display.
Starring a song edits the Favorites list in place. Starting a song refreshes
Recently Played and Less Played, reusing existing cards. The terminal case
measures the Python engine and the encoded catalog reply, excluding the Rust
client and D-Bus overhead. Both report library setup time, process RSS after
setup and median CPU time per edit. Setup includes synthetic data generation.
These figures exclude real Tracker indexing, window presentation and playback.

# Where can I find more?

Music has a wiki page at https://wiki.gnome.org/Apps/Music.

You can join the developers on IRC: [#gnome-music](irc://irc.libera.chat/gnome-music) on [Libera Chat](https://wiki.gnome.org/GettingInTouch/IRC).

# Join the development

Follow the [GNOME Newcomers guide](https://wiki.gnome.org/Newcomers/) and choose Music as your project. There are bugs labeled for newcomers, which should provide an easy entry point. Of course, feel free to pick something more challenging. Pick bugs if you can, not feature requests. The goal is to make the current Music experience sound & stable and only then extend it's functionality.

## Build Music

Music uses the [meson](http://mesonbuild.com/) build system. Use the following commands to build Music from the source directory:

```sh
$ meson _build
$ cd _build
$ ninja
```

Then you can either run in the build dir by running:

```sh
$ ./local-music
```

You can also install Music system-wide by running:

```sh
$ ninja install
```

## Debugging

GNOME Music uses [GLib logging facilities](https://developer.gnome.org/glib/stable/glib-running.html) to print debug messages. It can be activated by setting the `G_MESSAGES_DEBUG` environment variable:

```sh
G_MESSAGES_DEBUG=org.gnome.Music gnome-music
```

## Coding style

GNOME Music is written in Python and adheres to the coding style described in the python style guide [PEP-8](https://www.python.org/dev/peps/pep-0008/).

Docstrings adhere to [PEP-257](https://www.python.org/dev/peps/pep-0257/). The content of docstrings uses the [Sphinx markup style](http://www.sphinx-doc.org/). Docstrings should be added to all (new) public functions.

Take note of the following rules as a basic style guide, but when in doubt consult PEP-8.

### Line length

>>>
Limit all lines to a maximum of 79 characters.

For flowing long blocks of text with fewer structural restrictions (docstrings or comments), the line length should be limited to 72 characters.
>>>

### Indentation

Music uses hanging indents when the lines get too long.

>>>
When using a hanging indent the following should be considered; there should be no arguments on the first line and further indentation should be used to clearly distinguish itself as a continuation line.
>>>

```python
# More indentation included to distinguish this from the rest.
def long_function_name(
        var_one, var_two, var_three,
        var_four):
    print(var_one)

# Hanging indents should add a level.
foo = long_function_name(
    var_one, var_two,
    var_three, var_four)
```

### Line break before a binary operator

```python
# Yes: easy to match operators with operands
income = (gross_wages
          + taxable_interest
          + (dividends - qualified_dividends)
          - ira_deduction
          - student_loan_interest)

# Add some extra indentation on the conditional continuation line.
if (this_is_one_thing
        and that_is_another_thing):
    do_something()
```

### Class internals

All non-public classwide variables or methods should be prepended with an underscore.
>>>
_single_leading_underscore: weak "internal use" indicator. E.g. from M import * does not import objects whose name starts with an underscore.
>>>

### Type checking

Post 3.38 Music is starting to use type checking for all new code. This means that all arguments, returns values and variables have defined types and these types are checked for errors during the CI phase. Music uses [mypy](http://www.mypy-lang.org/) for the type checking pass.

The specific syntax is best learned from the code already adapted ([coresong.py](gnomemusic/coresong.py), [grltrackerwrapper.py](gnomemusic/grilowrappers/grltrackerwrapper.py)) or online sources, note that Music uses the annotation style. A simple example follows.

###### Old
```python
x = []

x.append(1)
```

###### New
```python
from typing import List

x: List[int] = []

x.append(1)
```

#### Properties

Mypy does not currently support PyGObject properties. This means property setters need to be forceibly ignored.

```python
@GObject.Property(type=bool, default=False)
def selected(self) -> bool:
    return self._selected

@selected.setter  # type: ignore
def selected(self, value: bool) -> None:
    self._selected = value
```

### PyGObject specifics

#### Properties

Most objects in Music are derived from GObject and have properties. Use [PyGObject properties](https://pygobject.readthedocs.io/en/latest/guide/api/properties.html) through decorator usage if you add properties to your code.

Short form for simple properties:

```python
selected = GObject.Property(type=bool, default=False)
```

With method definition if more control is needed:

```python
@GObject.Property(type=bool, default=False)
def selection_mode(self):
    return self._selection_mode

@selection_mode.setter
def selection_mode(self, value):
    self._selection_mode = value
```

Manipulate and refer to GObject properties with the *props* attribute to set them apart from regular python attributes:

```python
is_selected = object.props.selected

object.props.selection_mode = True
```

##### Multi-word properties

Note that GObject multi-word properties are separated by `-` as in `'selection-mode'`, however Python does not allow `-` in variable or method names. So these are translated to `_` instead. You might find both `'selection-mode'` and `selection_mode` in the code (depending on how they are used), but they refer to the same property.

#### Templates

Music uses ui templates extensively for building the user interface. The basic usage in Python is as follows, with the `widget.ui` file being a regular GTK template:

```python
@Gtk.Template(resource_path="/org/gnome/Music/widget.ui")
class Widget(Gtk.Widget):

    __gtype_name__ = "Widget"

    _button = Gtk.Template.Child()

    @Gtk.Template.Callback()
    def _on_button_clicked(self, klass):
        pass
```

## Commit messages

Music is fairly strict on the format and contents of commit messages. New contributors often struggle with this.

The GNOME wiki has a good [intro](https://wiki.gnome.org/Git/CommitMessages) on what a proper commit message is and this is a **must read** for first-time contributors.

It is always recommended to look at other Music commit messages as well to get an idea of what a good commit message is specific to Music.

It should look somewhat like:

>>>
tag: Short explanation

Problem in some detail.
Implemented fix.

Closes: #issuenr
>>>

## Merge requests

When opening a Merge Request, please enable the [_'Allow commits from members who can merge to the target branch'_](https://docs.gitlab.com/ee/user/project/merge_requests/allow_collaboration.html) checkbox. This allows the Music maintainers to help out on the Merge Request as needed.
