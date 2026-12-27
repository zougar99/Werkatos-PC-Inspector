# Werkatos PC Inspector

**Hardware Intelligence & Diagnostics Platform** — offline-first · private · open source.

A professional hardware inspection and diagnostics system that boots from a USB
stick, reads the machine's real hardware, tests it, and tells the truth about
what it found. No account, no cloud service, no telemetry, no internet required.

---

## What this repository contains

| Path | Purpose | State |
|---|---|---|
| `reference/` | Executable specification: the Python backend + the web dashboard. Runs anywhere CPython 3.9+ runs, zero third-party packages. | **Working, tested** |
| `backend/` | `werkatos-core` — the Rust/Axum implementation of the same contract. | Source complete, build in CI |
| `frontend/` | The official Qt 6 / QML desktop frontend. | Source complete, build in CI |
| `contracts/` | `openapi.yaml` — the API both backends implement. | Authoritative |
| `database/` | SQLite migrations, including the canonical initial schema. | Applied at startup |
| `docs/` | Architecture, security model, development guide, ADRs. | Current |
| `tests/` | Unit + integration suite (77 tests against the real API). | Passing |
| `packaging/` | `PKGBUILD` for Arch Linux. | Ready |
| `system/`, `updates/`, `packages/` | Boot integration, update manifests, adapter/license registry scaffolding. | Phase 4–7 |

## Run it now

```bash
PYTHONPATH=reference python3 -m werkatos_reference.server --port 8765
# → http://127.0.0.1:8765/
```

The dashboard opens on the Overview: a health verdict, per-component evidence,
live CPU / memory / thermal / network metrics over SSE, top processes, and the
run history. Everything is served by the local backend — the page contains no
hardcoded hardware numbers.

Run the test suite:

```bash
PYTHONPATH=reference python3 -m unittest discover -s tests -t .
```

## The one rule that shapes the product

> **Detection is not health.**

A component is reported `OK` only when a real test produced passing evidence for
it. Reading a CPU model from `/proc/cpuinfo` proves the CPU exists; it does not
prove it is healthy. So the verdict engine has five states, and the dashboard
shows them honestly:

| Status | Meaning |
|---|---|
| `ok` | A real test passed |
| `attention` | Tested, but at least one check warned |
| `fail` | Tested and failed, or a critical signal |
| `not_tested` | The hardware exists but has no evidence yet |
| `not_supported` | This machine does not expose it — with a reason |

This applies to the machine the demo runs on, too: on a virtual machine the GPU,
battery, DMI and thermal sensors are all `not_supported`, and the UI says so
rather than inventing numbers.

## Architecture at a glance

```
Qt 6 / QML frontend            web dashboard (reference)
        │                                │
        └──────────► Local API / IPC ◄───┘      JSON + Server-Sent Events
                          │
                  Rust: werkatos-core            (reference: Python)
        hardware · sensors · orchestrator · health · database · reports
                          │
                 /proc · /sys · hwmon · DMI
                          │
              optional fixed-argv tool adapters
              (smartctl, dmidecode, stress-ng …)
```

Full detail: [`docs/architecture.md`](docs/architecture.md).

## Capabilities in this build

Working today:

- **Hardware detection** for CPU, memory, storage (with partitions and mounts),
  GPU (PCI + DRM), battery, motherboard/DMI, firmware/boot mode, network, USB,
  audio, display connectors, input devices, cooling (hwmon) — with the kernel
  path recorded as `source` for each component.
- **Live monitoring**: CPU usage overall and per core, frequency, thermal
  channels, fan speeds, network throughput, top processes over SSE.
- **Test orchestrator**: `quick` / `standard` / `deep` profiles, a queue with one
  test at a time, pause/resume/stop, progress events, and stored evidence.
- **Real measurements**: RAM write/verify pattern test (MB/s), storage
  write/read/verify (MB/s), socket loopback, routing check, thermal headroom,
  battery wear analysis, bounded stress with a thermal abort at 95 °C.
- **Health verdict engine** with component-level evidence chips and coverage.
- **Power telemetry**: RAPL package watts computed from two energy-counter
  samples, battery draw, CPU governor and ACPI platform profile. The first read
  reports `null`, never `0 W`, because a rate has no value at one instant.
- **PCIe link health**: negotiated width and generation per device, plus AER
  error counters. A width downgrade is flagged; a speed downshift is reported as
  information because dynamic link speed is a legitimate idle state.
- **One-click full diagnostic**: `POST /tests/suite` queues every testable module
  in one request and returns the untestable ones with their reason, so the verdict
  goes from "Not Fully Tested" to a real answer without the UI guessing which
  modules exist. The verdict also carries a server-computed `next_action`.
- **Change detection**: structural diff between stored snapshots — volatile keys
  excluded, list entries matched by identity, both sides shown.
- **Advisor**: deterministic rules over measured values, each with an evidence
  reference and a confidence label. Offline, reproducible, and never executed
  automatically (see ADR-0005).
- **Reports**: JSON with SHA-256 fingerprints, a dependency-free PDF writer, and
  a self-contained HTML export that needs no network to open.
- **SQLite** persistence: inventory snapshots, sensor history, sessions, results,
  metrics, errors, reports, alerts, audit log.

Deliberately **not** implemented yet, and reported as such by the API:

- Deep tool adapters (SMART, dmidecode, stress-ng, fio, glmark2, iperf3) — Phase 3/4.
- Update manager (online + USB, signature verification, rollback) — Phase 6.
- Recovery actions — Phase 6.
- Custom Arch ISO and boot experience — Phase 7.

## Development

```bash
./scripts/setup-arch.sh     # Arch: rustup, Qt 6, build tools
./scripts/run-dev.sh        # reference backend + dashboard on :8765
./scripts/build-rust.sh     # cargo build for werkatos-core
./scripts/build-qt.sh       # cmake build for the Qt frontend
```

See [`docs/development.md`](docs/development.md) for prerequisites, the CI jobs,
and how the two implementations are kept in sync.

## Security posture

- The API binds to `127.0.0.1` by default; remote binding is an explicit flag.
- The frontend cannot execute shell commands. External tools are reachable only
  through fixed-argv adapters with an allow-list.
- `destructive: true` is rejected with `400` — the capability does not exist yet.
- Stress profiles require explicit consent, a duration cap, and a thermal abort.
- No credentials of any kind are embedded in the image or the update path.

Details: [`docs/security.md`](docs/security.md).

## License

MIT — see [LICENSE](LICENSE). Diagnostic tools integrated later keep their own
licenses; `GET /api/v1/packages` reports them per package and
`packages/licenses/` records the audit.
