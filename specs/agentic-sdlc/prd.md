---
spec: agentic-sdlc
doc: prd
status: draft
owner:
---
# PRD: Agentic SDLC

## Summary

A release controller that builds and improves this repository through the
Harness PRD and RPI loop, within configurable per-run budgets and issue and
pull request quotas, in autonomous or human-in-the-loop mode.

## Problem and Users

The product owner needs bounded, self-building development (BR-001, BR-008).
Today only iterations are capped and failed CI can still report success (BR-010).
A human reviewer needs approval checkpoints before external actions (BR-006).

## Goals and Success Metrics

- SM-001 (BO-001): Budget overruns per run from unmeasured (no run ledger) to = 0 across >= 10 runs by 2027-03-31, measured by run ledger records.
- SM-002 (BO-002): Issue or pull request quota overruns per run from unmeasured (no run ledger) to = 0 across >= 10 runs by 2027-03-31, measured by run ledger records.
- SM-003 (BO-003, IN-024): Merged self-improvement pull requests with Refs trailers from 0 to >= 3 by 2027-03-31, measured by GitHub pull request records.
- SM-004 (BO-004): Releases with failed CI from unmeasured to = 0 by 2027-03-31, measured by run ledger gate records.

## Scope

MVP: every requirement below. Later: monetary spend units, multi-run budget
windows, and unattended merging, which CON-003 excludes. Out of scope: the
exclusions listed in the BRD.

## Requirements

- FR-001 (BR-001, CON-001, CON-005): The controller shall read the budget spend/usage limit in premium requests per run from configuration, defaulting to 100.
- FR-002 (BR-002, CON-005): The controller shall read budget execution limits per run for agent calls, minutes, and iterations from configuration, defaulting to 60, 120, and 5.
- FR-003 (BR-001, BR-002): Before each agent call, the controller shall refuse the call when recorded usage plus its reservation exceeds any budget spend/usage or execution limit.
- FR-004 (CON-001): When the premium requests spent by an agent call cannot be determined, the controller shall admit no further agent calls in that run.
- FR-005 (BR-003, BR-004, CON-005): The controller shall read the number of issues and pull requests raised per run from configuration, defaulting to 5 and 3.
- FR-006 (BR-003): When the configured number of issues raised is reached, the controller shall raise no further issues in that run.
- FR-007 (BR-004): When the configured number of pull requests raised is reached, the controller shall raise no further pull requests in that run.
- FR-008 (BR-001, BR-003, BR-004): The controller shall write each usage record and created issue or pull request identifier to a run ledger before taking the next action.
- FR-009 (BR-001, BR-002, BR-003, BR-004): When a run resumes, the controller shall restore budget usage and the number of issues and pull requests raised from the run ledger.
- FR-010 (BR-005): When autonomous mode is selected, the controller shall create issues and pull requests without approval prompts.
- FR-011 (BR-005, CON-003): When autonomous mode is selected, the controller shall not merge pull requests.
- FR-012 (BR-006): When human-in-the-loop mode is selected, the controller shall pause for recorded human approval before each issue creation, pull request creation, and merge.
- FR-013 (BR-012): When a candidate change modifies a protected path, the controller shall require recorded human approval before publishing it, in every mode.
- FR-014 (BR-007, CON-002): The controller shall run PRD and RPI phases in Copilot SDK sessions that load the Harness plugin agents and skills.
- FR-015 (BR-007): When a session cannot load the Harness PRD and RPI loop, the controller shall stop the run and record the reason.
- FR-016 (BR-008): When a plan task is committed, the controller shall add a Refs trailer naming the spec slug and task ID.
- FR-017 (BR-010): When CI for the candidate commit fails, is missing, or is unknown, the controller shall mark the iteration failed.
- FR-021 (BR-010): The controller shall merge only commits whose CI passed for the same commit.
- FR-018 (BR-010): Before publishing or merging, the controller shall judge the candidate diff and acceptance evidence and block on a failed judgement.
- FR-019 (BR-009): After each run, the controller shall add self-improvement follow-ups from measured outcomes to a persistent backlog, skipping items already present.
- FR-020 (BR-011): Before an autonomous run starts, the controller shall refuse to start unless the locked install and the configured test suite pass.
- US-001 (BR-001, BR-003): As a product owner, I want to set per-run budgets and quotas, so that unattended work cannot exceed what I fund.
- US-002 (BR-006, BR-012): As a human reviewer, I want to approve external actions and protected changes, so that the process cannot weaken its own controls.

