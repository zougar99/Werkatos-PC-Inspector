#!/usr/bin/env bash
# Run the reference backend plus its dashboard on http://127.0.0.1:8765
set -euo pipefail
cd "$(dirname "$0")/.."

PORT="${PORT:-8765}"
HOST="${HOST:-127.0.0.1}"

if ! python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)'; then
  echo "Python 3.9+ is required." >&2
  exit 1
fi

echo "Werkatos PC Inspector — reference backend"
echo "  dashboard: http://${HOST}:${PORT}/"
echo "  database : data/werkatos.db"
echo

PYTHONPATH=reference exec python3 -m werkatos_reference.server --host "$HOST" --port "$PORT"
