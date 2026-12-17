---
spec: repo-onboarding
doc: brd
status: draft
owner:
---
# BRD: Evidence-Driven Repository Onboarding and Autonomous Evolution

## Summary

The product owner wants to point Release Flow at a repository and have it build itself through the DAH harness, or a future harness, following best practices (IN-001, IN-002, IN-003). This initiative covers every roadmap item from the assessment, starting with read-only onboarding (IN-004, IN-005, IN-006, IN-021).

## Problem

Release Flow guesses a target's validation command from test file names and does not read CI (IN-010). For Agentaeology it suggested pytest while CI runs unittest and a policy script (IN-007, IN-008). Singularity CI uses `uv run --locked`, which discovery also misses (IN-029). Discovery also counted a nested project's tests as the main project's (IN-009). Owners must correct these suggested defaults by hand (IN-011). Harness choice depends on an agent-name prefix (IN-012). Operator assessments carry no evidence citations (IN-013). Agentaeology already validates evidence, claims, specialist outputs, and memory (IN-014 through IN-018), but it needs Python 3.11 while Release Flow supports 3.10 (IN-019).

## Stakeholders

| Role | Interest | Decides |
|---|---|---|
| Product owner | Self-building repositories under control | Scope, targets, pilot repositories, approvals |
| Target repository owner | Correct, unmodified onboarding of their code | Approval of discovered commands and changes |

## Objectives

- BO-001 (IN-022, IN-023, IN-028): Raise validation contracts that match CI from 0 of 2 inspected to 3 of 3 pilot repositories by 2027-03-31. Measure by comparing onboarding output with each repository's CI commands.
- BO-002 (IN-024): Hold modifications to any target checkout at 0 across all onboarding runs through 2027-03-31. Measure by comparing checkout state before and after each run.
- BO-003 (IN-013, IN-025): Raise onboarding findings that cite at least one hashed evidence item from 0 citations to 100% by 2027-03-31. Measure from stored onboarding results.
- BO-004 (IN-026): Deliver at least 1 Singularity draft PR from an onboarding-generated backlog item through the DAH adapter by 2027-03-31. Measure from the run ledger and GitHub records.

## Scope

In scope: every roadmap item (IN-021): evidence-backed discovery and baseline, a harness-neutral lifecycle with a DAH adapter, validated specialist findings, an evidence-backed backlog, repository and outcome memory, a bounded improvement loop, additional harness adapters, and observability.

Out of scope: merging the Agentaeology repository or its reverse-engineering specialists (IN-019); executing target code during discovery (IN-006); merging without the approval rules that already govern Release Flow.

## Requirements

- BR-001 (IN-006, IN-024, BO-002): Onboarding must be read-only and make no modifications to the target checkout.
- BR-002 (IN-010, IN-030, BO-001): Onboarding must read the target's CI workflows to find the commands that validate it.
- BR-003 (IN-009, BO-001): Onboarding must separate each nested project that has its own `pyproject.toml` or other manifest, and count its test files apart.
- BR-004 (IN-011, BO-002): The target repository owner must confirm discovered commands before Release Flow runs them.
- BR-005 (IN-007, IN-028, BO-001): Onboarding must report when a suggested command differs from the CI validation command.
- BR-006 (IN-014, IN-015, IN-025, BO-003): Every onboarding finding must cite evidence IDs that carry a SHA-256 digest and are marked untrusted.
- BR-007 (IN-016, BO-003): Findings that lack evidence or resemble control directives must be rejected.
- BR-008 (IN-017, IN-032, BO-003): Specialist assessments must be validated before they inform other work.
- BR-009 (IN-003, BO-003): Onboarding must assess the target against named engineering best practices.
- BR-010 (IN-033, BO-004): The product owner must receive a prioritized backlog derived from validated findings.
- BR-011 (IN-002, IN-031, BO-004): The product owner must select the harness that delivers a backlog item, with DAH available first.
- BR-012 (IN-002, IN-012, IN-036, BO-004): Release Flow must run the dah harness and others in the future through one lifecycle, not an agent-name prefix.
- BR-013 (IN-018, IN-034, BO-003): Release Flow must keep repository memory across runs and skip unchanged evidence by hash.
- BR-014 (IN-034, BO-004): Release Flow must keep outcome memory: whether each delivered change met its objective.
- BR-015 (IN-035, BO-004): Release Flow must run a bounded continuous improvement loop: onboard, deliver, then reassess.
- BR-016 (IN-037, BO-004): The product owner must have observability of onboarding and loop progress.
- BR-017 (IN-001, IN-026, BO-004): Release Flow must point the same onboarding process at its own repo to self build.

## Constraints and Assumptions

- CON-001 (IN-019): Release Flow must keep Python 3.10 support, so it cannot depend on the Agentaeology package directly.
- CON-002 (IN-020): The initiative runs in DAH auto mode.
- CON-003 (IN-020): Requirement approvals stay human in auto mode.
- CON-004 (IN-027): The non-Python pilot repository is a configurable placeholder until the product owner names it.
- ASM-001 (IN-002, IN-012): The second harness adapter will be the existing generic installed-plugin agent path; the product owner may name others later.
- ASM-002 (IN-001, IN-021): Existing budget, quota, approval, and protected-path controls from the agentic-sdlc initiative govern every run here.

## Risks

- RSK-001 (BR-004): A discovered command could run untrusted target code; mitigation: require owner confirmation and use the existing restricted test environment.
- RSK-002 (BR-017): Self-building could weaken its own controls; mitigation: keep protected-path human approval for control changes.
- RSK-003 (BR-006): Model output could be presented as evidence; mitigation: keep evidence collection deterministic and treat model output as claims only.

## Open Questions

- Q-001 (IN-027): Which non-Python repository or standalone subproject is the third pilot; owner: product owner.

## Decisions

- DEC-001 (IN-021): All roadmap items are in this initiative, agreed by the product owner on 2026-12-16.
- DEC-002 (IN-022, IN-024, IN-025, IN-026): Objective targets and the 2027-03-31 date, agreed by the product owner on 2026-12-16.
- DEC-003 (IN-027): The third pilot repository is an environment placeholder, agreed by the product owner on 2026-12-16.
- DEC-015 (IN-042, Q-001): The product owner selected `/Users/shanepeckham/sources/bossanova/web` as the TypeScript-only third-pilot target on 2026-12-17; the Python repository root is not the pilot target.
