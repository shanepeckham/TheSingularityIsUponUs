---
spec: agentic-sdlc
doc: review
status: draft
---
# Review: Agentic SDLC

## Verdict

T-028/T-029 scoped recovery: Complete after independent review and local validation.
T-030 scoped implementation: Complete after independent review and regression corrections.
The repository-wide DAH gate remains blocked by historical trace defects and separate unfinished specs.

## Findings

- RV-001 (T-026, T-027) [must]: `dah check --strict` fails on three missing commit trailers in `research-best-in-class-autonomous-agentic` both before and after the change. Fix: the owner reconciles that spec's commit evidence outside the allowed paths.
- RV-002 (T-026, AC-013) [resolved]: Additional configured protected globs reach the spec controller and require human approval.
- RV-003 (T-026, AC-012, AC-017, AC-023) [resolved]: A reviewed supervised draft is marked ready before polling CI; merge still requires a separate exact-commit decision.
- RV-004 (T-026, AC-004, AC-018) [resolved]: Usage recovery and execution share the candidate-bound review predicate, including legacy requests.
- RV-005 (T-027, AC-020) [resolved]: Locked validation allows installed pytest plugins and executes inside a real uv environment in the offline test.
- RV-006 (T-027, AC-014, AC-015) [resolved]: SDK rejection records failure; a successful load is recorded only once a session opens.
- RV-007 (T-028, AC-021) [resolved]: Independent review found that resuming with a higher configured budget could replenish a root run. Every recorded cap now retains the lowest historical value; repair chains also clamp against saved root limits. File-size limits remain adjustable.
- RV-008 (T-030, AC-016, AC-018, AC-021) [resolved]: Independent review required explicit unresolved-blocker gates, correct revision ancestry, idempotent denied-merge reconciliation and truthful file-limit audits. Re-enqueue cannot imply a requirement decision. Interrupted file checks reuse verified work; exact authorized limits are frozen before decisions, and changed pending limits receive separate failed/completed records. Final independent verdict: Complete (scoped).

## Checks

- T-026: spec-run tests exercise candidate approvals, failed/missing CI, SHA changes, review refusal, and crash reconciliation (AC-009–AC-013, AC-017, AC-018, AC-022, AC-023).
- T-027: spec-run tests exercise SDK plugin failure records, task trailers, backlog deduplication, and failed base validation (AC-015, AC-016, AC-019, AC-020).
- `python3 -m pytest -q`: 393 passed. `git diff --check` and `node --check release_flow/web/mission-control.js` passed.
- `dah trace agentic-sdlc` reports all 26 FR/US/NFR planned and all 23 FR/US with acceptance criteria.

## Scoped recovery checks

- Independent reviewer verdict: Complete after the RV-007 correction; four targeted budget/repair tests passed in the fresh review context.
- `.venv/bin/python -m pytest -q`: 513 passed after root-budget correction. The subsequently added effective-budget display regression also passed.
- Parent controller/dashboard suite: 129 passed. Worker budget/ledger/pilot/core checks: 218 passed.
- Isolated Ruff, mypy for all seven changed implementation modules, JavaScript syntax and whitespace checks passed.
- Browser fixture verified bounded repair controls, root navigation, stage artifacts, rendered Markdown tables, source toggle and publication-message preview. The fixture was stopped and removed; no live run or GitHub state changed.
- Repository-wide `dah check --strict` still fails on historical missing trailers, duplicate task definitions and the separate unfinished continuous-PRD spec. No historical commit evidence or human approval was fabricated.

## Follow-ups

- Validate plugin loading and branch rules in an owner-authorized live run; add other locked-install adapters before running autonomously on non-uv projects.

## Spec decision checks

- Full suite: 541 passed. Four-module mypy, isolated Ruff, JavaScript syntax and whitespace checks passed.
- Focused regressions prove immutable failed-validation evidence, explicit requirement decisions, fresh revision review, interrupted decision reconciliation, exact changed-limit authorizations and bounded automatic repair.
- An isolated browser verified one decision card, readable specification tables, Spec-stage artifacts, linked revision continuation, unchanged original input and one grouped run. Audit export payload/filename and activation passed intercepted-dispatch checks; native download saving was not observable in the hosted browser.
- `dah check --strict` still fails on historical duplicate task IDs, missing commit references and the separate continuous-PRD core-items gate. Current inputs/BRD/PRD are ready at 100/97/98. Trace reports all 26 FR/US/NFR planned and all 23 FR/US with acceptance criteria.
- The owner's publication decision (DEC-016) authorizes commit/push/PR after disclosure. T-030 implementation is complete; repository-wide DAH validation remains failed and must be disclosed at publication. No approval, historical trailer or live rollout evidence was fabricated.
