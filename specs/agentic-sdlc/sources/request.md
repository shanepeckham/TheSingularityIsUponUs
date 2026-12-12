---
spec: agentic-sdlc
doc: source
status: captured
---
# Product request

Source: product owner, conversation on 2026-12-12.

The product owner requested a codebase assessment against an agentic SDLC
process that can self-build and self-improve. Configurable controls must include
budget and the number of issues and pull requests raised. The process must
support autonomous operation and a human in the loop.

The product owner requested use of the Disciplined AI Harness plugin,
particularly its PRD and RPI agents and loop. The supplied plugin source is
`/Users/shanepeckham/sources/Disciplined-AI-Harness/plugins/disciplined-ai-harness`.

In the budget clarification, the product owner selected `both`: spend/usage
and execution limits.

In a second clarification on 2026-12-12, the product owner accepted:

- Spend unit: Copilot premium requests; unknown usage blocks new work.
- Accounting window: per run.
- Default limits per run: 100 premium requests, 60 agent calls, 120 minutes,
  5 iterations, 5 issues, and 3 pull requests. All limits stay configurable.
- Runtime: Python controller with Copilot SDK sessions loading the Harness plugin.
- Autonomous mode opens issues and pull requests but never merges without a human.
- Protected paths needing human approval in every mode: `release_flow/budget*`,
  `release_flow/config.py`, `.github/`, `dah.json`, `specs/**/state.json`,
  `pyproject.toml`.
- Unattended rollout target date: 2027-03-31.
- Targets: 0 budget or quota overruns across at least 10 runs; 0 releases with
  failed CI; at least 3 merged self-improvement PRs with `Refs` trailers.
