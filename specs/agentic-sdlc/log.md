# Log: Agentic Sdlc

<!-- One entry per task, newest last:
## YYYY-MM-DD T-001
- Change: ... Checks: `<test>` failed first, then passed; `<command>` passed. Deviation: none or DEC-...
-->

## 2026-12-12 T-001
- Change: Refreshed `uv.lock`, restored enforced Operator model separation, and fixed security test imports and assertions. Checks: `UV_DEFAULT_INDEX=https://pypi.org/simple uv sync --locked --extra dev && UV_DEFAULT_INDEX=https://pypi.org/simple uv run pytest tests test_security.py -q` (103 passed); `uv lock --check --default-index https://pypi.org/simple`; `uv run python test_security.py`; `dah check`. Deviation: used the public package index because the environment's default is not portable.
- Traceability: The rebase incorporated the implementation in `d7af79c` without a task trailer. The follow-up commit supplies the trailer without rewriting history. After the rebase, the PyPI locked install, all 103 tests, and `dah check` passed again.

## 2026-12-13 T-002
- Change: Added `BudgetConfig`, public package export, six non-negative CLI settings, README usage, and tests for defaults, overrides, zero values, negative inputs, and CLI wiring. The CLI and README clarify that enforcement is not implemented yet. Checks: `uv run --locked --extra dev pytest tests/test_config.py -q` (41 passed); `uv run --locked --extra dev pytest -q` (110 passed); `uv run --locked ruff check --isolated --ignore F541 release_flow/config.py release_flow/cli.py release_flow/__init__.py tests/test_config.py`; `dah check`; `dah trace agentic-sdlc`; `git diff --check`. Ruff's project-config invocation could not parse the existing `ruff.toml`; isolated Ruff reported only two pre-existing F541 findings in unchanged CLI code, which were excluded for the targeted lint run.
- Traceability: Commit `07a5587` implements T-002; a follow-up commit provides a parser-recognized task reference.
