---
spec: research-best-in-class-autonomous-agentic
doc: prd
status: draft
owner: Release Flow maintainer
---
# PRD: Close evidence-backed gaps in Release Flow

## Summary

A comparative study and prioritized plan lead to working improvements in Release Flow's spec-run workflow. The release includes tests, a before-and-after evaluation, and instructions for operators and maintainers.

## Problem and Users

Operators need more control over how they run software delivery without more setup for the standard workflow. Maintainers need evidence of where stronger peers offer capabilities worth adopting and where Release Flow already meets the need (IN-001, IN-007).

Use the existing spec-run controller as the baseline. It already supports DAH, HVE Core RPI, and generic adapter prompts (`harness.py`), per-session models and saved requests (`spec_run.py`), and validation, approvals, and run evidence (`spec_run.py`, `tests/test_spec_run.py`). Do not treat those capabilities as missing simply because a peer exposes them differently.

## Goals and Success Metrics

- SM-001 (IN-003, IN-005): Verified gap closures from none at baseline to ≥ 1 by the end of implementation, measured from paired results in the evaluation report.
- SM-002 (IN-009): Additional required setup settings for the default spec-run path from 0 to = 0 settings by the end of implementation, measured from default-path regression test results.

## Scope

**MVP:** Benchmark, rank, and deliver a focused set of improvements to spec runs. Put research, plan, and evaluation evidence under `docs/**`; implementation, tests, and user documentation must stay in `release_flow/**`, `tests/**`, `README.md`, and `docs/**` (IN-008).

**Out of scope / follow-up:** Defer gaps not selected by the plan. Changes to dependencies, packaging manifests, CI workflows, external plugins, or spec-state files are follow-ups if the research identifies them; none is required for this release.

### Assumptions

- Compare at least two established peers with documented end-to-end delivery workflows, not just chat or code completion. Use public primary sources such as official documentation or release notes. “Best in class” means strong evidence on the dimensions below, not a claim of universal ranking.
- Start with the smallest useful, testable scope: ship at least one confirmed gap closure. Choose the changes after research rather than prescribing a feature in this PRD.
- Treat current defaults as the compatibility contract. New options are opt-in. Reuse existing extension and configuration points where they fit; a new platform or workflow engine is not required.
- Use local fixtures and the existing pytest setup for reproducible evaluation. Stub external services; the evaluation need not claim improvements in live model quality or production throughput.

## Requirements

- FR-001 (IN-001): The comparison report shall benchmark Release Flow against selected autonomous agentic SDLC frameworks.
- FR-002 (IN-002): The improvement plan shall prioritize confirmed Release Flow gaps for implementation or deferral.
- FR-003 (IN-003): The Release Flow spec-run workflow shall implement the selected improvements in working code.
- FR-004 (IN-007): When an operator supplies a valid new setting, Release Flow shall apply that operator configuration to the spec run.
- FR-005 (IN-007): When an operator supplies an invalid new setting, Release Flow shall reject that operator configuration before starting an agent session.
- FR-006 (IN-004): The tests shall verify each changed framework behavior and its failure or boundary case.
- FR-007 (IN-005): The evaluation report shall record reproducible baseline and candidate results for each shipped gap.
- FR-008 (IN-006): The user documentation shall explain the default path, how to opt into changes, and how to extend the changed framework.

## Non-Functional Requirements

- NFR-001 (IN-009): The default spec-run path requires at most 0 additional setup settings, verified by a regression test using the pre-change request and setup.

## Acceptance Criteria

- AC-001 (FR-001): Given the selected peers, when the comparison is reviewed, then it cites primary sources with versions or access dates, plus checked-in evidence for Release Flow.
- AC-002 (FR-001): Given the comparison, when a reader checks each framework, then it covers workflow and review, extension points, per-run configuration, recovery and run evidence, and operator setup. It distinguishes unsupported behavior from missing evidence.
- AC-003 (FR-002): Given the comparison, when the plan is reviewed, then each ranked gap has a source, operator impact, effort or dependency note, and ship-or-defer rationale.
- AC-004 (FR-003): Given a selected gap and its baseline scenario, when the changed spec run executes via the existing entry point, then working code in `release_flow/**` produces the planned result.
- AC-005 (FR-004): Given a valid new option, when a configured request is saved, reloaded, and run, then the run uses that option. A default request keeps its prior behavior.
- AC-006 (FR-005): Given an invalid value for a new option, when it is submitted, then the operator receives an error naming the setting and no agent session starts.
- AC-007 (FR-006): Given fixtures for shipped changes, when the tests run locally, then they check success and failure or boundary behavior. They show affected controller gates still reject invalid candidates.
- AC-008 (FR-007): Given the documented commands and fixtures, when the scenarios run against the baseline and candidate revisions, then the report shows the gap at baseline and the expected behavior in the candidate. It records expected and actual results, pass/fail, default-path checks, and limitations.
- AC-009 (FR-008): Given documentation in `README.md` or `docs/**`, when readers follow examples for the default path, opting in, or extending the framework, then they reproduce the documented behavior. New options list accepted values, defaults, and errors.
- AC-010 (NFR-001): Given a pre-change saved request and default setup, when the regression test loads and runs it, then it follows the same default path without new settings.
- AC-011 (FR-002): Given a gap selected for implementation, when its plan is checked before coding, then it lists allowed change paths, a baseline failure, and the expected result. It names any affected operator choices or extension points.

## Risks and Dependencies

- RSK-001 (IN-001): Peer documentation may describe features that require a different version or deployment; record that context and do not promote unverified claims to confirmed gaps.
- RSK-002 (IN-010): New extension or configuration paths could bypass existing controller checks; preserve controller ownership and verify affected checks with regression tests.

Delivery depends on the existing spec-run entry point and local test doubles for agent and publication services.

## Open Questions

None. Peer selection and implementation choices are research and planning outputs.
