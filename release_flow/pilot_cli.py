"""Command-line entry point for the default-off docs pilot and spec-run lane."""

import argparse
import json
import os
import sqlite3
from pathlib import Path

from github import Auth, Github, GithubException

from .backlog import Backlog
from .budget import BudgetLimitError
from .config import BudgetConfig, ReleaseFlowConfig
from .harness import HARNESS_ADAPTERS
from .pilot import LANE, DocsPilot, PilotError
from .pilot_metrics import collect_baseline
from .spec_run import LANE as SPEC_LANE
from .spec_run import (
    MERGE_APPROVAL,
    SpecRun,
    cancel_spec_run,
    copilot_factory,
    list_models,
)


def main(argv: list[str]) -> None:
    """Operate the pilot without starting the general-purpose Copilot client."""
    parser = argparse.ArgumentParser(prog="release-flow pilot")
    parser.add_argument("--repo", help="Target GitHub repository in owner/name format")
    parser.add_argument("--protected-path", action="append", default=[], metavar="GLOB",
                        help="Require human approval for this additional path glob; repeatable")
    parser.add_argument("--path", type=Path, default=Path.cwd(), help="Trusted local Git checkout")
    parser.add_argument("--state-dir", type=Path, help="Durable owner-controlled state directory")
    parser.add_argument("--main-branch", default="main")
    parser.add_argument(
        "--harness-plugin-path",
        type=Path,
        default=os.environ.get("DAH_PLUGIN_PATH"),
        help="Disciplined AI Harness plugin root for spec runs (default: DAH_PLUGIN_PATH)",
    )
    parser.add_argument("--model", help="Copilot model for spec runs (default: SDK default)")
    sub = parser.add_subparsers(dest="action", required=True)
    enqueue = sub.add_parser("enqueue", help="Queue a complete Markdown proposal")
    enqueue.add_argument("--task-ref", required=True)
    enqueue.add_argument("--target", required=True)
    enqueue.add_argument("--proposal", type=Path, required=True)
    enqueue.add_argument("--approval-mode", choices=("human", "autonomous"), default="human")
    enqueue.add_argument("--authoring-premium-requests", type=float)
    run = sub.add_parser("run", help="Prepare, publish, or reconcile one run")
    run.add_argument("run_id")
    run.add_argument("--max-pull-requests", type=int, default=1)
    run.add_argument("--max-runtime-minutes", type=int, default=120)
    approve = sub.add_parser("decide", help="Decide on the displayed candidate tree")
    approve.add_argument("run_id")
    approve.add_argument("tree")
    approve.add_argument("decision", choices=("approve", "deny"))
    sub.add_parser("enable", help="Enable publication after verifying GitHub rules")
    sub.add_parser("pause", help="Prevent new preparation and publication")
    sub.add_parser("status", help="List run IDs and recorded decisions without contacting GitHub")
    show = sub.add_parser("show", help="Inspect the exact queued proposal before approving it")
    show.add_argument("run_id")
    sub.add_parser("baseline", help="Read review, CI, rework and premium request evidence")
    spec_enqueue = sub.add_parser(
        "spec-enqueue", help="Queue a DAH RPI run from a spec, or from a prompt that writes one"
    )
    spec_source = spec_enqueue.add_mutually_exclusive_group(required=True)
    spec_source.add_argument("--spec", type=Path, help="Spec in the checkout")
    spec_source.add_argument(
        "--prompt-file", type=Path, help="Request the spec agent turns into specs/<slug>/prd.md"
    )
    spec_enqueue.add_argument(
        "--slug", default="", help="Spec name for --prompt-file (default: from the prompt)"
    )
    spec_enqueue.add_argument("--spec-agent", help="Plugin agent that writes the spec")
    spec_enqueue.add_argument(
        "--approve-spec",
        action="store_true",
        help="Pause for a human decision on the generated spec before implementing",
    )
    spec_enqueue.add_argument(
        "--allowed-paths", required=True, help="Comma-separated globs the run may change"
    )
    spec_enqueue.add_argument("--test-command", required=True, help="Gate run without a shell")
    spec_enqueue.add_argument(
        "--test-timeout-seconds",
        type=int,
        help="Validation command deadline in seconds (1-86400; default: 1800)",
    )
    spec_enqueue.add_argument("--approval-mode", choices=("human", "autonomous"), default="human")
    spec_enqueue.add_argument(
        "--plugin", type=Path, help="Installed plugin root (default: --harness-plugin-path)"
    )
    spec_enqueue.add_argument("--agent", help="Plugin agent that implements")
    spec_enqueue.add_argument(
        "--run-model", default="", help="Model for this run (default: --model)"
    )
    spec_enqueue.add_argument(
        "--spec-model", default="", help="Model for the spec session (default: --run-model)"
    )
    spec_enqueue.add_argument(
        "--review-model", default="", help="Model for the review session (default: --run-model)"
    )
    spec_enqueue.add_argument(
        "--no-require-code",
        dest="require_code",
        action="store_false",
        help="Allow a candidate that changes only spec files",
    )
    spec_enqueue.add_argument(
        "--auto-review", action="store_true", help="Compatibility flag; review is always required"
    )
    spec_enqueue.add_argument("--reviewer", help="Plugin review agent")
    spec_enqueue.add_argument(
        "--harness",
        choices=sorted(HARNESS_ADAPTERS),
        help="Prompt adapter; defaults to DAH unless the plugin is a generic plugin",
    )
    spec_enqueue.add_argument(
        "--auto-merge",
        action="store_true",
        help="Request a supervised squash merge after review, passing CI and separate approval",
    )
    spec_run = sub.add_parser("spec-run", help="Run, publish, or reconcile one spec run")
    spec_run.add_argument("run_id")
    spec_run.add_argument("--max-pull-requests", type=int, default=1)
    spec_run.add_argument("--max-runtime-minutes", type=int, default=120)
    spec_run.add_argument("--max-premium-requests", type=int, default=100)
    spec_decide = sub.add_parser("spec-decide", help="Decide on a spec run's candidate tree")
    spec_decide.add_argument("run_id")
    spec_decide.add_argument("tree")
    spec_decide.add_argument("decision", choices=("approve", "deny"))
    spec_decide.add_argument(
        "--stage", choices=("candidate", "spec", "merge"), default="candidate", help="What to decide on"
    )
    sub.add_parser("spec-enable", help="Allow spec runs to start and publish")
    sub.add_parser("spec-pause", help="Prevent new spec run steps")
    sub.add_parser("spec-plugins", help="List installed plugins and their agents")
    sub.add_parser("spec-models", help="List models the Copilot CLI offers this account")
    spec_cancel = sub.add_parser("spec-cancel", help="Cancel an inactive, unpublished spec run")
    spec_cancel.add_argument("run_id")
    dashboard = sub.add_parser("dashboard", help="Open a loopback-only browser dashboard")
    dashboard.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)
    owner = os.environ.get("GITHUB_REPO_OWNER")
    name = os.environ.get("GITHUB_REPO_NAME")
    if args.repo is not None and not args.repo:
        parser.error("--repo must be in OWNER/NAME format")
    if args.repo is None and (not owner or not name):
        parser.error("Specify --repo OWNER/NAME or set GITHUB_REPO_OWNER and GITHUB_REPO_NAME")

    try:
        config = ReleaseFlowConfig(
            repo=args.repo if args.repo is not None else f"{owner}/{name}",
            local_path=args.path.resolve(),
            protected_paths=args.protected_path,
            budget=BudgetConfig(
                max_issues=0,
                max_pull_requests=getattr(args, "max_pull_requests", 1),
                max_runtime_minutes=getattr(args, "max_runtime_minutes", 120),
                max_premium_requests=getattr(args, "max_premium_requests", 100),
            ),
        )
        if not config.local_path.is_dir():
            raise PilotError("Trusted checkout path must be an existing directory")
        backlog = Backlog((args.state_dir or config.local_path / ".release-flow").resolve())
        plugin_path = args.harness_plugin_path.resolve() if args.harness_plugin_path else None
        if args.action == "dashboard":
            from .dashboard import serve

            if not 0 <= args.port <= 65535:
                raise ValueError("Dashboard port must be between 0 and 65535.")
            serve(
                config.local_path,
                backlog,
                config.repo,
                args.main_branch,
                args.port,
                plugin_path=plugin_path,
                model=args.model,
                **({"protected_paths": tuple(config.protected_paths)} if args.protected_path else {}),
            )
            return
        spec_switch = f"{config.repo}#{SPEC_LANE}"
        if args.action == "spec-enable":
            backlog.set_enabled(True, repo=spec_switch)
            print("Spec runs enabled.")
            return
        if args.action == "spec-pause":
            backlog.set_enabled(False, repo=spec_switch)
            print("Spec runs paused.")
            return
        if args.action == "spec-plugins":
            from .harness import discover_plugins

            for plugin in discover_plugins([plugin_path] if plugin_path else []):
                print(
                    json.dumps(
                        {
                            "name": plugin.name,
                            "root": str(plugin.root),
                            "agents": plugin.agent_names,
                        }
                    )
                )
            return
        if args.action == "spec-models":
            print("\n".join(list_models()))
            return
        if args.action == "spec-cancel":
            cancel_spec_run(backlog, config.repo, args.main_branch, args.run_id)
            print(f"Spec run {args.run_id} cancelled. Saved evidence is still available.")
            return
        if args.action == "pause":
            backlog.set_enabled(False, repo=config.repo)
            print("Docs pilot paused.")
            return
        if args.action == "status":
            from .ledger import RunLedger

            print(
                "Docs pilot enabled." if backlog.is_enabled(config.repo) else "Docs pilot paused."
            )
            for item in backlog.list(config.repo, LANE):
                snapshot = RunLedger(item.run_id, directory=backlog.directory).restore()
                print(
                    json.dumps(
                        {
                            "run_id": item.run_id,
                            "task_ref": item.task_ref,
                            "approval_mode": item.mode,
                            "pending_candidate": (
                                None
                                if snapshot.approvals
                                else snapshot.checkpoints.get("approval_pending")
                            ),
                            "decisions": [decision.approved for decision in snapshot.approvals],
                            "pull_requests": snapshot.pull_request_ids,
                            "needs_reconciliation": bool(
                                snapshot.checkpoints.get("pr_attempted")
                                and not snapshot.pull_request_ids
                            ),
                        }
                    )
                )
            return
        if args.action == "show":
            item = backlog.get(args.run_id)
            if item.repo != config.repo.casefold() or item.lane != LANE:
                raise PilotError("Run does not belong to this repository's docs pilot")
            print(json.dumps({"task_ref": item.task_ref, "file": item.path, "proposal": item.text}))
            return

        token = os.environ.get("GITHUB_TOKEN")
        if not token:
            raise PilotError("GITHUB_TOKEN must be set for GitHub-backed pilot commands")
        # PyGithub otherwise retries POST requests before the controller can reconcile.
        with Github(auth=Auth.Token(token), retry=None, timeout=30) as client:
            if args.action.startswith("spec-"):
                runner = SpecRun(
                    config.local_path,
                    backlog,
                    client.get_repo(config.repo),
                    args.main_branch,
                    config.budget,
                    agent_factory=copilot_factory(plugin_path, args.model),
                    plugin_path=plugin_path,
                    protected_paths=tuple(config.protected_paths),
                )
                if args.action == "spec-enqueue":
                    prompt = ""
                    if args.prompt_file:
                        spec: str | Path = args.slug
                        with args.prompt_file.open("rb") as handle:
                            data = handle.read(32 * 1024 + 1)
                        try:
                            prompt = data.decode("utf-8")
                        except UnicodeDecodeError as error:
                            raise PilotError("Prompt file must be UTF-8 text") from error
                    elif args.spec.is_absolute():
                        spec = args.spec
                    else:
                        spec = config.local_path / args.spec
                    item = runner.enqueue(
                        spec,
                        allowed_paths=args.allowed_paths,
                        test_command=args.test_command,
                        test_timeout_seconds=args.test_timeout_seconds,
                        mode=args.approval_mode,
                        plugin=args.plugin,
                        agent=args.agent,
                        model=args.run_model,
                        spec_model=args.spec_model,
                        review_model=args.review_model,
                        require_code=args.require_code,
                        auto_review=args.auto_review,
                        reviewer=args.reviewer,
                        auto_merge=args.auto_merge,
                        prompt=prompt,
                        spec_agent=args.spec_agent,
                        approve_spec=args.approve_spec,
                        harness=args.harness,
                    )
                    print(f"Queued spec {item.path}: {item.run_id}")
                elif args.action == "spec-run":
                    number = runner.run(args.run_id)
                    if number is None:
                        pending = runner.ledger(backlog.get(args.run_id)).restore().checkpoints
                        if "approval_pending" in pending:
                            print(f"Review {runner.patch_path(args.run_id)}")
                            print(
                                f"Waiting for human decision on tree {pending['approval_pending']}"
                            )
                        elif "spec_approval_pending" in pending:
                            tree = pending["spec_approval_pending"]
                            print(f"Review {runner.generated_spec_path(args.run_id)}")
                            print(
                                f"Waiting for a spec decision: spec-decide {args.run_id} {tree}"
                                " approve --stage spec"
                            )
                    else:
                        print(f"Pull request: https://github.com/{config.repo}/pull/{number}")
                        state = runner.ledger(runner.backlog.get(args.run_id)).restore()
                        if (
                            "merge_approval_pending" in state.checkpoints
                            and not any(a.action == MERGE_APPROVAL for a in state.approvals)
                        ):
                            sha = state.checkpoints["merge_approval_pending"]
                            print(f"To allow merging: spec-decide {args.run_id} {sha} approve --stage merge")
                elif args.action == "spec-decide":
                    if args.stage == "spec":
                        decide = runner.approve_spec
                    elif args.stage == "merge":
                        decide = runner.approve_merge
                    else:
                        decide = runner.approve
                    decide(args.run_id, args.tree, approved=args.decision == "approve")
                    print("Decision recorded.")
                return
            pilot = DocsPilot(
                config.local_path,
                backlog,
                client.get_repo(config.repo),
                args.main_branch,
                config.budget,
            )
            if args.action == "enable":
                pilot.verify_rules()
                backlog.set_enabled(True, repo=config.repo)
                print("Docs pilot enabled.")
            elif args.action == "enqueue":
                with args.proposal.open("rb") as proposal:
                    text = proposal.read(128 * 1024 + 1).decode("utf-8")
                item = pilot.enqueue(
                    args.task_ref,
                    args.target,
                    text,
                    mode=args.approval_mode,
                    premium_requests=args.authoring_premium_requests,
                )
                print(f"Queued {item.task_ref}: {item.run_id}")
            elif args.action == "run":
                number = pilot.run(args.run_id)
                if number is None:
                    candidate = pilot.ledger(backlog.get(args.run_id)).restore().checkpoints
                    print(f"Waiting for human decision on tree {candidate['approval_pending']}")
                else:
                    print(f"Draft evidence: https://github.com/{config.repo}/pull/{number}")
            elif args.action == "decide":
                pilot.approve(args.run_id, args.tree, approved=args.decision == "approve")
                print("Decision recorded.")
            elif args.action == "baseline":
                print(json.dumps(collect_baseline(pilot), indent=2, allow_nan=False))
    except GithubException as error:
        parser.exit(1, f"Pilot GitHub request failed (HTTP {error.status}); no blind retry.\n")
    except (BudgetLimitError, PilotError, OSError, ValueError, sqlite3.Error) as error:
        parser.exit(1, f"Pilot stopped: {error}\n")
