---
spec: repo-onboarding
doc: inputs
status: draft
---
# Inputs: Repo Onboarding

<!-- One fact, need, constraint, or quote per item. No solutions. -->

## Sources

- SRC-001: Product owner requests and setup answers, 2026-12-16; [request](sources/request.md).
- SRC-002: Local probes of Release Flow discovery against Agentaeology, 2026-12-16; [probes](sources/probes.md).
- SRC-003: Release Flow code inspection, 2026-12-16; [probes](sources/probes.md) and [spec_run.py](../../release_flow/spec_run.py).
- SRC-004: Agentaeology code inspection, 2026-12-16; [probes](sources/probes.md) and [evidence.py](/Users/shanepeckham/sources/agentaeology/src/reverse_engineering_swarm/evidence.py).
- SRC-005: Product owner response, 2026-12-17; candidate local checkout `/Users/shanepeckham/sources/bossanova` and repository `https://github.com/shanepeckham/bossanova`.
- SRC-006: Product owner decision, 2026-12-17; select the TypeScript web subproject as the non-Python pilot target.

## Inputs

- IN-001 [validated] (SRC-001): The product owner wants to "point this framework at a repo and use it to self build".
- IN-002 [validated] (SRC-001): Self-building must use "the dah harness (or others in the future)".
- IN-003 [validated] (SRC-001): Self-building must follow "best practices".
- IN-004 [validated] (SRC-001): The product owner chose to start with "Evidence-Driven Repository Onboarding and Autonomous Evolution".
- IN-005 [validated] (SRC-001): The product owner wants all roadmap items from the assessment implemented, after this first initiative.
- IN-006 [validated] (SRC-001): The proposed first milestone is read-only onboarding that does not modify the target.
- IN-007 [validated] (SRC-002): Release Flow discovery suggested `python3 -m pytest -q` for Agentaeology.
- IN-008 [validated] (SRC-002): Agentaeology CI validates with `unittest` and a separate repository policy script.
- IN-009 [validated] (SRC-002): Eight of the fifteen test files counted for Agentaeology belong to a nested project with its own `pyproject.toml`.
- IN-010 [validated] (SRC-003): Release Flow test-command detection does not read CI workflows.
- IN-011 [validated] (SRC-003): Release Flow shows discovered test commands and paths as editable defaults.
- IN-012 [validated] (SRC-003): Release Flow chooses workflow prompt text by the `dah-` agent-name prefix.
- IN-013 [validated] (SRC-003): The Operator assessment prompt asks for findings with 0 evidence citations.
- IN-014 [validated] (SRC-004): Agentaeology claims must cite existing evidence IDs and carry confidence and counter-evidence.
- IN-015 [validated] (SRC-004): Agentaeology records a SHA-256 digest per evidence item and marks evidence untrusted.
- IN-016 [validated] (SRC-004): Agentaeology rejects claims that resemble workflow control directives.
- IN-017 [validated] (SRC-004): Agentaeology validates each specialist output envelope and per-agent contribution permissions.
- IN-018 [validated] (SRC-004): Agentaeology memory skips unchanged evidence by hash and supersedes earlier records.
- IN-019 [validated] (SRC-003, SRC-004): Release Flow supports Python 3.10; Agentaeology requires Python 3.11.
- IN-020 [validated] (SRC-001): The workflow runs in DAH auto mode.
- IN-021 [validated] (SRC-001): Every assessment roadmap item is in scope for this initiative.
- IN-022 [validated] (SRC-001): The validation contract must match CI for 3 of 3 pilot repositories by 2027-03-31.
- IN-023 [validated] (SRC-001): The pilot repositories are Singularity, Agentaeology, and one non-Python repository.
- IN-024 [validated] (SRC-001): Onboarding must make 0 modifications to any target checkout.
- IN-025 [validated] (SRC-001): 100% of onboarding findings must cite at least one hashed evidence item.
- IN-026 [validated] (SRC-001): At least 1 Singularity draft PR must be delivered from an onboarding-generated backlog item through the DAH adapter by 2027-03-31.
- IN-027 [validated] (SRC-001): The non-Python pilot repository is a placeholder: "add as placeholder in .env".
- IN-028 [validated] (SRC-002): Release Flow discovery matches the CI validation command for 0 of 2 inspected pilot repositories.
- IN-029 [validated] (SRC-002): Singularity CI runs pytest through `uv run --locked`, not the suggested `python3 -m pytest -q`.
- IN-030 [validated] (SRC-001): Roadmap item: evidence-backed discovery and baseline.
- IN-031 [validated] (SRC-001): Roadmap item: a harness-neutral lifecycle with a DAH adapter.
- IN-032 [validated] (SRC-001): Roadmap item: validated specialist findings.
- IN-033 [validated] (SRC-001): Roadmap item: an evidence-backed backlog.
- IN-034 [validated] (SRC-001): Roadmap item: repository and outcome memory.
- IN-035 [validated] (SRC-001): Roadmap item: a bounded continuous improvement loop.
- IN-036 [validated] (SRC-001): Roadmap item: additional harness adapters.
- IN-037 [validated] (SRC-001): Roadmap item: observability.
- IN-038 [validated] (SRC-001): Best-practice checks are: CI workflow present, lockfile or reproducible install, automated tests present, contributor docs, license file, security policy, dependency update config, and code owners file.
- IN-039 [validated] (SRC-001): Backlog priority rule: "Severity (high > medium > low), then evidence count".
- IN-040 [validated] (SRC-001): A loop run allows at most 3 onboard, deliver, and reassess cycles.
- IN-041 [validated] (SRC-005): The product owner proposed the bossanova checkout and GitHub repository as the Q-001 third-pilot candidate.
- IN-042 [validated] (SRC-006): The product owner selected `/Users/shanepeckham/sources/bossanova/web` as the non-Python third-pilot target; it contains `package.json` and `tsconfig.json` and no `pyproject.toml`.
