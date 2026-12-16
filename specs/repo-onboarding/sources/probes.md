---
spec: repo-onboarding
doc: source
status: captured
---
# Local probes, 2026-12-16

Observations by the assistant from local commands and file inspection.

## Release Flow discovery against Agentaeology

Command: `inspect_target(Path("/Users/shanepeckham/sources/agentaeology"))` from `release_flow/spec_run.py`.

Output: `test_command='python3 -m pytest -q'`, `allowed_paths=('src/**', 'tests/**')`, evidence `15 Python test files`.

`git ls-files '*test_*.py'` in Agentaeology lists 15 files: 8 under `oni-android-port/tests/` and 7 under `tests/`. `oni-android-port/` has its own `pyproject.toml` and `uv.lock`.

The committed Agentaeology CI (`.github/workflows/validate.yml`) runs `PYTHONPATH=src python -m unittest discover -s tests -v` and `python3 scripts/validate_repository.py`. The uncommitted local version runs both through `uv run --frozen`.

`PYTHONPATH=src python3 -m unittest discover -s tests -p test_evidence_memory.py` in Agentaeology: 27 tests pass.

## Release Flow discovery against Singularity

`inspect_target(Path("."))` in Singularity returns `test_command='python3 -m pytest -q'` and `allowed_paths=('release_flow/**', 'tests/**')`. Singularity CI (`.github/workflows/locked-preflight.yml`) runs `uv run --locked --extra dev --default-index https://pypi.org/simple pytest tests test_security.py -q --override-ini addopts= -p pytest_asyncio.plugin`.

Measured: discovery matches the CI validation command for 0 of the 2 inspected pilot repositories.

## Release Flow code

- `_detect_test_command` in `release_flow/spec_run.py` returns `python3 -m pytest -q` when any tracked file is named `test_*.py` or `*_test.py`; it does not read CI workflows.
- `inspect_target` results are shown as editable defaults in the dashboard (`dashboard.py`, `dashboard_api.py`).
- `build_prompt` and `build_spec_prompt` choose the DAH workflow text when the agent name starts with `dah-`.
- `operator_prompts/assess.md` asks for a structured report with severity ratings and no evidence citations.
- `tests/test_harness.py` and `tests/test_spec_run.py`: 37 tests pass under pytest.
- `pyproject.toml` declares `requires-python = ">=3.10"`.

## Agentaeology code

- `evidence.py` validates claims: each claim cites existing evidence IDs, has confidence in [0, 1], lists counter-evidence, and is rejected when it resembles a workflow control directive. Evidence items record SHA-256 digests and `untrusted_evidence: true`.
- `agent_outputs.py` validates each specialist envelope: exact fields, size limit, matching run ID, agent, and target, allowed status values, and per-agent permission to add items or claims.
- `memory.py` keys run memory by evidence hash, skips unchanged evidence, and supersedes earlier records.
- `pyproject.toml` declares `requires-python = ">=3.11"`; both repositories use the MIT license.
