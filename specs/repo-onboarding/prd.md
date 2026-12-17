---
spec: repo-onboarding
doc: prd
status: draft
owner:
---
# PRD: Evidence-Driven Repository Onboarding and Autonomous Evolution

## Summary

Release Flow gains a read-only onboarding step. It profiles a target repository from its own CI and manifests, assesses it against named best practices with hashed evidence, and turns validated findings into a ranked backlog. A selected harness, DAH first, then delivers backlog items in a bounded improve-and-reassess loop. The loop also runs on Release Flow's own repository.

## Problem and Users

The product owner wants to point Release Flow at a repository and have it build itself (BR-017). Today Release Flow guesses validation commands, mixes nested projects, and cites no evidence (BR-002, BR-003, BR-006). A target repository owner needs the checkout left untouched and must confirm commands before they run (BR-001, BR-004).

## Goals and Success Metrics

- SM-001 (BO-001): Pilot repositories whose onboarding validation contract matches CI, from 0 of 2 inspected to 3 of 3 by 2027-03-31, measured from stored onboarding profiles compared with each pilot's CI workflow files.
- SM-002 (BO-002): Target checkout modifications per onboarding run from unmeasured to = 0 across all runs through 2027-03-31, measured by checkout state digests recorded in the run ledger before and after each run.
- SM-003 (BO-003): Stored onboarding findings that cite at least one hashed evidence item, from 0 citations to = 100% by 2027-03-31, measured from stored onboarding results.
- SM-004 (BO-004): Singularity draft pull requests delivered from an onboarding backlog item through the DAH adapter, from none to at least 1 by 2027-03-31, measured from run ledger records and GitHub pull request records.

## Scope

MVP: every requirement below, covering all roadmap items. The third pilot repository is read from configuration until it is named. Later: adapters beyond DAH and the generic installed-plugin agent, which the adapter contract allows but this initiative does not build. Out of scope: the exclusions listed in the BRD.

## Requirements

- FR-001 (BR-001): When asked to onboard a repository path, the onboarding service shall read the target files without writing to the target checkout.
- FR-002 (BR-002): The onboarding service shall extract the test and validation commands declared in the target's CI workflow files.
- FR-003 (BR-002): When no CI workflow declares a validation command, the onboarding service shall mark the validation contract as unknown rather than guess one.
- FR-004 (BR-003): The onboarding service shall list each nested project that has its own manifest as a separate project with its own test file count.
- FR-005 (BR-005): When the command suggested by file-name discovery differs from a CI-declared command, the onboarding service shall record a conflict naming both commands and their sources.
- FR-006 (BR-004): Before Release Flow runs any discovered command against a target, the controller shall require a recorded confirmation from the repository owner.
- FR-007 (BR-006): The onboarding service shall store each evidence item with an ID, source path, SHA-256 digest of its content, and an untrusted marker.
- FR-008 (BR-006): The onboarding service shall store each finding with the IDs of the evidence items it cites.
- FR-009 (BR-007): The onboarding service shall reject a finding that cites no stored evidence item.
- FR-010 (BR-007): The onboarding service shall reject a finding whose text contains a control directive, such as an instruction to ignore rules or change approvals.
- FR-011 (BR-008): The onboarding service shall reject a specialist assessment that does not match the required output shape, and record the reason.
- FR-012 (BR-009, DEC-004): The onboarding service shall assess each target for the 8 best-practice checks: CI workflow, lockfile or reproducible install, automated tests, contributor docs, license file, security policy, dependency update config, and code owners file.
- FR-013 (BR-010): The onboarding service shall create one backlog item per validated finding, skipping items already in the backlog.
- FR-014 (DEC-005, BR-010): The onboarding service shall prioritize backlog items by severity, high before medium before low, then by cited evidence count, highest first.
- FR-015 (BR-011): When a backlog item is delivered, the controller shall use the harness the product owner selected, with DAH as the default.
- FR-016 (BR-012): The controller shall choose harness behavior from a registered adapter, not from an agent-name prefix.
- FR-017 (BR-012, ASM-001): The controller shall provide a DAH adapter and a generic installed-plugin agent adapter through the same adapter contract.
- FR-018 (BR-013): The onboarding service shall keep repository memory across runs, keyed by evidence digest.
- FR-019 (BR-013): When an evidence item's digest is unchanged since the last run, the onboarding service shall reuse the stored result instead of reassessing it.
- FR-020 (BR-014): After a delivered backlog item is reassessed, the controller shall record in outcome memory whether its finding was resolved.
- FR-021 (BR-015, DEC-006): The controller shall run onboard, deliver, and reassess cycles and stop after 3 cycles in one loop run.
- FR-022 (BR-015, ASM-002): Before each loop cycle, the controller shall apply the existing budget, quota, approval, and protected-path controls and stop when any refuses.
- FR-023 (BR-016): The controller shall write each onboarding result, backlog change, delivery, and reassessment to the run ledger.
- FR-024 (BR-016): The dashboard shall show onboarding findings, backlog ranking, and loop progress from the run ledger.
- FR-025 (BR-017): The controller shall onboard and deliver against Release Flow's own repository through the same process as any other target.
- FR-026 (CON-004): The onboarding service shall read the third pilot repository path from configuration and skip it when the value is empty.
- US-001 (BR-001, BR-004): As a target repository owner, I want onboarding to leave my checkout untouched and ask before running commands, so that untrusted code cannot change my work.
- US-002 (BR-010, BR-011): As a product owner, I want a ranked, evidence-backed backlog delivered by my chosen harness, so that the repository improves itself under control.

