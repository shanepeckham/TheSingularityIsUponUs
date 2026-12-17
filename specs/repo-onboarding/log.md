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

## 2026-12-17 T-003

- Change: Add eight best-practice checks with severities, an assess entry point that stores digest-cited findings outside the target, self-onboarding, and pilot runs with the third pilot read from ONBOARDING_PILOT_REPO and skipped when empty.
- Checks: `tests/test_onboarding.py` failed first, then 12 passed; Black and Ruff clean on changed files. Deviation: none.

## 2026-12-17 T-004

- Change: Rank validated findings by severity then evidence count and queue one onboarding-lane backlog item per finding; deterministic text keeps repeat runs from adding duplicates.
- Checks: `tests/test_onboarding.py` failed first, then 14 passed with `tests/test_backlog.py`; Black and Ruff clean. Deviation: none.

## 2026-12-17 T-005

- Change: Keep repository memory keyed by evidence digest so unchanged CI files reuse parsed commands and only changed evidence is reassessed; record per-finding resolved outcomes after reassessment.
- Checks: `tests/test_onboarding.py` failed first, then 16 passed; `tests/test_spec_run.py` 32 passed; Black and Ruff clean. Deviation: none.

## 2026-12-17 T-006

- Change: Move DAH and generic prompt methods into a registered HarnessAdapter set chosen by SpecRequest.harness (default DAH, generic for non-DAH plugins); legacy requests infer the harness from the stored agent; expose the choice in the dashboard, API, and CLI.
- Checks: `tests/test_harness.py` failed first; harness, spec-run, dashboard, and pilot-CLI tests 77 passed; Black and Ruff clean. Deviation: none.

## 2026-12-17 T-007

- Change: Add a bounded loop (at most 3 cycles) that onboards, delivers the top queued finding through a SpecRun-backed deliverer with the selected harness, and reassesses; it stops on any budget or control refusal and refuses discovered commands that the owner has not confirmed.
- Checks: `tests/test_onboarding.py` failed first, then 20 passed; Black, Ruff, and mypy clean for onboarding. Deviation: none.

## 2026-12-17 T-008

- Change: Add an `onboarding` ledger event (stage, cycle, items) with restore and validation, and `GET /api/onboarding`, which returns ranked findings with backlog state, the ranked backlog, the cycle count, and the stop reason.
- Checks: 3 new tests failed first, then `tests/test_ledger.py`, `tests/test_onboarding.py`, and `tests/test_dashboard.py` passed (77); Black, Ruff, and mypy clean for the changed files. Deviation: the dashboard API test lives in `tests/test_onboarding.py`, not `tests/test_dashboard.py`, so it can reuse the onboarding fixture; it calls MissionControl directly.

## 2026-12-17 T-009

- Change: Add `release-flow onboard <path>`. It prints the profile, checks, and ranked findings without writing to the target, and refuses state directories inside the target. `--queue` queues findings, `--confirm-command` with `--owner` records confirmation, and `--loop --yes` delivers through SpecRun with the chosen harness while the spec lane is enabled. Document it in the README.
- Checks: 3 CLI tests were added, and `tests/test_onboarding.py` passed (25). The full suite `pytest tests test_security.py` passed (334) on Python 3.12, and a real self-onboarding of Singularity left `git status` unchanged. Black and Ruff are clean for the changed lines. Deviation: NFR-004 is partly verified. Every changed module byte-compiles on Python 3.10.20, but the locked 3.10 suite could not install because files.pythonhosted.org was unreachable; blocker B-001.

## 2026-12-17 T-010

- Change: Conflict findings no longer quote target CI text; spec_delivery fences finding text as untrusted data and neutralises embedded fences.
- Checks: tests/test_onboarding.py + tests/test_spec_run.py 59 passed; failing first confirmed. Deviation: none.

## 2026-12-17 T-011

- Change: Checkout reads go through checkout_file, which skips symlinks, non-regular files, and paths that resolve outside the target; _read_small caps reads; evidence digests stream in chunks.
- Checks: tests/test_onboarding.py + tests/test_spec_run.py 60 passed; failing first confirmed. Deviation: none.

## 2026-12-17 T-012

- Change: spec_delivery raises AwaitingApproval when SpecRun.run opens no PR; the loop records the run ID, marks the item awaiting_approval, and stops; a failed backlog transition stops with backlog conflict.
- Checks: tests/test_onboarding.py + tests/test_ledger.py 54 passed; failing first confirmed. Deviation: the backlog item moves to awaiting_approval (not left queued) so a rerun never starts a duplicate agent session.

## 2026-12-17 T-013

- Change: Budget and pilot refusals raised during delivery stop the loop with a stop event; the CLI adds a runtime budget control from BudgetConfig.max_runtime_minutes.
- Checks: tests/test_onboarding.py 31 passed; failing first confirmed. Deviation: none.

