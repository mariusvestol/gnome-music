#!/usr/bin/env bash
# Runtime requirements belong to Music so dotfiles can follow main unchanged.
set -Eeuo pipefail
MUSIC_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
if (( $# > 1 )) || [[ $# == 1 && $1 != --with-terminal ]]; then
    printf 'Usage: ./install.sh [--with-terminal]\n' >&2
    exit 2
fi
if ((EUID == 0)); then
    printf 'Run ./install.sh as your regular user, without sudo.\n' >&2
    exit 1
fi
if ! command -v apt-get >/dev/null || ! command -v dpkg-query >/dev/null; then
    printf 'This installer needs Ubuntu 24.04 runtime packages (apt and dpkg).\n' >&2
    exit 1
fi

# GNOME Music 46 runtime, local resource compilers, and the audio plugins used
# by playback, ReplayGain, the equalizer and limiter. No distro Music launcher.
packages=(
    python3 python3-gi python3-gi-cairo python3-requests
    gir1.2-adw-1 gir1.2-gdkpixbuf-2.0 gir1.2-girepository-2.0
    gir1.2-glib-2.0 gir1.2-goa-1.0 gir1.2-grilo-0.3
    gir1.2-gst-plugins-base-1.0 gir1.2-gstreamer-1.0 gir1.2-gtk-4.0
    gir1.2-mediaart-2.0 gir1.2-pango-1.0 gir1.2-soup-3.0
    gir1.2-totemplparser-1.0 gir1.2-tracker-3.0
    gnome-settings-daemon grilo-plugins-0.3 tracker tracker-miner-fs
    dconf-gsettings-backend gstreamer1.0-plugins-base gstreamer1.0-plugins-good
    libglib2.0-bin libgtk-3-bin desktop-file-utils
)
if [[ ${1:-} == --with-terminal ]]; then
    packages+=(build-essential pkg-config libglib2.0-dev libgstreamer1.0-dev)
    # Ubuntu 24.04's unversioned compiler is too old for the locked crates.
    # Prefer a working user toolchain. A versioned apt package coexists with it.
    if [[ -x "$HOME/.cargo/bin/cargo" ]]; then
        export PATH="$HOME/.cargo/bin:$PATH"
    fi
    recent_rust_tool() {
        local version
        version=$("$1" --version 2>/dev/null) &&
            [[ $version =~ ^[^[:space:]]+\ ([0-9]+\.[0-9]+) ]] &&
            dpkg --compare-versions "${BASH_REMATCH[1]}" ge 1.88
    }
    if recent_rust_tool rustc && recent_rust_tool cargo; then
        export MUSIC_CARGO=cargo
    else
        packages+=(cargo-1.91)
        export MUSIC_CARGO=cargo-1.91
    fi
fi
missing=()
for package in "${packages[@]}"; do
    if [[ "$(dpkg-query -W -f='${db:Status-Status}' "$package" 2>/dev/null || true)" != installed ]]; then
        missing+=("$package")
    fi
done
if ((${#missing[@]})); then
    sudo apt-get update
    sudo apt-get install -y "${missing[@]}"
fi

# This quick resource build also repairs deleted resources or menu entries.
# The same app ID preserves the user's settings, library and dock favorite.
/usr/bin/python3 "$MUSIC_DIR/run-local" --install
if [[ ${1:-} == --with-terminal ]]; then
    bash "$MUSIC_DIR/install-terminal.sh" --resources-ready
fi
