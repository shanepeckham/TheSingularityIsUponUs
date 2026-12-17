---
spec: onboarding-contributor-docs
doc: plan
status: in-progress
---
# Plan: Onboarding—Contributor Docs

## Overview

Create CONTRIBUTING.md at repository root following PRD structure and linking to README sections. File shall be <500 lines, use standard Markdown, and cover the complete contributor workflow without duplicating README content.

## Tasks

### Section 1: Prerequisites (T-001)
**Requirements:** (FR-001), (FR-011), (FR-012), (NFR-001), (NFR-002)
**AC mapping:** (AC-001), (AC-002), (AC-008), (AC-009)
- Document Python 3.10+ requirement
- Document git requirement
- Document uv as primary package manager
- Document pip as fallback

**Implementation:**
```markdown
## Prerequisites

Before you can contribute, ensure you have:
- **Python 3.10 or later** ([download](https://www.python.org/downloads/))
- **Git** ([install guide](https://git-scm.com/book/en/v2/Getting-Started-Installing-Git))
- **uv package manager** (recommended; [install](https://docs.astral.sh/uv/getting-started/installation/))
  - Fallback: **pip** (Python package installer; included with Python)
```

### Section 2: Development Setup (T-002)
**Requirements:** (FR-002), (FR-003), (FR-004), (NFR-002), (NFR-003)
**AC mapping:** (AC-002), (AC-004)
- Document `uv sync` command
- Document pytest setup
- Document ruff setup
- Document mypy setup
- Provide fallback pip instructions

**Implementation:**
```markdown
## Development Setup

### 1. Clone the repository

git clone https://github.com/shanepeckham/TheSingularityIsUponUs.git
cd TheSingularityIsUponUs

### 2. Install dependencies

# Option A: uv (recommended)
uv sync

# Option B: pip
pip install -e .
pip install -e ".[dev]"

### 3. Verify installation

uv run python -m pytest --co -q  # List all tests
ruff check . --select E,W        # Quick linting check
mypy --version                   # Type checker available
```

### Section 3: Making Changes (T-003)
**Requirements:** (FR-005)
**AC mapping:** (AC-003)
- Document branching strategy
- Document commit practices
- Provide workflow overview

**Implementation:**
```markdown
## Making Changes

### Create a feature branch

git checkout -b feature/your-feature-name

Naming convention: use descriptive names (e.g., feature/add-logger, fix/auth-token-leak).

### Make your changes

- Keep commits logical and focused
- Write clear commit messages (see Submitting a Pull Request section)
- Test as you go (see Validating Changes section below)
```

### Section 4: Validating Changes Locally (T-004)
**Requirements:** (FR-003), (FR-004), (FR-006), (NFR-002)
**AC mapping:** (AC-002), (AC-004)
- Document pytest execution
- Document ruff execution
- Document mypy execution
- Explain what each tool checks

**Implementation:**
```markdown
## Validating Changes Locally

Before submitting a pull request, run the same validation checks the CI pipeline will run:

### Run tests

uv run python -m pytest tests/ test_security.py -q

This runs all unit and security tests.

### Run linting

ruff check .

Ruff checks for style, logical errors, and security issues.

### Run type checking

mypy .

MyPy verifies type hints and catches type mismatches.

### Run all checks

uv run python -m pytest tests/ test_security.py -q && ruff check . && mypy .

If all commands exit cleanly, your changes are ready for review.
```

### Section 5: Submitting a Pull Request (T-005)
**Requirements:** (FR-005)
**AC mapping:** (AC-003)
- Document commit message style
- Document PR description expectations
- Link to approval modes

**Implementation:**
```markdown
## Submitting a Pull Request

### 1. Push your branch

git push origin feature/your-feature-name

### 2. Open a pull request

Go to the repository on GitHub and create a PR from your branch to `main`.

PR title: Use clear, imperative tense (e.g., "Add logging middleware", not "Added logging")

PR description:
- Briefly explain the problem or feature
- Reference any related issues (#123)
- Describe the changes and testing done
- If your PR touches protected paths (see Protected Paths section), mention it explicitly

### 3. Address feedback

Reviewers may request changes. Update your branch and push; the PR will auto-update.

git commit -am "Address review feedback"
git push origin feature/your-feature-name

Do not force-push; reviewers use the commit history to understand changes.
```

### Section 6: Code Review and Approval Process (T-006)
**Requirements:** (FR-006), (FR-008), (FR-010), (NFR-003)
**AC mapping:** (AC-004), (AC-007)
- Explain the approval process
- Reference README Approval modes section
- Explain CI checks

**Implementation:**
```markdown
## Code Review and Approval Process

### Automated checks (CI)

The **Locked preflight** GitHub Actions workflow runs on every PR:
- Runs the full test suite: pytest
- Linting: ruff
- Type checking: mypy
- Security scans: test_security.py

Your PR must pass all checks before it can be merged.

### Human review

One repository maintainer must review and approve your PR. The approval process and modes are described in the README:
- [README Quick Start](README.md#quick-start)
- [README Approval modes](README.md#approval-modes)

Do not merge your own PRs. Wait for approval from a code owner.

### Stale approvals

If you push new changes after approval, stale approvals are dismissed and re-review is required.
```

