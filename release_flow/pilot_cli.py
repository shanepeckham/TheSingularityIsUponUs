"""Command-line entry point for the default-off docs pilot."""

import argparse
import json
import os
import sqlite3
from pathlib import Path

from github import Auth, Github, GithubException

from .backlog import Backlog
from .budget import BudgetLimitError
from .config import BudgetConfig, ReleaseFlowConfig
from .pilot import LANE, DocsPilot, PilotError
from .pilot_metrics import collect_baseline


def main(argv: list[str]) -> None:
    """Operate the pilot without starting the general-purpose Copilot client."""
    parser = argparse.ArgumentParser(prog="release-flow pilot")
    parser.add_argument("--repo", help="Target GitHub repository in owner/name format")
    parser.add_argument("--path", type=Path, default=Path.cwd(), help="Trusted local Git checkout")
    parser.add_argument("--state-dir", type=Path, help="Durable owner-controlled state directory")
    parser.add_argument("--main-branch", default="main")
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
            budget=BudgetConfig(
                max_issues=0,
                max_pull_requests=getattr(args, "max_pull_requests", 1),
                max_runtime_minutes=getattr(args, "max_runtime_minutes", 120),
            ),
        )
        if not config.local_path.is_dir():
            raise PilotError("Trusted checkout path must be an existing directory")
        backlog = Backlog((args.state_dir or config.local_path / ".release-flow").resolve())
        if args.action == "dashboard":
            from .dashboard import serve

            if not 0 <= args.port <= 65535:
                raise ValueError("Dashboard port must be between 0 and 65535.")
            serve(config.local_path, backlog, config.repo, args.main_branch, args.port)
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
