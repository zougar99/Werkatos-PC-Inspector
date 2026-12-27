# ADR-0002 — Keep a Python reference implementation of the backend

**Status:** Accepted · **Date:** 2026-12-27

## Context

The approved stack (Rust + Qt) cannot be compiled in the environment used for
much of this work. Shipping a subsystem that has never been executed is how a
project accumulates silent breakage: the code looks complete, and nobody can say
whether a single endpoint works.

## Decision

Maintain `reference/` as a CPython, stdlib-only implementation of the same
contract, plus a web dashboard, and treat it as:

1. **Executable specification** — the API and engine behaviour that actually ran
   against real hardware.
2. **Test oracle** — `tests/` exercises it over real HTTP.
3. **Development tool** — the fastest way to check a change on an Arch machine
   before rebuilding the Rust core.

It is **not** the shipped product. The ISO ships `werkatos-core` + the Qt
frontend.

## Consequences

* Two implementations must be kept in sync; `contracts/openapi.yaml` is the
  arbiter, and a change that lands in only one place is considered incomplete.
* Behaviour is verified before it is ported, which is why the port is mechanical.
* The reference needs no `pip` packages, so it runs on a bare live image — the
  same constraint the product itself has.

## Alternatives rejected

* **Only Rust, unverified** — no way to prove the design works before the first
  successful build; rejected because unverifiable code reads as finished when it
  is not.
* **Python as the shipped backend** — a runtime and interpreter footprint on a
  diagnostics image, and weaker guarantees in code that parses privileged data.
