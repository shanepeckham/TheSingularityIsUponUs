---
spec: agentic-sdlc
doc: brd
status: draft
owner:
---
# BRD: Agentic SDLC

## Summary

The product owner needs self-building and self-improving development with
configurable budgets, issue/PR quotas, and human or autonomous operation
(IN-001 through IN-010).

## Problem

The current loop limits iterations, not spend or publication volume (IN-011).
Failed checks can report success and judging happens after optional merge
(IN-012, IN-013). Baseline tests and dependency restoration have drifted
(IN-014, IN-016).

## Stakeholders

| Role          | Interest                          | Decisions                         |
| ------------- | --------------------------------- | --------------------------------- |
| Product owner | Controlled continuous improvement | Budgets, scope, approval policies |

## Objectives

- BO-001 (IN-022, IN-023): Reach 0 budget overruns across at least 10 runs by 2027-03-31, measured from the run ledger.
- BO-002 (IN-022, IN-023): Reach 0 issue or pull request quota overruns across at least 10 runs by 2027-03-31, measured from the run ledger.
- BO-003 (IN-002, IN-022, IN-023): Merge at least 3 self-improvement pull requests with Refs trailers by 2027-03-31, measured from GitHub records.
- BO-004 (IN-012, IN-022, IN-023): Reach 0 releases with failed CI by 2027-03-31, measured from run ledger gate records.

## Scope

In scope: budgets, quotas, selectable oversight, Harness PRD/RPI adoption,
release correctness, and evidence-driven feedback (IN-001 through IN-016).

Out of scope: deployment, arbitrary production changes, unrestricted
self-modification, and a replacement IDE. No input requests these capabilities.

## Requirements

- BR-001 (IN-003, IN-009, BO-001): Budget spend/usage limits must be configurable by the product owner.
- BR-002 (IN-003, IN-010, IN-011, BO-001): Budget execution limits must be configurable by the product owner.
- BR-003 (IN-004, BO-002): The product owner must configure the number of issues raised.
- BR-004 (IN-005, BO-002): The product owner must configure the number of pull requests raised.
- BR-005 (IN-006, BO-003): The product owner must select autonomous operation within granted permissions.
- BR-006 (IN-007, BO-004): The product owner must select a human in the loop for approval checkpoints.
- BR-007 (IN-008, IN-015, BO-003): The product owner must use the Harness PRD and RPI loop for development evidence.
- BR-008 (IN-001, BO-003): The agentic SDLC process must self-build against defined acceptance criteria.
- BR-009 (IN-002, BO-003): The process must prioritize self-improvement from measured outcomes.
- BR-010 (IN-012, IN-013, BO-004): The process must prevent failed CI or failed Operator judging from producing a successful release.
- BR-011 (IN-014, IN-016, BO-004): The process must resolve failing baseline tests and locked dependency restoration before autonomous rollout.
- BR-012 (IN-021, BO-004): The process must require human approval for changes to protected paths in every mode.

## Constraints and Assumptions

- CON-001 (IN-017): Spend is counted in premium requests per run.
- CON-005 (IN-018): Default per-run limits are 100 premium requests, 60 agent calls, 120 minutes, 5 iterations, 5 issues, and 3 pull requests.
- CON-002 (IN-019): The runtime is a Python controller running Copilot SDK sessions that load the Harness plugin.
- CON-003 (IN-020): Autonomous mode never merges without a human.
- CON-004 (IN-015): Plugin instruction budgets do not count runtime spend.

## Risks

Unknown billing data can invalidate spend limits; block admission until
accounting is trustworthy (BR-001). Self-improvement can weaken its own
controls; protect control changes with independent human review (BR-009).

## Open Questions

None open. Earlier questions are resolved by decisions in [research](research.md).

## Decisions

Budget categories, limits, runtime, permissions, and targets follow DEC-001
through DEC-005 in [research](research.md). This BRD is not approved.
