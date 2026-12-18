---
spec: run-models-and-blockers
doc: research
status: draft
---
# Research: Run Models And Blockers

Guidance: lean (the `dah guidance` command is not exposed by the plugin runtime).

## Questions

None open. Product owner decisions DEC-001 to DEC-006 settle scope, defaults, and limits.

## Findings

- F-001 ✅ (FR-001): The file gate raises one generic `PilotError` at the first failing entry and keeps no path, size, or type. Evidence: `release_flow/spec_run.py#SpecRun._candidate` (2026-12-18). Implication: collect all failing entries, then raise a typed error that carries them.
- F-002 ✅ (FR-001, FR-002): `explain_failure` turns errors into a `(code, reason)` pair saved in `dashboard_attempt.message`; the dashboard summary reads only that pair. Evidence: `release_flow/dashboard_api.py#explain_failure`, `release_flow/backlog.py#finish_dashboard_attempt`. Implication: save structured block details as a ledger checkpoint (`file_block`) so the run API can return them.
- F-003 ✅ (FR-007): The gate fails inside `_prepare` before the `candidate` checkpoint exists, so a resume re-runs the implement agent and spends premium requests. Evidence: `release_flow/spec_run.py#SpecRun._prepare`, `#SpecRun.run`. Implication: checkpoint the post-agent tree (`implemented`) and reuse a matching workspace on resume.
- F-004 ✅ (FR-007): Run `8aa2c00a…` saved `agent_summary` and its workspace, but no post-agent tree. Evidence: [probes](sources/probes.md). Implication: a run with `agent_summary`, no `candidate`, and an existing workspace adopts the current workspace tree once.
- F-005 ✅ (FR-008, NFR-001, NFR-002): Per-attempt limits travel in `BudgetConfig` and `dashboard_attempt`; the saved request is immutable and its JSON keys the dedupe fingerprint. Evidence: `release_flow/dashboard.py#Dashboard.schedule`, `release_flow/backlog.py#Backlog.enqueue`. Implication: the file limit belongs on `BudgetConfig` and the attempt record, which lets a resume raise it.
- F-006 ✅ (FR-010): `copilot_factory` gives all 3 roles `request.model`. Evidence: `release_flow/spec_run.py#copilot_factory`. Implication: add `spec_model` and `review_model` to `SpecRequest`; `model` stays the implement model; missing fields fall back to `model` (NFR-003).
- F-007 ✅ (FR-012): `create_session` takes no Fusion tier; `session.set_fusion_tier` applies one before the next turn and returns `pending`. Evidence: `copilot/session.py#CopilotSession.set_fusion_tier`; live call in [probes](sources/probes.md). Implication: encode the choice as `fusion:<tier>`, start the session with model `fusion`, then set the tier before `send_and_wait`.
- F-008 ✅ (FR-015): Fusion sessions emit `session.start` and `session.model_change` with `auto` after `assistant.usage` names the routed model. Evidence: [probes](sources/probes.md). Implication: never record `auto` or `fusion` as a confirmed model.
- F-009 ✅ (FR-014): Spec activity kinds are an allowlist (`SPEC_ACTIVITY_KINDS`), not free-form; `model` and `requested_model` are shared by all sessions and cleared at each iteration start. Evidence: `release_flow/ledger.py#SPEC_ACTIVITY_KINDS`, `RunLedger.restore`. Implication: add role-scoped kinds (`model:spec`, `requested_model:review`) to the allowlist and keep them across iterations. (Corrected during T-007.)
- F-010 ✅ (FR-009): The model field is a datalist input. Evidence: `release_flow/web/index.html` Model label. Implication: replace it with 3 select lists.

## Options

| Option | Pros | Cons | Evidence | Pick |
|---|---|---|---|---|
| File limit on `SpecRequest` | Saved with the request | Immutable; changes the dedupe fingerprint; resume cannot raise it | F-005 | |
| File limit on `BudgetConfig` and attempt | Per attempt; resume can raise it; fits Budget settings | Needs one backlog column | F-005 | ✅ |
| Fusion as model `fusion:<tier>` | One field per session; passes the name check | Encoding to parse | F-007 | ✅ |

## Decisions

- DEC-007: Adopt the existing workspace once for runs that blocked before the `implemented` checkpoint existed (F-004). Tests, review, and approval gates still run. Proposed by the implementer to avoid a second paid agent call; approved by the product owner on 2026-12-18, who agreed that run #1 resumes with a raised limit and its saved candidate is re-checked.

## Ready to plan?

Yes.
