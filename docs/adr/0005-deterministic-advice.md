# ADR-0005 — Advice is deterministic rules, not a model

* Status: accepted
* Date: 2026-12-27
* Supersedes: none
* Related: ADR-0002 (reference implementation), ADR-0004 (no shell surface)

## Context

The Advisor page answers "what should I do next?" from measurements the tool has
already taken. The obvious 2026 answer is to put a language model in the loop.
The product constraints make that a bad trade:

* the application must work with **no network and no account**;
* a recommendation that cannot be reproduced is worthless in a support thread;
* the user has already been promised that nothing is invented — a model that
  paraphrases a measurement into a claim is exactly the failure mode being
  avoided.

## Decision

Advice is produced by ordered, pure rules in `advice.py`, each with an explicit
threshold, an evidence reference and a confidence label.

A rule may only fire on:

1. a value present in the hardware inventory (with its `source`), or
2. a metric stored in a completed test result.

Every item carries:

* `evidence` — component, metric, value and the sysfs path it came from;
* `confidence` — `measured` when a sample produced the number, `inferred` when
  the conclusion follows from a capability statement;
* `automatically_applied: false` — advice is never executed.

The set is sorted by severity, so the ranking is a property of the data rather
than of a model's mood.

## Consequences

* Two engineers with the same evidence get the same list — reproducible.
* Adding a rule is a reviewable diff with a test, not a prompt change.
* The engine cannot discuss anything outside its rules. That is accepted: the
  product is a diagnostic tool, not an assistant, and an unanswerable question
  is better than a confident wrong answer.
* Text quality is bounded by the rule authors. Every rationale therefore quotes
  its threshold and its source so the user can verify it independently.
