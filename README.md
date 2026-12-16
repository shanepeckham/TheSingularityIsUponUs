# Release Flow Framework

> **⚠️ Experimental — Use with caution**
>
> This framework uses **unmanaged AI** to autonomously modify code, create branches,
> and open pull requests. Autonomous mode never merges; human mode requires approval
> before issues, pull requests, and merges. AI-generated changes may introduce bugs, security
> vulnerabilities, or unintended behaviour. **Always review PRs before merging in
> production repositories.** Run in a sandboxed or non-critical repo until you are
> confident in the workflow.

A self-contained, pluggable framework for automated code improvement using GitHub Copilot SDK. This framework creates a continuous improvement loop that evaluates your codebase, implements changes, raises PRs, and can request merges in human approval mode.

An optional **Operator** (a second LLM acting as product owner and judge) can be enabled to assess the codebase, define a roadmap, generate prompts, and evaluate the agent's work — all using a different model for independent oversight.

## 🔒 Security

This framework implements comprehensive security measures to protect against common vulnerabilities:

- **Command Injection Prevention**: All subprocess calls use parameterized arguments
- **Path Traversal Protection**: File paths are validated and sanitized
- **Token Security**: GitHub tokens never exposed in logs or error messages
- **Input Validation**: All user input sanitized with length limits
- **Resource Limits**: Protection against DoS via large files or inputs

See [SECURITY.md](SECURITY.md) for detailed security documentation.

## Features

- **Automated Code Improvement**: Use Copilot to analyze and improve your codebase
- **Operator (Optional, LLM-as-Judge)**: A second LLM acts as product owner — assesses the codebase, defines a roadmap, generates prompts, and judges the agent's changes
- **Model Separation**: The Operator deliberately uses a different model from the agent to avoid echo-chamber effects
- **PR Workflow**: Automatically create branches, commits, and pull requests
- **Approval Modes**: General agent work is supervised. The opt-in internal-docs pilot can publish drafts without a prompt and never merges.
- **CI Integration**: Wait for CI checks before merging
- **Continuous Mode**: Run multiple improvement iterations automatically
- **Highly Configurable**: Customize every aspect of the workflow
- **Easy Integration**: Drop into any Python project
- **Callbacks**: Hook into the workflow for custom integrations

---

## Disciplined AI Harness adoption

The [agentic SDLC assessment](specs/agentic-sdlc/research.md) records the current
gaps and a prioritized roadmap. [Inputs](specs/agentic-sdlc/inputs.md),
[BRD](specs/agentic-sdlc/brd.md), [PRD](specs/agentic-sdlc/prd.md), and
[plan](specs/agentic-sdlc/plan.md) track the initiative;
[state](specs/agentic-sdlc/state.json) records decisions and the next step.
Implementation has started in manual mode. T-001 restored the locked test
baseline, T-002 adds budget and quota configuration, T-004 adds fail-closed
agent-call admission, T-005 enforces issue and pull-request quotas, and T-006
adds fail-closed CI and merge gates. T-008 adds autonomous and human approval
modes, with all decisions recorded in the ledger.

This workspace is initialized with [dah.json](dah.json). Harness initialization
can be loaded into release-flow's primary Copilot SDK authoring session by
setting `DAH_PLUGIN_PATH` to the plugin root or passing
`--harness-plugin-path`. The loader supplies the plugin's custom agents,
including DAH PRD Builder and DAH RPI, its skills and shared rules, and the
local `dah` MCP server. Invalid local plugin assets stop the iteration before
budget admission or agent work; a failed SDK session is recorded and never
falls back to the CLI. Loaded assets and load failures are recorded in the
`.release-flow/` ledger. The separate Operator judge does not receive the
write-capable DAH MCP tools. If no plugin path is configured, release-flow
continues without Harness integration.

T-006 makes CI fail closed: absent, failed, or unknown checks fail the
iteration, and merges require passing checks for the same PR head SHA plus
GitHub's explicit merged confirmation. Premium-request, agent-call, runtime,
iteration, issue, and pull-request limits are recorded in the `.release-flow/`
ledger.
Publication quota is reserved before each GitHub request; unresolved requests
remain reserved after restart, and exhausted-quota refusals are recorded.
DAH integration is opt-in when no plugin path is configured. Autonomous mode
never merges; human mode prompts before each issue, pull request, and merge.

Each SDK call reserves 1.0 premium-request unit, then settles against the SDK's
reported cumulative usage. A call may exceed its reservation; once actual usage
reaches a limit, the run stops. Missing usage stops the authoring iteration
before publication. The CLI fallback is also budget-admitted, then stops the
iteration because it does not expose equivalent per-call telemetry. When
Operator judging is enabled, it reviews the candidate diff, changed files, and
pytest output before commit/push/PR creation; any verdict other than PASS blocks
publication. Runtime admission reserves the configured call timeout; the SDK
timeout is not a guaranteed cancellation of in-flight work.

For Copilot SDK integration, point release-flow at the supplied plugin root:

```text
DAH_PLUGIN_PATH=<path-to>/Disciplined-AI-Harness/plugins/disciplined-ai-harness
```

