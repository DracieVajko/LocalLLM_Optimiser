#!/usr/bin/env bash
# Build the desktop front-end on Linux or macOS.
#
# The default build is the native pure-Rust window (egui). Pass --features webui
# for the optional embedded Web UI window (Linux needs webkit2gtk).
#
# Linux packages for the native window (Debian/Ubuntu):
#   sudo apt-get install -y libxkbcommon-dev libwayland-dev libx11-dev \
#     libxi-dev libgl1-mesa-dev
# For --features webui additionally: libwebkit2gtk-4.1-dev libgtk-3-dev
set -euo pipefail
cd "$(dirname "$0")"

cargo build --release "$@"

binary="target/release/llm-optimiser-desktop"
echo "built: $(pwd)/$binary"
