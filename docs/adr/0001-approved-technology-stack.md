# ADR-0001 — Approved technology stack

**Status:** Accepted · **Date:** 2026-12-27

## Context

The product must run offline from a USB stick, present a premium native
interface, and work with hardware at low level. The stack therefore has to
minimise runtime dependencies and startup cost while remaining maintainable.

## Decision

| Layer | Choice |
|---|---|
| Frontend | **Qt 6 / QML**, C++ where integration needs it |
| Backend | **Rust** — `werkatos-core` |
| Local API | **Axum** HTTP + WebSocket/SSE events |
| Database | **SQLite** |
| Base system | **Arch Linux** minimal (no KDE, no GNOME) |
| Boot | UEFI → Plymouth → systemd → dashboard |
| Updates | **Hybrid**: online signed releases + USB offline bundles |

## Consequences

* QML gives a native, GPU-composited interface with no browser engine on the
  image, which matters for a live environment.
* Rust gives a single static-ish binary with no runtime to install and memory
  safety in the code that parses kernel data.
* Axum keeps the API layer thin and lets both transports (SSE and WebSocket)
  share one event bus.
* Qt and Rust are not buildable in every development sandbox, so the project
  also carries a reference implementation (ADR-0002) and CI builds both.

## Alternatives rejected

* **Tauri** — a browser engine on the image, larger surface, and its own update
  channel to secure.
* **Flutter** — extra runtime and a rendering stack that is not native to the
  target session.
* **Qt Widgets** — faster to write but visibly dated for a product that must look
  like a commercial tool.
