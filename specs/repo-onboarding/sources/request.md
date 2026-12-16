---
spec: repo-onboarding
doc: source
status: captured
---
# Product request

Source: product owner, conversation on 2026-12-16.

First request, verbatim:

"Assess /Users/shanepeckham/sources/agentaeology, is this a good fit to bring into this repo. The goal, we want to be able to point this framework at a repo and use it to self build, using the dah harness (or others in the future) according to best practices"

The assistant answered with an assessment (summarized in [probes](probes.md)) and recommended selectively adopting Agentaeology's evidence, validated specialist output, and memory contracts rather than merging the repositories. It proposed a roadmap whose first milestone is read-only onboarding that identifies project boundaries, validation commands, and engineering conventions without modifying the target.

Second request, verbatim:

"We want to Implement everything that you have suggested above but let's start with **Evidence-Driven Repository Onboarding and Autonomous Evolution**,"

Setup answers on 2026-12-16:

- Commit the in-progress Mission Control work as-is, then branch `repo-onboarding/spec` from it.
- Run the DAH workflow in auto mode.

BRD answers on 2026-12-16:

- Scope: "everything" — every roadmap item from the assessment lands in this initiative: evidence-backed discovery and baseline, harness-neutral lifecycle with a DAH adapter, validated specialist findings, evidence-backed backlog, repository and outcome memory, a bounded continuous improvement loop, additional harness adapters, and observability.
- Targets accepted as proposed, due 2027-03-31:
  - Validation contract matches the target's CI for 3 of 3 pilot repositories: Singularity, Agentaeology, and one non-Python repository.
  - 0 modifications to any target checkout during onboarding, across all onboarding runs.
  - 100% of onboarding findings cite at least one hashed evidence item.
  - At least 1 Singularity draft PR delivered end to end from an onboarding-generated backlog item through the DAH harness adapter.
- Non-Python pilot repository: "add as placeholder in .env".

## PRD answers (product owner, 2026-12-16)

- Best-practice checks: "CI workflow present, Lockfile / reproducible install, Automated tests present, Contributor docs (README/CONTRIBUTING), License file, Security policy (SECURITY.md), Dependency update config (dependabot/renovate), Code owners file"
- Backlog priority rule: "Severity (high > medium > low), then evidence count"
- Maximum loop cycles per run: 3
