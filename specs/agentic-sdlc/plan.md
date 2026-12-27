---
spec: agentic-sdlc
doc: plan
status: draft
---
# Plan: Agentic SDLC

## Approach

Keep the Python controller and GitHub adapter. Add controller-owned budget,
quota, approval, and ledger modules, then bridge Harness PRD/RPI sessions
(DEC-003). Gates come first: fix the baseline and fail-closed CI and judging
before admitting any autonomous work (F-002, F-003, F-005, F-008). Budgets
count premium requests per run with execution caps (DEC-001, DEC-002).
Autonomous mode publishes but never merges; protected paths always need a
human (DEC-004). The ledger is append-only JSON Lines under `.release-flow/`,
flushed before each external action (F-001). DEC-008 limits unattended work to
one internal Markdown proposal per run, with no tool-capable agent in the
publisher. Verify with the locked command used by the GitHub workflow.

## Tasks

- [x] T-001 (FR-020, AC-020): Locked install and the configured suite pass; model separation raises as the README states; the stale `test_security.py` imports `release_flow`. Files: `uv.lock`, `release_flow/config.py`, `release_flow/judge.py`, `test_security.py`. Verify: `uv sync --locked --extra dev && uv run pytest tests test_security.py -q`.
- [x] T-002 (FR-001, FR-002, FR-005, AC-001, AC-002, AC-005): A budget section in configuration and CLI flags sets per-run limits with defaults 100, 60, 120, 5, 5, and 3. Files: `release_flow/config.py`, `release_flow/cli.py`, `release_flow/__init__.py`, `tests/test_config.py`, `README.md`. Verify: `uv run pytest tests/test_config.py -q`. Depends: T-001.
- [x] T-003 (FR-008, FR-009, NFR-002, AC-008, AC-009): A run ledger records usage, issues, pull requests, and approvals before the next action, and restores them on resume. Files: `release_flow/ledger.py`, `tests/test_ledger.py`. Verify: `uv run pytest tests/test_ledger.py -q`. Depends: T-001.
- [x] T-004 (FR-003, FR-004, US-001, NFR-001, NFR-003, AC-003, AC-004, AC-021): A shared budget gate reserves 1.0 premium-request unit per agent call, settles fractional usage from SDK events, blocks over-limit or unknown usage, and enforces runtime and iteration caps. Files: `.gitignore`, `README.md`, `release_flow/__init__.py`, `release_flow/budget.py`, `release_flow/config.py`, `release_flow/core.py`, `release_flow/judge.py`, `release_flow/ledger.py`, `tests/test_budget.py`, `tests/test_core.py`, `tests/test_ledger.py`. Verify: `uv run pytest tests/test_budget.py -q`. Depends: T-002, T-003.
- [x] T-005 (FR-006, FR-007, AC-006, AC-007): Issue and pull request creation reserve quota before GitHub requests, stop at configured limits, and persist refusals. Interrupted requests stay reserved; confirmed 4xx rejections release their slots. Files: `release_flow/budget.py`, `release_flow/core.py`, `release_flow/ledger.py`, `tests/test_budget.py`, `tests/test_core.py`, `tests/test_ledger.py`, `README.md`. Verify: `uv run --no-sync pytest tests/test_core.py tests/test_budget.py tests/test_ledger.py -q`. Depends: T-004.
- [x] T-006 (FR-017, FR-021, AC-017, AC-023): Failed, missing, or unknown CI fails the iteration; merge requires passing CI on the same head SHA and GitHub's explicit `merged` flag. Files: `README.md`, `release_flow/cli.py`, `release_flow/core.py`, `tests/test_core.py`. Verify: `.venv/bin/pytest tests/test_core.py -q`. Depends: T-001.
- [x] T-007 (FR-018, AC-018): The Operator judges the diff, file list, and test evidence before publication; a non-PASS judgement blocks publication. Files: `README.md`, `operator_prompts/judge.md`, `release_flow/config.py`, `release_flow/core.py`, `release_flow/judge.py`, `tests/test_core.py`, `tests/test_operator.py`. Verify: `.venv/bin/pytest tests/test_operator.py tests/test_core.py -q`. Depends: T-006.
- [x] T-008 (FR-010, FR-011, FR-012, US-002, AC-010, AC-011, AC-012, AC-022): An approval policy with `autonomous` and `human` modes gates issues, pull requests, and merges; decisions persist in the ledger. Files: `README.md`, `release_flow/approval.py`, `release_flow/config.py`, `release_flow/core.py`, `release_flow/cli.py`, `tests/test_approval.py`, `tests/test_config.py`, `tests/test_core.py`. Verify: `.venv/bin/pytest tests/test_approval.py tests/test_config.py tests/test_core.py -q`. Depends: T-003, T-005.
- [x] T-009 (FR-013, AC-013): Changes touching configured protected paths wait for recorded human approval in every mode. Built-in repository-relative glob patterns cover controller code, workflows, Harness configuration, spec state, and packaging; additional patterns are configurable. Files: `README.md`, `release_flow/approval.py`, `release_flow/config.py`, `release_flow/core.py`, `tests/test_approval.py`, `tests/test_core.py`. Verify: `.venv/bin/pytest tests/test_approval.py tests/test_core.py tests/test_config.py -q`. Depends: T-008.
- [x] T-010 (FR-014, FR-015, AC-014, AC-015): SDK sessions load Harness agents and skills from a configured plugin path, record them, and stop the run on load failure. Files: `.env.example`, `README.md`, `release_flow/cli.py`, `release_flow/config.py`, `release_flow/core.py`, `release_flow/harness.py`, `release_flow/ledger.py`, `tests/test_config.py`, `tests/test_core.py`, `tests/test_harness.py`, `tests/test_ledger.py`. Verify: `.venv/bin/pytest tests/test_harness.py tests/test_core.py tests/test_config.py tests/test_ledger.py -q`; live SDK spike deferred under F-009. Depends: T-004.
- [x] T-011 (FR-016, AC-016): Bind the same DAH task and run ID to pilot intake, commit trailers, ledger, and draft evidence. Verify: `pytest tests/test_core.py tests/test_pilot.py`. Depends: T-010.
- [x] T-012 (FR-019, AC-019, AC-009): Deduplicate and persist follow-ups; restore candidate-bound pilot decisions and observe uncertain draft creation without a second create. Verify: `pytest tests/test_backlog.py tests/test_ledger.py tests/test_pilot.py`. Depends: T-003, T-007.
- [x] T-013 (FR-020, AC-020): Before unattended preparation or publication, require the locked preflight on the protected base and the effective GitHub checks and review rules. Verify: the workflow command and fail-closed pilot tests. Depends: T-001, T-008.
- [x] T-014 (AC-011, F-004, DEC-008): Isolate the source checkout and limit the default-off pilot to internal Markdown drafts, with human merge, a persistent pause, and baseline reporting. Verify: `pytest tests/test_pilot.py`. Depends: T-011, T-012, T-013.
- [x] T-015 (AC-012, AC-020, DEC-009): Add a local docs-pilot dashboard for configuring proposals and limits, running or pausing work, and viewing evidence and decisions. Verify: `pytest tests/test_dashboard.py`. Depends: T-014.
- [x] T-016 (AC-012, DEC-009): Fix same-origin dashboard form submissions and expose explicit target-repository selection. Verify: `pytest tests/test_dashboard.py tests/test_pilot_cli.py`. Depends: T-015.
- [x] T-017 (AC-010, AC-011, AC-012, AC-016, AC-021, DEC-010): Start a full DAH RPI run from a spec document in any local target checkout, in an isolated clone, limited to owner-chosen paths, gated by the owner's test command and approval mode, and published as one draft PR. Verify: `pytest tests/test_spec_run.py tests/test_dashboard.py tests/test_pilot_cli.py`. Depends: T-014, T-015.
- [x] T-018 (AC-009, DEC-008, DEC-010): Show pause and activity per dashboard lane; reject paused starts without blocking reconciliation. Verify: `pytest tests/test_dashboard.py tests/test_spec_run.py tests/test_pilot.py`. Depends: T-017.
- [x] T-019 (AC-009, DEC-010): Show live worker outcomes and saved execution evidence. Verify: `pytest tests/test_dashboard.py`. Depends: T-018.
- [x] T-020 (NFR-003, AC-021, DEC-011): Count only active runtime against the runtime cap, and show one state-aware spec-lane pause toggle. Verify: `pytest tests/test_budget.py tests/test_dashboard.py`. Depends: T-004, T-019.
- [x] T-021 (AC-014, DEC-010): Start spec sessions with a compatible Copilot CLI. Verify: `pytest tests/test_spec_run.py` and a local handshake. Depends: T-017.
- [x] T-022 (FR-014, DEC-010): Show saved spec-run steps, model and subagent events in live dashboard cards. Verify: spec-run and dashboard tests. Depends: T-019, T-021.
- [x] T-023 (FR-004, AC-004): Show unresolved usage on spec cards and refuse retries before scheduling. Verify: dashboard, budget, and spec-run tests. Depends: T-022.
- [x] T-024 (FR-004, FR-009, DEC-012): Record verified spend or queue a linked replacement from a usage-blocked spec run. Verify: spec-run, dashboard, ledger and budget tests. Depends: T-023.
- [x] T-025 (FR-014, AC-012, DEC-009, DEC-010): Show each spec run's stage graph and a per-phase conversation from a bounded, redacted session transcript; pick and preview a target-repo spec before queuing or starting it. Verify: spec-run and dashboard tests; HTTP render smoke check. Depends: T-024.
- [ ] T-026 (AC-010, AC-011, AC-012, AC-013, AC-017, AC-018, AC-022, AC-023): Gate draft publication on candidate-bound review and protected-path approval; require separate human merge approval and passing exact-head CI. Verify: `python3 -m pytest -q tests/test_spec_run.py tests/test_dashboard.py tests/test_pilot_cli.py`.
- [ ] T-027 (AC-014, AC-015, AC-016, AC-019, AC-020): Require autonomous locked base validation, record SDK load failures and deduplicated outcome follow-ups, and put newly completed task IDs in candidate commit trailers. Verify: `python3 -m pytest -q`.
- [x] T-028 (FR-001, FR-002, FR-008, AC-016, AC-021): Recover the tested repair candidate's immutable budget and deadline safeguards; resolve lazy GitHub fields within the deadline and bound SQLite pause checks. Verify: `.venv/bin/python -m pytest -q tests/test_budget.py tests/test_ledger.py tests/test_pilot.py tests/test_core.py`.
- [x] T-029 (FR-016, FR-018, FR-019, AC-016, AC-018, AC-019): Separate controller publication checks from code review; verify planned trailers locally before publication, bound repair chains and cumulative usage, and expose escalation and repair progress without overriding failed reviews. Verify: `.venv/bin/python -m pytest -q tests/test_spec_run.py tests/test_dashboard.py`.
- [x] T-030 (FR-016, FR-019, AC-016, AC-018, DEC-015): Record structured blockages and human/policy decisions before execution; display them in the spec with actionable options and an audit appendix; group linked attempts and automatically continue eligible repairs within saved limits. Edits create immutable linked spec revisions; failed tests/reviews, unknown usage, protected paths and merge approvals remain gates. Verify: `.venv/bin/python -m pytest -q tests/test_ledger.py tests/test_spec_run.py tests/test_dashboard.py`.

