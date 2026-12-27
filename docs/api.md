# API reference

The authoritative specification is [`contracts/openapi.yaml`](../contracts/openapi.yaml).
This page is a map, not a second copy — two copies of a contract always drift.

## Base

```
http://127.0.0.1:8765/api/v1
```

Loopback only by default. Start with `--host 0.0.0.0` to change that deliberately.
Optional bearer token: `--token <value>` (or `WERKATOS_TOKEN`).

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | Liveness, version, schema version |
| GET | `/system/overview` | Everything the Overview needs, one call |
| GET | `/system/sensors` | Live sampled readings |
| GET | `/system/sensors/history` | Stored readings from SQLite |
| GET | `/system/processes` | Top processes by CPU |
| GET | `/system/audit-log` | Recent API calls |
| GET | `/system/update` | Update capability state (Phase 6) |
| GET | `/system/power` | RAPL watts, battery draw, CPU power policy |
| POST | `/system/power/measure` | Fresh three-sample power plateau (~0.75 s) |
| GET | `/system/pcie` | Negotiated link width/generation per PCIe device |
| GET | `/system/changes` | Structural diff between stored snapshots |
| GET | `/advice` | Deterministic recommendations with evidence |
| GET | `/hardware` | Full inventory + coverage + provenance |
| GET | `/hardware/history` | Change detection between snapshots |
| GET | `/memory` `/storage` `/battery` `/cpu` `/gpu` `/pci` `/usb` `/network` | Per-component detail |
| GET | `/diagnostics/modules` | Module catalogue and profiles |
| GET | `/health/verdict` | Evidence-based verdict |
| GET | `/tests` | Sessions and stored results |
| POST | `/tests` | Start a test (`202`) or `400 SAFETY_POLICY` |
| POST | `/tests/suite` | Queue every testable module in one request (`202`) |
| GET | `/tests/{id}` | Status and progress |
| POST | `/tests/{id}/(stop\|pause\|resume)` | Lifecycle control |
| GET | `/reports` | Report index |
| GET | `/reports/{session_id}` | Full report payload |
| GET | `/reports/{session_id}.pdf` | Same report as PDF |
| GET | `/reports/{session_id}.html` | Self-contained HTML report (no external assets) |
| GET | `/packages` | Toolchain, licences, installation state |
| GET | `/alerts` · POST `/alerts/{id}/ack` | Threshold alerts |
| GET | `/events` | SSE: `snapshot` + test lifecycle events |

## Error envelope

Every non-2xx response:

```json
{ "error": { "code": "SAFETY_POLICY", "message": "…", "status": 400 } }
```

Codes: `VALIDATION`, `SAFETY_POLICY`, `UNAUTHORISED`, `NOT_FOUND`, `CONFLICT`,
`INTERNAL`.

## Starting a test

```bash
curl -s http://127.0.0.1:8765/api/v1/tests \
  -H 'Content-Type: application/json' \
  -d '{"module":"memory","profile":"standard"}'
```

```json
{ "id": "6f1c…", "module": "memory", "profile": "standard",
  "status": "queued", "progress_percent": 0 }
```

## Running the whole diagnostic

One request is enough to turn "no evidence yet" into a definitive verdict:

```bash
curl -s http://127.0.0.1:8765/api/v1/tests/suite \
  -H 'Content-Type: application/json' \
  -d '{"profile":"standard","only_missing":true}'
```

```json
{
  "profile": "standard",
  "queued": [{ "module": "cpu", "session_id": "c14a…" }],
  "queued_count": 1,
  "skipped": [
    { "module": "memory", "reason": "Already has test evidence." },
    { "module": "gpu",    "reason": "No PCI or DRM interface on this machine." }
  ],
  "skipped_count": 2,
  "only_missing": true,
  "message": "1 test(s) queued, 2 module(s) skipped."
}
```

