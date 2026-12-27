# ADR-0004 — The UI can never name a shell command

**Status:** Accepted · **Date:** 2026-12-27

## Context

Diagnostic tools are command-line programs. The obvious shortcut is an endpoint
like `POST /exec {command}` and a frontend that composes strings. That single
endpoint turns any UI bug, XSS, or over-permissive binding into arbitrary code
execution on a machine whose whole purpose is to touch hardware.

## Decision

* The API exposes **named operations only** (`POST /tests {module, profile}`).
* External tools are reached through **adapters** with fixed argv arrays: the
  program and its flags are literals in code; the only variables are validated
  values (a device path that must exist in the inventory, an integer duration).
* No `shell=True`, no `os.system`, no string interpolation into a command line.
* Destructive operations are not implemented at all in this phase; the API
  rejects `destructive: true` rather than pretending to gate it.

## Consequences

* Adding a tool means writing an adapter and an allow-list entry — slower than a
  generic runner, and that is the point.
* The frontend's authority is limited to selecting from operations the backend
  already knows how to perform safely.
* Security review is tractable: read the adapter directory, not every call site.
