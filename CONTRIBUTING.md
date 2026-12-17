# Contributing to Release Flow

Thank you for your interest in contributing! This document explains how to set up your development environment, validate your changes, and submit a pull request.

## Prerequisites

Before you can contribute, ensure you have:

- **Python 3.10 or later** ([download](https://www.python.org/downloads/))
- **Git** ([install guide](https://git-scm.com/book/en/v2/Getting-Started-Installing-Git))
- **uv package manager** (recommended; [install](https://docs.astral.sh/uv/getting-started/installation/))
  - Fallback: **pip** (Python package installer; included with Python)

## Development Setup

### 1. Clone the repository

```bash
git clone https://github.com/shanepeckham/TheSingularityIsUponUs.git
cd TheSingularityIsUponUs
```

### 2. Install dependencies

**Option A: uv (recommended)**

```bash
uv sync --extra dev
```

**Option B: pip**

```bash
pip install -e .
pip install -e ".[dev]"
```

For detailed setup instructions, see [README Quick Start](README.md#quick-start).

### 3. Verify installation

```bash
uv run python -m pytest --co -q  # List all tests
uv run ruff check . --select E,W        # Quick linting check
uv run mypy --version                   # Type checker available
```

## Making Changes

### Create a feature branch

```bash
git checkout -b feature/your-feature-name
```

Use descriptive branch names:
- `feature/add-logger` for new features
- `fix/auth-token-leak` for bug fixes
- `docs/update-readme` for documentation

### Make your changes

- Keep commits logical and focused
- Write clear commit messages (see [Submitting a Pull Request](#submitting-a-pull-request) section)
- Test as you go (see [Validating Changes Locally](#validating-changes-locally) section)

## Validating Changes Locally

Before submitting a pull request, run the same validation checks the CI pipeline will run:

### Run tests

```bash
uv run python -m pytest tests/ test_security.py -q
```

This runs all unit tests and security tests. All tests must pass before opening a PR.

### Run linting

```bash
ruff check .
```

Ruff checks configured style, import, and common Python errors. Fix any issues it reports.

### Run type checking

```bash
mypy .
```

MyPy verifies type hints and catches type mismatches. Resolve any type errors before submission.

### Run all checks together

```bash
uv run python -m pytest tests/ test_security.py -q && ruff check . && mypy .
```

If all commands complete without errors, your changes are ready for review.

## Submitting a Pull Request

### 1. Push your branch

```bash
git push origin feature/your-feature-name
```

### 2. Open a pull request

Go to the repository on GitHub and create a pull request from your branch to `main`.

**Pull request title:**
- Use clear, imperative tense
- Good: "Add logging middleware"
- Avoid: "Added logging", "Logging feature"

**Pull request description:**
- Briefly explain the problem or feature
- Reference any related issues (#123)
- Describe what changed and why
- Mention any testing you performed
- If your PR touches protected paths (see [Protected Paths](#protected-paths-and-special-considerations) section), mention it explicitly

**Example PR description:**

```
Fixes #42: Add error handling for API timeouts

Changes:
- Adds timeout parameter to API client
- Returns graceful error message on timeout
- Adds 3 test cases for timeout scenarios

Testing:
- All existing tests pass
- New tests verify timeout behavior
- Tested locally with slow network simulation
```

### 3. Address feedback

Reviewers may request changes. Update your branch and push; the PR will auto-update.

```bash
git add -A && git commit -m "Address review feedback"
git push origin feature/your-feature-name
```

**Do not force-push.** Reviewers use the commit history to understand your changes.

## Code Review and Approval Process

### Automated checks (CI)

The **Locked preflight** GitHub Actions workflow runs the test suite, including `test_security.py`, on every PR. Run the following additional checks locally before opening a PR:
- Linting checks (`ruff`)
- Type checking (`mypy`)

Your PR must pass all automated checks before it can be merged. If any check fails:
1. Read the error message carefully
2. Run the same check locally to reproduce
3. Fix the issue
4. Push again; CI will re-run

### Human review

The supported approval modes are described in the README:
- **Human (default):** pause for recorded human approval before issue, pull-request, and merge actions.
- **Autonomous:** limited to the internal documentation pilot; eligible drafts can be published without a local decision, but merges and protected-path changes remain human-owned. See [README Approval modes](README.md#approval-modes).

Do not merge your own PRs. Wait for the required review approval; protected-path changes also require approval from the relevant code owner listed in [.github/CODEOWNERS](.github/CODEOWNERS).

### Stale approvals

If you push new changes after approval, stale approvals are dismissed and re-review is required. This ensures reviewers see all final changes.

## Protected Paths and Special Considerations

Some repository files have special approval requirements due to security, stability, or policy. If your PR modifies any of the following paths, human approval is **required** before commit:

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

**If your change touches any protected path:**
1. Mention it prominently in your PR description
2. Expect extended review time
3. Address all reviewer feedback completely
4. Only maintainers can approve protected-path changes

Changes to protected paths always require human approval; there is no automated bypass.

## References

For more information:

- [README Quick Start](README.md#quick-start) — Installation and running the agent
- [README Approval modes](README.md#approval-modes) — Change approval policies
- [SECURITY.md](SECURITY.md) — Security guidelines and vulnerability reporting
- [.github/workflows/locked-preflight.yml](.github/workflows/locked-preflight.yml) — CI workflow definition
- [.github/rulesets/pilot-main.json](.github/rulesets/pilot-main.json) — Branch protection rules
- [.github/CODEOWNERS](.github/CODEOWNERS) — Code owner list
- [pyproject.toml](pyproject.toml) — Project metadata, dependencies, and tool configuration

If you have questions not answered in this document, open a GitHub discussion or issue on the repository.

---

**Thank you for contributing!** Your work makes this project better.