The same path can be supplied with `--harness-plugin-path`. The plugin is
loaded into new authoring sessions; use `dah_run` with the absolute project
workspace and arguments `["status"]` to resume the project workflow. Only a
human may approve requirements.

The plugin's instruction-token budget is not a runtime spending cap.

---

## Quick Start

### 1. Install

```bash
git clone https://github.com/shanepeckham/TheSingularityIsUponUs.git
cd TheSingularityIsUponUs

# Option A: uv (recommended)
uv sync

# Option B: pip
pip install -e .
```

### 2. Configure environment

```bash
cp .env.example .env
```

Edit `.env`:

```env
GITHUB_TOKEN=your_token_here        # or run: gh auth login
GITHUB_REPO_OWNER=your-username
GITHUB_REPO_NAME=your-repo
# Optional: enable the local Disciplined AI Harness plugin in SDK sessions
DAH_PLUGIN_PATH=/path/to/Disciplined-AI-Harness/plugins/disciplined-ai-harness
```

### 3. Create prompts

Create a `prompts.txt` file (one prompt per line, `#` lines are comments):

```text
# prompts.txt
Review security vulnerabilities and fix them
Add comprehensive error handling
Improve test coverage for edge cases
```

### 4. Run the agent

```bash
# Supervised backlog mode — imports prompts.txt and asks before PR publication
uv run python -m release_flow --continuous

# Human mode — pause before publishing and merging
uv run python -m release_flow --prompt "Add error handling" \
  --approval-mode human --auto-merge

# Limit to 5 iterations
uv run python -m release_flow --continuous -i 5

# Configure per-run limits
uv run python -m release_flow --prompt "Add tests" \
  --max-premium-requests 100 --max-agent-calls 60 \
  --max-runtime-minutes 120 --budget-iterations 5 \
  --max-issues 5 --max-pull-requests 3 \
  --harness-plugin-path /path/to/disciplined-ai-harness

# Use a specific model and human approval before merges
uv run python -m release_flow --continuous --model gpt-4o \
  --approval-mode human --auto-merge
```

Budget flags enforce admission for agent calls and bound issue and pull-request
creation. The ledger records quota reservations, created identifiers, and
refusals.

Missing, failed, pending, or unknown CI never passes the gate. `--no-wait-ci`
skips polling only; it does not bypass the requirement for successful checks.

The general agent works in a clean, operator-provided checkout, asks before
publishing, and waits for CI without merging by default. `--auto-merge`
requests an additional human decision after CI. Start a requirements-backed
single prompt with `--task-ref <slug>/T-###` to put the DAH reference and
controller run ID in Git trailers and publication evidence.

## Approval modes

