---
spec: run-models-and-blockers
doc: prd
status: draft
owner: Product owner
---
# PRD: Run Models And Blockers

## Summary

Release Flow shows the operator exactly why a run is blocked and what to do next. Each run gets its own model choice for the spec, implement, and review sessions, with Copilot Fusion at tier high as the default. Each run also carries its own maximum file size.

## Problem and Users

The operator is the product owner running Release Flow from the dashboard. A blocked run shows a generic reason in a side panel, with no file, size, or limit (BR-001, BR-002). The dashboard then suggests a resume that fails the same way (BR-010). The operator cannot pick from the available models or choose one per session (BR-004, BR-005), and cannot choose Copilot Fusion (BR-006).

## Goals and Success Metrics

- SM-001 (BO-001): Share of size-blocked runs whose blocker names each failing file, its size, and the limit, from 0% to = 100% by 2026-12-31, measured from blocked run summaries returned by the dashboard run API.
- SM-002 (BO-002): Sessions per run with an independent model choice, from 1 to = 3 by 2026-12-31, measured from saved run requests in the backlog store.
- SM-003 (BO-003): Share of new runs whose model choices include Copilot Fusion, from 0% to = 100% by 2026-12-31, measured from the model options returned by the dashboard setup API.

## Scope

MVP: every requirement below. Later: none. Out of scope: the exclusions listed in the BRD.

## Requirements

- FR-001 (BR-001): When the file check blocks a run, the controller shall record each failing path, its size in bytes, its file type, and the limit in effect.
- FR-002 (BR-001): When the dashboard reports a size-blocked run, the dashboard shall show each failing path, its size, and the limit.
- FR-003 (BR-002): When a run is blocked, the dashboard shall show the blocker beside the stage timeline at the blocked stage.
- FR-004 (BR-003): When a run is blocked by file size, the dashboard shall show next-step advice that matches the blocker and advise removing or shrinking the file, or raising the run's limit when every failing file fits under the ceiling.
- FR-005 (BR-010): When a run is blocked by file size, the dashboard shall not offer a resume that keeps the same limit.
- FR-006 (BR-009, DEC-006): When every failing file fits under the ceiling, the dashboard shall offer to raise the run's limit and resume.
- FR-007 (BR-009, DEC-006): When a blocked run resumes with a raised limit, the controller shall re-check the saved candidate against the new limit.
- FR-008 (BR-009): The controller shall record the file size limit with each run.
- FR-009 (BR-004): The dashboard shall present the account's available models as a selectable list.
- FR-010 (BR-005): The controller shall start the spec, implement, and review sessions each with the model chosen for that session.
- FR-011 (BR-006): The dashboard shall offer Copilot Fusion with tiers standard, high, and max as a choice for each session.
- FR-012 (BR-006): When a session's choice is Copilot Fusion, the controller shall start the session on Fusion and apply the chosen tier before the first prompt.
- FR-013 (BR-007): The dashboard shall preselect Copilot Fusion at tier high for each session of a new run.
- FR-014 (BR-008): The dashboard shall show, for each session, the chosen model and the model that last answered.
- FR-015 (BR-008): When a session runs on Copilot Fusion, the controller shall record the routed model, not the routing label.
- FR-016 (BR-006, RSK-001): When a session cannot start with Copilot Fusion, the controller shall block the run with a reason that names Copilot Fusion and advises choosing a named model.
- US-001 (BR-001, BR-002): As an operator, I want to see which file blocked my run and why, so that I can fix it without reading saved state.
- US-002 (BR-005, BR-006): As an operator, I want to pick a model or Copilot Fusion for each session, so that each stage uses a model suited to it.

## Non-Functional Requirements

- NFR-001 (BR-009, IN-024): The default per-run file size limit = 1 MiB, verified by a controller test of a new run without a limit.
- NFR-002 (BR-009, DEC-005): The per-run file size limit ≤ 10 MiB, verified by controller and dashboard tests that reject 10 MiB + 1 byte.
- NFR-003 (BR-005): Runs saved before this change shall load with their single model applied to every session, with 0 load failures, verified by a backlog test of a saved legacy request.

## Acceptance Criteria

- AC-001 (FR-001, IN-010, NFR-001): Given a candidate with a 9656532-byte file and a 1 MiB limit, when the file check runs, then the saved block names the path, 9656532 bytes, and 1 MiB.
- AC-002 (FR-002, US-001): Given that saved block, when the operator opens the run, then the run view lists the path, its size, and the limit.
- AC-003 (FR-003): Given a run blocked at Test, when the operator opens the run, then the blocker appears beside the stage timeline at Test.
- AC-004 (FR-004, NFR-002): Given a size-blocked run whose failing file fits under 10 MiB, when the operator opens the run, then the advice offers removing or shrinking the file or raising the limit.
- AC-005 (FR-005): Given a size-blocked run, when the operator views its actions, then no resume with the unchanged limit is offered.
- AC-006 (FR-006, NFR-002): Given a size-blocked run whose failing files are all ≤ 10 MiB, when the operator views its actions, then a raise-limit-and-resume action is offered.
- AC-007 (FR-006, NFR-002): Given a size-blocked run with a failing file > 10 MiB, when the operator views its actions, then no raise-limit action is offered.
- AC-008 (FR-007, IN-010, NFR-001, NFR-002): Given a run blocked at 1 MiB with a 9656532-byte file, when the operator raises the limit to 10 MiB and resumes, then the file check passes for the saved candidate.
- AC-009 (FR-008): Given a run queued with a 5 MiB limit, when the run is saved and reloaded, then its limit is 5 MiB.
- AC-010 (NFR-001): Given a new run with no limit chosen, when it is queued, then its limit is 1 MiB.
- AC-011 (NFR-002): Given a limit of 10 MiB + 1 byte, when the operator submits it, then the run is refused with a message naming the 10 MiB ceiling.
- AC-012 (FR-009): Given the account offers 25 models, when the operator opens a new run, then each session's model list contains those 25 models.
- AC-013 (FR-010, US-002): Given spec, implement, and review choices of 3 different models, when the run executes, then each session starts with its own chosen model.
- AC-014 (FR-011): Given a new run, when the operator opens a session's model choice, then Copilot Fusion standard, high, and max are offered.
- AC-015 (FR-012): Given a session choice of Copilot Fusion at tier max, when the session starts, then it starts on Fusion and tier max is applied before the first prompt.
- AC-016 (FR-013): Given a new run, when the form opens, then each session is preselected to Copilot Fusion at tier high.
- AC-017 (FR-014): Given a finished session, when the operator opens the run, then the session shows its chosen model and the model that last answered.
- AC-018 (FR-015): Given a Fusion session whose turn routes to a named model and then reports the routing label, when activity is recorded, then the recorded model is the named model.
- AC-019 (FR-016): Given a session that fails to start on Copilot Fusion, when the run stops, then the blocker names Copilot Fusion and advises choosing a named model.
- AC-020 (NFR-003): Given a saved request with one model and no session choices, when it loads, then the spec, implement, and review sessions use that model.

## Risks and Dependencies

Inherited risks RSK-001 and RSK-002 apply. Delivery depends on Copilot SDK 1.0.35 Fusion support (CON-001).

## Open Questions

None.

## Decisions

- DEC-005 (BR-009): The per-run file size limit ceiling is 10 MiB, agreed by the product owner on 2026-12-18.
- DEC-006 (BR-009, BR-010): A blocked run may raise its file size limit and resume against the saved candidate, agreed by the product owner on 2026-12-18.