## Deferred

- Success metrics SM-001 through SM-004 (measured from live runs after rollout; product owner).
- Pilot rollout and live measurements: owner verifies the ruleset, separate reviewer, and a complete locked environment before enabling the pilot. Agent-side sandboxing and repair loops are not in the pilot.

## Decisions

- DEC-006 (user): Reserve 1.0 premium-request unit before each agent call, then settle against SDK-reported actual usage. If one call exceeds the cap, record the overrun and stop; a single-call overrun remains possible. Missing telemetry blocks further agent calls.
- DEC-007 (user): Use repository-relative POSIX glob patterns for protected paths, with defaults `release_flow/**`, `.github/workflows/**`, `dah.json`, `specs/**/state.json`, `pyproject.toml`, and `uv.lock`.
- DEC-008 (user): Bring F-004 forward, require locked CI and code-owner review, and pilot internal documentation drafts only. Keep merge human-owned, add an owner pause, and measure review wait, first-pass CI, rework, and premium requests per accepted PR before widening scope. Implementation: accept a DAH or human Markdown proposal as data; do not run a shell-capable agent in the unattended publisher.
- DEC-009 (user): Build a local browser dashboard for the docs pilot only. Stop pauses new work and publication without cancelling an in-flight GitHub request.
- DEC-010 (user): Add a spec-run lane: point at a spec document in a local target repository and run full DAH RPI through to a draft PR. Choose human or autonomous approval per run; set allowed paths and the test command per run in the dashboard or CLI; sending target code and spec context to the Copilot SDK model is accepted. Merge stays human-owned.
- DEC-011 (decided by owner @shanepeckham, 2026-12-16; NFR-003 updated): The runtime cap (NFR-003) counts active time only. That means recorded agent-call time from earlier attempts plus the current attempt. Queueing, approval waits, and restarts do not count, because wall-clock time from the first ledger event exhausted a resumed run.
- DEC-012 (owner, 2026-12-16): Unblock the same run only with verified usage. If usage cannot be verified, explicitly re-submit as a linked new run with a new budget.
- DEC-013 (owner-delegated, 2026-12-26): Stop after three linked repair attempts by default; permit an explicit per-request limit from zero to twenty. Stop earlier after two unchanged product candidates. Repairs share the original request/runtime ceilings; unknown ancestor usage requires reconciliation, not a new allowance.
- DEC-014 (owner-delegated, 2026-12-26): Code review must not require a not-yet-created publication commit or reject unrelated historical trace gaps. Tasks marked complete mean implementation and tests are complete. The controller independently derives and verifies the intended trailers before creating any GitHub object, then verifies the returned commit message.
- DEC-015 (owner, 2026-12-26): Implement spec-visible blocker cards with Change, Approve and Reject options, a complete decision audit, and minimal intervention in autonomous mode. Keep existing isolated attempts internally, reuse the append-only ledger, and never approve failing code or mutate a frozen spec. Automatic actions are limited to saved policy; requirement changes remain explicit human decisions.
- DEC-016 (owner, 2026-12-27): After the disclosed historical DAH gate failures, explicitly requested committing, pushing and opening a PR to close this implementation line. Publish the scoped tested changes with those failures disclosed; leave unrelated specs and historical evidence unchanged. Merge remains human-owned.

## Risks

Inherited RSK-001 is mitigated by starting T-010 with a spike that stops on
failure. Inherited RSK-002 is mitigated by T-004 treating missing usage as
unknown; DEC-006 explicitly accepts possible single-call overrun. Tasks editing
protected paths (T-001, T-002, T-009) need human review.

## Critique

This pass adds resume-path coverage: queue-time checks alone cannot invalidate old unattended merge requests, and publication approval is not merge approval. Preserve existing hard-denied paths. Record pre-existing strict-check errors and live rollout evidence separately.

All 21 FRs, both USs, and all three NFRs map to tasks. Every task has a
targeted test command. Simplification: budgets, quotas, and approvals share one
ledger instead of separate stores. Fix applied: FR-020 split into baseline
restoration (T-001) and the run preflight (T-013).
