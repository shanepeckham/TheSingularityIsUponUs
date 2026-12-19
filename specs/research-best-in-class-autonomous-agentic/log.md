# Log: Research Best In Class Autonomous Agentic

<!-- One entry per task, newest last:
## YYYY-MM-DD T-001
- Change: ... Checks: `<test>` failed first, then passed; `<command>` passed. Deviation: none or DEC-...
-->

## 2026-12-19 PRD
- Change: recorded operator request verbatim in `inputs.md` (IN-001..IN-010); drafted `prd.md` (FR-001..FR-008, NFR-001, AC-001..AC-011, SM-001..SM-002); shortened 5 over-long AC/SM sentences after first eval. Checks: `dah eval inputs.md` 100/100 ready, gates ok; `dah eval prd.md` 99/100 ready, gates ok (first run flagged 7 long sentences, now 4; remaining findings are style only); `dah trace` ok (8/8 FR with AC); `dah check` PASS. Full output in `eval.txt`. State set to `phase: research`, `next: RPI research`. Deviation: none.

## 2026-12-19 research-best-in-class-autonomous-agentic/T-001
- Change: benchmarked OpenHands and Aider against the checked-in controller and recorded ranked, sourced decisions before coding. Checks: reviewed the sources in `docs/spec-run-benchmark.md`, verified local gaps and defaults, and critiqued the plan against AC-001 through AC-011.

## 2026-12-19 research-best-in-class-autonomous-agentic/T-002
- Change: saved and applied the optional validation deadline with validation at intake and reload. The existing subprocess runner now reports timeout and nonzero exit for executable-only commands without indexing a nonexistent argument. Checks: 11 expected failures and 2 compatibility passes on unchanged product; 13 targeted passes after implementation; `uv run --locked --extra dev pytest -q`: 366 passed. Deviation: none.

## 2026-12-19 research-best-in-class-autonomous-agentic/T-003
- Change: published the paired evaluation with a baseline replay recipe and documented the default, opt-in, and integration interface. Checks: targeted fixture selection passed on candidate; CLI `spec-enqueue --help` and the enqueue/run tests agree with the examples. Also clarified the ranked plan's expected deadlines for the fast and slow fixtures.
