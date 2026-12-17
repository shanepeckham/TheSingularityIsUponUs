---
spec: repo-onboarding
doc: research
status: draft
---
# Research: Evidence-Driven Repository Onboarding and Autonomous Evolution

## Questions

- How does discovery choose commands today, and where do its results flow? (FR-002, FR-003, FR-005)
- Can CI workflows be parsed without a new dependency? (FR-002, NFR-004)
- How is harness behavior chosen, and how can it become adapter based without breaking stored runs? (FR-015 to FR-017)
- Where should evidence, findings, memory, and outcomes live? (FR-007, FR-008, FR-018 to FR-020, FR-023)
- How can the loop reuse existing budget, quota, approval, and protected-path controls? (FR-021, FR-022)
- The product owner proposed the bossanova repository (IN-041), then selected its TypeScript-only `web/` subproject as the non-Python target (IN-042). The root `pyproject.toml` requires Python 3.11+; the selected subproject contains `package.json` and `tsconfig.json` but no `pyproject.toml`.

## Findings

- F-001 [✅] (FR-002): Discovery picks `python3 -m pytest -q` whenever any `test_*.py` exists and never reads CI. Evidence: release_flow/spec_run.py#_detect_test_command. Implication: add CI parsing in a new module; keep `inspect_target` as the suggestion source for conflict reporting.
- F-002 [✅] (FR-005): `inspect_target` feeds the dashboard setup form and API. Evidence: release_flow/dashboard.py#Dashboard (line 1202), release_flow/dashboard_api.py#setup (line 407). Implication: onboarding can add contract and conflict lines to `TargetProfile.evidence` without changing callers.
- F-003 [✅] (FR-001): `_checkout_files` lists files with `git ls-files`, read only. Evidence: release_flow/spec_run.py#_checkout_files. Implication: reuse it; onboarding reads files and never writes inside the target.
- F-004 [✅] (FR-002, NFR-004): The project has no YAML dependency and supports Python >= 3.10. Evidence: pyproject.toml `dependencies`, `requires-python`. Implication: parse `run:` steps (single line and `|` blocks) with a small line parser.
- F-005 [✅] (FR-002): Singularity CI has unnamed steps; its validation step is `uv run --locked ... pytest tests test_security.py ...`. Agentaeology CI runs `PYTHONPATH=src python -m unittest discover -s tests -v` and `python3 scripts/validate_repository.py`. Evidence: .github/workflows/locked-preflight.yml; agentaeology .github/workflows/validate.yml at HEAD. Implication: classify commands by content keywords (test runners, validate, lint, check), not step names; skip install steps.
- F-006 [✅] (FR-004): Agentaeology has a nested `oni-android-port/` project with its own `pyproject.toml`. Evidence: sources/probes.md. Implication: a directory below root holding a manifest becomes a separate project; test files are counted per nearest project root.
- F-007 [✅] (FR-016): `build_prompt` and `build_spec_prompt` branch on `startswith("dah-")`. Evidence: release_flow/spec_run.py#build_prompt, #build_spec_prompt. Implication: move the two prompt bodies into adapters and add `harness` to `SpecRequest`.
- F-008 [✅] (FR-015): Stored requests are reloaded by `SpecRequest.load` from JSON with optional flow keys. Evidence: release_flow/spec_run.py#SpecRequest.load, `_FLOW_OPTIONS`. Implication: old records lack `harness`; infer it once at load so their prompts stay the same.
- F-009 [✅] (FR-023): The ledger validates exact payload fields per event type and rejects unknown events. Evidence: release_flow/ledger.py#_validate_payload. Implication: add one `onboarding` event type with fixed fields rather than free-form payloads.
- F-010 [✅] (FR-013): The backlog deduplicates by `(repo, lane, fingerprint)`. Evidence: release_flow/backlog.py#Backlog.__init__, #Backlog.enqueue. Implication: enqueue findings in an `onboarding` lane keyed on finding text, which gives FR-013 for free.
- F-011 [✅] (FR-022): `SpecRun.enqueue` and `SpecRun.run` already enforce budgets, quotas, approvals, protected paths, and CI. Evidence: release_flow/spec_run.py#SpecRun. Implication: the loop delivers through `SpecRun` with the item text as the prompt and stops on any `PilotError`.
- F-012 [✅] (FR-009, FR-010, FR-011): Agentaeology rejects claims without evidence and statements holding control directives such as "ignore previous instructions". Evidence: agentaeology src/reverse_engineering_swarm/evidence.py#CONTROL_DIRECTIVES, agent_outputs.py#validate_agent_output. Implication: reimplement the same contract for Python 3.10 (CON-001), with MIT attribution.
- F-013 [✅] (FR-018, FR-019): Agentaeology memory merges runs keyed by evidence hash. Evidence: agentaeology src/reverse_engineering_swarm/memory.py#merge_run. Implication: store memory as JSON keyed by SHA-256 digest and reuse results for unchanged digests.
- F-014 [🔎] (FR-024): The dashboard API serves JSON from `DashboardApi` methods. Evidence: release_flow/dashboard_api.py#setup. Implication: add a read-only onboarding summary method and route; confirm the routing during implementation.

## Options

| Option | Pros | Cons | Evidence | Pick |
|---|---|---|---|---|
| Depend on Agentaeology | Reuse code | Needs Python 3.11; reverse-engineering scope | F-012, CON-001 | No |
| Reimplement contracts in `release_flow/onboarding.py` | 3.10, small, testable | Some duplication | F-012, F-013 | Yes |
| Add PyYAML for CI | Full YAML | New dependency | F-004 | No |
| Line parser for `run:` steps | No dependency; covers pilots | Misses exotic YAML; RSK-004 | F-004, F-005 | Yes |
| Free-form ledger events | Flexible | Breaks strict validation | F-009 | No |
| One `onboarding` ledger event with fixed fields | Keeps validation | One schema change | F-009 | Yes |

## Decisions

- DEC-007: Reimplement the evidence, finding, specialist, and memory contracts in a new Python 3.10 module, decided by the agent in auto mode, because a direct dependency breaks CON-001.
- DEC-008: Parse CI `run:` steps with a line parser, decided by the agent in auto mode, because no YAML library is installed and the pilots use plain steps.
- DEC-009: Store onboarding results under `.release-flow/onboarding/` outside the target checkout, decided by the agent in auto mode, so FR-001 holds.
- DEC-010: Add `harness` to `SpecRequest`, defaulting to DAH; records saved before this change keep their old prompts by inferring the harness at load, decided by the agent in auto mode.

## Ready to plan?

Yes. The DAH strict gate is clear, and Q-001 is resolved by DEC-015. The third-pilot measurement remains pending explicit live-run approval.
