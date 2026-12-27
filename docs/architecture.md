# Architecture

Werkatos PC Inspector is a diagnostics operating system, not a Linux distribution
with a dashboard on top. This document describes the layers, the boundaries
between them, and the rules that keep the product honest.

## 1. Layers

```
┌──────────────────────────────────────────────────────────────────┐
│ 01  Frontend                                                     │
│     Official: Qt 6 / QML desktop application                     │
│     Reference: web dashboard (reference/web-dashboard)           │
│     Responsibility: present state, collect intent. Never decides │
│     what is true about hardware.                                 │
├──────────────────────────────────────────────────────────────────┤
│ 02  Communication                                                │
│     Local HTTP JSON API + Server-Sent Events.                    │
│     Loopback only by default; optional bearer token.             │
├──────────────────────────────────────────────────────────────────┤
│ 03  Backend core                                                 │
│     Rust (werkatos-core, Axum). Reference mirror: Python.        │
│     hardware · sensors · orchestrator · health · reports · db    │
├──────────────────────────────────────────────────────────────────┤
│ 04  Test orchestrator                                            │
│     Queue, profiles, safety policy, progress, cancellation.      │
├──────────────────────────────────────────────────────────────────┤
│ 05  Diagnostic adapters                                          │
│     Fixed-argv wrappers around open-source tools, output          │
│     normalisation, licence audit.                                │
├──────────────────────────────────────────────────────────────────┤
│ 06  Open-source tools                                            │
│     smartmontools, dmidecode, stress-ng, fio, glmark2, iperf3…   │
├──────────────────────────────────────────────────────────────────┤
│ 07  SQLite + reports                                             │
│     Inventory, evidence, metrics, findings, fingerprints.        │
├──────────────────────────────────────────────────────────────────┤
│ 08  Update & recovery                                            │
│     Signed bundles (online or USB), A/B rollback, recovery boot. │
└──────────────────────────────────────────────────────────────────┘
```

The layering is a dependency rule, not a diagram: layer *n* may call layer *n-1*
but never the reverse. The frontend never reads `/sys`; the backend never renders
a pixel.

## 2. Why the reference implementation exists

The shipped system is Rust + Qt. Those cannot be built inside the development
sandbox used for this work, and unverifiable code is a liability. So the project
carries **two implementations of one contract**:

* `reference/` — CPython, stdlib only, no packages to install. It is executable
  documentation: the fastest way to prove that a design decision works on real
  hardware, and it can be run on any Arch machine during development.
* `backend/` + `frontend/` — the Rust and Qt versions that ship on the ISO.

Both are held to the same source of truth: `contracts/openapi.yaml` and the tests
in `tests/`. When behaviour is ambiguous, the contract wins. See
[ADR-0002](adr/0002-reference-implementation.md).

## 3. Data flow

### Read path

1. The frontend requests `/system/overview`.
2. The backend reads `/proc` and `/sys` (cached for ~5 s; these are cheap but the
   dashboard polls several views).
3. Parsers convert kernel text into a normalised structure.
4. Each component carries `source`, naming the kernel paths used.
5. The verdict engine merges the inventory with stored test evidence.
6. The response is JSON. Unsupported components carry `supported: false` and a
   `reason`.

### Live path

The backend samples CPU deltas, hwmon channels and network counters in a
background thread and pushes `snapshot` events over `/events` every ~2 s. The
orchestrator publishes lifecycle events on the same bus. The browser consumes
these with `EventSource`; Qt consumes them with `QWebSocket`/`QNetworkAccessManager`
long-poll if the SSE transport is unavailable.

### Test path

```
POST /tests {module, profile, allow_stress?, duration_seconds?}
   │
   ├─ validate(): module exists · profile known · destructive rejected ·
   │              deep requires consent · duration ≤ cap · battery sane
   ├─ queue (one test at a time — concurrent stress can damage hardware)
   ├─ execute(): run checks, publish test_check / test_progress
   ├─ persist(): session row, result row (with fingerprint), metrics, errors
   └─ verdict: PASS | WARNING | FAIL | NOT_SUPPORTED
```