## Non-Functional Requirements

- NFR-001 (BR-001, CON-005): Premium requests consumed per run <= the configured limit, default 100, measured by run ledger audit in tests.
- NFR-002 (BR-003, BR-004, CON-005): Issues and pull requests raised in a run with a crash and restart <= the configured numbers, default 5 and 3, measured by a fault-injection test.
- NFR-003 (BR-002, CON-005, DEC-011): Run active time <= the configured limit, default 120 minutes, measured by a controlled-clock test.

## Acceptance Criteria

- AC-001 (FR-001): Given no premium request limit is configured, when a run starts, then the ledger records a limit of 100.
- AC-002 (FR-002): Given no execution limits are configured, when a run starts, then the ledger records 60 agent calls, 120 minutes, and 5 iterations.
- AC-003 (FR-003, NFR-001): Given recorded usage plus a reservation exceeds a limit, when an agent call is requested, then the call is refused and the stop reason names the limit.
- AC-004 (FR-004): Given an agent call returns no usage data, when the next call is requested, then it is refused with reason unknown usage.
- AC-005 (FR-005): Given no quotas are configured, when a run starts, then the ledger records 5 issues and 3 pull requests.
- AC-006 (FR-006): Given the issue quota is reached, when another issue is proposed, then no issue is created and the ledger records the refusal.
- AC-007 (FR-007): Given the pull request quota is reached, when another pull request is proposed, then none is created and the ledger records the refusal.
- AC-008 (FR-008): Given an issue is created, when the controller takes its next action, then the ledger already holds the issue identifier.
- AC-009 (FR-009, NFR-002): Given a run stops after creating a pull request, when it resumes, then no duplicate pull request is created.
- AC-010 (FR-010): Given autonomous mode, when a pull request is admitted by budget and quota, then it is created without an approval prompt.
- AC-011 (FR-011): Given autonomous mode and all gates pass, when the iteration ends, then the pull request remains unmerged.
- AC-012 (FR-012): Given human-in-the-loop mode, when an issue, pull request, or merge is proposed, then nothing happens until an approval is recorded.
- AC-013 (FR-013): Given a change touches a protected path in autonomous mode, when publication is attempted, then it waits for recorded human approval.
- AC-014 (FR-014): Given a PRD phase starts, when the session opens, then the ledger records the loaded Harness agents and skills.
- AC-015 (FR-015): Given the Harness plugin path is invalid, when a session opens, then the run stops with a recorded load failure.
- AC-016 (FR-016): Given a plan task is committed, when the commit is inspected, then its Refs trailer names that spec and task.
- AC-017 (FR-017): Given CI fails or reports no status, when the iteration is evaluated, then it is marked failed.
- AC-023 (FR-021): Given CI passed for an older commit only, when merge is attempted for the newer commit, then no merge occurs.
- AC-018 (FR-018): Given the judge fails a candidate, when publication is attempted, then no pull request is created or merged.
- AC-019 (FR-019): Given a follow-up already exists in the backlog, when the same follow-up is judged again, then the backlog count is unchanged.
- AC-020 (FR-020): Given the configured suite has a failing test, when an autonomous run is requested, then the run does not start.
- AC-021 (US-001, NFR-003): Given limits are configured, when a run exhausts any limit, then it stops and reports which limit stopped it.
- AC-022 (US-002): Given human-in-the-loop mode, when a reviewer rejects an action, then the action is skipped and the rejection is recorded.

## Risks and Dependencies

- RSK-001 (FR-014): Child SDK sessions may not discover the plugin; mitigation: run an integration spike before dependent tasks.
- RSK-002 (FR-004): The SDK may not report premium request usage per call; mitigation: treat it as unknown usage and stop admission.

Dependencies: Copilot SDK, GitHub API access, and the supplied Harness plugin.

## Open Questions

None.

## Decisions

Limits, runtime, permissions, and targets follow DEC-002 through DEC-005 in
[research](research.md). DEC-011 in [plan](plan.md), decided by the owner, defines
active time as recorded agent-call time from earlier attempts plus the current
attempt; queueing, approval waits, and restarts do not count. This PRD is not approved.
