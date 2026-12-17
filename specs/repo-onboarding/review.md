---
spec: repo-onboarding
doc: review
status: draft
---
# Review: Evidence-driven repository onboarding and autonomous evolution

## Verdict

The B-003 blocker is resolved: the contributor-docs trace has no gaps and `dah check --strict` passes. T-010 through T-016 resolved RV-001 through RV-007. AC-001 through AC-027 pass unit tests; draft PR #22 verifies AC-028. Python 3.10 passed 343 tests, clearing B-001 and NFR-004. Q-001 is resolved by DEC-015. Read-only `bossanova/web` onboarding found an unknown validation contract (2/8 checks passed; 6 findings), so SM-001 remains unverified.

## Findings

- RV-001 (T-003, T-007, AC-028) [must]: The `command_conflict` finding copies the target's CI `run:` text verbatim, and `spec_delivery` passes finding text as the authoritative operator request. Fix: keep finding text fixed (advice plus evidence paths) and pass finding detail as fenced untrusted data.
- RV-002 (T-007, AC-020, AC-028) [must]: `deliver` returns the run ID even when `SpecRun.run` returns no PR, so in `human` mode the loop marks items delivered and starts new agent runs without a PR. Fix: return the PR or `None`; on `None` stop with `awaiting approval`, and stop when the backlog transition fails.
- RV-003 (T-001, T-003, AC-001) [must]: Checkout reads follow symlinks outside the target and have no size cap (`/dev/zero` hangs). Fix: one safe-read helper that skips symlinks and non-regular files, keeps the resolved path inside the target, and caps reads.
- RV-004 (T-007, T-009, AC-022) [should]: A `PilotError` or `BudgetLimitError` raised during delivery escapes the loop without a `stop` event, and the CLI wires no budget control. Fix: convert delivery refusals into ledgered stops and add a budget pre-check control.
- RV-005 (T-002, T-003, AC-012) [should]: One control phrase in an untrusted CI line aborts onboarding. Fix: record a rejected built-in finding instead of raising.
- RV-006 (T-008, AC-024) [should]: Every target and loop run shares the ledger `onboarding-loop`, so cycle counts and stop reasons mix across targets. Fix: key the ledger by target state key.
- RV-007 (T-003, T-009, AC-001) [should]: Only the CLI refuses a state directory inside the target. Fix: enforce it in `state_directory`.
- RV-008 (T-005, AC-019) [nit]: Memory entries are not type-checked before reuse.
- RV-009 (T-005, AC-019) [nit]: Only CI parsing is reused for unchanged digests; checks rerun.
- RV-010 (T-006, AC-017) [nit]: Legacy requests infer the harness from `agent` only, not `spec_agent`.
- RV-011 (T-008, AC-024) [resolved by T-019]: Mission Control now has an Onboarding panel and ledger rollups.

## Resolution

| Commit | Fixes | Result |
|---|---|---|
| `b7c706f` | RV-001, T-010 | Fixed: fixed finding text; finding detail fenced as untrusted data |
| `e52fa19` | RV-003, T-011 | Fixed: `checkout_file` skips symlinks and non-regular files; reads capped |
| `1786965` | RV-002, T-012 | Fixed: no PR stops the loop `awaiting approval`; backlog conflict stops |
| `c7de3c4` | RV-004, T-013 | Fixed: delivery refusals become ledgered stops; CLI runtime budget control |
| `e32c544` | RV-005, T-014 | Fixed: rejected built-in findings recorded, assess continues |
| `742d1e7` | RV-006, T-015 | Fixed: ledger ID `onboarding-<target key>` |
| `665d4e1` | RV-007, T-016 | Fixed: `state_directory` refuses state inside the target |
| `ee99312` | T-017 | Fixed: package the logging helper and restore the logging CLI flags required for clean-checkout execution |

## Checks

`pytest tests test_security.py`: 343 passed on Python 3.12. On CPython 3.10.20, the same suite passed all 343 tests using `uv run --locked --extra dev` and the package mirror supplied by the product owner (DEC-014). The repository's dependency configuration and lockfile were unchanged.

Live DAH evidence: run `bdd926c84bf345a69ebb7e09e8d1de7d` generated and validated the contributor-docs candidate (343 passed). After the owner approved a one-review requirement on `main`, the run published [#22](https://github.com/shanepeckham/TheSingularityIsUponUs/pull/22) as a draft without merging it. The PR was merged later. AC-028 is verified.

`dah check --strict` passes after correcting duplicate and dangling references and requirement/task trace links in the separate [onboarding-contributor-docs spec](../onboarding-contributor-docs/). The check still reports advisory target warnings for that draft PRD.

## Decisions

- DEC-014: The product owner supplied a package mirror for the Python 3.10 validation run after the default host failed to serve dependencies.

## Follow-ups

1. Compare the stored profile with applicable `bossanova/web` CI workflows before claiming the SM-001 match. Live delivery was not attempted.
2. Nits RV-008 to RV-010: optional polish, not planned.
