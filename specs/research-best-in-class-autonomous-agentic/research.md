---
spec: research-best-in-class-autonomous-agentic
doc: research
status: draft
---
# Research: Spec-run delivery

## Questions

- Which peers document a delivery workflow, and what do they allow operators to configure?
- Which gap has a small, falsifiable closure without changing the default path or moving controller gates into an agent?

## Findings

- F-001 [✅] (FR-001): OpenHands documents an issue-to-merge factory; Aider documents unattended task-to-tested-local-commit delivery. Primary sources and deployment context: [comparison](../../docs/spec-run-benchmark.md).
- F-002 [✅] (FR-003, FR-004): OpenHands documents time limits on individual validation automations. Release Flow has a subprocess timeout (`SpecRun.__init__`, `_test_candidate`) but no saved per-run override (`SpecRequest`, `pilot_cli`). The peer bounds a broader unit of work; the comparable operator need is choosing a validation deadline without changing global setup.
- F-003 [✅] (FR-002): Aider feeds test output back into editing (`Linting and Testing` in the comparison). Release Flow rejects failed controller validation (`test_failing_test_command_blocks_approval_and_publication`); an adapter can iterate before returning, not repair based on the controller's test outcome.
- F-004 [✅] (FR-002): OpenHands documents evidence-rich runtime QA as distinct from CI. Release Flow accepts arbitrary validation commands but does not offer a separate QA agent or structured QA stage (`SpecRun.run`, `_test_candidate`).

## Options

| Option | Upside | Downside | Evidence | Pick |
| --- | --- | --- | --- | --- |
| Saved validation timeout | Different deadlines for fast and slow suites; keeps one invocation and one gate | Validation-specific, not a run-wide time limit | F-002 | Yes |
| Bounded repair after failed validation | Can recover a candidate without a manual rerun | More paid work; needs attempt accounting and crash/replay design | F-003 | Defer |
| Dedicated QA stage | Structured runtime evidence beyond test output | Separate execution environment and potentially new dependencies | F-004 | Defer |

## Decisions

- DEC-001 (RPI implementer, as delegated by the PRD): Select the validation timeout. A test wrapper or constructor override can already bound execution but does not make the deadline a saved, validated operator choice. Reuse the subprocess runner rather than introduce a new policy engine.

## Ready to plan?

Yes; no external service or operator decision is needed to test this scope.
