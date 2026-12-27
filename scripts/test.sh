#!/usr/bin/env bash
# Full Python contract suite (unit + integration).
set -euo pipefail
cd "$(dirname "$0")/.."
PYTHONPATH=reference exec python3 -m unittest discover -s tests -t . "$@"
