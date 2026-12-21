"""Verify the publication and recovery boundaries of the docs pilot."""

import json
import os
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from github import GithubException

from release_flow.backlog import Backlog
from release_flow.budget import BudgetLimitError
from release_flow.config import BudgetConfig
from release_flow.pilot import (
    LOCKED_PREFLIGHT,
    DocsPilot,
    PilotError,
    _isolated_environment,
    prepare_candidate,
)
from release_flow.pilot_metrics import collect_baseline


def git(path: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(path), *args], text=True).strip()


def test_given_trusted_uv_config_when_isolated_then_index_settings_are_preserved(tmp_path, monkeypatch):
    config = tmp_path / "config" / "uv" / "uv.toml"
    config.parent.mkdir(parents=True)
    config.write_text('default-index = "https://trusted.invalid/simple"\n', encoding="utf-8")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config.parent.parent))
    monkeypatch.delenv("UV_CONFIG_FILE", raising=False)
    monkeypatch.setenv("UV_DEFAULT_INDEX", "https://override.invalid/simple")
    monkeypatch.setenv("UNRELATED_SECRET", "not forwarded")

    env = _isolated_environment(tmp_path / "home")

    assert env["UV_CONFIG_FILE"] == str(config)
    assert env["UV_DEFAULT_INDEX"] == "https://override.invalid/simple"
    assert "UV_NO_CONFIG" not in env and "UNRELATED_SECRET" not in env
    assert "--default-index" not in LOCKED_PREFLIGHT


def test_given_no_user_uv_config_when_isolated_then_project_config_is_not_used(tmp_path, monkeypatch):
    if not shutil.which("uv"):
        pytest.skip("uv is not installed")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "missing"))
    for name in ("UV_CONFIG_FILE", "UV_DEFAULT_INDEX", "UV_INDEX_URL", "UV_INDEX", "UV_EXTRA_INDEX_URL"):
        monkeypatch.delenv(name, raising=False)
    workspace = tmp_path / "work"
    workspace.mkdir()
    (workspace / "uv.toml").write_text('invalid-config-key = true\n', encoding="utf-8")
    (workspace / "pyproject.toml").write_text(
        '[project]\nname = "fixture"\nversion = "1.0"\n'
        '[tool.uv]\ninvalid-project-config-key = true\n',
        encoding="utf-8",
    )
    env = _isolated_environment(tmp_path / "home")

    result = subprocess.run(
        ["uv", "sync", "--offline", "--dry-run", "--python", os.sys.executable],
        cwd=workspace, env=env, text=True, capture_output=True, check=True,
    )

    assert env["UV_CONFIG_FILE"] == os.devnull
    assert "invalid-config-key" not in result.stderr
    assert "invalid-project-config-key" not in result.stderr


def test_given_explicit_uv_config_when_isolated_then_it_overrides_user_config(tmp_path, monkeypatch):
    explicit = tmp_path / "trusted.toml"
    explicit.write_text("", encoding="utf-8")
    monkeypatch.setenv("UV_CONFIG_FILE", str(explicit))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "other"))

    env = _isolated_environment(tmp_path / "home")

    assert env["UV_CONFIG_FILE"] == str(explicit)