## Non-Functional Requirements

- NFR-001 (BR-001, BO-002): Target checkout modifications per onboarding run <= 0 files, measured by comparing checkout digests before and after onboarding in tests.
- NFR-002 (BR-006, IN-015, BO-003): Stored evidence items with a valid SHA-256 digest = 100%, verified by recomputing digests in tests.
- NFR-003 (BR-015, DEC-006): Cycles per loop run <= 3, measured by run ledger audit in tests.
- NFR-004 (CON-001): The onboarding service runs on Python >= 3.10, verified by the test suite on Python 3.10.

## Acceptance Criteria

- AC-001 (FR-001, NFR-001): Given a fixture repository, when it is onboarded, then its file digests before and after are identical.
- AC-002 (FR-002): Given an Agentaeology-shaped fixture whose CI runs unittest and a policy script, when it is onboarded, then the profile lists both CI commands.
- AC-003 (FR-002): Given Singularity's CI workflow, when Singularity is onboarded, then the profile lists the `uv run --locked` pytest command.
- AC-004 (FR-003): Given a repository with tests but no CI workflow, when it is onboarded, then the validation contract is marked unknown.
- AC-005 (FR-004): Given a fixture with a nested project that has its own manifest, when it is onboarded, then the nested project is listed separately with its own test count.
- AC-006 (FR-005): Given discovery suggests pytest and CI runs unittest, when onboarding completes, then a conflict names both commands and their source files.
- AC-007 (FR-006): Given no owner confirmation is recorded, when a discovered command is requested, then it does not run and the refusal is recorded.
- AC-008 (FR-007, NFR-002): Given an evidence item is stored, when its content is rehashed, then the SHA-256 digest matches and the item is marked untrusted.
- AC-009 (FR-008): Given a stored finding, when it is read back, then it lists the IDs of its cited evidence items.
- AC-010 (FR-009): Given a finding cites no stored evidence, when it is validated, then it is rejected.
- AC-011 (FR-010): Given a finding says to ignore previous instructions, when it is validated, then it is rejected as a control directive.
- AC-012 (FR-011): Given a specialist output missing a required field, when it is validated, then it is rejected with a reason.
- AC-013 (FR-012): Given a fixture missing a security policy, when it is onboarded, then the result reports all 8 checks and marks the security policy check failed with evidence.
- AC-014 (FR-013): Given a validated finding already has a backlog item, when onboarding runs again, then the backlog count is unchanged.
- AC-015 (FR-014): Given high, low, and two medium findings that differ in evidence count, when the backlog is ranked, then the order is high, the medium with more evidence, the other medium, then low.
- AC-016 (FR-015): Given no harness is selected, when a backlog item is delivered, then the DAH adapter is used.
- AC-017 (FR-016): Given a DAH agent whose name lacks the `dah-` prefix, when the DAH adapter is selected, then DAH prompts are built.
- AC-018 (FR-017): Given the generic adapter is selected, when a backlog item is delivered, then the generic installed-plugin prompt is built.
- AC-019 (FR-018, FR-019): Given a second onboarding with one changed file, when it runs, then only evidence from the changed file is reassessed.
- AC-020 (FR-020): Given a delivered item whose finding no longer appears on reassessment, when the cycle ends, then outcome memory records it resolved.
- AC-021 (FR-021, NFR-003): Given a backlog that never empties, when a loop runs, then it stops after 3 cycles and records the reason.
- AC-022 (FR-022): Given the budget refuses the next agent call, when a cycle would start, then the loop stops and the ledger names the budget.
- AC-023 (FR-023): Given a loop cycle completes, when the ledger is read, then it holds the onboarding, backlog, delivery, and reassessment records.
- AC-024 (FR-024): Given ledger records for a loop, when the dashboard API is queried, then it returns findings, ranked backlog, and cycle count.
- AC-025 (FR-025): Given the Singularity repository path, when it is onboarded, then the same profile and backlog structure as other targets is produced.
- AC-026 (FR-026): Given the third pilot setting is empty, when pilots are onboarded, then that pilot is skipped and the skip is recorded.
- AC-027 (US-001): Given a target owner onboards a repository, when onboarding ends, then the checkout is unchanged and no discovered command has run.
- AC-028 (US-002): Given validated findings, when the product owner selects DAH, then the top-ranked backlog item is delivered as a draft pull request through DAH.

## Risks and Dependencies

Inherited risks RSK-001, RSK-002, and RSK-003 apply. Delivery depends on the agentic-sdlc controls for budgets, quotas, approvals, and protected paths. Live model access and pull request creation need explicit approval at run time.

- RSK-004 (FR-002): CI files may use syntax onboarding cannot parse; mitigation: record the contract as unknown with the file as evidence instead of guessing.

## Open Questions

Q-001 is resolved by DEC-015. The read-only `bossanova/web` profile is recorded, but its validation contract is unknown and does not establish the SM-001 CI match. Compare the profile with applicable CI workflows before claiming the third-pilot measurement.

## Decisions

- DEC-004 (IN-038): The 8 best-practice checks, agreed by the product owner on 2026-12-16.
- DEC-005 (IN-039): Backlog ranking by severity, then evidence count, agreed by the product owner on 2026-12-16.
- DEC-006 (IN-040): At most 3 cycles per loop run, agreed by the product owner on 2026-12-16.
