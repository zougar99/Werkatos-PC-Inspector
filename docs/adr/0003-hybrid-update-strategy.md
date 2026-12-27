# ADR-0003 — Hybrid updates: signed online channel plus offline USB bundles

**Status:** Accepted · **Date:** 2026-12-27 · **Phase:** 6

## Context

The product must update without an internet connection, and must never carry a
GitHub token, password or private key on a distributed image. A failed update
must not leave the machine unbootable.

## Decision

One bundle format, two delivery paths:

```
bundle.tar.zst + manifest.json + bundle.sig
```

* **Online** — check the private repository's signed release metadata, download
  the bundle, verify, install.
* **Offline** — the same bundle copied to a USB stick; verify, install. Identical
  code path after download.
* **Verification** — a detached signature over `manifest.json`, checked against a
  public key compiled into the image. Credentials are never needed to verify.
* **Application** — A/B: stage beside the current tree, switch the boot entry
  only after the new tree passes a self-check. Rollback is switching back.

Granularity: full image, backend, frontend, diagnostic modules, individual
packages.

## Consequences

* The signing key stays with the maintainer; the image carries only the public
  key, so a stolen USB stick yields nothing.
* Because both paths converge on one verification routine, offline updates are
  not a second, weaker implementation.
* A/B doubles the space used by the system tree — acceptable for a diagnostic
  environment, which is not storing user data.

## Alternatives rejected

* **USB only** — loses the ability to ship urgent fixes to connected machines.
* **Online only** — contradicts the offline-first requirement.
* **Authenticated GitHub API from the image** — would require a token on the USB
  stick. Rejected outright: a distributed credential is a leaked credential.
