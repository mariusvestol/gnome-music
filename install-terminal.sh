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
if ! command -v cargo >/dev/null; then
    printf 'Install stable Rust with Cargo, then run ./install-terminal.sh again.\n' >&2
    exit 1
fi
/usr/bin/python3 "$root/run-local" --build-only
cargo build --manifest-path "$root/terminal/Cargo.toml" --target-dir "$target" \
    --release --locked --jobs "${CARGO_BUILD_JOBS:-4}"
mkdir -p "$(dirname "$link")"
if [[ ! -L "$link" ]]; then
    ln -s "$target/release/music" "$link"
fi
printf 'Installed %s. Run music in a terminal.\n' "$link"
