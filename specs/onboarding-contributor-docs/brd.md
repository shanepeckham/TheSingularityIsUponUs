---
spec: onboarding-contributor-docs
doc: brd
status: draft
owner:
---
# BRD: Onboarding—Contributor Docs

## Summary

The repository needs dedicated CONTRIBUTING.md guidance that explains how changes are proposed and validated. This resolves an automated onboarding finding (severity low) and improves the developer experience for contributors.

## Problem and Users

New contributors to the repository lack clear, discoverable guidance on how to submit changes and what validation is required. The README contains some workflow information scattered across sections (Quick Start, Approval modes, Testing), but does not consolidate the contributor path end-to-end. Developers cannot quickly understand the change proposal and validation workflow without reading the entire README.

## Goals

- BR-001 (IN-002, IN-010): Provide one discoverable CONTRIBUTING.md that new contributors consult first to understand the change workflow.
- BR-002 (IN-002, IN-004): Explain how to propose changes (branch, commit, PR process, approval modes).
- BR-003 (IN-002, IN-005, IN-006, IN-007): Describe validation requirements (tests, linting, CI checks, security).
- BR-004 (IN-004, IN-007): Reference existing README sections and development tools without duplicating README content.
- BR-005 (IN-003, IN-005, IN-009): Ensure the guidance aligns with best practices and actual repository policy (approval modes, protected paths, branch rules).

## Scope

MVP: A single CONTRIBUTING.md file that covers setup, development workflow, testing, linting, and change submission. The file shall link to or reference the README, SECURITY.md, and other policies without duplicating them.

Out of scope: Changes to existing README.md, automation of enforcement, or changes to actual approval workflows or CI rules.

## Assumptions

- ASM-001: The .github/rulesets/ and locked-preflight workflow are the source of truth for validation and approval requirements.
- ASM-002: New contributors have already cloned the repo; CONTRIBUTING.md focuses on how to work with the code and propose changes, not git clone.
- ASM-003: The uv tool is the preferred dependency manager, and pip is an optional fallback.
- ASM-004: The pytest + ruff + mypy stack is the normative test/lint/type-check tooling.

## Success Criteria

- BC-001: A CONTRIBUTING.md file exists in the repository root.
- BC-002: The file explains the full change workflow: fork/branch → develop → test → lint → commit → PR → approval → merge.
- BC-003: The file lists the validation checks that CI runs and what a contributor must do before opening a PR.
- BC-004: The file references or links to README.md sections on approval modes, Quick Start, and config.
- BC-005: The file covers both the standard change path and special considerations (protected paths, approval modes, security).
