---
spec: agentic-sdlc
doc: research
status: draft
---
# Research: Agentic SDLC

## Assessment

The repository is a prompt-to-PR prototype, not yet a governed, self-improving
SDLC. Reuse its GitHub adapter and configurable Operator prompts; do not expand
the current loop before fixing release gates.

Current flow: prompt, SDK implementation, commit, push, PR, CI, optional merge,
post-merge tests, Operator judgement, append follow-up prompts.

Recommended flow: sourced inputs, BRD, PRD, RPI research/plan, budget admission,
isolated implementation, tests, independent review, authorized issue/PR
publication, required checks, separately authorized merge, measured feedback.

The controller, not agent prompts, should own admission and permissions.
Account for authoring, judging, retries, and fallback calls. Persist reservations,
usage, quota consumption, and external operation identifiers before retrying.
Unknown billing must block admission, not count as free. A hard spend ceiling
requires enforceable provider limits or trustworthy reservation bounds.
Self-improvement must not authorize changes to its own budgets, approval policy,
or validation gates.

## Findings

- F-001 [validated] (IN-003, IN-004, IN-005, IN-011): Only iterations and delays are capped. No issue creation, PR quota, spend ledger, or restart-safe admission exists. Evidence: [configuration](../../release_flow/config.py#L70), [continuous loop](../../release_flow/core.py#L1010). Implication: iteration limits are not a budget.
- F-002 [validated] (IN-012): CI failure still allows `success=True`. Missing CI and unknown status can pass. Evidence: [checks](../../release_flow/core.py#L793), [iteration](../../release_flow/core.py#L955), [mock baseline](sources/baseline.md). Implication: fail closed before publication/merge; bind evidence to the candidate SHA.
- F-003 [validated] (IN-013): Judging follows possible merging; the iteration omits the summary and file list required by the judge. Build results are ignored. Evidence: [iteration](../../release_flow/core.py#L971), [judge consumer](../../release_flow/judge.py#L626), [baseline](sources/baseline.md). Implication: review actual diff and AC evidence before publication.
- F-004 [validated] (IN-007): Git preparation ignores checkout/pull failures, stashes without restoration, and defaults to hard reset. Evidence: [preparation](../../release_flow/core.py#L485), [defaults](../../release_flow/config.py#L25). Implication: isolate work and preserve the operator's checkout.
- F-005 [validated] (IN-006): Merge success ignores the API's returned `merged` value. CLI fallback ignores exit status; build exceptions return success. Evidence: [fallback](../../release_flow/core.py#L623), [merge/build](../../release_flow/core.py#L899), [baseline](sources/baseline.md). Implication: explicit terminal states must replace success-shaped fallbacks.
- F-006 [validated] (IN-002): Prompts rotate modulo list length; follow-ups append only after a run, without deduplication or convergence checks. Constructor defaults prevent the intended empty-prompt assessment path. Evidence: [defaults](../../release_flow/core.py#L335), [loop](../../release_flow/core.py#L1058). Implication: persist eligible work, evidence, retries, and stop reasons.
- F-007 [validated] (IN-008, IN-015): Supplied PRD/RPI agents, skills, hooks, and MCP exist, but release-flow sessions do not configure them. Plugin instruction budgets are not financial limits. Evidence: [plugin README](/Users/shanepeckham/sources/Disciplined-AI-Harness/plugins/disciplined-ai-harness/README.md), [SDK sessions](../../release_flow/core.py#L573), [baseline](sources/baseline.md). Implication: project initialization alone is not runtime integration.
- F-008 [validated] (IN-014, IN-016): Tests and packaging have drifted: 95 pass, 3 fail; legacy security collection and locked dependency restoration fail. No CI files were found. Evidence: [baseline](sources/baseline.md). Implication: establish a reproducible pre-change baseline.
- F-009 [partial] (IN-008): Installed SDK session fields support custom agents, skills, MCP, hooks, and permission callbacks. Evidence: [annotation inspection](sources/baseline.md). Implication: a bridge is plausible, not yet proven; do not assume plugin discovery in child sessions.
- F-010 [validated] (FR-011, FR-012, FR-017, FR-018, FR-021): `SpecRun.run`, `_finish` and `_wait_for_checks` permit optional review, unattended merge and merge without reported CI. Existing tests explicitly exercise those behaviors. Enforce the PRD at runtime as well as intake, including saved requests; a UI-only restriction would not reach resumes.
- F-011 [validated] (FR-013, FR-016, FR-020): `SpecRun._candidate` denies workflow and ownership changes outright; `_authorized` does not use controller protected paths, `_create_commit` emits a slug-only trailer, and `_checkout` does not validate the autonomous base. Reuse existing path matches, locked uv conventions and exact candidate evidence rather than expanding editable paths or changing CI.
- F-012 [validated] (FR-014, FR-015, FR-019): DAH session options and a deduplicating `Backlog` already exist. `CopilotAgent.__call__` needs a durable load failure, and spec-run outcomes need to be recorded as follow-ups. Live SDK/GitHub rollout remains separate from fixture evidence.

## Prioritized roadmap

Effort labels are assessment estimates, not approved commitments.

| Priority | Category | Effort | Improvement | Acceptance target |
| --- | --- | --- | --- | --- |
| P0 | NON-FUNCTIONAL | M | Correct release gates (F-002, F-003, F-005) | Failed/unknown checks or review never permit merge |
| P0 | FUNCTIONAL | M | Add approval policy (F-004, F-005) | Human mode pauses durably; unattended mode stays within granted capabilities |
| P0 | FUNCTIONAL | L | Add budget and quota admission (F-001) | Reservations and actual usage survive restart; exhausted limits stop actions |
| P1 | NON-FUNCTIONAL | M | Isolate workspaces (F-004) | Original checkout and uncommitted work remain unchanged |
| P1 | FUNCTIONAL | L | Bridge Harness PRD/RPI (F-007, F-009) | Child session loads supplied artifacts and records phase evidence |
| P1 | FUNCTIONAL | L | Persist backlog and feedback (F-006) | Restart resumes without duplicate issues/PRs; repeated failure stops |
| P1 | NON-FUNCTIONAL | M | Restore baseline and CI (F-008) | Locked install and configured tests pass before candidate review |
| P2 | FUNCTIONAL | M | Trial self-hosted improvement (F-006, F-009) | Candidate improves a declared metric without weakening its gates |

## Options

| Option | Benefit | Limitation | Recommendation |
| --- | --- | --- | --- |
| SDK controller plus plugin bridge | Reuses adapters; owns budgets and permissions | Must validate child-session artifact loading | Preferred pending spike |
| CLI-native plugin execution | Matches documented plugin install | CLI unavailable on PATH; runtime usage/cancellation still unproven | Alternative |
| Copy prompt text only | Small initial change | Loses plugin hooks, evidence, state, and gates | Reject |

## Decisions

- DEC-001 (IN-009, IN-010): Product owner selected both spend/usage and execution budgets on 2026-12-12.
- DEC-002 (IN-017, IN-018): Product owner set premium requests per run and the default limits on 2026-12-12.
- DEC-003 (IN-019): Product owner chose the SDK bridge on 2026-12-12. A spike still validates plugin loading (F-009).
- DEC-004 (IN-020, IN-021): Product owner set PR-only autonomy and protected paths on 2026-12-12.
- DEC-005 (IN-022, IN-023): Product owner set the rollout date and targets on 2026-12-12.

## Open questions

None open; DEC-002 through DEC-005 settle the earlier questions.

## Ready to plan?

Yes. Plan the P0 gates, budget and quota admission, and approval policy before
the plugin bridge. No live autonomous run was attempted.
