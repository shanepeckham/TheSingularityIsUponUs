# Log: Agentic Sdlc

<!-- One entry per task, newest last:
## YYYY-MM-DD T-001
- Change: ... Checks: `<test>` failed first, then passed; `<command>` passed. Deviation: none or DEC-...
-->

## 2026-12-26 T-030

- Change (DEC-015): Added append-only blocker/decision lifecycles; choices are recorded before actions and outcomes afterward. Specification cards show the reason, requirements, evidence and valid options. Human decisions continue asynchronously with saved limits; requirement edits create linked immutable revisions.
- Automatic repair is explicitly opt-in and covers failed independent reviews and read-only validation failures. It retains cumulative root limits, fresh tests/review, unknown-usage stops, protected-path approvals and human-owned merge gates. Repeated unchanged repairs require a specification decision instead of another automatic attempt.
- Mission Control groups attempts while retaining per-attempt APIs and evidence. The spec audit appendix/export records actors, policies, reasons, alternatives, exact trees, budgets, timestamps and outcomes without editing frozen inputs. Interrupted choices reconcile existing replacements/approvals instead of repeating work.
- Checks: five initial controller regressions failed before implementation. Final full suite: 541 passed. Four-module mypy, isolated Ruff, JavaScript syntax and whitespace checks passed. Cross-instance ledger integration exposed stale append sequences; synchronized restore/append fixes passed the added regression.
- Independent review: Complete after resolving unanswered-blocker execution, revision-parent lookup, denied-merge reconciliation and file-limit auditing. Regression tests cover interrupted outcome/blocker writes and changed pending limits, retaining one engineering call and immutable authorizations.
- Isolated browser checks verified one interactive card, Markdown tables, Spec-stage evidence, linked revision continuation with saved limits, unchanged original input and one grouped run. Export activation and exact Markdown blob/filename were verified with intercepted download dispatch; the hosted browser did not expose a native download event.
- The fixture was stopped and removed. No live models or existing-run changes were performed; the separate untracked continuous-PRD initiative remains untouched.

## 2026-12-27 T-030 publication

- Publication (DEC-016): The owner explicitly requested commit, push and PR after the existing DAH failures were disclosed. Revalidated 541 passing tests, four-module mypy, isolated Ruff, JavaScript syntax and whitespace. Remote main matches the branch base.
- Publish only the scoped implementation and audit documents; disclose the unchanged historical duplicate IDs, missing references and separate unfinished-spec gate in the PR. Do not bypass Git hooks, fabricate historical evidence, merge or include the untracked continuous-PRD draft.

## 2026-12-26 T-028 and T-029

- Recovered tested candidate `c406aa55ac8ba83beb825ed45c16d09194276b4c` from run `a9791f7f538d428e9c466107613ad441`, fixing RV-051 lazy GitHub reads and RV-052 bounded SQLite pause checks. Child ledgers retain immutable ancestor premium/runtime baselines.
- Bounded repairs, unchanged product escalation, root limits and unknown usage now apply to repair creation, requeue, execution and scheduling. Mission Control exposes chain consumption, escalation, stage artifacts and formatted Markdown. Review remains non-overridable; the controller independently verifies future publication trailers.
- Tests: three new parent regressions failed first. Independent review found root-budget replenishment; corrected by retaining the lowest historical caps. Worker checks: 218 passed. Final full suite: 513 passed, plus the new effective-budget display regression; parent controller/dashboard: 129 passed. Seven-module mypy, isolated Ruff, JavaScript and whitespace checks passed.
- Browser fixture verified root navigation, no repair override, rendered Markdown table, source toggle, publication artifact and repair-limit inputs. Independent scoped verdict: Complete. DAH strict check remains blocked by historical trace defects and the separate unfinished continuous-PRD spec. No approvals or historical evidence were fabricated; no live model, publication, merge or existing-run mutation occurred.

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

## 2026-12-14 T-008
- Change: Added `autonomous` and `human` approval modes for issue creation, pull-request creation, and merges. Every decision is persisted before the requested action; rejected publication releases its reserved quota, autonomous merges are denied, and a PR head change during human approval blocks the merge. Added CLI/config coverage and documented the modes. Checks: `.venv/bin/pytest tests/test_approval.py tests/test_config.py tests/test_core.py -q`; `.venv/bin/pytest tests test_security.py -q` (189 passed); isolated Ruff on changed Python files excluding pre-existing F541/F401/E722/F841 findings; Black on the new approval module and tests; `git diff --check`; DAH check PASS. The repository Ruff configuration remains unparsable by the installed Ruff; DAH MCP does not expose `guidance`, so local plugin guidance returned `full`. Deviation: reused existing ledger approval records; no ledger change was needed.
- Traceability: Implementation commit `73f618f`; this follow-up keeps its `Refs` trailer in Git's parser-recognized block without rewriting history.

