---
spec: repo-onboarding
doc: plan
status: draft
---
# Plan: Evidence-Driven Repository Onboarding and Autonomous Evolution

## Approach

Add one read-only module, `release_flow/onboarding.py`, with four parts. It builds a repository profile from CI `run:` steps, manifests, and nested projects (F-001, F-004 to F-006, DEC-008). It keeps an evidence store with SHA-256 digests and untrusted markers, and validates findings and specialist outputs (F-012, DEC-007). It runs the 8 best-practice checks (DEC-004). It keeps digest-keyed repository and outcome memory (F-013). All state lives under `.release-flow/onboarding/`, outside the target (DEC-009). Findings enter the existing backlog in an `onboarding` lane and are ranked by severity, then evidence count (F-010, DEC-005). Harness prompts move into adapters selected by a new `SpecRequest.harness` field (F-007, F-008, DEC-010). A bounded loop delivers through `SpecRun`, so existing controls apply, and stops after 3 cycles (F-011, DEC-006). A new `onboarding` ledger event and a dashboard API summary give visibility (F-009, F-014). Verify with the locked CI command.

## Tasks

- [x] T-001 (FR-001, FR-002, FR-003, FR-004, FR-005, NFR-001, AC-001, AC-002, AC-003, AC-004, AC-005, AC-006): Onboarding profiles a checkout read-only: CI validation commands, an unknown contract when CI declares none, nested projects with their own test counts, and conflicts with the suggested command; `inspect_target` shows the contract and conflicts. Files: `release_flow/onboarding.py`, `release_flow/spec_run.py`, `tests/test_onboarding.py`. Verify: `uv run --locked --extra dev pytest tests/test_onboarding.py tests/test_spec_run.py -q`.
- [x] T-002 (FR-007, FR-008, FR-009, FR-010, FR-011, NFR-002, AC-008, AC-009, AC-010, AC-011, AC-012): Evidence items carry SHA-256 digests and untrusted markers; findings must cite stored evidence and hold no control directive; specialist outputs must match the required shape. Files: `release_flow/onboarding.py`, `tests/test_onboarding.py`, `NOTICE` or module docstring attribution. Verify: `uv run --locked --extra dev pytest tests/test_onboarding.py -q`. Depends: T-001.
- [x] T-003 (FR-012, FR-025, FR-026, AC-013, AC-025, AC-026): Onboarding reports all 8 best-practice checks with evidence, profiles Release Flow's own checkout, and reads an optional third pilot path from configuration. Files: `release_flow/onboarding.py`, `.env.example`, `tests/test_onboarding.py`. Verify: `uv run --locked --extra dev pytest tests/test_onboarding.py -q`. Depends: T-002.
- [x] T-004 (FR-013, FR-014, AC-014, AC-015): Validated findings become deduplicated backlog items ranked by severity, then evidence count. Files: `release_flow/onboarding.py`, `tests/test_onboarding.py`. Verify: `uv run --locked --extra dev pytest tests/test_onboarding.py tests/test_backlog.py -q`. Depends: T-003.
- [x] T-005 (FR-018, FR-019, FR-020, AC-019, AC-020): Repository memory reuses results for unchanged evidence digests, and outcome memory records whether a delivered finding was resolved. Files: `release_flow/onboarding.py`, `tests/test_onboarding.py`. Verify: `uv run --locked --extra dev pytest tests/test_onboarding.py -q`. Depends: T-004.
- [x] T-006 (FR-015, FR-016, FR-017, AC-016, AC-017, AC-018): Prompt building uses a registered DAH or generic adapter chosen by `SpecRequest.harness`, defaulting to DAH; stored requests keep their old prompts. Files: `release_flow/harness.py`, `release_flow/spec_run.py`, `release_flow/dashboard.py`, `release_flow/dashboard_api.py`, `tests/test_harness.py`, `tests/test_spec_run.py`. Verify: `uv run --locked --extra dev pytest tests/test_harness.py tests/test_spec_run.py tests/test_dashboard.py -q`.
- [x] T-007 (FR-006, FR-021, FR-022, NFR-003, US-001, US-002, AC-007, AC-021, AC-022, AC-027, AC-028): A bounded loop onboards, delivers the top backlog item through `SpecRun` with the selected harness, and reassesses. It refuses discovered commands without recorded owner confirmation, stops on any control refusal, and stops after 3 cycles. Files: `release_flow/onboarding.py`, `tests/test_onboarding.py`. Verify: `uv run --locked --extra dev pytest tests/test_onboarding.py -q`. Depends: T-005, T-006.
- [x] T-008 (FR-023, FR-024, AC-023, AC-024): Onboarding, backlog, delivery, and reassessment write `onboarding` ledger events, and the dashboard API returns findings, ranked backlog, and cycle count. Files: `release_flow/ledger.py`, `release_flow/onboarding.py`, `release_flow/dashboard_api.py`, `tests/test_ledger.py`, `tests/test_onboarding.py`, `tests/test_dashboard.py`. Verify: `uv run --locked --extra dev pytest tests/test_ledger.py tests/test_onboarding.py tests/test_dashboard.py -q`. Depends: T-007.
- [x] T-009 (FR-001, FR-006, FR-021, NFR-004): `release-flow onboard <path>` prints the profile and findings, records owner confirmation, and starts the loop only with explicit confirmation; the README documents it. Files: `release_flow/cli.py`, `release_flow/onboarding.py`, `README.md`, `tests/test_onboarding.py`. Verify: `uv run --locked --extra dev --default-index https://pypi.org/simple pytest tests test_security.py -q --override-ini addopts= -p pytest_asyncio.plugin`, then the same suite on Python 3.10. Depends: T-008.
- [x] T-010 (FR-010, AC-012, AC-028): Review follow-up RV-001: finding text holds no target file content, and `spec_delivery` wraps finding detail as untrusted data under the operator request. Files: `release_flow/onboarding.py`, `tests/test_onboarding.py`. Verify: `.venv/bin/python -m pytest tests/test_onboarding.py -q`.
- [x] T-011 (FR-001, AC-001): Review follow-up RV-003: onboarding and spec-run checkout reads skip symlinks and non-regular files, stay inside the target, and cap size. Files: `release_flow/onboarding.py`, `release_flow/spec_run.py`, `tests/test_onboarding.py`. Verify: `.venv/bin/python -m pytest tests/test_onboarding.py tests/test_spec_run.py -q`.
- [x] T-012 (FR-021, AC-020, AC-028): Review follow-up RV-002: the loop stops with `awaiting approval` when delivery returns no PR, and stops when the backlog transition fails. Files: `release_flow/onboarding.py`, `tests/test_onboarding.py`. Verify: `.venv/bin/python -m pytest tests/test_onboarding.py -q`.
- [x] T-013 (FR-022, AC-022): Review follow-up RV-004: refusals raised during delivery become ledgered stops, and the CLI adds a budget pre-check control. Files: `release_flow/onboarding.py`, `tests/test_onboarding.py`. Verify: `.venv/bin/python -m pytest tests/test_onboarding.py -q`.
- [x] T-014 (FR-010, AC-012): Review follow-up RV-005: a built-in finding with a control phrase is recorded as a rejection instead of aborting onboarding. Files: `release_flow/onboarding.py`, `tests/test_onboarding.py`. Verify: `.venv/bin/python -m pytest tests/test_onboarding.py -q`.
- [x] T-015 (FR-023, FR-024, AC-024): Review follow-up RV-006: the loop ledger is keyed per target, and the dashboard reads the ledger for its own source. Files: `release_flow/onboarding.py`, `release_flow/dashboard_api.py`, `tests/test_onboarding.py`. Verify: `.venv/bin/python -m pytest tests/test_onboarding.py -q`.
- [x] T-016 (FR-001, AC-001): Review follow-up RV-007: `state_directory` refuses a state path inside the target. Files: `release_flow/onboarding.py`, `tests/test_onboarding.py`. Verify: `.venv/bin/python -m pytest tests/test_onboarding.py -q`.
- [x] T-017 (AC-028): Live-run blocker: `release-flow` crashed in a clean checkout because `cli.py` imported `setup_logging` from outside the package and read undefined logging flags. Move `setup_logging` into `release_flow/logging_setup.py` and restore `--verbose`, `--debug`, `--log-file`, `--quiet`. Files: `release_flow/logging_setup.py`, `release_flow/cli.py`, `utils.py`. Verify: `.venv/bin/python -m pytest tests/test_config.py -q -k test_cli_passes_budget`.

