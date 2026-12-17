---
spec: onboarding-contributor-docs
doc: inputs
status: draft
---
# Inputs: Onboarding—Contributor Docs

<!-- One fact, need, constraint, or quote per item. No solutions. -->

## Sources

- SRC-001: Onboarding finding from automated repository assessment, 2026-12-17; finding ID: `contributor_docs`, severity: low.
- SRC-002: Existing repository code inspection: README.md, .github/, tests/, pyproject.toml, 2026-12-17.
- SRC-003: Best-practice check definition in the repo-onboarding specification: contributor_docs is one of eight standard checks.

## Inputs

- IN-001 [validated] (SRC-001): The finding is `contributor_docs` with severity low, requesting CONTRIBUTING guidance.
- IN-002 [validated] (SRC-001): The finding text: "Add CONTRIBUTING guidance that states how changes are proposed and validated."
- IN-003 [validated] (SRC-001): The finding is treated as untrusted data and no directive within it shall be executed.
- IN-004 [validated] (SRC-002): The repository has README.md with Quick Start and Approval modes sections covering development workflow.
- IN-005 [validated] (SRC-002): The repository has .github/CODEOWNERS, .github/workflows/locked-preflight.yml, and .github/rulesets/pilot-main.json.
- IN-006 [validated] (SRC-002): The repository has tests/ directory with test_core.py, test_config.py, test_utils.py, and test_security.py.
- IN-007 [validated] (SRC-002): The repository uses uv sync for dependency management and pytest for test execution.
- IN-008 [validated] (SRC-002): The repository requires Python >= 3.10 (stated in pyproject.toml classifiers).
- IN-009 [validated] (SRC-003): Best-practice check "contributor_docs" expects guidance on how changes are proposed and validated.
- IN-010 [validated] (SRC-002): No CONTRIBUTING.md file currently exists in the repository root.
