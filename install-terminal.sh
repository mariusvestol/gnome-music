#!/usr/bin/env bash
# Optional local Music front end. No root access, shell changes or autostart.
set -Eeuo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
target="$root/terminal/target"
link="$HOME/.local/bin/music"
if [[ -e "$link" || -L "$link" ]]; then
    if [[ ! -L "$link" || "$(readlink "$link")" != "$target/release/music" ]]; then
        printf 'Keeping the existing command at %s\n' "$link" >&2
        exit 1
    fi
fi
if [[ -x "$HOME/.cargo/bin/cargo" ]]; then
    export PATH="$HOME/.cargo/bin:$PATH"
fi
if [[ -z ${MUSIC_CARGO:-} ]] && command -v cargo-1.91 >/dev/null; then
    MUSIC_CARGO=cargo-1.91
fi
cargo_bin="${MUSIC_CARGO:-cargo}"
if ! command -v "$cargo_bin" >/dev/null; then
    printf 'Install stable Rust with Cargo, then run ./install-terminal.sh again.\n' >&2
    exit 1
fi
if [[ ${1:-} != --resources-ready ]]; then
    /usr/bin/python3 "$root/run-local" --build-only
fi
"$cargo_bin" build --manifest-path "$root/terminal/Cargo.toml" --target-dir "$target" \
    --release --locked --jobs "${CARGO_BUILD_JOBS:-4}"
mkdir -p "$(dirname "$link")"
if [[ ! -L "$link" ]]; then
    ln -s "$target/release/music" "$link"
fi
printf 'Installed %s. Run music in a terminal.\n' "$link"