- [x] T-018 (FR-017): Add HVE RPI; verify VSIX, routing, and gates.
- [x] T-019 (FR-023, FR-024, AC-024): Show findings, backlog, loop, and rollups in Mission Control.

Phase 7: 346 tests passed; Chromium and HVE Core 4.0.0 checks passed.

## Deferred

- Live delivery evidence (needs owner approval for live model access and a draft PR): SM-004 measurement through a real DAH run on Singularity. T-007 proves the path with test doubles.
- Third pilot measurement (SM-001): Q-001 is resolved by DEC-015; run against `bossanova/web` only after explicit live-run approval.

## Risks

- RSK-005: Adapter refactor could change prompts for runs already queued; mitigation: infer the harness for stored requests and test both old shapes (DEC-010).
- RSK-006: A new ledger event type could make older readers reject new ledgers; mitigation: add the type in the same release and test restore with it.

## Critique

One pass: every FR, US, and NFR maps to a task. NFR-004 is verified by running the suite on Python 3.10 in T-009. T-006 has no dependency on T-001 to T-005 and can land early, but it stays before T-007, which needs it. Simpler alternative considered: extending `inspect_target` in place. Rejected because evidence, memory, and loop state would crowd `spec_run.py`, which is already 1,610 lines. Fix applied: T-001 now also feeds the contract into `inspect_target`, so the dashboard shows conflicts without a separate UI task.
