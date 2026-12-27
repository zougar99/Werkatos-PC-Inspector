# Development guide

## Prerequisites

### Running the reference implementation (any Linux, no packages)

* CPython 3.9+ (stdlib only — no `pip install`)
* Nothing else. This is deliberate: the reference must run on a bare Arch ISO
  with no network.

```bash
PYTHONPATH=reference python3 -m werkatos_reference.server --port 8765
```

### Building the shipped system (Arch Linux)

```bash
sudo pacman -Syu
sudo pacman -S --needed base-devel git cmake ninja rustup \
    qt6-base qt6-declarative qt6-tools qt6-svg qt6-websockets \
    qt6-wayland qt6-graphs
rustup default stable
```

Or, once only:

```bash
./scripts/setup-arch.sh
```

Then:

```bash
./scripts/build-rust.sh      # backend  → backend/target/release/werkatos-core
./scripts/build-qt.sh        # frontend → frontend/build/werkatos-frontend
./scripts/run-dev.sh         # reference backend + dashboard on :8765
./scripts/test.sh            # full Python suite
```

## Repository map

```
backend/        Rust workspace: werkatos-core (Axum)
frontend/       Qt 6 / QML application (CMake)
reference/      Python reference backend + web dashboard
contracts/      openapi.yaml — the single source of truth for the API
database/       migrations (0001_init.sql is canonical)
tests/          unit + integration suite
docs/           architecture, security, development, ADRs
packages/       adapter wrappers and licence audit
system/         Arch packaging, systemd units, boot assets (Phase 7)
updates/        update manifests and signing policy (Phase 6)
packaging/      PKGBUILD for Arch
scripts/        developer entry points
```

## Keeping the implementations in sync

`contracts/openapi.yaml` is authoritative. When behaviour changes:

1. Change the contract.
2. Change the Python reference and its tests — this is the executable proof.
3. Mirror the change in `backend/` (Rust) and `frontend/` (QML).
4. Update this document if the workflow changed.

A change that lands in only one implementation is not finished.

## Tests

```bash
PYTHONPATH=reference python3 -m unittest discover -s tests -t .
```

The suite covers:

* `tests/unit/test_parsers.py` — kernel text parsing against realistic fixtures.
* `tests/unit/test_health.py` — the verdict rules, including "detection is never
  health".
* `tests/unit/test_orchestrator.py` — safety policy, lifecycle, evidence shape.
* `tests/integration/test_api.py` — a real HTTP server: status codes, error
  envelope, SSE, PDF output, path traversal, safety rejections.

Hardware-dependent assertions are written to be meaningful on any machine: they
assert the *shape* and the *honesty* of results (`null` vs a real number,
`not_supported` plus a reason) rather than specific values that only exist on one
box.

## Continuous integration

`.github/workflows/ci.yml` runs three jobs:

| Job | What it proves |
|---|---|
| `python-reference` | the contract suite passes; the dashboard is served |
| `rust-backend` | `cargo build` succeeds for `werkatos-core` |
| `qt-frontend` | `cmake` configures and builds the QML application |

The Rust and Qt jobs exist because those sources cannot be compiled in every
development environment. If they fail, that is real information, not noise.

## Conventions

* **No invented data.** In code review, `null` plus a reason beats a placeholder.
* **Provenance everywhere.** Every hardware block carries `source`.
* **Safety lives in the backend.** A UI-only guard is not a guard.
* **Pure functions for decisions.** Parsers and the verdict engine take values and
  return values; they do not read the world.
* **Comments explain why.** The kernel's quirks are not obvious; record them.
