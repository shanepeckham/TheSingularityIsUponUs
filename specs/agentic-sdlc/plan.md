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
flushed before each external action (F-001). Run tests with
`uv run pytest` after T-001 restores the locked install.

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
- [ ] T-011 (FR-016, AC-016): Commits for plan tasks carry `Refs: <slug>/T-###`. Files: `release_flow/core.py`, `tests/test_core.py`. Verify: `uv run pytest tests/test_core.py -q`. Depends: T-010.
- [ ] T-012 (FR-019, AC-019): A persistent backlog replaces prompt rotation and skips duplicate follow-ups. Files: `release_flow/backlog.py`, `release_flow/core.py`, `tests/test_backlog.py`. Verify: `uv run pytest tests/test_backlog.py -q`. Depends: T-003, T-007.
- [ ] T-013 (FR-020, AC-020): Autonomous runs refuse to start unless the locked install and configured suite pass. Files: `release_flow/core.py`, `release_flow/cli.py`, `tests/test_core.py`. Verify: `uv run pytest tests/test_core.py -q`. Depends: T-001, T-008.

## Deferred

- Success metrics SM-001 through SM-004 (measured from live runs after rollout; product owner).
- Workspace isolation replacing hard reset (F-004; not a PRD requirement; next loop via quick lane).

## Decisions

- DEC-006 (user): Reserve 1.0 premium-request unit before each agent call, then settle against SDK-reported actual usage. If one call exceeds the cap, record the overrun and stop; a single-call overrun remains possible. Missing telemetry blocks further agent calls.
- DEC-007 (user): Use repository-relative POSIX glob patterns for protected paths, with defaults `release_flow/**`, `.github/workflows/**`, `dah.json`, `specs/**/state.json`, `pyproject.toml`, and `uv.lock`.

## Risks

Inherited RSK-001 is mitigated by starting T-010 with a spike that stops on
failure. Inherited RSK-002 is mitigated by T-004 treating missing usage as
unknown; DEC-006 explicitly accepts possible single-call overrun. Tasks editing
protected paths (T-001, T-002, T-009) need human review.

## Critique

All 21 FRs, both USs, and all three NFRs map to tasks. Every task has a
targeted test command. Simplification: budgets, quotas, and approvals share one
ledger instead of separate stores. Fix applied: FR-020 split into baseline
restoration (T-001) and the run preflight (T-013).