@pytest.fixture
def source(tmp_path):
    repo = tmp_path / "source"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "config", "user.email", "test@example.com")
    git(repo, "config", "user.name", "Test")
    guide = repo / "docs/internal/welcome.md"
    guide.parent.mkdir(parents=True)
    guide.write_text("Original\n", encoding="utf-8")
    plan = repo / "specs/docs/plan.md"
    plan.parent.mkdir(parents=True)
    plan.write_text("- [ ] T-001: Improve the internal guide.\n", encoding="utf-8")
    (repo / "local.txt").write_text("Original\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "base")
    return repo


def test_candidate_uses_committed_base_without_touching_source(source, monkeypatch):
    (source / "local.txt").write_text("Staged\n", encoding="utf-8")
    git(source, "add", "local.txt")
    (source / "local.txt").write_text("Unstaged\n", encoding="utf-8")
    (source / "private.txt").write_text("Untracked\n", encoding="utf-8")
    before = git(source, "status", "--porcelain")
    base = git(source, "rev-parse", "HEAD")

    def preflight(workspace, *, timeout):
        assert workspace != source
        assert (workspace / "local.txt").read_text() == "Original\n"
        assert not (workspace / "private.txt").exists()
        assert (workspace / "docs/internal/welcome.md").read_text() == "Original\n"

    monkeypatch.setattr("release_flow.pilot.locked_preflight", preflight)
    candidate = prepare_candidate(
        source, base, "docs/internal/welcome.md", "Updated\n", timeout=10, task_ref="docs/T-001"
    )
    assert candidate.base == base
    assert candidate.tree != git(source, "rev-parse", "HEAD^{tree}")
    assert git(source, "status", "--porcelain") == before
    assert (source / "local.txt").read_text() == "Unstaged\n"


@pytest.mark.parametrize(
    "path",
    [
        "release_flow/core.md",
        "docs/internal/../outside.md",
        "docs/internal/.github/agent.md",
        "docs/internal/script.sh",
    ],
)
def test_out_of_scope_proposal_is_refused_before_preflight(source, path):
    with pytest.raises(PilotError, match="docs/internal"):
        prepare_candidate(
            source,
            git(source, "rev-parse", "HEAD"),
            path,
            "Text\n",
            timeout=10,
            task_ref="docs/T-001",
        )


def test_symlink_cannot_turn_a_markdown_path_into_a_code_edit(source):
    guide = source / "docs/internal/welcome.md"
    guide.unlink()
    guide.symlink_to("../../local.txt")
    git(source, "add", "-A")
    git(source, "commit", "-qm", "add symlink")
    with pytest.raises(PilotError, match="regular"):
        prepare_candidate(
            source,
            git(source, "rev-parse", "HEAD"),
            "docs/internal/welcome.md",
            "New\n",
            timeout=10,
            task_ref="docs/T-001",
        )
    assert (source / "local.txt").read_text() == "Original\n"


@pytest.fixture
def pilot(source, tmp_path, monkeypatch):
    monkeypatch.setattr("release_flow.pilot.locked_preflight", Mock())
    state = tmp_path / "state"
    backlog = Backlog(state)
    repo = Mock(full_name="owner/repo")
    repo.get_branch.return_value = SimpleNamespace(
        commit=SimpleNamespace(sha=git(source, "rev-parse", "HEAD"))
    )
    repo.get_git_ref.side_effect = GithubException(404, {"message": "Not Found"})
    repo.get_pulls.return_value = []
    controller = DocsPilot(source, backlog, repo, "main", BudgetConfig())
    monkeypatch.setattr(controller, "verify_rules", Mock())
    return controller


def test_failed_preflight_creates_no_approval_branch_or_pr(pilot, monkeypatch):
    run = pilot.enqueue("docs/T-001", "docs/internal/welcome.md", "Updated\n", mode="human")
    pilot.backlog.set_enabled(True, repo=pilot.repo.full_name)
    monkeypatch.setattr(
        "release_flow.pilot.locked_preflight", Mock(side_effect=PilotError("preflight failed"))
    )
    with pytest.raises(PilotError, match="preflight failed"):
        pilot.run(run.run_id)
    assert not pilot.ledger(run).restore().checkpoints.get("approval_pending")
    pilot.repo.create_git_blob.assert_not_called()
    pilot.repo.create_git_ref.assert_not_called()
    pilot.repo.create_pull.assert_not_called()


def test_zero_pr_quota_blocks_all_github_writes(pilot):
    pilot.budget = BudgetConfig(max_pull_requests=0)
    run = pilot.enqueue("docs/T-001", "docs/internal/welcome.md", "Updated\n", mode="autonomous")
    pilot.backlog.set_enabled(True, repo=pilot.repo.full_name)

    with pytest.raises(BudgetLimitError, match="max_pull_requests"):
        pilot.run(run.run_id)

    pilot.repo.create_git_blob.assert_not_called()
    pilot.repo.create_git_ref.assert_not_called()
    pilot.repo.create_pull.assert_not_called()


def test_pause_and_approval_survive_reopening_the_controller(pilot):
    run = pilot.enqueue("docs/T-001", "docs/internal/welcome.md", "Updated\n", mode="human")
    with pytest.raises(PilotError, match="paused"):
        pilot.run(run.run_id)
    pilot.backlog.set_enabled(True, repo=pilot.repo.full_name)
    assert pilot.run(run.run_id) is None
    reopened = DocsPilot(
        pilot.source, Backlog(pilot.backlog.directory), pilot.repo, "main", BudgetConfig()
    )
    candidate = reopened.ledger(run).restore().checkpoints["approval_pending"]
    with pytest.raises(PilotError, match="candidate"):
        reopened.approve(run.run_id, "0" * 40, approved=True)
    reopened.approve(run.run_id, candidate, approved=True)
    assert reopened.ledger(run).restore().approvals[-1].approved is True
    pilot.repo.create_git_ref.assert_not_called()


def test_publication_timeout_reconciles_exact_draft_without_a_second_create(pilot, monkeypatch):
    run = pilot.enqueue("docs/T-001", "docs/internal/welcome.md", "Updated\n", mode="autonomous")
    repeated = pilot.enqueue(
        "docs/T-001", "docs/internal/welcome.md", "Updated\n", mode="autonomous"
    )
    assert repeated.run_id == run.run_id
    pilot.backlog.set_enabled(True, repo=pilot.repo.full_name)
    sha = "a" * 40
    monkeypatch.setattr(pilot, "_create_commit", Mock(return_value=sha))
    pilot.repo.create_git_ref.return_value = SimpleNamespace(object=SimpleNamespace(sha=sha))
    pilot.repo.create_pull.side_effect = TimeoutError
    with pytest.raises(PilotError, match="uncertain"):
        pilot.run(run.run_id)
    args = pilot.repo.create_pull.call_args.kwargs
    assert args["draft"] is True
    assert run.run_id in args["body"] and run.task_ref in args["body"]
    pilot.repo.get_git_ref.side_effect = None
    pilot.repo.get_git_ref.return_value = SimpleNamespace(object=SimpleNamespace(sha=sha))
    with pytest.raises(PilotError, match="uncertain"):
        pilot.run(run.run_id)
    pilot.repo.get_pulls.return_value = [
        SimpleNamespace(
            number=17,
            draft=True,
            body=args["body"],
            head=SimpleNamespace(sha=sha, ref=args["head"], repo=pilot.repo),
            base=SimpleNamespace(ref="main", repo=pilot.repo),
        )
    ]
    assert pilot.run(run.run_id) == 17
    pilot.repo.create_pull.assert_called_once()
    assert pilot.ledger(run).restore().pull_request_ids == ("17",)

    pilot.repo.get_branch.return_value = SimpleNamespace(commit=SimpleNamespace(sha="b" * 40))
    revised = pilot.enqueue(
        "docs/T-001",
        "docs/internal/welcome.md",
        "Revised\n",
        mode="autonomous",
    )
    with pytest.raises(PilotError, match="already submitted"):
        pilot.run(revised.run_id)
    pilot.repo.create_pull.assert_called_once()


def test_base_advance_requires_new_approval_even_for_the_same_proposal(pilot):
    kwargs = {"mode": "human"}
    original = pilot.enqueue("docs/T-001", "docs/internal/welcome.md", "Updated\n", **kwargs)
    pilot.backlog.set_enabled(True, repo=pilot.repo.full_name)
    assert pilot.run(original.run_id) is None
    tree = pilot.ledger(original).restore().checkpoints["approval_pending"]
    pilot.approve(original.run_id, tree, approved=True)
    pilot.repo.get_branch.return_value = SimpleNamespace(commit=SimpleNamespace(sha="b" * 40))

    with pytest.raises(PilotError, match="base advanced"):
        pilot.run(original.run_id)
    replacement = pilot.enqueue("docs/T-001", "docs/internal/welcome.md", "Updated\n", **kwargs)

    assert replacement.run_id != original.run_id
    assert not pilot.ledger(replacement).restore().approvals
    pilot.repo.create_git_ref.assert_not_called()


def test_rules_reject_pr_review_without_code_owner_or_expected_check(pilot):
    pilot.repo.requester.requestJsonAndCheck.return_value = (
        {},
        [{"type": "pull_request", "parameters": {"required_approving_review_count": 1}}],
    )
    with pytest.raises(PilotError, match="GitHub"):
        DocsPilot.verify_rules(pilot)


def test_unknown_task_is_refused_before_preflight(source, monkeypatch):
    preflight = Mock()
    monkeypatch.setattr("release_flow.pilot.locked_preflight", preflight)
    with pytest.raises(PilotError, match="DAH task docs/T-002"):
        prepare_candidate(
            source,
            git(source, "rev-parse", "HEAD"),
            "docs/internal/welcome.md",
            "New\n",
            timeout=10,
            task_ref="docs/T-002",
        )
    preflight.assert_not_called()


def test_publish_commits_exact_candidate_and_returns_draft_number(pilot):
    run = pilot.enqueue("docs/T-001", "docs/internal/welcome.md", "Updated\n", mode="autonomous")
    pilot.backlog.set_enabled(True, repo=pilot.repo.full_name)
    sha = "a" * 40

    def candidate():
        return json.loads(pilot.ledger(run).restore().checkpoints["candidate"])

    def create_commit(message, *, tree, parents):
        assert message.endswith(f"\nRefs: {run.task_ref}\nRun-ID: {run.run_id}")
        return SimpleNamespace(sha=sha, tree=tree)

    def create_pull(*, title, body, head, base, draft):
        return SimpleNamespace(
            number=17,
            draft=draft,
            body=body,
            head=SimpleNamespace(sha=sha, ref=head, repo=pilot.repo),
            base=SimpleNamespace(ref=base, repo=pilot.repo),
        )

    pilot.repo.create_git_blob.side_effect = lambda content, encoding: SimpleNamespace(
        sha=candidate()["blob"]
    )
    pilot.repo.create_git_tree.side_effect = lambda entries, base_tree: SimpleNamespace(
        sha=candidate()["tree"]
    )
    pilot.repo.create_git_commit.side_effect = create_commit
    pilot.repo.create_git_ref.return_value = SimpleNamespace(object=SimpleNamespace(sha=sha))
    pilot.repo.create_pull.side_effect = create_pull
    assert pilot.run(run.run_id) == 17
    assert pilot.run(run.run_id) == 17
    assert pilot.repo.create_pull.call_args.kwargs["draft"] is True
    pilot.repo.create_pull.assert_called_once()


def test_baseline_uses_original_ci_attempt_and_cost_of_all_queued_runs(pilot):
    observed = pilot.enqueue(
        "docs/T-001",
        "docs/internal/welcome.md",
        "Updated\n",
        mode="human",
        premium_requests=1.5,
    )
    pilot.enqueue(
        "docs/T-001",
        "docs/internal/another.md",
        "Queued\n",
        mode="human",
        premium_requests=0.5,
    )
    ledger = pilot.ledger(observed)
    sha = "a" * 40
    ledger.record_checkpoint("candidate_sha", sha)
    ledger.record_pull_request("17")
    opened = datetime(2026, 12, 14, tzinfo=timezone.utc)
    human = SimpleNamespace(type="User", login="reviewer")
    reviewer_bot = SimpleNamespace(type="Bot", login="review-bot")
    pr = Mock(
        user=SimpleNamespace(login="publisher"),
        created_at=opened,
        merged_at=opened + timedelta(hours=5),
        head=SimpleNamespace(sha=sha),
        state="closed",
    )
    pr.get_reviews.return_value = [
        SimpleNamespace(user=reviewer_bot, state="COMMENTED", submitted_at=opened),
        SimpleNamespace(
            user=human, state="CHANGES_REQUESTED", submitted_at=opened + timedelta(hours=2)
        ),
    ]
    pilot.repo.get_pull.return_value = pr
    workflow = pilot.repo.get_workflow.return_value
    workflow.get_runs.return_value = [
        SimpleNamespace(id=1, created_at=opened, url="https://api.example.test/runs/1"),
        SimpleNamespace(
            id=2, created_at=opened + timedelta(hours=1), url="https://api.example.test/runs/2"
        ),
    ]
    pilot.repo.requester.requestJsonAndCheck.return_value = (
        {},
        {"status": "completed", "conclusion": "failure"},
    )

    baseline = collect_baseline(pilot)

    assert baseline["median_review_wait_hours"] == 2
    assert baseline["first_pass_ci_rate"] == 0
    assert baseline["rework_rate"] == 1
    assert baseline["premium_requests_per_accepted_pr"] == 2
    assert baseline["premium_requests_known_runs"] == 2
    pilot.repo.requester.requestJsonAndCheck.assert_called_once_with(
        "GET", "https://api.example.test/runs/1/attempts/1"
    )


def test_empty_and_unknown_baselines_are_not_zero_measurements(pilot):
    pilot.enqueue("docs/T-001", "docs/internal/welcome.md", "Updated\n", mode="human")

    baseline = collect_baseline(pilot)

    assert baseline["published_prs"] == 0
    assert baseline["first_pass_ci_rate"] is None
    assert baseline["median_review_wait_hours"] is None
    assert baseline["rework_rate"] is None
    assert baseline["premium_requests_per_accepted_pr"] is None
    assert baseline["premium_requests_known_runs"] == 0