`--approval-mode human` is the default and is required for general SDK and
Operator work. This still gives a shell-capable agent access to the supplied
checkout: run it with supervision, not from a scheduled job. The controller
refuses a dirty checkout and no longer stashes, rebases, or hard-resets it.
Human publication and merge decisions are written to the ledger. Unattended
execution is restricted to the [internal documentation pilot](#internal-documentation-pilot).

Changes matching protected paths always require human approval before commit
or publication. Built-in protection covers `release_flow/**`, `.github/**`,
`operator_prompts/**`, `tests/**`, `test_security.py`, `dah.json`, `specs/**`,
`pyproject.toml`, and `uv.lock`. Configure additional
POSIX glob patterns with `ReleaseFlowConfig(protected_paths=[...])`; `*`
matches within one path segment and `**` matches zero or more segments. The
built-in patterns cannot be removed by configuration.

## Internal documentation pilot

The pilot is **off by default** and accepts one UTF-8 Markdown proposal under
`docs/internal/` per run. It does not expose a tool-capable SDK session,
publisher credentials, or the source checkout to the author. Prepare the
proposal separately using the DAH workflow or by hand. The task must already
appear in its DAH plan on the protected base. The controller tests that exact
base in a disposable clone before applying the inert proposal, then verifies
the candidate tree before creating a draft. It cannot open issues, push to the
base branch, mark a draft ready, or merge.

### One-time GitHub setup

1. Land the [workflow](.github/workflows/locked-preflight.yml) and
   [CODEOWNERS](.github/CODEOWNERS) on `main`. Verify the `Locked preflight`
   Actions job runs and GitHub recognizes the owners.
2. As a repository administrator, import the
   [ruleset](.github/rulesets/pilot-main.json) in **Settings → Rules → Rulesets**.
   Keep enforcement active and the bypass list empty. Verify the base branch
   requires the GitHub Actions check and code-owner approval with stale approvals
   dismissed. The files alone do not enable branch protection.
3. Use a dedicated publisher identity distinct from the reviewing owner, with
   access limited to this repository. Do not grant ruleset bypass or admin
   rights. Use one persistent, owner-controlled state directory on a POSIX host
   for this repository, and keep it outside agent workspaces. Fetch the trusted
   base into the source checkout before running; the pilot does not fetch into
   or update that checkout. If PyPI is unreachable, point `UV_CACHE_DIR` at an
   owner-controlled cache already warmed with the locked dependencies.

### Queue, review, and publish

For browser controls, start the local dashboard:

```bash
uv run release-flow pilot --repo OWNER/REPO --path /absolute/path/to/checkout dashboard --port 8765
```

Run this command from the Release Flow checkout. Set `--repo` to the target
GitHub repository and `--path` to its local Git checkout, then fetch its
protected base into that checkout. Use `--main-branch BRANCH` before `dashboard`
if the target base is not `main`. Alternatively, omit `--repo` and set
`GITHUB_REPO_OWNER` and `GITHUB_REPO_NAME`. Supply a `GITHUB_TOKEN` scoped to
the target repository. The dashboard header shows the selected repository,
branch, and checkout; restart it to change them.

The target must have the DAH plan task, `docs/internal/` scope, compatible
locked Python preflight, and GitHub rules described above. These checks are
not automatically installed in another project. The pilot cannot currently run
against an arbitrary codebase without that setup.

Open the printed loopback address and sign in as `operator` with the
one-session password printed in the terminal. The dashboard shares the CLI
backlog and ledger, and keeps `GITHUB_TOKEN` in the server process. Use it to
configure a proposal and run limits, enable or pause the pilot, start or
resume a run, inspect Markdown and approve or deny its candidate tree, and
view PR links and pilot metrics. Run progress and errors update automatically.
Refresh to load new candidate details and PR links.
Stop pauses new preparation and publication; it does not cancel a GitHub
request already in flight. Do not expose the dashboard through a proxy or port
forward. GitHub still owns PR review and merge.

```bash
# Set GITHUB_REPO_OWNER, GITHUB_REPO_NAME and a fine-grained GITHUB_TOKEN.
# Enable only after verifying the GitHub setup above.
uv run release-flow pilot enable
uv run release-flow pilot enqueue --task-ref docs-update/T-001 \
  --target docs/internal/getting-started.md --proposal /path/to/proposal.md
uv run release-flow pilot run RUN_ID
uv run release-flow pilot show RUN_ID
uv run release-flow pilot decide RUN_ID TREE_SHA approve
uv run release-flow pilot run RUN_ID
uv run release-flow pilot baseline
uv run release-flow pilot pause
```

Use `--state-dir PATH` before the pilot subcommand for a dedicated state
location (default: `.release-flow` under the selected checkout). `status`
shows pending decisions and uncertain submissions. To let the pilot publish a
draft without a local decision, select `--approval-mode autonomous` **when
queuing** that proposal. Its mode and evidence do not change on restart.
`pause` takes effect before new writes; it does not cancel a request already
in flight. A timed-out PR creation is reconciled by draft state, branch, exact
original head, and the task/run marker. If it cannot be proven, the run remains blocked
and retains its quota; investigate manually rather than re-queueing it.
If `main` advances before submission, fetch it locally and enqueue against the
new base. The previous approval does not carry forward.

Baseline reports show the sample size and unknowns for time from draft opening
to first submitted non-author human review; success on the first attempt of the
required workflow for the original head; rework signaled by a revision or a
changes-requested review; and total cohort premium requests divided by merged
PRs. The controller itself makes no model calls in this lane. Record measured
external authoring usage with `enqueue --authoring-premium-requests COUNT`;
omit it when unknown, and record only incremental cost on re-queued proposals.
Missing cost evidence or no merged PRs makes cost per
accepted PR unknown, not zero. Do not expand the pilot until those live
measurements have been reviewed.

## Spec runs against an existing codebase

The locked Copilot SDK 0.1.22 requires CLI protocol 2. From the framework
checkout, after `uv sync`, install a compatible CLI without changing your global
installation:

```bash
npm install --prefix .venv/copilot-cli --ignore-scripts --save-exact @github/copilot@0.0.403
```

Spec runs use `COPILOT_CLI_PATH` if set, then the virtual environment's
`copilot-cli/node_modules/.bin/copilot`, then `copilot` on `PATH`. They disable
auto-update for the CLI subprocess so a cached update cannot change protocols.
If startup reports an ISO timestamp instead of an integer, check for an
incompatible `COPILOT_CLI_PATH` override and restart the dashboard.

A spec run starts from a Markdown spec in **your target repository's** checkout,
such as `specs/my-feature/prd.md`. It does not need a spec in this repository.
The controller clones the target base into an isolated workspace with no
`origin` remote. A Copilot SDK session with the Disciplined AI Harness plugin
then runs DAH RPI in `auto` mode: research, plan, implement, and review. The
agent keeps its artifacts in `specs/<slug>/`. The controller collects the
candidate, then:

1. Rejects changes outside the allowed paths. The spec folder is always
   allowed. Workflows, `CODEOWNERS`, `.git`, and `.release-flow` are always
   denied.
2. Runs your test command without a shell or `GITHUB_TOKEN` and requires a
   zero exit code.
3. Waits for your approval of the exact candidate tree, or publishes directly
   in autonomous mode.
4. Opens one draft PR whose commit carries `Refs: <slug>` and `Run-ID:`
   trailers.

The source checkout is never modified. Merge stays human-owned.

```bash
export GITHUB_TOKEN=...   # scoped to the target repository
export DAH_PLUGIN_PATH=/path/to/Disciplined-AI-Harness/plugins/disciplined-ai-harness
git -C /path/to/target fetch origin main
uv run release-flow pilot --repo OWNER/TARGET --path /path/to/target dashboard --port 8765
```

In the **Spec runs** section of the dashboard:

1. Choose **Allow spec runs**. This lane's owner kill switch starts paused so
   nothing runs until you allow it; once allowed, the button becomes **Pause
   spec runs**. The **Docs pilot** can stay paused.
2. Pick a Markdown spec from the target checkout and select **Preview spec** to
   read the exact text the agent will receive, or type a path. Enter the allowed
   paths (one glob per line), the test command, and the approval mode.
3. Select **Queue spec run**, then **Start / resume** with a draft quota,
   runtime limit, and premium request budget. Alternatively, tick **Start
   immediately** and enter the limits to queue and start in one step; this
   requires spec runs to be allowed. The runtime limit counts active
   time only: recorded agent-call time from earlier attempts plus the current
   attempt. Time spent queued, waiting for approval, or between restarts does
   not count. Watch progress or errors in
   the **Spec runs** section. The run card updates the last step, reported
   model, and latest subagent event without reloading. Expand **Recent
   activity** for recent changes from the current attempt. The model stays
   unconfirmed until Copilot reports it, and work done by the main session
   does not necessarily produce subagent events. Saved activity remains
   visible after restarting the dashboard.
   The stage graph (Research → Plan → Implement → Test → Approval → Draft PR)
   highlights the current stage, drawn from saved controller steps and the
   phase DAH writes to its spec `state.json`. **Conversation** groups the
   session's messages, tool calls, subagent and skill events by phase. Text is
   redacted for common token patterns and truncated; refresh to load new
   events. Each attempt starts a fresh transcript.
   If the SDK does not report premium-request usage, the run card shows why
   another attempt is blocked. Raising the budget does not resolve missing
   usage. A blocked attempt can leave unvalidated edits in its isolated
   checkout; those edits are not an approved candidate or draft PR.
   Refresh to load the recovery controls. **Record verified usage** accepts
   the actual usage and a non-secret billing evidence reference from the
   operator. It does not retrieve billing records. **Re-submit blocked run**
   queues a linked replacement using the saved spec and current base. It
   keeps the original checkout and supersedes the original run. Set a new
   premium-request budget and select **Start / resume** to start the replacement.
4. In human mode, inspect the candidate patch and the RPI summary, approve or
   deny, and resume to publish. Use **Refresh spec run status** to load new
   candidate details and PR links.

The same flow is available from the CLI with `spec-enable`, `spec-enqueue
--spec … --allowed-paths … --test-command …`, `spec-run RUN_ID`, `spec-decide
RUN_ID TREE approve`, and `spec-pause`. The spec pause switch is separate from
the docs pilot switch.

Safety notes:

- The target code and spec are sent to the model.
- The test command executes code the agent wrote, so run the dashboard on a
  machine where that is acceptable.
- Human review and required CI on the draft are the backstop.
- Autonomous mode refuses to publish unless the base branch has a rule
  requiring at least one approving review.
- If the base branch advances or is missing locally, fetch it and queue again.

---

## Operator Setup (Optional)

The Operator is a second LLM that acts as **product owner and judge**. It is
**disabled by default** and entirely optional. Enable it when you want independent
oversight of the agent's work.

### Why a separate model?

Using the same model for both generating and evaluating code creates a blind spot —
the model may not catch its own systematic weaknesses. A different model brings
a fresh perspective and catches issues the first misses.

### Quick start with the Operator

The recommended workflow is a **two-step process**: run the Operator first to
generate prompts, review them, then run the agent separately.

```bash
# Step 1: Operator assesses the codebase and writes prompts.txt
uv run python -m release_flow --assess

# Step 2: Review prompts.txt, then run the agent with the Operator judging
uv run python -m release_flow --continuous --with-operator
```

**Why two steps?** This gives you a chance to review and edit the operator-generated
prompts before the agent acts on them. When `--with-operator` is used and
`prompts.txt` already exists (from step 1), the agent **will not overwrite it** —
it uses the existing prompts and skips operator re-assessment.  If you want the
operator to regenerate prompts from scratch, delete `prompts.txt` first.

| Scenario | Prompts overwritten? |
|---|---|
| `--assess` | Yes — this is the Operator writing prompts.txt |
| `--continuous` (no operator) | No — reads existing prompts.txt |
| `--continuous --with-operator` (prompts.txt exists) | **No** — uses existing prompts, Operator only judges |
| `--continuous --with-operator` (no prompts.txt) | Yes — Operator runs assessment + generates prompts |

By default the Operator uses `claude-3.5-sonnet` and the agent uses whatever
`--model` you provide. You can override both:

```bash
uv run python -m release_flow --continuous --with-operator \
  --model gpt-4o \
  --operator-model claude-3.5-sonnet \
  --approval-mode human --auto-merge
```

### Operator modes

| Command | What it does |
|---|---|
| `--assess` | Operator-only — assess codebase, define roadmap, write `prompts.txt`. No agent work. |
| `--with-operator` | Enable Operator for continuous mode — assess before and judge each candidate before publication. |
| `--no-operator-judge` | Disable pre-publication judging (keep assessment + prompt generation only). |
| `--stop-on-fail-verdict` | Stop the continuous run if the Operator gives a FAIL verdict. |

### Operator pipeline

```mermaid
flowchart LR
    A[Assess\n8 dimensions] --> B[Roadmap\nPrioritise P0–P3]
    B --> C[Generate Prompts\nWrite prompts.txt]
    C --> D[Agent runs...]
    D --> E{Judge Changes\n6 criteria}
    E -- PASS --> F{More prompts?}
    E -- NEEDS_WORK --> D
    E -- FAIL --> G([Stop])
    F -- yes --> D
    F -- no --> H[Follow-up\nAppend unresolved\nto prompts.txt]
    H --> I([Done])

    style A fill:#e0d4fc,stroke:#7c3aed
    style B fill:#e0d4fc,stroke:#7c3aed
    style C fill:#e0d4fc,stroke:#7c3aed
    style E fill:#e0d4fc,stroke:#7c3aed
    style H fill:#e0d4fc,stroke:#7c3aed
```

| Step | What it does |
|---|---|
| **Assess** | Analyses the codebase across 8 dimensions (functionality, tests, security, quality, docs, architecture, error handling, performance) |
| **Roadmap** | Prioritises findings into a ranked list (P0–P3) |
| **Generate Prompts** | Converts roadmap items into actionable prompts and writes `prompts.txt` |
| **Judge** | After each agent iteration, evaluates changes on 6 criteria and issues a PASS / FAIL / NEEDS_WORK verdict |
| **Follow-up** | Queues unresolved items in the persistent backlog for the next cycle |

### Custom Operator prompts

The Operator uses four prompt templates (assess, roadmap, generate-prompts, judge).
By default these are built-in, but you can override any or all of them by placing
Markdown files in a directory and passing `--operator-prompts-dir`:

```bash
uv run python -m release_flow --assess --operator-prompts-dir operator_prompts
```

The directory should contain one or more of these files:

| File | Overrides | Placeholders available |
|---|---|---|
| `assess.md` | Assessment prompt | `{local_path}` |
| `roadmap.md` | Roadmap prompt | `{local_path}`, `{assessment}` |
| `generate_prompts.md` | Prompt-generation prompt | `{roadmap}` |
| `judge.md` | Judging prompt | `{agent_prompt}`, `{changes_summary}`, `{files_changed}`, `{candidate_diff}`, `{test_evidence}` |

Any file that is missing is silently skipped — the built-in default is used instead.
A starter set of templates is provided in the `operator_prompts/` directory.

### Operator constitution

The Operator supports a **constitution file** — a set of first principles that are
prepended to every prompt the Operator sends. This ensures the Operator always
operates within defined guardrails, regardless of which task it is performing.

```bash
uv run python -m release_flow --assess --constitution operator_prompts/constitution.md
```

The constitution is injected before every prompt (assess, roadmap, generate, judge),
so the LLM always has the first principles in context. A default constitution is
provided in `operator_prompts/constitution.md` covering:

- Do no harm — never weaken security or remove safety checks
- Preserve correctness — favour working solutions over clever ones
- Maintain transparency — always explain reasoning
- Respect scope — stay within the prompt's boundaries
- Security first — treat every change through a security lens
- Test coverage is non-negotiable
- Human-in-the-loop — bias toward keeping reviewers in control
- Incremental progress — many small changes over few large ones
- Model independence — prompts must work with any LLM
- Continuous improvement — learn from previous iterations

Edit this file to encode your team's own engineering principles.

### Embedding in another repository

When you embed Release Flow into a target repository, operator-generated files
(`prompts.txt`, `operator_prompts/`, `validation_report.txt`) intended as local
artifacts should not be tracked by Git. Changes to tracked files make the
checkout dirty, and the supervised runner will stop rather than discard them.
When the Operator is enabled, Release Flow adds the configured ignore patterns
to the checkout's local Git exclude file, not to tracked policy.

The following entries are added:

```gitignore
# Release Flow artefacts (auto-managed)
prompts.txt
operator_prompts/
validation_report.txt
```

To disable this behaviour:

```bash
uv run python -m release_flow --continuous --with-operator --no-manage-gitignore
```

Or in Python:

```python
OperatorConfig(
    enabled=True,
    manage_gitignore=False,         # don't touch .gitignore
)
```

You can also customise which patterns are added:

```python
OperatorConfig(
    enabled=True,
    gitignore_patterns=["prompts.txt", "operator_prompts/", "my_custom_dir/"],
)
```

### Operator CLI options

```
--assess                   Run Operator assessment only (no agent work)
--with-operator            Enable the Operator for continuous mode
--operator-model STR       Model for the Operator (default: claude-3.5-sonnet)
--operator-timeout INT     Timeout for Operator LLM calls in seconds (default: 300)
--operator-prompts-dir DIR Directory with custom prompt templates (assess.md, etc.)
--constitution FILE        First-principles file prepended to every Operator prompt
--no-operator-judge        Disable post-iteration judging
--stop-on-fail-verdict     Stop if Operator gives FAIL verdict
```

---

## Configuration

### Python API — basic (no Operator)

```python
import asyncio
from release_flow import ReleaseFlow, ReleaseFlowConfig

config = ReleaseFlowConfig(repo="owner/repo")
flow = ReleaseFlow(config)

result = asyncio.run(flow.run_single_iteration(
    prompt="Improve error handling",
))
print(f"PR: #{result['pr_number']}")
```

### Python API — with Operator

```python
import asyncio
from release_flow import (
    ReleaseFlow,
    ReleaseFlowConfig,
    CopilotConfig,
    OperatorConfig,
)

config = ReleaseFlowConfig(
    repo="owner/repo",
    approval_mode="human",  # prompts before issue/PR publication and merging
    copilot=CopilotConfig(model="gpt-4o"),
    operator=OperatorConfig(
        enabled=True,
        model="claude-3.5-sonnet",   # must differ from copilot model
    ),
)
flow = ReleaseFlow(config)
results = asyncio.run(flow.run_continuous(auto_merge=True))
```

### Full configuration reference

```python
from pathlib import Path
from release_flow import (
    ReleaseFlowConfig,
    BudgetConfig,
    GitConfig,
    CopilotConfig,
    PRConfig,
    ContinuousConfig,
    OperatorConfig,
)

config = ReleaseFlowConfig(
    # Required
    repo="owner/repo",
    
    # Optional
    local_path=Path("."),
    github_token="...",  # Falls back to GITHUB_TOKEN env or gh CLI
    
    # Custom prompts for continuous mode
    prompts=[
        "Fix security vulnerabilities",
        "Add unit tests",
        "Improve documentation",
    ],
    
    # Sub-configurations
    git=GitConfig(
        main_branch="main",
        branch_prefix="copilot-improvement",
        commit_prefix="🤖 Copilot:",
    ),
    
    copilot=CopilotConfig(
        timeout=300,
        model="gpt-4o",              # or "claude-3.5-sonnet", None for default
        fallback_to_cli=True,
        cli_command="copilot",
    ),
    
    pr=PRConfig(
        title_prefix="🤖 Copilot:",
        auto_request_review=True,
        merge_method="squash",        # "merge", "squash", or "rebase"
        wait_for_ci=True,
        ci_timeout=600,
        delete_branch_after_merge=True,
    ),
    
    continuous=ContinuousConfig(
        max_iterations=10,
        delay_between_runs=3600,      # 1 hour
        stop_on_failure=False,
    ),

    budget=BudgetConfig(
        max_premium_requests=100,
        max_agent_calls=60,
        max_runtime_minutes=120,
        max_iterations=5,
        max_issues=5,
        max_pull_requests=3,
    ),
    
    # Operator — optional, disabled by default
    operator=OperatorConfig(
        enabled=True,                  # set to False (default) to disable
        model="claude-3.5-sonnet",     # must differ from copilot.model
        timeout=300,
        judge_after_iteration=True,
        generate_prompts_before_run=True,
        update_prompts_after_run=True,
        operator_prompts_dir="operator_prompts",  # custom prompt templates
        constitution_file="operator_prompts/constitution.md",  # first principles
        stop_on_fail_verdict=False,
        manage_gitignore=True,               # auto-add artefacts to .gitignore
        gitignore_patterns=["prompts.txt", "operator_prompts/", "validation_report.txt"],
    ),
)
```

### Callbacks

Hook into the workflow with callbacks:

```python
def on_iteration_start(iteration: int, prompt: str):
    print(f"Starting iteration {iteration}: {prompt}")

def on_pr_created(pr_number: int, url: str):
    slack_notify(f"New PR: {url}")

def on_error(e: Exception) -> bool:
    log_error(e)
    return True  # Continue, or False to stop

config = ReleaseFlowConfig(
    repo="owner/repo",
    on_iteration_start=on_iteration_start,
    on_pr_created=on_pr_created,
    on_error=on_error,
)
```

---

## CLI Reference

```
usage: release_flow [-h] [--prompt PROMPT | --continuous | --assess]
                    [--auto-merge] [--approval-mode {autonomous,human}]
                    [--iterations N] [--delay SECONDS]
                    [--max-premium-requests N] [--max-agent-calls N]
                    [--max-runtime-minutes N] [--budget-iterations N]
                    [--max-issues N] [--max-pull-requests N]
                    [--path PATH] [--prompts-file FILE] [--main-branch BRANCH]
                    [--no-wait-ci] [--merge-method METHOD] [--timeout SECONDS]
                    [--model MODEL] [--stop-on-failure]
                    [--with-operator] [--operator-model MODEL]
                    [--operator-timeout SECONDS] [--no-operator-judge]
                    [--stop-on-fail-verdict]

Agent Options:
  --prompt, -p         Single improvement prompt
  --continuous, -c     Run in continuous mode
  --approval-mode {autonomous,human}
                       human (default); unattended work uses the pilot subcommand
  --auto-merge, -m     Request human merge approval after CI
  --iterations, -i     Max iterations (default: 10)
  --delay, -d          Delay between iterations in seconds (default: 3600)
  --path               Local repo path (default: .)
  --prompts-file       File with prompts (one per line, default: prompts.txt)
  --main-branch        Main branch name (default: main)
  --no-wait-ci         Skip CI check waiting
  --merge-method       Merge method: merge, squash, rebase (default: squash)
  --timeout            Copilot timeout in seconds (default: 300)
  --model              Copilot model (e.g., 'gpt-4o', 'claude-3.5-sonnet')
  --stop-on-failure    Stop if an iteration fails

Per-run Budget and Quota Options:
  --max-premium-requests  Maximum premium requests (default: 100)
  --max-agent-calls       Maximum agent calls (default: 60)
  --max-runtime-minutes   Maximum run time in minutes (default: 120)
  --budget-iterations     Maximum budgeted iterations (default: 5)
  --max-issues            Maximum issues raised (default: 5)
  --max-pull-requests     Maximum pull requests raised (default: 3)
  Set any limit to 0 to disallow the corresponding work.

Operator Options (all optional):
  --assess             Run Operator assessment only (no agent work)
  --with-operator      Enable the Operator for continuous mode
  --operator-model     Model for the Operator (default: claude-3.5-sonnet)
  --operator-timeout   Timeout for Operator LLM calls (default: 300)
  --operator-prompts-dir  Directory with custom Operator prompt templates
  --constitution         First-principles file prepended to every Operator prompt
  --no-operator-judge  Disable post-iteration judging
  --stop-on-fail-verdict  Stop if Operator gives FAIL verdict
  --no-manage-gitignore   Don't auto-add release flow artefacts to .gitignore

Environment Variables:
  GITHUB_TOKEN         GitHub personal access token (or use 'gh auth login')
  GITHUB_REPO_OWNER    Repository owner (e.g., 'microsoft')
  GITHUB_REPO_NAME     Repository name (e.g., 'vscode')
```

### prompts.txt format

```text
# Lines starting with # are ignored
# One prompt per line

Review security vulnerabilities and fix them
Add comprehensive error handling
Improve test coverage for edge cases
Refactor for better maintainability
Update deprecated dependencies
```

### prompts.txt lifecycle

```mermaid
flowchart TD
    subgraph Manual
        M[Developer writes\nprompts.txt by hand]
    end

    subgraph Operator Auto-Generation
        O1[Operator assesses codebase] --> O2[Operator defines roadmap]
        O2 --> O3[Operator writes\nprompts.txt]
    end

    M --> P[(prompts.txt)]
    O3 --> P
    P --> Q[Import into durable backlog]
    Q --> A[Agent claims one queued item]
    A --> R{Iteration result}
    R -- done --> NEXT[Next prompt]
    NEXT --> A
    R -- follow-up --> OP[Operator suggests follow-up items]
    OP --> Q

    style P fill:#fef3c7,stroke:#d97706
    style O1 fill:#e0d4fc,stroke:#7c3aed
    style O2 fill:#e0d4fc,stroke:#7c3aed
    style O3 fill:#e0d4fc,stroke:#7c3aed
    style OP fill:#e0d4fc,stroke:#7c3aed
```

`prompts.txt` can be written manually or generated by the Operator. Continuous
mode imports it into the backlog once per distinct prompt and does not rotate
through completed work. Operator follow-ups go to the same backlog; a failed
or interrupted general-purpose item is not retried automatically.

---

## Workflow

### Without Operator (default)

```mermaid
flowchart TD
    A([Start]) --> B[Initialize\nConnect to GitHub & Copilot SDK]
    B --> C[Clean checkout\nRequire clean tree and fast-forward base]
    C --> D[Create Branch\nFeature branch from main]
    D --> E[Evaluate\nSend prompt to Copilot · modify code]
    E --> F[Commit & Push]
    F --> G{Approve PR creation?}
    G -- approved --> H[Create PR]
    G -- rejected --> K2([Done — PR not created])
    H --> I[Request Review\nCopilot reviews the PR]
    I --> J{Wait for CI}
    J -- fails --> K([Done — manual fix needed])
    J -- passes --> L{Human merge approval?}
    L -- approved --> M[Squash Merge]
    L -- disabled or rejected --> K3([Done — PR ready for review])
    M --> N{More prompts?}
    N -- yes --> C
    N -- no --> O([Done])
```

### With Operator enabled

```mermaid
flowchart TD
    A([Start]) --> OP1[Operator: Assess Codebase\n8 dimensions]
    OP1 --> OP2[Operator: Define Roadmap\nPrioritised P0–P3]
    OP2 --> OP3[Operator: Generate Prompts\nWrite prompts.txt]
    OP3 --> C[Require clean checkout and fast-forward base]
    C --> D[Create Branch]
    D --> E[Evaluate\nSend prompt to Copilot · modify code]
    E --> OP4{Operator: Judge candidate}
    OP4 -- PASS --> F[Commit & Push]
    OP4 -- NEEDS_WORK --> E
    OP4 -- FAIL --> STOP([Stop — fail verdict])
    F --> G{Approve PR creation?}
    G -- approved --> H[Create PR]
    G -- rejected --> K2([Done — PR not created])
    H --> I[Request Review]
    I --> J{Wait for CI}
    J -- fails --> K([Done — manual fix needed])
    J -- passes --> L{Human merge approval?}
    L -- approved --> M[Squash Merge]
    L -- disabled or rejected --> K3([Done — PR ready for review])
    M --> N{More prompts?}
    N -- yes --> C
    N -- no --> OP5[Persist deduplicated follow-ups in backlog]
    OP5 --> O([Done])

    style OP1 fill:#e0d4fc,stroke:#7c3aed
    style OP2 fill:#e0d4fc,stroke:#7c3aed
    style OP3 fill:#e0d4fc,stroke:#7c3aed
    style OP4 fill:#e0d4fc,stroke:#7c3aed
    style OP5 fill:#e0d4fc,stroke:#7c3aed
```

**Legend**: Purple nodes are Operator steps (optional, using a second LLM).

---

## Integration Examples

### GitHub Actions

```yaml
# .github/workflows/release-flow.yml
name: Release Flow

on:
  schedule:
    - cron: '0 0 * * 0'  # Weekly
  workflow_dispatch:
    inputs:
      prompt:
        description: 'Improvement prompt'
        required: false

jobs:
  improve:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      
      - uses: actions/setup-python@v5
        with:
          python-version: '3.12'
      
      - name: Install dependencies
        run: pip install PyGithub github-copilot-sdk python-dotenv
      
      - name: Run Release Flow
        env:
          GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}
          GITHUB_REPO_OWNER: ${{ github.repository_owner }}
          GITHUB_REPO_NAME: ${{ github.event.repository.name }}
        run: |
          if [ -n "${{ github.event.inputs.prompt }}" ]; then
            python -m release_flow \
              --prompt "${{ github.event.inputs.prompt }}"
          else
            python -m release_flow \
              --continuous --iterations 1
          fi
```

### GitHub Actions — with Operator

```yaml
      - name: Run Release Flow with Operator
        env:
          GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}
          GITHUB_REPO_OWNER: ${{ github.repository_owner }}
          GITHUB_REPO_NAME: ${{ github.event.repository.name }}
        run: |
          python -m release_flow --continuous --with-operator \
            --model gpt-4o --operator-model claude-3.5-sonnet \
            --iterations 3
```

### Programmatic Integration

```python
import asyncio
from release_flow import ReleaseFlow, ReleaseFlowConfig, ContinuousConfig

async def run_improvements():
    config = ReleaseFlowConfig(
        repo="my-org/my-repo",
        prompts=[
            "Analyze this codebase and suggest architectural improvements",
            "Find and fix potential memory leaks",
            "Add input validation where missing",
        ],
        continuous=ContinuousConfig(
            max_iterations=3,
            delay_between_runs=60,
        ),
    )
    
    flow = ReleaseFlow(config)
    results = await flow.run_continuous(auto_merge=False)
    
    for r in results:
        if r["success"] and r["pr_number"]:
            print(f"Review needed: https://github.com/my-org/my-repo/pull/{r['pr_number']}")
    
    return results

if __name__ == "__main__":
    asyncio.run(run_improvements())
```

---

## File Structure

```
release_flow/
├── __init__.py      # Package exports (Operator is lazy-loaded)
├── __main__.py      # python -m release_flow support
├── cli.py           # Command-line interface
├── config.py        # Configuration dataclasses (incl. OperatorConfig)
├── core.py          # Main ReleaseFlow class (with optional Operator hooks)
├── judge.py         # Operator: LLM-as-judge / product owner (optional)
operator_prompts/    # Customisable Operator prompt templates
├── assess.md        #   Codebase assessment prompt
├── roadmap.md       #   Roadmap definition prompt
├── generate_prompts.md  # Agent prompt generation prompt
├── judge.md         #   Change evaluation / judging prompt
├── constitution.md  #   First principles the Operator must follow
prompts.txt          # Agent prompts (can be auto-generated by the Operator)
pyproject.toml       # Package configuration
tests/               # Test suite
```

## Requirements

- Python 3.10+
- GitHub token with `repo` and `workflow` permissions
- GitHub Copilot subscription (for Copilot SDK)
- Git installed locally

## Testing

```bash
# Run all tests
python -m pytest tests/ -v

# Run just operator tests
python -m pytest tests/test_operator.py -v
```

## Security

This framework has been hardened against common security vulnerabilities:

- ✅ Command injection prevention
- ✅ Path traversal protection  
- ✅ Token exposure prevention
- ✅ Input validation and sanitization
- ✅ Resource exhaustion protection
- ✅ Subprocess security

For detailed security information, see [SECURITY.md](SECURITY.md).

### Security Best Practices

1. Store tokens securely using environment variables or GitHub CLI
2. Only run on trusted repositories
3. Enable branch protection and require code reviews
4. Monitor PR creation activity
5. Use prompts from trusted sources only

## License

MIT License — see LICENSE file for details.

## Contributing

Contributions welcome! Please open an issue or PR.