## 4. The honesty contract

Three rules are enforced in code, not just in documentation:

1. **No invented values.** A missing measurement is `null`. The first network
   sample has no baseline, so `rx_bps` is `null`, not `0`.
2. **No confident absence.** A component the kernel does not expose becomes
   `not_supported` *with a reason*, and is excluded from the coverage
   calculation. A missing battery on a desktop is not a fault.
3. **No health from detection.** `ok` requires a passing test. This is why the
   verdict engine takes both the inventory *and* the stored results, and why
   `HealthEngine` refuses to infer health from presence.

## 5. Module boundaries

Each backend module is independently replaceable:

| Module | Interface | Contract |
|---|---|---|
| `hardware` | `inventory() -> Map<Component, ComponentStatus>` | every component has `supported`, `source` |
| `sensors` | `snapshot()`, `hwmon_channels()`, `top_processes()` | stateful sampling; `null` until a baseline exists |
| `orchestrator` | `start/stop/pause/resume/get/list` | safety policy is the only gate |
| `health` | `verdict(inventory, results)` | pure function, no I/O |
| `database` | typed methods per table | migrations are additive |
| `reports` | `build_session_report`, `render_pdf` | fingerprint over canonical JSON |

`health` being pure is deliberate: the verdict can be unit-tested exhaustively,
which is where the product's credibility lives.

## 5b. Phase 2 engines

Four engines were added on top of the Phase 1 detection/verdict core. All four
read the kernel's read-only interfaces and none of them invents a value.

| Engine | Source | Why it exists |
|---|---|---|
| `power.py` | `/sys/class/powercap`, `/sys/class/power_supply`, `cpufreq` | Package watts are the number users actually feel: a machine drawing 40 W at idle has a problem no temperature sensor will show. |
| `pcie.py` | `/sys/bus/pci/devices` | A GPU linking at `x1` performs like a decade-old card while every "is it present?" check passes. |
| `changes.py` | stored snapshots | "Did it behave like this yesterday?" is the question that solves most support cases, so the tool answers it structurally. |
| `advice.py` | inventory + test evidence | Turns measurements into next steps without a model, a network call or a guess. |

Two deliberate asymmetries:

* **Power reports `null`, not zero, until two samples exist.** A rate has no
  value at a single instant.
* **PCIe flags width downgrades but only notes speed downshifts.** Dynamic link
  speed management is a legitimate power feature; a narrowed link never is.

The advice engine is rule-based on purpose (see ADR-0005). Reproducibility is a
support property: two engineers looking at the same evidence must get the same
recommendation, and every item can be traced back to a sysfs path or a stored
test result.

## 6. Storage model

SQLite, single file, WAL mode. Snapshots are append-only so hardware changes can
be detected offline. `test_results` stores the full evidence document as JSON and
a SHA-256 fingerprint over its canonical form, so a report can be proven
unmodified. `test_metrics` extracts scalars for trend queries and regression
detection without parsing JSON.

## 7. Boot target (Phase 7)

```
UEFI → Plymouth (Werkatos mark) → kernel + drivers → systemd →
werkatos-core.service → Wayland compositor → Qt dashboard
```

No KDE, no GNOME. A separate `recovery` boot entry runs the rescue tooling, so a
failed update is always recoverable without network access.

## 8. Failure behaviour

| Failure | Result |
|---|---|
| `/proc` or `/sys` unreadable | component `not_supported` with reason; the dashboard still loads |
| External tool missing | adapter reports `supported: false`; the test yields `NOT_SUPPORTED` |
| Sensor absent during stress | load runs without a thermal guard, and the result says so |
| Check raises an exception | recorded as a failed check with the exception text |
| Backend unreachable | the UI shows `Backend unreachable` and reconnects; it never falls back to cached demo values |
