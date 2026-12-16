# Log: Repo Onboarding

<!-- One entry per task, newest last:
## YYYY-MM-DD T-001
- Change: ... Checks: `<test>` failed first, then passed; `<command>` passed. Deviation: none or DEC-...
-->

## 2026-12-17 T-001

- Change: Add read-only repository profiling from CI run steps, nested manifests, and conflicts with file-name discovery; inspect_target reports the contract.
- Checks: `tests/test_onboarding.py` failed first (no module), then 5 passed; spec-run and dashboard suites pass; Black and Ruff clean. Deviation: none.

## 2026-12-17 T-002

- Change: Add an evidence store with SHA-256 digests and untrusted markers, citation and control-directive checks for findings, and specialist envelope validation that records rejection reasons (contracts adapted from Agentaeology, MIT).
- Checks: `tests/test_onboarding.py` failed first, then 9 passed; Black and Ruff clean. Deviation: none.