## 2026-12-14 T-009
- Change: Added built-in protected-path patterns and configurable additional patterns. The controller now obtains changed paths from a NUL-delimited Git diff, detects renames and spaces safely, and asks for recorded human approval before commit whenever protected paths change, regardless of approval mode. Checks: protected-path tests initially failed before implementation; `.venv/bin/pytest tests/test_approval.py tests/test_core.py tests/test_config.py -q` (108 passed); `.venv/bin/pytest tests test_security.py -q` (202 passed); isolated Ruff excluding pre-existing F541/F401/E722/F841 findings; Black on `approval.py` and `test_approval.py`; `git diff --check`; DAH check PASS. The repository Ruff configuration remains unparsable by the installed Ruff. Decision: DEC-007.

## 2026-12-14 T-010
- Change: Added configurable plugin-root loading for all DAH agents and skills, shared rules, and the bundled local MCP server; wired session options and DAH workflow guidance into authoring sessions; persisted loaded assets and load failures. Invalid local assets fail before budget admission or Operator work; SDK session-creation failures are recorded, block CLI fallback, and stop continuous retries. Checks: focused Harness/core/config/ledger tests (118 passed); full suite (205 passed); local probe loaded 8 agents and 10 skills from the supplied plugin; Black, isolated Ruff, mypy for Harness/ledger, `git diff --check`, and `dah check` passed. Deviation: live SDK spike is deferred because it would transmit repository context to an external model; F-009 remains.
- Traceability: Implementation commit `5c4bdd5`; this follow-up records the parser-recognized `Refs` trailer without rewriting implementation history.

## 2026-12-15 T-011 through T-014

- T-011: Pilot intake, ledger, commit, and PR share the DAH task reference and run ID. The supervised single-prompt path also accepts `--task-ref` and writes Git-recognized trailers.
- T-012: SQLite preserves deduplicated prompts and proposal identity. Human decisions bind to the prepared tree and base. An uncertain PR creation restores the reserved slot and reconciles the exact draft; it does not send another create request.
- T-013: The locked command passed on the provisioned environment. Isolated preflight failure blocks publication. Added CI, code owners, and an importable GitHub ruleset. Public `main` rules returned none before rollout; no remote settings changed. A fresh clone failed to restore missing locked wheels because the host could not reach `files.pythonhosted.org`, including with the existing uv cache.
- T-014 (F-004, DEC-008): The publisher handles one Markdown proposal in a disposable clone, with no SDK tool invocation or merge capability. Tests cover a dirty source checkout, path escape and symlink rejection, pause, draft-only creation, base changes, and all four baseline calculations. No live pilot ran.
- Checks: locked CI command (229 passed); scoped Black, Ruff, and mypy; workflow/ruleset check-name agreement; `git diff --check`; DAH strict check. Deviation: T-011 through T-014 land together because the draft publisher, state, and locked gate depend on the same recovery contract.

## 2026-12-15 T-015

- Change (DEC-009): Added a password-protected loopback dashboard that uses the existing pilot gates, durable queue, and candidate-specific decisions. Stop remains available during a run. GitHub still owns review and merge, and GitHub rules were not changed.
- Checks: locked CI command (233 passed), including authenticated HTTP flows, escaped proposal display, GitHub rule gating, and pause during an active run; scoped Ruff and mypy; DAH strict check. No live pilot ran.

## 2026-12-15 T-016

- Change: Fixed same-origin browser forms without relaxing origin validation and added explicit repository selection and checkout display.
- Checks: targeted tests failed before the fix and passed afterward; full suite (237 passed); scoped Black, Ruff, and mypy; browser enabled and paused an isolated mock pilot; DAH strict check. No live pilot ran or GitHub rules changed.

## 2026-12-15 T-017

