# Security model

A diagnostics system runs with hardware access. That makes the boundaries
around it more important than the features inside it. This document states what
the product allows, what it refuses, and why.

## Threat model

| Threat | Mitigation |
|---|---|
| A web page in a browser reaching the API | Loopback binding by default; optional bearer token; no CORS wildcard |
| The UI being tricked into running a command | The API has no "run command" surface at all; adapters use fixed argv |
| A destructive operation triggered remotely | `destructive: true` is rejected with `400` before it reaches any engine |
| Hardware damage during stress testing | Single-test queue, explicit consent, duration cap, thermal abort at 95 °C, battery gate |
| A tampered report | SHA-256 fingerprint over canonical evidence JSON, stored with the row |
| A malicious update bundle | Detached signature verified against a public key baked into the image (Phase 6) |
| Credential leakage in a distributed image | No credentials are ever embedded; updates are signed, not authenticated |

Explicitly out of scope for this phase: multi-user isolation, remote access,
and running as root for the dashboard process.

## Privilege separation

```
werkatos (unprivileged)          runs the API and the frontend
  └─ reads /proc, /sys            available without privilege
  └─ runs safe adapters           fixed argv, no root

werkatos-helper (restricted)     polkit / sudoers, per-operation, Phase 4
  └─ dmidecode, smartctl, flashrom, fwupd
```

The dashboard never needs root. Anything privileged is a distinct, auditable
operation on a separate path, and it is asked for one action at a time.

## API surface rules

1. **Local only by default.** `--host 127.0.0.1` is the default. Binding to
   `0.0.0.0` is a deliberate, documented flag.
2. **JSON only, validated.** Unknown fields are ignored, required fields are
   checked, and every rejection uses one error envelope:
   `{"error": {"code", "message", "status"}}`.
3. **Allow-listed operations.** `POST /tests` accepts a module from a fixed
   enum and a profile from a fixed enum. There is no parameter that becomes part
   of a command line.
4. **Audit trail.** Every request is recorded in `audit_log` with method, path
   and status, including the ones that were refused.
5. **No static path escape.** The static file server resolves paths and rejects
   anything outside the dashboard root.

## Test safety policy

Enforced in the orchestrator, so it applies to every client (web, Qt, CLI):

| Rule | Behaviour |
|---|---|
| `destructive: true` | `400 SAFETY_POLICY` — always, no exceptions |
| `profile: deep` without `allow_stress` | `400 SAFETY_POLICY` — consent is explicit |
| `duration_seconds > 300` | `400 SAFETY_POLICY` — hard cap |
| Battery discharging below 15 % | `400` for stress profiles |
| Temperature reaches 95 °C during load | Load stops immediately, verdict `FAIL` with the reading |
| Second test while one runs | Queued, never executed in parallel |

## Reporting integrity

Each result is fingerprinted:

```python
sha256(json.dumps(evidence, sort_keys=True, separators=(",", ":")))
```

The fingerprint is stored beside the evidence and shown in the UI. Re-exporting
the same evidence reproduces the same digest; changing one measurement changes
it. This is tamper *evidence*, not tamper *proof* — the verifier needs a trusted
copy of the digest, which is what the signed report bundle will provide in
Phase 6.

## Update path (Phase 6 design)

```
bundle.tar.zst  +  bundle.sig  +  manifest.json
                   ▲
                   └─ detached signature over manifest.json
                      verified with a public key compiled into the image
```

* The manifest names the version, target architecture, component hashes and
  rollback target.
* Verification happens **before** extraction, from the USB device or the
  download, offline.
* A/B application: the new tree is staged beside the current one; the boot
  entry flips only after the new tree reports healthy.
* No GitHub token, no password, no private key ever ships in the image. Online
  and USB updates use the same bundle format and the same verification code.

## Logging

Local only. Logs contain operation outcomes, not personally identifying
information, and are never transmitted. `audit_log` is capped by query limit and
intended for the person holding the machine.