Why the backend owns this decision: the client used to infer what was runnable
from a module catalogue it had only loaded on one page, so the Overview's button
could queue nothing and the verdict stayed `not_fully_tested` forever. Modules the
machine cannot measure are now returned as `skipped` **with a reason** rather
than queued into a test that could only fail. Every module in the suite still
passes the single-test safety policy, so `deep` without `allow_stress` is refused
with `400 SAFETY_POLICY` exactly as before.

The verdict carries `next_action` (one sentence, computed server-side),
`untested_components` and `attention_components`, so every frontend can point at
the same next step instead of inventing one.

Deep profiles additionally require `"allow_stress": true` and accept
`"duration_seconds"` up to the cap; without consent the request is refused with
`400 SAFETY_POLICY` and the reason.

## Events

```
event: snapshot
data: {"cpu_usage_percent":12.4,"per_core_percent":[10.1,14.7],"hottest_celsius":null,…}

event: test_progress
data: {"id":"6f1c…","percent":50,"check":"Write/verify pattern","passed":true}
```

`null` means "no baseline yet" or "not exposed" — never "zero".

## Power (`/system/power`)

Watts are a rate: an energy counter becomes a watt figure only once two samples
are separated in time. The first read after start-up therefore returns
`package_watts: null` with `reason: "First sample taken — watts need two samples
in time."`, because a zero would be indistinguishable from an idle machine.

```json
{
  "supported": true,
  "package_watts": 11.8,
  "rapl": {"supported": true, "total_watts": 11.8,
           "zones": [{"zone": "package-0", "watts": 9.4}, {"zone": "dram", "watts": 2.4}]},
  "battery": {"supported": true, "power_w": 14.2, "status": "Discharging"},
  "cpu_policy": {"governor": "schedutil", "epp": "balance_performance",
                 "platform_profile": "balanced"},
  "source": "/sys/class/powercap, /sys/class/power_supply, /sys/devices/system/cpu/cpu*/cpufreq"
}
```

`POST /system/power/measure` takes three samples and returns the spread:

```json
{"available": true, "samples": [11.5, 12.0, 11.8],
 "average_watts": 11.77, "spread_watts": 0.5, "spread_percent": 4.3}
```

## PCIe (`/system/pcie`)

The interesting question is not "is the card present?" but "did it negotiate the
link it was designed for?".

* A **width** downgrade is a fault signal — width only shrinks when the slot, the
  riser or the card cannot provide more lanes.
* A **speed** downshift is often a legitimate idle power state, so it is reported
  as information and never as a warning.

Each device carries `current_link_width`, `max_link_width`, `current_link_speed`,
`max_link_speed`, the bound `driver` and the AER counters.

## Changes (`/system/changes`)

Snapshots are compared structurally, not as strings. Volatile values (uptime,
usage percentages, live clocks) are excluded, list items are matched by identity
(`bdf`, `name`, `zone`, …), and every entry keeps both sides:

```json
{"path": "storage.devices[name=nvme0n1].serial", "kind": "changed",
 "severity": "high", "previous": "S4EWNX0R…", "current": "S4EWNX0T…"}
```

## Advice (`/advice`)

Deterministic rules over measured values. Offline, reproducible, and advisory
only — every item declares `automatically_applied: false`.

```json
{"headline": "1 recommendation(s) worth acting on.",
 "counts": {"critical": 0, "warning": 1, "info": 2},
 "items": [{"id": "pcie.width.0000:01:00.0", "severity": "warning",
            "title": "0000:01:00.0 links at x4 but supports x16",
            "rationale": "Link width only shrinks when the slot, the riser or the card cannot provide more lanes…",
            "actions": ["Reseat the card and check the slot's lane allocation in the manual."],
            "evidence": {"component": "pcie", "metric": "current_link_width", "value": 4,
                         "source": "/sys/bus/pci/devices/0000:01:00.0/current_link_width"},
            "confidence": "measured", "automatically_applied": false}],
 "policy": {"mode": "deterministic-rules", "network_required": false,
            "thresholds": {"thermal_warning_c": 85.0, "battery_wear_warning_percent": 30.0}}}
```