- Change (DEC-010): Added a spec-run lane. An owner points at a Markdown spec in any local target checkout. DAH RPI runs in auto mode in an isolated clone with the plugin loaded. The controller enforces allowed and denied paths, runs the owner's test command without a shell or token, binds approval to the candidate tree, and opens one draft PR with `Refs` and `Run-ID` trailers. Reconciliation and pausing are covered, the pause switch is separate from the docs pilot, and autonomous publication requires a review rule. Wired the lane into the dashboard and CLI.
- Checks: full suite (246 passed), including isolation, path and protected-file blocks, test-gate failure, exact-tree approval, pause, quota, review-rule refusal, and uncertain-create reconciliation; scoped Black, Ruff, and mypy. No live model or GitHub run occurred.

## 2026-12-15 T-018

- Change (DEC-008, DEC-010): Show pause and run activity per lane. Reject paused starts before scheduling, while allowing reconciliation of uncertain drafts.
- Checks: 30 dashboard, spec-run, and pilot tests passed. No live job or GitHub state changed.

## 2026-12-15 T-019

- Change: Poll authenticated worker status without reloading forms. Show recorded execution on run cards and explain how to reconnect when the target or state directory is missing.
- Checks: 22 targeted tests, scoped Black, Ruff, and mypy. Edge confirmed a synthetic run changed status without a page reload. No live job or GitHub state changed.

## 2026-12-16 T-020

- Change (DEC-011): The runtime budget is now restored from recorded call runtime instead of wall-clock time since the first ledger event. The spec lane shows a single **Allow** / **Pause** toggle that explains its default-paused kill switch.
- Checks: new idle-gap test failed before the fix and passed after; 60 budget, dashboard, ledger, and spec-run tests; scoped Black and Ruff. No live job or GitHub state changed.

## 2026-12-16 T-021

- Change: Prefer a virtual-environment CLI unless explicitly overridden. Disable CLI auto-update for spec sessions and clean up failed starts with actionable errors.
- Checks: SDK 0.1.22 failed on the protocol 4 ISO timestamp. CLI 0.0.403 passed protocol 2 ping and controller session creation with DAH configured and prompt sending mocked. Regression failed before the fix; 22 tests, Black, Ruff and mypy passed. No live job retry.

## 2026-12-16 T-022

- Change: Show the last controller step, SDK-reported model and latest subagent event in the spec-run card. Poll the current run and retain recent metadata in the ledger without copying message or tool payloads.
- Checks: Targeted dashboard, ledger, spec-run and budget tests; SDK event fixtures only. No live job retry.

## 2026-12-16 T-023

- Change: Start redirects to live lane status instead of a static scheduling notice. Show persisted usage blockers before retrying and keep publication reconciliation available.
- Evidence: The previous call recorded missing premium usage. The budget guard prevented a further iteration. No retry, usage override, or target-state change.
- Checks: 40 targeted tests, Black, Ruff, mypy, and DAH strict. Headless Edge confirmed the blocker appeared and the retry form hid without a reload.

## 2026-12-16 T-024

- Change (DEC-012): Show the recorded reason; append operator-verified usage or queue one linked replacement with a separately entered budget. No model call on queueing.
- Checks: 68 targeted tests, Black, Ruff, mypy, and DAH strict. The live run was not changed or submitted.

## 2026-12-16 T-025

- Change: Show a stage graph per spec run, from saved controller steps and the DAH-reported phase. Add a phase-grouped conversation from a bounded, redacted session transcript. Pick and preview a target-repo spec, then queue it or queue and start it.
- Checks: 261 tests, Black, Ruff, mypy, and DAH strict. An in-process HTTP smoke test rendered the picker, preview, stage graph, and conversation, and `node --check` parsed the status script. No live run.

## 2026-12-21 agentic-sdlc/T-026

- Made review mandatory and bound it to the tested candidate tree. Protected changes await human publication approval; autonomous requests cannot merge. A supervised merge needs its own recorded SHA-bound approval and passing CI.
- Regressions cover failed reviews, protected changes, missing checks, changed PR heads, merge denial, and draft reconciliation without duplicate publication.

## 2026-12-21 agentic-sdlc/T-027

- Added locked base validation, durable SDK plugin load failures, task-level commit trailers, and deduplicated follow-ups from recorded failures.
- Independent review found five gaps. Fixed custom protected globs, ready-for-review ordering, legacy usage recovery, locked test plugin loading, and SDK load evidence.
- Tests use local repositories, SDK/GitHub doubles, and a real offline uv fixture. No live external run.
- Evidence: `python3 -m pytest -q` passed 393 tests (baseline: 383); `git diff --check` and `node --check release_flow/web/mission-control.js` passed.
- Local code delivered to the controller; task closure awaits the commit/trace gate. Baseline DAH check errors are outside allowed paths.