## 2026-12-17 T-014

- Change: assess records rejected built-in findings via EvidenceStore.record_finding instead of aborting; loading saved state stays strict.
- Checks: tests/test_onboarding.py 32 passed; failing first confirmed. Deviation: none.

## 2026-12-17 T-015

- Change: Loop ledger ID is onboarding-<target key> via loop_ledger_id(source); CLI and MissionControl.onboarding default use it.
- Checks: test_onboarding, test_ledger, test_dashboard: 88 passed; failing first confirmed. Deviation: none.

## 2026-12-17 T-016

- Change: state_directory refuses a resolved state path equal to or inside the target, so assess, run_loop, and the dashboard all enforce it.
- Checks: test_onboarding + test_dashboard 64 passed; failing first confirmed. Deviation: none.

## 2026-12-17 T-017

- Change: the first live DAH loop on Singularity (run 2f429661) failed validation with 1 failed, 342 passed. `test_cli_passes_budget_limits_to_flow` hit `ImportError` from `from ..utils import setup_logging`, then `AttributeError` on `args.verbose`. The test passed only in the main checkout through test ordering. Moved `setup_logging` into the package; `utils.py` re-exports it. Restored the logging flags that commit b90b9d4 removed.
- Checks: target test 1 passed in isolation (failed first); full suite 343 passed. Deviation: validation used the owner-confirmed local venv because files.pythonhosted.org is unreachable (DEC in state.json).

## Live pilot · AC-028

- Run: `bdd926c84bf345a69ebb7e09e8d1de7d` generated the contributor-docs candidate and passed 343 tests using the owner-confirmed local venv. The first publication attempt stopped because autonomous drafts require a GitHub review rule.
- Decision: the product owner approved one required approving review on `main` (DEC-012). Updated the existing main ruleset, changing only `required_approving_review_count` from 0 to 1.
- Result: resumed the same candidate and created open draft PR #22. No merge was performed. AC-028 is verified.
- Remaining: Python 3.10 validation is blocked because files.pythonhosted.org is unreachable; Q-001 still needs the third pilot repository name.

## 2026-12-17 Python 3.10 validation

- On `main` at `a78b218`, the mirror supplied by the product owner (DEC-014) resolved and installed the locked dependencies in a temporary environment. No repository package settings or lockfile changed.
- Checks: `uv run --python 3.10 --locked --extra dev --default-index "$PYPI_MIRROR" pytest tests test_security.py -q --override-ini addopts= -p pytest_asyncio.plugin` reported 343 passed on CPython 3.10.20. Pytest plugin autoload was disabled, as in locked preflight. This verifies NFR-004 and clears B-001.
- Separate blocker: the repository-wide DAH strict check already failed on `main` for the contributor-docs spec (B-003).

## 2026-12-17 B-003 and Q-001 follow-up

- Change: Repair the contributor-docs spec trace and record the product owner's bossanova proposal as IN-041. The repository root has a Python `pyproject.toml` requiring Python 3.11+ and a TypeScript `web/package.json`, so the proposed whole-repository target does not meet the existing non-Python pilot description.
- Checks: `dah trace onboarding-contributor-docs --matrix` reports no gaps; `dah check --strict` passes with the contributor-docs draft-metric warning. No pilot was run.
- At this point, Q-001 remained open while awaiting the product owner's target selection.

## 2026-12-17 Q-001 decision

- Decision: The product owner selected `bossanova/web` as the TypeScript-only third-pilot target (DEC-015). The local subproject contains `package.json` and `tsconfig.json` but no `pyproject.toml`.
- Follow-up: Run the pilot only after separate explicit live-run approval; no target code or workflow was run or changed.

## 2026-12-17 Read-only bossanova/web pilot

- Run: `.venv/bin/release-flow onboard /Users/shanepeckham/sources/bossanova/web --state-dir "$HOME/.release-flow/bossanova-web-pilot"` completed successfully. The assessment used no loop, queue, command confirmation, target commands, or publication.
- Profile: Validation contract `unknown`; project `.` uses `package.json` and reports 6 tests. Two of 8 best-practice checks passed (`automated_tests`, `reproducible_install`); six findings remain: high `ci_workflow`; medium `license`, `security_policy`; low `code_owners`, `contributor_docs`, `dependency_updates`.
- Evidence: Seven hashed evidence records and zero rejected findings were stored under `~/.release-flow/bossanova-web-pilot/onboarding/b7ccf44caf5d565e/` in `evidence.json` and `memory.json`.
- Target status: The post-run Git status scoped to `bossanova/web` is clean; the pre-run repository status showed only changes outside that subdirectory.
- Result: This read-only profile does not establish an SM-001 match because its validation contract is unknown. Compare it with applicable CI workflows before claiming the third-pilot metric. No live delivery was attempted.
