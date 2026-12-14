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
- Traceability: Commit `07a5587` implements T-002; a subsequent commit records its `Refs` trailer.

## 2026-12-14 T-003
- Change: Added an append-only, sequenced JSONL ledger for usage, issue and pull request identifiers, and approval decisions. Each append is flushed and synced before returning; restore aggregates run state and fails closed on malformed or incomplete records. Checks: `uv run --locked --extra dev pytest -q` (127 passed); `uv run --locked --extra dev mypy --follow-imports=skip release_flow/ledger.py`; `uv run --locked --extra dev black --check release_flow/ledger.py tests/test_ledger.py`; `uv run --locked ruff check --isolated release_flow/ledger.py tests/test_ledger.py`; `dah check`; `git diff --check`.

## 2026-12-14 T-004
- Change: Added a shared call gate for the main agent, Operator, and CLI fallback. It durably reserves one premium-request unit and the call/runtime allowance before work, settles fractional SDK usage, persists iterations, and stops on exhausted, over-limit, missing, or interrupted usage. Added `.release-flow/` ignore handling and updated README guidance. Decision: DEC-006; one call may overrun its fixed reservation, and missing usage stops the iteration. Checks: an initial full-suite run exposed iteration-event validation fall-through, fixed before `uv run --no-sync pytest -q` (147 passed); `uv run --no-sync black --check release_flow/budget.py release_flow/ledger.py tests/test_budget.py tests/test_ledger.py`; isolated Ruff on the budget/ledger modules and tests; mypy with silent imported modules; `dah check` (PASS); `dah trace agentic-sdlc` (3/4 before the parser-compatible trace follow-up); `git diff --check`. `uv run --locked` could not run because the existing lockfile is stale; `--no-sync` was used without changing it.
- Traceability: Implementation commit `44ad0ac`; a follow-up records the parser-recognized `Refs: agentic-sdlc/T-004` trailer without rewriting history.

## 2026-12-14 T-005
- Change: Added quota reservations before issue and pull-request API calls, durable refusal events, and successful publication identifiers. Interrupted or uncertain requests continue consuming quota after restore; a confirmed GitHub 4xx rejection releases its reservation. Checks: targeted core/budget/ledger tests (69 passed); full suite (156 passed); scoped Black, Ruff, and mypy for budget/ledger code; `dah check` (PASS); `git diff --check`. Black's scoped check on `core.py` reported existing whitespace in adjacent legacy methods; no broad reformat was applied. `uv run --no-sync` rewrote registry URLs in `uv.lock`; restored the generated change without modifying dependency manifests.

## 2026-12-14 T-006
- Change: CI checks now resolve the current PR head SHA, fail closed for absent, failed, pending-at-timeout, or unknown results, and re-check the head before passing. Merges require passing checks for the unchanged SHA, send that SHA as GitHub's merge precondition, and succeed only when the API returns `merged: true`. A failed gate marks the iteration unsuccessful; `--no-wait-ci` no longer bypasses CI. Checks: `.venv/bin/pytest tests/test_core.py -q` (41 passed); `.venv/bin/pytest -q` (169 passed); isolated Ruff on the changed test file excluding pre-existing F401/F841 findings; `git diff --check`. Verified PyGithub's merge signature accepts the `sha` precondition.

## 2026-12-14 T-007
- Change: Operator review now receives the full candidate diff, changed-file list, and captured pytest command/output before commit or publication. Non-PASS and unavailable judgements block commit, push, PR creation, and merge; legacy custom judge templates still receive the evidence. Checks: `.venv/bin/pytest tests/test_operator.py tests/test_core.py -q` (72 passed); `.venv/bin/pytest -q` (174 passed); isolated Ruff excluding pre-existing F541/F401/F841/E722 findings; `git diff --check`; DAH check PASS. Mypy reports 16 existing errors in `core.py` and `judge.py`; Black reports all changed Python files were already unformatted at HEAD. Deviation: none.
- Traceability: Implementation commit `e583aec` carries reference text outside the parser's trailer block; this follow-up records `Refs: agentic-sdlc/T-007` as a Git-recognized trailer without rewriting history.
