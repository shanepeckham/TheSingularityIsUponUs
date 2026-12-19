---
spec: research-best-in-class-autonomous-agentic
doc: plan
status: draft
---
# Plan: Save a spec-run validation deadline

## Approach

F-002 and DEC-001 select a per-run deadline using the existing validation runner.
See the [ranked improvement plan](../../docs/spec-run-improvement-plan.md).

- DEC-002 (RPI implementer): Accept integer seconds from 1 through 86400 (one
day), bounding the override while supporting long integration suites.
Omission preserves the existing 1800-second controller default or the host's
constructor override. CLI and Python intake expose the option; dashboard
intake remains unchanged. JSON null represents unset, like the Python default.

## Tasks

- [x] T-001 (FR-001, FR-002, AC-001, AC-002, AC-003, AC-011): Compare and prioritize two peers; define the affected extension points, baseline failure, expected result, and allowed paths before coding. Files: `docs/spec-run-benchmark.md`, `docs/spec-run-improvement-plan.md`, and initiative research and plan. Verify: read sources and compare against checked-in code.
- [x] T-002 (FR-003, FR-004, FR-005, FR-006, NFR-001, AC-004, AC-005, AC-006, AC-007, AC-010): Validate and save the setting at intake, apply it only to the controller test gate, and prove opt-in, invalid value, actual timeout, scope rejection, and old saved defaults. Files: `release_flow/{spec_run,pilot_cli,pilot}.py`, `tests/test_{spec_run,pilot_cli}.py`. Verify: targeted `pytest` against unchanged product first; then `uv run --locked --extra dev pytest -q`. Depends: T-001.
- [x] T-003 (FR-007, FR-008, AC-008, AC-009): Record paired baseline/candidate results and document default, opt-in, errors, and programmatic extension. Files: `README.md`, `docs/spec-run-timeout-evaluation.md`. Verify: replay commands in the evaluation and compare CLI help and API tests with examples. Depends: T-002.

## Deferred

- FUT-001: Bounded controller repair after test failure (F-003; requires cost/replay design).
- FUT-002: Dedicated runtime QA stage (F-004; environment and evidence design).
- FUT-003: Dashboard control for the validation deadline (CLI/API feature first; no dashboard setting required).

## Risks

- Avoid claiming parity between an automation-wide timeout and a subprocess deadline (mitigates RSK-001).
- Keep the override in the controller and exercise scope, timeout, and approval gates (mitigates RSK-002). Omit unset values from serialized requests to preserve deduplication.

## Critique

One pass against the PRD found two verification gaps in the initial approach:
checking only the timeout argument would not prove failure blocks approval;
checking only newly enqueued defaults would not protect stored requests.
T-002 now requires an actual subprocess timeout and a replay of legacy JSON.
No new workflow engine, wrapper requirement, or prerequisite is needed.
