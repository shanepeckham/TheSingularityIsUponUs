# Spec-run improvement priorities

Ranked by operator benefit relative to implementation and verification effort.
Sources and baseline are in the [benchmark](spec-run-benchmark.md).

| Rank | Confirmed gap and source | Operator impact | Effort / dependency | Decision |
| --- | --- | --- | --- | --- |
| 1 | No deadline saved for an individual spec's validation command. OpenHands documents configurable automation deadlines, including a QA example. | Bound a smoke check or allow longer integration tests without changing other queued runs. | Small: existing request, CLI, and subprocess timeout; no new dependencies. | Ship as an opt-in CLI/API setting, preserving the controller default. |
| 2 | No controller-level repair after test failure. Aider's auto-test can feed failures into another edit. | Less manual recovery on test failures. | Medium/high: needs bounded spend, safe replay, failure classification and fresh gate checks. | Defer; agent-side iteration is already possible, and controller retries need a separate design. |
| 3 | No dedicated runtime QA stage. OpenHands documents such a stage and a report with reproduction evidence. | Richer evidence for behavior not covered by the test suite. | High: setup and isolation differ by target; likely new tooling and evidence contracts. | Defer; arbitrary read-only validation commands already cover simple cases without a new execution stage. |

## Shipped scenario

At baseline, `spec-enqueue` cannot accept a deadline, and the request cannot
carry one to `spec-run`. After the change, a quick command reloaded with a
30-second deadline reaches the existing approval gate, while a slow command
reloaded with a one-second deadline fails without approval or publication. A
saved request without the option behaves as before.

The affected extension points are `SpecRun.enqueue`, `SpecRequest` serialization,
and the controller's test subprocess, not the harness adapters. Changes are
limited to `release_flow/**`, `tests/**`, `README.md`, `docs/**`, and this
initiative's DAH artifacts under `specs/research-best-in-class-autonomous-agentic/`.
