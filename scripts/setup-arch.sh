#!/usr/bin/env bash
# Install everything needed to build Werkatos PC Inspector on Arch Linux.
set -euo pipefail

if ! command -v pacman >/dev/null 2>&1; then
  echo "This script targets Arch Linux (pacman not found)." >&2
  echo "For the reference implementation you only need python3." >&2
  exit 1
fi

sudo pacman -Syu --needed \
  base-devel git cmake ninja rustup \
  qt6-base qt6-declarative qt6-tools qt6-svg qt6-websockets \
  qt6-wayland qt6-graphs \
  python

rustup default stable
rustup component add rustfmt clippy || true

echo
echo "Toolchain ready:"
rustc --version
cargo --version
cmake --version | head -1
echo
echo "Next: ./scripts/build-rust.sh && ./scripts/build-qt.sh"
