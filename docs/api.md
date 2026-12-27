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
| GET | `/hardware` | Full inventory + coverage + provenance |
| GET | `/hardware/history` | Change detection between snapshots |
| GET | `/memory` `/storage` `/battery` `/cpu` `/gpu` `/pci` `/usb` `/network` | Per-component detail |
| GET | `/diagnostics/modules` | Module catalogue and profiles |
| GET | `/health/verdict` | Evidence-based verdict |
| GET | `/tests` | Sessions and stored results |
| POST | `/tests` | Start a test (`202`) or `400 SAFETY_POLICY` |
| GET | `/tests/{id}` | Status and progress |
| POST | `/tests/{id}/(stop\|pause\|resume)` | Lifecycle control |
| GET | `/reports` | Report index |
| GET | `/reports/{session_id}` | Full report payload |
| GET | `/reports/{session_id}.pdf` | Same report as PDF |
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
