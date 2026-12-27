#!/usr/bin/env bash
# Build werkatos-core (the shipped backend).
set -euo pipefail
cd "$(dirname "$0")/../backend"

if ! command -v cargo >/dev/null 2>&1; then
  echo "cargo not found. Run ./scripts/setup-arch.sh first." >&2
  exit 1
fi

cargo build --release
echo
echo "Binary: $(pwd)/target/release/werkatos-core"
echo "Run it with: ./target/release/werkatos-core --port 8765"
