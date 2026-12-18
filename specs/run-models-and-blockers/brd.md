---
spec: run-models-and-blockers
doc: brd
status: draft
owner: Product owner
---
# BRD: Run Models And Blockers

<!-- Business why and what, not how. Every item cites what it derives from: (IN-001, BO-001). -->

## Summary

The operator cannot tell why a run is blocked and cannot choose which model works on each part of a run (IN-001, IN-003). This BRD asks for blockers the operator can act on, a model choice per run session, and Copilot Fusion as the default choice (IN-002, IN-004, IN-005, IN-007).

## Problem

Run "1 more creature" stopped at Test with "Changes must be regular files of at most 1 MiB" (IN-009). The message names no file and no size (IN-011), although one 9656532-byte file caused it (IN-010). The reason appears only in a side panel (IN-012), and the advice is generic (IN-014). The dashboard offers a resume that re-checks the same files (IN-013).

The service offers 25 models (IN-015), but the model field shows no list of choices (IN-016). Spec, implement, and review sessions all use one model (IN-017). Copilot Fusion selects a model automatically (IN-021), but no model list includes it (IN-020).

## Stakeholders

| Role | Interest | Decides |
|---|---|---|
| Product owner and operator | Sees why runs stop; picks models per session | Scope, defaults, limits, approval |

## Objectives

- BO-001 (IN-011, DEC-004): Raise the share of size-blocked runs whose blocker names each failing file, its size, and the limit from 0% to 100% by 2026-12-31.
- BO-002 (IN-017, DEC-004): Raise the number of run sessions with an independent model choice from 1 to 3 by 2026-12-31.
- BO-003 (IN-005, DEC-004): Raise the share of new runs that offer Copilot Fusion from 0% to 100% by 2026-12-31.

## Scope

In scope: blocker clarity for blocked runs, a model choice for each of the 3 sessions, Copilot Fusion with its tiers, and a per-run file size limit.

Out of scope: separate models for research, plan, and implement inside the implement session (IN-006).

## Requirements

- BR-001 (IN-010, IN-011, BO-001): The operator must see which file blocked a run, its size, and the limit it exceeded.
- BR-002 (IN-002, IN-012, BO-001): The operator must see the blocker next to the stage where the run stopped.
- BR-003 (IN-014, BO-001): The operator must get next-step advice that matches the blocker.
- BR-010 (IN-013, BO-001): The operator must not be offered a resume that repeats a check that will fail again.
- BR-004 (IN-003, IN-015, IN-016, BO-002): The operator must choose a model from the models the account can use.
- BR-005 (IN-004, IN-006, BO-002): The operator must choose a model separately for the spec, implement, and review sessions of a run.
- BR-006 (IN-005, IN-019, BO-003): The operator must choose Copilot Fusion and its tier for each session.
- BR-007 (IN-007, BO-003): New runs must default to Copilot Fusion at tier high for the spec, implement, and review sessions.
- BR-008 (IN-021, IN-022, IN-023, BO-002): The operator must see which model actually answered in each session, including under Copilot Fusion.
- BR-009 (IN-008, IN-024, BO-001): The operator must set a per-run maximum file size, defaulting to 1 MiB.

## Constraints and Assumptions

- CON-001 (IN-018): Copilot Fusion is experimental in the SDK and may change or be removed.
- CON-002 (IN-006): A model choice applies to a whole session.
- CON-003 (IN-006): The implement session covers research, plan, implement, and test.
- ASM-001 (IN-021): Copilot Fusion stays available to this account.

## Risks

- RSK-001 (CON-001): An SDK update removes or renames Copilot Fusion; mitigation: show the failure as a blocker and let the operator choose a named model.
- RSK-002 (IN-008): A higher per-run file size limit admits large files into draft PRs; mitigation: keep the 1 MiB default and record the chosen limit with the run.

## Open Questions

None.

## Decisions

- DEC-001 (IN-006): A model choice per session (spec, implement, review), agreed by the product owner on 2026-12-18.
- DEC-002 (IN-007): Copilot Fusion at tier high is the default for all 3 sessions, agreed by the product owner on 2026-12-18.
- DEC-003 (IN-008): Keep the 1 MiB default and add a per-run limit, agreed by the product owner on 2026-12-18.
- DEC-004 (IN-001, IN-004, IN-005): Targets: 100% of size blockers name file, size, and limit; 3 sessions (spec, implement, review) each take their own model instead of 1 shared; 100% of new runs offer Copilot Fusion, up from 0%; all by 2026-12-31. Agreed by the product owner on 2026-12-18.
