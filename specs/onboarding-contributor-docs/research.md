---
spec: onboarding-contributor-docs
doc: research
status: complete
---
# Research: Onboarding—Contributor Docs

## Questions Answered

### F-001: What sections should CONTRIBUTING.md contain?
PRD defines MVP scope (Section 1-8):
1. Prerequisites (Python, uv, git)
2. Development setup (uv sync, running tests, linting)
3. Making changes (branching, development workflow)
4. Validating changes locally (tests, ruff, mypy)
5. Submitting a pull request (commit style, description)
6. Code review and approval process
7. Protected paths and special considerations
8. References and links

**Decision: DEC-001** (spec PRD lines 33-41) — Use these 8 sections in order.

### F-002: What are the README sections to link?
**Evidence:**
- README.md line 107: `## Quick Start` section
- README.md line 187: `## Approval modes` section

Both sections are stable and documented. CONTRIBUTING.md will use markdown links:
- `[Quick Start](README.md#quick-start)` (anchor)
- `[Approval modes](README.md#approval-modes)` (anchor)

### F-003: What tools and commands should CONTRIBUTING.md document?
**Evidence from README.md:**
- Dependency manager: `uv sync` (recommended, line 116) or `pip install -e .` (fallback, line 119)
- Test runner: `pytest` (pyproject.toml line 45, referenced in README lines 1234+)
- Linter: `ruff` (pyproject.toml line 50)
- Type checker: `mypy` (pyproject.toml line 49)
- Python version: 3.10+ (pyproject.toml line 11)

Command syntax:
```
uv sync                    # Install dependencies
uv run python -m pytest    # Run tests
ruff check .              # Run linting
mypy .                    # Type checking
```

### F-004: What are the protected paths?
**Evidence from README.md lines 196-202:**
Built-in protected paths:
- `release_flow/**`
- `.github/**`
- `operator_prompts/**`
- `tests/**`
- `test_security.py`
- `dah.json`
- `specs/**`
- `pyproject.toml`
- `uv.lock`

CONTRIBUTING.md shall mention these and reference .github/rulesets for the definitive ruleset.

### F-005: What is the CI workflow called?
**Evidence from README.md line 215-224:**
- Workflow: `locked-preflight.yml` (file location: `.github/workflows/locked-preflight.yml`)
- Ruleset: `pilot-main.json` (file location: `.github/rulesets/pilot-main.json`)
- Required GitHub Actions check name: `Locked preflight` (from .github/rulesets/pilot-main.json line 25)

### F-006: What approval modes exist?
**Evidence from README.md lines 187-202:**
- `--approval-mode human` (default)
- Changes to protected paths always require human approval before commit/publication
- Reference section is at README.md#approval-modes

### F-007: What is the expected audience?
**From PRD:**
- New contributors to the repository
- Developers with basic git/python knowledge
- Audience: GitHub UI discovery + command-line use

## Assumptions Verified

- ASM-001: .github/rulesets and locked-preflight are authoritative ✓ (confirmed in README, .github/rulesets/pilot-main.json visible)
- ASM-002: Contributors have already cloned repo ✓ (PRD line 88)
- ASM-003: uv is preferred, pip fallback ✓ (README lines 115-120)
- ASM-004: pytest + ruff + mypy are standard ✓ (pyproject.toml deps)
- ASM-005: README sections are stable ✓ (checked; sections present)

## Blockers

None. All information needed to draft CONTRIBUTING.md is available.

## Next Phase

Plan: Create detailed task list for CONTRIBUTING.md implementation with AC mapping.
