---
spec: repo-onboarding
doc: review
status: draft
---
# Review: Evidence-driven repository onboarding and autonomous evolution

## Verdict

Blocked. Fix loop T-010 to T-016 resolved RV-001 to RV-007, and AC-001 to AC-027 pass at unit level. AC-028 stays unverified until the owner approves a live DAH draft-PR run (B-002). Python 3.10 tests are still not run (B-001).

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
- RV-011 (T-008, AC-024) [nit]: The dashboard has the onboarding API but no panel.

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

## Checks

`pytest tests test_security.py` 343 passed on Python 3.12 after T-016 · Python 3.10 grammar parse of changed modules passed · Python 3.10 pytest not run (B-001) · AC verified: AC-001 to AC-027 · AC-028 not verified.

## Follow-ups

1. (B-002, AC-028, SM-004) Live DAH draft-PR run on a pilot target; needs owner approval.
2. (B-001) Run the suite on Python 3.10 once the package index is reachable.
3. (Q-001) Name the third pilot repository (product owner).
4. Nits RV-008 to RV-011: optional polish, not planned.
