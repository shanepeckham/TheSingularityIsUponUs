# Log: Run Models And Blockers

<!-- One entry per task, newest last:
## YYYY-MM-DD T-001
- Change: ... Checks: `<test>` failed first, then passed; `<command>` passed. Deviation: none or DEC-...
-->

## 2026-12-18 T-001
- Change: the file gate collects every oversized or irregular file, saves a `file_block` checkpoint, and raises `FileSizeError` (code `file_size`). Checks: `test_file_gate_names_every_oversized_or_irregular_file_and_saves_the_block` fails against the old generic error, then passed. Deviation: none.

## 2026-12-18 T-002
- Change: `BudgetConfig.max_file_mib` (default 1, ceiling 10) drives the file gate; each attempt stores `file_mib`; the ledger records the latest `file_check` (limit and refused files) instead of an immutable checkpoint. Checks: dashboard API test rejects 11 MiB and round-trips 5 MiB; legacy limits read 1 MiB; full suite 342 passed. Deviation: file block moved from checkpoint to a `file_check` ledger event because checkpoints cannot change between attempts.

## 2026-12-18 T-003
- Change: when the last stop was the file gate (latest `file_check` refused files, or a pre-change attempt message), resume re-checks and re-tests the saved workspace without a new agent call or iteration. Checks: `test_raised_file_limit_rechecks_saved_work_without_calling_the_agent_again` and `test_run_blocked_before_file_checks_were_recorded_reuses_its_saved_work` passed; full suite 344 passed. Run `8aa2c00a…` meets the legacy condition. Deviation: reuse is limited to file-gate stops so test-failure resumes still re-run the agent.

## 2026-12-18 T-004
- Change: run summaries return `file_block` (files, sizes, limit) and `raise_limit` (smallest whole MiB that fits, up to 10). Advice says to remove or shrink the files, or raise the limit. `resume` is false for file-size blocks. `schedule` refuses a resume that keeps the blocked limit and carries the previous attempt's limit forward when none is given. Legacy blocks are rebuilt once from the saved index (`saved_file_block`) and cached. Checks: 2 new dashboard tests failed first and then passed; full suite 346 passed. Run `8aa2c00a…` now reports the 9.2 MiB `.glb` and offers 10 MiB.

## 2026-12-18 T-005
- Change: a stopped run shows a blocker panel inside the Stage timeline, titled with the blocked stage ("Blocked at Test"). The panel lists each refused file with its size and problem, the next step, and an open "Raise the file size limit to N MiB and resume" form. The blocked stage has an amber outline. The Resume and New run budget forms gain "Max file size (MiB)" (1–10, default 1). Checks: `node --check` passed; dashboard tests 33 passed. A browser check of run `8aa2c00a…` on a temporary dashboard (port 8799, since stopped) showed the panel with `psalidognathus-superbus.glb` at 9.2 MiB and the form preset to 10 MiB; New run showed the field at 1.

## 2026-12-18 T-006
- Change: `SpecRequest` gains `spec_model` and `review_model`. `model_for(role)` falls back to `model`, and `copilot_factory` uses it. `SpecRequest.dumps()` omits unset session models so saved JSON and dedupe keys stay the same for single-model requests. `enqueue`, the dashboard, and `pilot_cli` (`--spec-model`, `--review-model`) accept the new fields and validate them like model names. Checks: `test_each_session_starts_with_its_own_model_and_old_requests_use_one_model` (AC-013, AC-020) passed; full suite 347 passed.

## 2026-12-18 T-007
- Change: a `fusion:<tier>` choice starts the session on `fusion` and awaits `set_fusion_tier(tier)` before the first prompt. If creating the session or setting the tier fails, the run raises `FusionUnavailableError`; the dashboard maps it to code `fusion_unavailable` with advice to prepare a new run with a named model (`new_run` on, `resume` off). SDK activity ignores the `auto`/`fusion` routing labels and records role-scoped `model:<role>`/`requested_model:<role>`, which survive iteration starts. Run summaries return `sessions`, and the run view shows chosen → answered model per session. Preflight checks each session's model. Enqueue accepts only `fusion:standard|high|max`. Deviation: F-009 corrected (allowlist, not free-form). Checks: 3 new spec_run tests and 1 dashboard test passed; full suite 351 passed.

## 2026-12-18 T-008
- Change: New run replaces the free-text Model field with 3 selects: Spec, Implement, and Review session. Each offers Copilot Fusion standard/high/max plus the account's named models, preselected to `fusion:high` (or the dashboard's `--model` when set). Spec shows only for prompt runs and Review only with auto review. "Prepare a new run" prefills each session's saved choice. `/api/setup` returns `fusion` and `default_model`. For runs recorded before per-session models, the implement row falls back to the last unscoped model. Checks: `test_new_run_setup_offers_fusion_tiers_and_account_models_defaulting_to_fusion_high` (AC-012, AC-014, AC-016) passed; dashboard tests 35 passed. A headless Chromium check on a temporary dashboard (port 8799, since stopped) showed 28 options per select (3 Fusion + 25 models), each defaulting to Fusion (high), and the Review select appearing when auto review is checked. Run `8aa2c00a…` shows the implement session answered by `claude-sonnet-5.5`. The integrated browser cached stale basic-auth credentials, so the check used headless Playwright.

## 2026-12-18 T-009
- Change: README documents per-session models (Fusion standard/high/max or a named model, defaulting to Fusion high), the Fusion start failure path, the file size check (1 MiB default, 10 MiB ceiling, raise-and-resume), the blocker beside the stage timeline, and the `--spec-model`/`--review-model` CLI flags. Checks: review of the rendered sections.

## 2026-12-18 T-010
- Change: RV-001: `Dashboard.schedule` now writes a `file_check` event built from the saved index (`FileBlock.tree`) before `start_dashboard_attempt` replaces the legacy failure message, so a dashboard resume reuses the saved work instead of re-checking out and calling the agent again. RV-003: model names starting with "fusion" in any case must exactly match `fusion:standard|high|max`. RV-002: `BudgetConfig` tests for 0 and 11 MiB. Checks: the legacy test now resumes through `Dashboard.schedule`; with the dashboard fix stashed it failed (agent called twice), and with the fix it passed. Full suite 354 passed.
- Deviation (RV-004): T-002, T-003, T-006, T-007 and T-008 recorded only passing runs; their tests were written alongside the code, not run red first. T-010's test was run red first.
