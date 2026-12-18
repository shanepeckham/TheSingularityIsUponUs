---
spec: run-models-and-blockers
doc: review
status: draft
---
# Review: Run blockers and per-session models

## Verdict

Complete. An independent review of commits `b5b4ee0` to `4c7597a` returned Iterate, with one major finding (RV-001) and three minor ones. T-010 (`63515c4`) fixes RV-001 to RV-003, and the log records the RV-004 deviation. AC-001 to AC-020 pass: unit tests prove the server-side behavior, and the logged browser checks prove the UI parts of AC-002, AC-003, AC-012, AC-014 and AC-016.

## Findings

- RV-001 (T-003, FR-007, AC-008) [must]: A dashboard resume of a run blocked before file checks were recorded never reused its saved work. `start_dashboard_attempt` replaces the attempt row, which erases the legacy failure message, so the runner checked out again and called the agent again. Fix: `Dashboard.schedule` saves the block as a `file_check` built from the saved index before the new attempt starts. Resolved in T-010; the test now resumes through `Dashboard.schedule` and failed before the fix.
- RV-002 (T-002, NFR-002, AC-011) [should]: Only the dashboard API tested the 10 MiB ceiling. Fix: `BudgetConfig` tests for 0 and 11 MiB. Resolved in T-010.
- RV-003 (T-007, FR-011, FR-012) [should]: A Fusion choice in another case, such as `Fusion:high`, was accepted as a named model with no tier set. Fix: names starting with "fusion" in any case must exactly match a Fusion choice. Resolved in T-010.
- RV-004 (T-002, T-003, T-006, T-007, T-008) [should]: The log recorded only passing test runs for these tasks. Fix: deviation recorded in `log.md` under T-010.

## Checks

`.venv/bin/python -m pytest -q`: 354 passed on Python 3.15.2 · `dah check --strict` · browser checks of run `8aa2c00a…` (blocker panel at Test, raise-to-10-MiB form) and New run (3 session selects, 28 options each, Fusion high preselected) · AC verified: AC-001 to AC-020.

## Follow-ups

1. (RV-001) Restart the dashboard on port 8766, then resume run `8aa2c00a…` with a 10 MiB limit. It re-tests the saved candidate without a new agent call (DEC-007, which the product owner should review).
2. (RV-003) Copilot Fusion is experimental in SDK 1.0.35. Recheck `set_fusion_tier` after each SDK upgrade (inherited RSK-001).
