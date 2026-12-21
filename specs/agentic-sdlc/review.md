---
spec: agentic-sdlc
doc: review
status: draft
---
# Review: Agentic SDLC

## Verdict

Blocked at the repository-wide DAH gate; product code and regression tests are delivered in the working tree for the controller.

## Findings

- RV-001 (T-026, T-027) [must]: `dah check --strict` fails on three missing commit trailers in `research-best-in-class-autonomous-agentic` both before and after the change. Fix: the owner reconciles that spec's commit evidence outside the allowed paths.
- RV-002 (T-026, AC-013) [resolved]: Additional configured protected globs reach the spec controller and require human approval.
- RV-003 (T-026, AC-012, AC-017, AC-023) [resolved]: A reviewed supervised draft is marked ready before polling CI; merge still requires a separate exact-commit decision.
- RV-004 (T-026, AC-004, AC-018) [resolved]: Usage recovery and execution share the candidate-bound review predicate, including legacy requests.
- RV-005 (T-027, AC-020) [resolved]: Locked validation allows installed pytest plugins and executes inside a real uv environment in the offline test.
- RV-006 (T-027, AC-014, AC-015) [resolved]: SDK rejection records failure; a successful load is recorded only once a session opens.

## Checks

- T-026: spec-run tests exercise candidate approvals, failed/missing CI, SHA changes, review refusal, and crash reconciliation (AC-009–AC-013, AC-017, AC-018, AC-022, AC-023).
- T-027: spec-run tests exercise SDK plugin failure records, task trailers, backlog deduplication, and failed base validation (AC-015, AC-016, AC-019, AC-020).
- `python3 -m pytest -q`: 393 passed. `git diff --check` and `node --check release_flow/web/mission-control.js` passed.
- `dah trace agentic-sdlc` reports all 26 FR/US/NFR planned and all 23 FR/US with acceptance criteria.

## Follow-ups

- Validate plugin loading and branch rules in an owner-authorized live run; add other locked-install adapters before running autonomously on non-uv projects.