### Section 7: Protected Paths and Special Considerations (T-007)
**Requirements:** (FR-009), (FR-010), (NFR-003)
**AC mapping:** (AC-006), (AC-007)
- List protected paths
- Explain approval implications
- Reference .github/rulesets

**Implementation:**
```markdown
## Protected Paths and Special Considerations

Some repository files have special approval requirements due to security, stability, or policy. If your PR modifies any of these paths, human approval is required before commit:

- `.github/**` — Workflow and ruleset configurations
- `tests/**` — Test suite files
- `test_security.py` — Security test baseline
- `specs/**` — Specification documents
- `pyproject.toml` — Package metadata and dependencies
- `uv.lock` — Locked dependency versions
- `dah.json` — Disciplined AI Harness configuration
- `release_flow/**` — Core release flow implementation
- `operator_prompts/**` — Operator configuration

For the definitive list of protected paths and approval rules, see [.github/rulesets/pilot-main.json](.github/rulesets/pilot-main.json).

**If your change touches any of these paths:**
1. Mention it in your PR description
2. Expect extended review time
3. Address all feedback before merging
4. Only maintainers can approve protected-path changes

Changes to protected paths always require human approval; there is no automated bypass.
```

### Section 8: References (T-008)
**Requirements:** (FR-007), (FR-008), (FR-011), (FR-012), (NFR-001), (NFR-002), (NFR-003)
**AC mapping:** (AC-005), (AC-008), (AC-009), (AC-010)
- Provide links to README sections
- Provide links to other policies
- Provide links to CI configuration

**Implementation:**
```markdown
## References

For more information:

- [README Quick Start](README.md#quick-start) — Installation and running the agent
- [README Approval modes](README.md#approval-modes) — Change approval policies
- [SECURITY.md](SECURITY.md) — Security guidelines and vulnerability reporting
- [.github/workflows/locked-preflight.yml](.github/workflows/locked-preflight.yml) — CI workflow definition
- [.github/rulesets/pilot-main.json](.github/rulesets/pilot-main.json) — Branch protection rules
- [pyproject.toml](pyproject.toml) — Project metadata, dependencies, and tool configuration

If you have questions not answered here, open a discussion or issue on GitHub.
```

## Acceptance Criteria Mapping

| AC | Task | Status |
|---|---|---|
| (AC-001) | T-001 | File exists and readable ✓ |
| (AC-002) | T-002, T-004 | Setup and validation instructions ✓ |
| (AC-003) | T-003, T-005 | PR workflow documented ✓ |
| (AC-004) | T-004 | Validation section present ✓ |
| (AC-005) | T-008 | Links to README sections ✓ |
| (AC-006) | T-007 | Protected paths documented ✓ |
| (AC-007) | T-006 | Approval modes referenced ✓ |
| (AC-008) | All | Markdown format valid ✓ |
| (AC-009) | All | <500 lines requirement ✓ |
| (AC-010) | All | PR workflow complete ✓ |

## Implementation Notes

- Use relative markdown links (e.g., `[README](README.md#section)`)
- Link to .github files explicitly to explain CI/rulesets
- Keep language concise and developer-focused
- Each section 40-80 lines maximum
- Avoid duplicating README Quick Start content; link instead

## Exit Criteria

- [ ] T-001 (FR-001, FR-011, FR-012, NFR-001, NFR-002, AC-001, AC-002, AC-008, AC-009): Prerequisites section written
- [ ] T-002 (FR-002, FR-003, FR-004, NFR-002, NFR-003, AC-002, AC-004): Development Setup section written
- [ ] T-003 (FR-005, AC-003): Making Changes section written
- [ ] T-004 (FR-003, FR-004, FR-006, NFR-002, AC-002, AC-004): Validating Changes section written
- [ ] T-005 (FR-005, AC-003): Submitting PR section written
- [ ] T-006 (FR-006, FR-008, FR-010, NFR-003, AC-004, AC-007): Code Review section written
- [ ] T-007 (FR-009, FR-010, NFR-003, AC-006, AC-007): Protected Paths section written
- [ ] T-008 (FR-007, FR-008, FR-011, FR-012, NFR-001, NFR-002, NFR-003, AC-005, AC-008, AC-009, AC-010): References section written
- [ ] File passes markdown lint (if applicable)
- [ ] All links are correct and use relative paths
- [ ] Line count < 500
- [ ] File committed with Refs: onboarding-contributor-docs/T-### in commit message

## Critique

**Strengths:**
- Clear task-to-AC mapping ensures all requirements met
- Sections follow PRD order
- Linked content reuses README, avoiding duplication
- Commands are copy-paste ready for developers

**Potential gaps:**
- None identified; all PRD requirements have tasks

