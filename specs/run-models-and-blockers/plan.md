---
spec: run-models-and-blockers
doc: plan
status: draft
---
# Plan: Run Models And Blockers

## Approach

The file gate collects every failing entry against a per-attempt limit and saves the details as a `file_block` checkpoint (F-001, F-002, F-005). The implement step checkpoints its post-agent tree, so a resume with a raised limit re-checks the saved candidate without a second agent call (F-003, DEC-006, DEC-007). Each session gets its own model; Copilot Fusion is encoded as `fusion:<tier>` and applied before the first prompt (F-006, F-007, DEC-001, DEC-002). Routing labels are never recorded as confirmed models (F-008, F-009).

## Tasks

- [x] T-001 (FR-001, AC-001): The file gate reports every failing path with size, type, and limit, saved as a `file_block` checkpoint, with error code `file_size`. Files: `release_flow/spec_run.py`, `release_flow/dashboard_api.py`, `tests/test_spec_run.py`. Verify: `.venv/bin/python -m pytest tests/test_spec_run.py -q`.
- [x] T-002 (FR-008, NFR-001, NFR-002, AC-009, AC-010, AC-011): Each attempt carries a file size limit (default 1 MiB, ceiling 10 MiB) that the gate uses and the ledger records. Files: `release_flow/config.py`, `release_flow/backlog.py`, `release_flow/dashboard.py`, `release_flow/spec_run.py`, tests. Verify: `.venv/bin/python -m pytest tests/test_config.py tests/test_backlog.py tests/test_dashboard.py tests/test_spec_run.py -q`. Depends: T-001.
- [x] T-003 (FR-007, AC-008): A resumed run whose agent already finished re-checks the saved workspace instead of calling the agent again, including runs blocked before this change. Files: `release_flow/spec_run.py`, `tests/test_spec_run.py`. Verify: `.venv/bin/python -m pytest tests/test_spec_run.py -q`. Depends: T-002.
- [x] T-004 (FR-002, FR-004, FR-005, FR-006, US-001, AC-002, AC-004, AC-005, AC-006, AC-007): The run API returns block details, matching advice, no same-limit resume, and a raise-limit offer when every file fits under 10 MiB. Files: `release_flow/dashboard_api.py`, `release_flow/dashboard.py`, `tests/test_dashboard.py`. Verify: `.venv/bin/python -m pytest tests/test_dashboard.py -q`. Depends: T-003.
- [x] T-005 (FR-003, FR-006, AC-003): The run page shows the blocker beside the stage timeline, with a raise-limit-and-resume form; Budget settings include the file size limit. Files: `release_flow/web/mission-control.js`, `release_flow/web/index.html`, `release_flow/web/mission-control.css`, `tests/test_dashboard.py`. Verify: `.venv/bin/python -m pytest tests/test_dashboard.py -q` and a browser check of run `8aa2c00a…`. Depends: T-004.
- [x] T-006 (FR-010, US-002, NFR-003, AC-013, AC-020): Spec, implement, and review sessions each start with their own saved model; legacy requests apply their one model to all 3. Files: `release_flow/spec_run.py`, `release_flow/dashboard.py`, `release_flow/pilot_cli.py`, `tests/test_spec_run.py`. Verify: `.venv/bin/python -m pytest tests/test_spec_run.py tests/test_pilot_cli.py -q`.
- [x] T-007 (FR-012, FR-014, FR-015, FR-016, AC-015, AC-017, AC-018, AC-019): Fusion sessions start on `fusion` with the tier set before the first prompt; each session records its requested and routed model; a Fusion start failure blocks with named-model advice. Files: `release_flow/spec_run.py`, `release_flow/dashboard_api.py`, `release_flow/web/mission-control.js`, `tests/test_spec_run.py`, `tests/test_dashboard.py`. Verify: `.venv/bin/python -m pytest tests/test_spec_run.py tests/test_dashboard.py -q`. Depends: T-006.
- [x] T-008 (FR-009, FR-011, FR-013, AC-012, AC-014, AC-016): New run offers 3 model lists with the account's models and Fusion standard, high, and max, preselected to Fusion high. Files: `release_flow/web/index.html`, `release_flow/web/mission-control.js`, `release_flow/dashboard_api.py`, `tests/test_dashboard.py`. Verify: `.venv/bin/python -m pytest tests/test_dashboard.py -q` and a browser check of New run. Depends: T-007.
- [x] T-009 (FR-011, FR-013): README documents per-session models, Fusion tiers, and the per-run file size limit. Files: `README.md`. Verify: review. Depends: T-008.
- [x] T-010 (FR-007, NFR-002, FR-011, AC-008, AC-011): Review fixes RV-001 to RV-003. A dashboard resume of a legacy file-blocked run saves the block as a `file_check` before the new attempt overwrites the message; Fusion choices are matched case-insensitively; `BudgetConfig` rejects 0 and 11 MiB. Files: `release_flow/dashboard.py`, `release_flow/spec_run.py`, `tests/test_spec_run.py`, `tests/test_config.py`. Verify: `.venv/bin/python -m pytest -q`.

## Deferred

None.

## Risks

- Inherited RSK-001 (Fusion API changes in a later SDK) is handled by FR-016, which turns a start failure into a blocker with named-model advice.
- RSK-003: Adopting a pre-change workspace (DEC-007) could accept edits made after the block; mitigation: tests, review, and approval gates still run before publication.

## Critique

All FR, US, and NFR items map to T-001 to T-009. Each task has a test command; T-005 and T-008 also need a browser check. Simplest path: the limit rides on the existing per-attempt budget instead of a new request field, and Fusion reuses the `model` field encoding instead of a parallel tier field.
