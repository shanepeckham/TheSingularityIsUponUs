# Spec-run benchmark

This comparison uses public primary documentation accessed 2026-12-19 and
Release Flow at `34299ddc58255d9f44359e3ca19fef6d46db4525`. The peers
represent two strong but different delivery workflows: OpenHands takes issues
through reviewed merges, while Aider takes a task through implementation,
test feedback, and a reviewable local commit. This is a feature comparison, not
a ranking of model quality or production performance.

| Dimension | Release Flow | OpenHands Agent Canvas / Cloud | Aider CLI |
| --- | --- | --- | --- |
| Workflow and review | `SpecRun.run` tests in an isolated checkout, gates publication on approval or policy, and can use a separate reviewer and optional checked squash merge. | The [Software Factory][factory] (Canvas 1.24+) separates triage, implementation, exact-head review and tests, and merge into automations. | [Scripting][script] supports unattended task-to-edit runs; [architect mode][modes] separates planning from editing, and [auto-test][test] feeds failures back into editing. Local diffs and commits support operator review; an independent PR approval/merge gate is not established by these sources. |
| Extension points | `release_flow/harness.py` supports DAH, HVE Core RPI, and generic prompt adapters and packaged agents. The controller owns validation and publication. | [Automation forms][automation] support prompts, plugins (skills, MCP servers and commands), and deterministic scripts. | [CLI options][options] include model and edit-format selection; [lint/test hooks][test] accept custom commands. The [Python scripting API][script] is explicitly unsupported. |
| Per-run configuration | `SpecRequest` saves paths, a test command, adapter, role models, and review options; `SpecRun._test_candidate` uses a controller-wide test timeout (30 minutes by default). CLI and dashboard intake cannot save a timeout for one run. | [Automation configuration][automation] includes models/profiles and execution timeouts (deployment-dependent limit); the [Cloud QA example][qa] explicitly configures a 600-second timeout for validation automation. This bounds the QA agent, not an individual subprocess. | [CLI options][options] accept invocation-specific model and validation settings. `--timeout` concerns LLM requests, not a documented controller validation deadline. |
| Recovery and run evidence | `SpecRun.run`, `resubmit`, and `release_flow/ledger.py` persist checkpoints, approval and usage, reconcile publication, and support linked replacement requests. The controller saves validation output, patch, and bounded transcript. | The [factory walkthrough][factory] reports restart recovery and revalidation after a changed head; automation activity, native reviews, and exact-head statuses show results. The QA plugin [reports commands and outputs][qa]. | [Git integration][git] stores edits in reviewable commits and supports `/undo`; [history options][options] can restore chat. The sources do not show durable automation checkpoint/retry semantics. |
| Operator setup | [README](../README.md) documents a target checkout, service credentials, and allowed paths plus test command at intake; adapters and role overrides are optional. | [Canvas setup][setup] documents npm/Docker paths and model configuration. The factory walkthrough also uses bounded workspaces, three scoped tokens, and four automations. | [Install guide][install] uses an installer and provider credentials; operate in the project checkout, adding a test command only when desired. |

Absence of peer documentation is marked as missing evidence, not proof of
non-support. Release Flow observations are limited to the spec-run lane and
checked against `release_flow/spec_run.py`, `release_flow/pilot_cli.py`,
`release_flow/dashboard_api.py`, and `tests/test_spec_run.py`. In particular,
separate review, role models, request snapshots, and run evidence are **not**
new gaps.

[factory]: https://docs.openhands.dev/openhands/usage/use-cases/software-factory
[automation]: https://docs.openhands.dev/openhands/usage/automations/creating-automations
[qa]: https://docs.openhands.dev/openhands/usage/use-cases/qa-changes
[setup]: https://docs.openhands.dev/openhands/usage/agent-canvas/setup
[script]: https://aider.chat/docs/scripting.html
[modes]: https://aider.chat/docs/usage/modes.html
[options]: https://aider.chat/docs/config/options.html
[test]: https://aider.chat/docs/usage/lint-test.html
[git]: https://aider.chat/docs/git.html
[install]: https://aider.chat/docs/install.html
