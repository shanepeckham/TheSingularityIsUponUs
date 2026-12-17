---
spec: onboarding-contributor-docs
doc: prd
status: draft
owner:
---
# PRD: Onboarding—Contributor Docs

## Summary

Create a CONTRIBUTING.md file in the repository root that documents the contributor workflow: how to set up a development environment, run tests and linting locally, propose changes via pull request, and understand validation and approval gates. The file shall reference existing README sections and policies (SECURITY.md, approval modes, protected paths) without duplicating them, making it the entry point for new contributors.

## Problem and Users

New contributors need a single, discoverable document that explains:
- How to set up their local development environment
- How to validate changes before submitting
- How to submit a pull request
- What automated and human reviews their change will undergo
- Special considerations for protected paths and approval modes

Today this information is scattered throughout the README, forcing contributors to search and infer the full workflow.

## Goals and Success Metrics

- SM-001 (BR-001): New contributors can discover CONTRIBUTING.md by standard convention and GitHub UI (linked from repo header).
- SM-002 (BR-002, BR-003): The document clearly explains the complete change proposal workflow end-to-end, with no step requiring guess-work.
- SM-003 (BR-004): The file references README Quick Start and Approval modes sections by link, reducing duplication.
- SM-004 (BR-005): The document acknowledges protected paths and special approval requirements for core files.

## Scope

MVP: Create CONTRIBUTING.md with the following sections:
1. Prerequisites (Python, uv, git)
2. Development setup (uv sync, running tests, linting)
3. Making changes (branching, development workflow)
4. Validating changes locally (running tests, ruff linting, mypy type checks)
5. Submitting a pull request (commit message style, PR description)
6. Code review and approval process (reference approval modes from README)
7. Protected paths and special considerations (reference .github/rulesets)
8. References (links to README Quick Start, SECURITY.md, etc.)

Out of scope:
- Modifying README.md or other existing files
- Changing approval workflows, CI rules, or protected paths
- Automating contributor compliance checks
- Creating a separate DEVELOPER.md or MAINTAINER.md

## Requirements

### Functional Requirements

- FR-001 (BR-001): The repository shall have a CONTRIBUTING.md file in the root directory.
- FR-002 (BR-002): CONTRIBUTING.md shall explain how to set up a development environment using uv.
- FR-003 (BR-002): CONTRIBUTING.md shall explain how to run tests using pytest.
- FR-004 (BR-002): CONTRIBUTING.md shall explain how to run linting and type checks using ruff and mypy.
- FR-005 (BR-002): CONTRIBUTING.md shall explain the pull request workflow (create branch, commit, push, open PR).
- FR-006 (BR-003): CONTRIBUTING.md shall list the CI validation checks (locked-preflight workflow) and what developers must do locally.
- FR-007 (BR-004): CONTRIBUTING.md shall link to the README Quick Start section.
- FR-008 (BR-004): CONTRIBUTING.md shall link to the README Approval modes section.
- FR-009 (BR-005): CONTRIBUTING.md shall acknowledge protected paths (.github/**, tests/**, etc.) and reference .github/rulesets.
- FR-010 (BR-005): CONTRIBUTING.md shall describe the approval modes (human, autonomous) and distinguish them from continuous execution, including when each applies.
- FR-011 (BR-001): CONTRIBUTING.md shall be written in Markdown format.
- FR-012 (BR-002): CONTRIBUTING.md shall be accessible and use clear, concise language for a developer audience.

### Non-Functional Requirements

- NFR-001: The document shall be no longer than 500 lines (keep it accessible; link to README for detail).
- NFR-002: The document shall use standard Markdown headings and formatting for readability and GitHub parsing.
- NFR-003: All links to repository files and sections shall be relative paths or anchors that work in GitHub UI and markdown renderers.

## Acceptance Criteria

- AC-001 (FR-001): Given the repository root, when searched, then CONTRIBUTING.md exists and is readable.
- AC-002 (FR-002, FR-003, FR-004): Given a new developer clones the repo and reads CONTRIBUTING.md, then they can run `uv sync`, `pytest`, and `ruff check` without consulting README.
- AC-003 (FR-005): Given CONTRIBUTING.md is read, when a developer follows the PR workflow steps, then they create a branch, make commits, and open a PR on GitHub.
- AC-004 (FR-006): Given CONTRIBUTING.md is read, when a developer checks the validation section, then they know to run tests and linting before opening a PR.
- AC-005 (FR-007, FR-008): Given CONTRIBUTING.md is read, when a developer clicks the Quick Start link, then they are taken to the README Quick Start section.
- AC-006 (FR-009): Given a contributor asks about protected paths, when they read CONTRIBUTING.md, then they learn that some files (e.g., .github/**, tests/**) have special approval requirements.
- AC-007 (FR-010): Given a contributor reads CONTRIBUTING.md, when they look for approval mode info, then they find a reference to README Approval modes with clear guidance.
- AC-008 (FR-011, FR-012): Given CONTRIBUTING.md is opened in GitHub or a markdown renderer, then it displays correctly with proper formatting and no broken links.
- AC-009 (NFR-001): Given CONTRIBUTING.md is complete, when it is line-counted, then it is under 500 lines.
- AC-010 (BR-002): Given a contributor follows all steps in CONTRIBUTING.md, then they produce a compliant PR with no CI validation surprises.

## Assumptions

- ASM-001 (SRC-002, SRC-003): The .github/rulesets/ and locked-preflight workflow are the definitive source for validation rules; CONTRIBUTING.md documents them as they exist.
- ASM-002: Contributors have already performed `git clone`; CONTRIBUTING.md focuses on the post-clone development workflow.
- ASM-003: uv is the primary package manager; pip is documented as a fallback.
- ASM-004: pytest, ruff, and mypy are the standard test, lint, and type-check tools; updates to these stacks would require CONTRIBUTING.md updates.
- ASM-005: The README Quick Start and Approval modes sections are stable; CONTRIBUTING.md links to them rather than duplicating.

## Risks and Dependencies

- Risk: If the README is reorganized or sections are moved, links in CONTRIBUTING.md could break. Mitigation: use relative paths and test links in CI.
- Risk: If approval modes, protected paths, or CI rules change, CONTRIBUTING.md may become stale. Mitigation: add a note that CONTRIBUTING.md should be reviewed and updated whenever .github/rulesets or locked-preflight workflow changes.
- Dependency: This spec depends on the existing README, SECURITY.md, .github/rulesets/, and CI workflows being stable during the creation of CONTRIBUTING.md.

## Out-of-Scope and Future Work

- Automating contributor checks or enforcement
- Creating separate DEVELOPER.md or MAINTAINER.md files
- Changing approval workflows or protected paths
- Localizing CONTRIBUTING.md into other languages
