#!/usr/bin/env bash
# Build the Qt 6 / QML frontend.
set -euo pipefail
cd "$(dirname "$0")/.."

if ! command -v cmake >/dev/null 2>&1; then
  echo "cmake not found. Run ./scripts/setup-arch.sh first." >&2
  exit 1
fi

cmake -S frontend -B frontend/build -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake --build frontend/build
echo
echo "Binary: frontend/build/werkatos-frontend"
echo "Start the backend first: ./scripts/build-rust.sh && backend/target/release/werkatos-core"
