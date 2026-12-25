#!/usr/bin/env bash
# Build the native desktop front-end (pure Rust / egui; no WebView).
#
# Linux packages (Debian/Ubuntu):
#   sudo apt-get install -y libxkbcommon-dev libwayland-dev libx11-dev \
#     libxi-dev libgl1-mesa-dev
set -euo pipefail
cd "$(dirname "$0")"

# Keep the builder's home folder and checkout path out of the binary.
sep=$'\x1f'
export CARGO_ENCODED_RUSTFLAGS="${CARGO_ENCODED_RUSTFLAGS:+$CARGO_ENCODED_RUSTFLAGS$sep}--remap-path-prefix=${CARGO_HOME:-$HOME/.cargo}=cargo$sep--remap-path-prefix=$PWD=desktop"

cargo build --release "$@"

binary="target/release/llm-optimiser-desktop"
echo "built: $(pwd)/$binary"
