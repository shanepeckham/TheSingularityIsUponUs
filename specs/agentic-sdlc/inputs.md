---
spec: agentic-sdlc
doc: inputs
status: draft
---
# Inputs: Agentic SDLC

## Sources

- SRC-001: Product owner request and two clarifications, 2026-12-12; [request](sources/request.md).
- SRC-002: Local configuration inspection, 2026-12-12; [config.py](../../release_flow/config.py).
- SRC-003: Local release-loop inspection, 2026-12-12; [core.py](../../release_flow/core.py).
- SRC-004: Supplied plugin inspection, 2026-12-12; [plugin README](/Users/shanepeckham/sources/Disciplined-AI-Harness/plugins/disciplined-ai-harness/README.md).
- SRC-005: Local commands and mocked release-gate probes, 2026-12-12; [baseline](sources/baseline.md).
- SRC-006: Local Operator inspection, 2026-12-12; [judge.py](../../release_flow/judge.py).

## Inputs

- IN-001 [validated] (SRC-001): The product owner needs an agentic SDLC process that can self-build.
- IN-002 [validated] (SRC-001): The product owner needs the process to self-improve.
- IN-003 [validated] (SRC-001): Budget must be configurable.
- IN-004 [validated] (SRC-001): The number of issues raised must be configurable.
- IN-005 [validated] (SRC-001): The number of pull requests raised must be configurable.
- IN-006 [validated] (SRC-001): The process must support autonomous operation.
- IN-007 [validated] (SRC-001): The process must support a human in the loop.
- IN-008 [validated] (SRC-001): The product owner needs the Disciplined AI Harness PRD and RPI agents and loop.
- IN-009 [validated] (SRC-001): Budget includes spend/usage limits.
- IN-010 [validated] (SRC-001): Budget includes execution limits.
- IN-011 [validated] (SRC-002, SRC-003): Configuration limits iteration count but provides no spend ledger or issue quota.
- IN-012 [validated] (SRC-003, SRC-005): Failed CI can still produce a successful iteration result.
- IN-013 [validated] (SRC-003, SRC-006, SRC-005): Operator judging occurs after optional merging and receives no change summary or file list from the iteration.
- IN-014 [validated] (SRC-005): The configured suite has 95 passing tests and 3 failing model-separation tests.
- IN-015 [validated] (SRC-004, SRC-005): The plugin budget measures instruction tokens rather than runtime spend.
- IN-016 [validated] (SRC-005): Locked development dependency restoration fails because the lockfile needs updating.
- IN-017 [validated] (SRC-001): Spend is counted in Copilot premium requests per run; unknown usage blocks new work.
- IN-018 [validated] (SRC-001): Default per-run limits are 100 premium requests, 60 agent calls, 120 minutes, 5 iterations, 5 issues, and 3 pull requests.
- IN-019 [validated] (SRC-001): The runtime is a Python controller running Copilot SDK sessions that load the Harness plugin.
- IN-020 [validated] (SRC-001): Autonomous mode may open issues and pull requests but never merges without a human.
- IN-021 [validated] (SRC-001): Changes to budget, configuration, workflow, Harness configuration, spec state, and packaging paths need human approval in every mode.
- IN-022 [validated] (SRC-001): Unattended rollout targets 2027-03-31.
- IN-023 [validated] (SRC-001): Targets are 0 budget or quota overruns across at least 10 runs, 0 releases with failed CI, and at least 3 merged self-improvement PRs with Refs trailers.
- IN-024 [validated] (SRC-005): The repository history has 0 commits with Refs trailers, so 0 self-improvement pull requests are traced.
