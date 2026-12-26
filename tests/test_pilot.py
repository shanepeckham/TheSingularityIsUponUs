"""Verify the publication and recovery boundaries of the docs pilot."""

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from github import Auth, Github, GithubException

import release_flow.pilot as pilot_module
from release_flow.backlog import Backlog
from release_flow.budget import BudgetLimitError, BudgetManager
from release_flow.config import BudgetConfig
from release_flow.ledger import RunLedger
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

    def preflight(workspace, *, timeout, **_):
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
    monkeypatch.setattr(
        controller, "_create_draft",
        lambda *, deadline, clock, **pull: repo.create_pull(**pull, base="main", draft=True),
    )
    real_post = controller._post

    def post(path, body, *, deadline, clock):
        if path == "/git/blobs":
            return {"sha": repo.create_git_blob(body["content"], body["encoding"]).sha}
        if path == "/git/trees":
            return {"sha": repo.create_git_tree(body["tree"], base_tree=body["base_tree"]).sha}
        if path == "/git/commits":
            commit = repo.create_git_commit(
                body["message"], tree=SimpleNamespace(sha=body["tree"]), parents=body["parents"]
            )
            return {"sha": commit.sha, "tree": {"sha": commit.tree.sha}}
        if path == "/git/refs":
            return {"object": {"sha": repo.create_git_ref(body["ref"], body["sha"]).object.sha}}
        return real_post(path, body, deadline=deadline, clock=clock)

    monkeypatch.setattr(controller, "_post", post)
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


@pytest.mark.parametrize(("elapsed", "expected_timeout"), [(15, 45), (60, None)])
def test_candidate_preparation_uses_recorded_runtime_after_config_mutation(
    pilot, monkeypatch, elapsed, expected_timeout
):
    pilot.budget = BudgetConfig(max_runtime_minutes=1)
    run = pilot.enqueue("docs/T-001", "docs/internal/welcome.md", "Updated\n", mode="human")
    pilot.backlog.set_enabled(True, repo=pilot.repo.full_name)
    now = 0.0
    monkeypatch.setattr(pilot, "_clock", lambda: now)
    prepare = Mock(wraps=prepare_candidate)
    monkeypatch.setattr("release_flow.pilot.prepare_candidate", prepare)

    def get_branch(_name):
        nonlocal now
        assert pilot.ledger(run).restore().budget_limits["max_runtime_minutes"] == 1
        pilot.budget.max_runtime_minutes = 30
        now += elapsed
        return pilot.repo.get_branch.return_value

    pilot.repo.get_branch.side_effect = get_branch

    if expected_timeout is None:
        with pytest.raises(BudgetLimitError, match="max_runtime_minutes"):
            pilot.run(run.run_id)
        prepare.assert_not_called()
    else:
        assert pilot.run(run.run_id) is None
        prepare.assert_called_once()
        assert prepare.call_args.kwargs["timeout"] == pilot_module.PREPARATION_LIMIT_SECONDS
        assert pilot_module.locked_preflight.call_args.kwargs["timeout"] == expected_timeout


@pytest.mark.parametrize(("handoff_delay", "expected_timeout"), [(15, 35), (50, None)])
def test_given_pause_during_deadline_handoff_then_preparation_cannot_extend_budget(
    pilot, monkeypatch, handoff_delay, expected_timeout
):
    pilot.budget = BudgetConfig(max_runtime_minutes=1)
    run = pilot.enqueue("docs/T-001", "docs/internal/welcome.md", "Updated\n", mode="human")
    pilot.backlog.set_enabled(True, repo=pilot.repo.full_name)
    ledger = pilot.ledger(run)
    ledger.record_usage(premium_requests=0.25, agent_calls=1, runtime_seconds=10)
    now = 100.0
    monkeypatch.setattr(pilot, "_clock", lambda: now)

    def delayed_prepare(*args, **kwargs):
        nonlocal now
        now += handoff_delay
        return prepare_candidate(*args, **kwargs)

    monkeypatch.setattr(pilot_module, "prepare_candidate", delayed_prepare)
    preflight = pilot_module.locked_preflight

    if expected_timeout is None:
        with pytest.raises((BudgetLimitError, PilotError), match="max_runtime_minutes"):
            pilot.run(run.run_id)
        snapshot = pilot.ledger(run).restore()
        assert "candidate" not in snapshot.checkpoints
        assert snapshot.iteration_count == 0
        preflight.assert_not_called()
        pilot.repo.create_pull.assert_not_called()
    else:
        assert pilot.run(run.run_id) is None
        assert preflight.call_args.kwargs["timeout"] == expected_timeout


@pytest.mark.parametrize("setup_seconds", [45, 60])
def test_given_setup_consumes_budget_when_preparing_then_preflight_gets_one_deadline(
    pilot, monkeypatch, setup_seconds
):
    pilot.budget = BudgetConfig(max_runtime_minutes=1)
    run = pilot.enqueue("docs/T-001", "docs/internal/welcome.md", "Updated\n", mode="human")
    pilot.backlog.set_enabled(True, repo=pilot.repo.full_name)
    now = 0.0
    monkeypatch.setattr(pilot, "_clock", lambda: now)
    real_run = pilot_module._run
    timeouts = []

    def slow_run(cwd, args, *, timeout, **kwargs):
        nonlocal now
        timeouts.append(timeout)
        result = real_run(cwd, args, timeout=30, **kwargs)
        if "clone" in args:
            now += setup_seconds
        return result

    monkeypatch.setattr("release_flow.pilot._run", slow_run)
    preflight = Mock()
    monkeypatch.setattr("release_flow.pilot.locked_preflight", preflight)

    if setup_seconds >= 60:
        with pytest.raises(PilotError, match="max_runtime_minutes"):
            pilot.run(run.run_id)
        preflight.assert_not_called()
        assert "candidate" not in pilot.ledger(run).restore().checkpoints
    else:
        assert pilot.run(run.run_id) is None
        assert timeouts[0] == 30
        assert all(timeout <= 15 for timeout in timeouts[1:])
        assert preflight.call_args.kwargs["timeout"] == 15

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


@pytest.mark.parametrize("resume_quota", [0, 1])
def test_given_runtime_expires_during_pr_marker_write_then_request_is_not_sent(
    pilot, monkeypatch, resume_quota
):
    pilot.budget = BudgetConfig(max_runtime_minutes=1, max_pull_requests=1)
    run = pilot.enqueue("docs/T-001", "docs/internal/welcome.md", "Updated\n", mode="autonomous")
    pilot.backlog.set_enabled(True, repo=pilot.repo.full_name)
    now = 0.0
    monkeypatch.setattr(pilot, "_clock", lambda: now)
    sha = "a" * 40
    create_commit = Mock(return_value=sha)
    monkeypatch.setattr(pilot, "_create_commit", create_commit)
    ref = SimpleNamespace(object=SimpleNamespace(sha=sha))
    pilot.repo.create_git_ref.return_value = ref
    pilot.repo.create_pull.side_effect = TimeoutError
    record_checkpoint = pilot_module.RunLedger.record_checkpoint
    reservations = []

    def slow_marker(ledger, name, value):
        nonlocal now
        record_checkpoint(ledger, name, value)
        if name == "pr_attempted":
            reservations.append(value)
            if len(reservations) == 1:
                now += 60

    monkeypatch.setattr(pilot_module.RunLedger, "record_checkpoint", slow_marker)

    with pytest.raises(BudgetLimitError, match="max_runtime_minutes"):
        pilot.run(run.run_id)

    pilot.repo.create_pull.assert_not_called()
    snapshot = pilot.ledger(run).restore()
    assert "pr_attempted" not in snapshot.checkpoints
    assert [r.reservation_id for r in snapshot.pending_publications] == reservations

    pilot.repo.get_git_ref.side_effect = None
    pilot.repo.get_git_ref.return_value = ref
    pilot.budget.max_pull_requests = resume_quota
    if resume_quota == 0:
        with pytest.raises(BudgetLimitError, match="max_pull_requests"):
            pilot.run(run.run_id)
        ledger = pilot.ledger(run)
        snapshot = ledger.restore()
        assert snapshot.budget_limits["max_pull_requests"] == 0
        assert "pr_attempted" not in snapshot.checkpoints
        assert [r.reservation_id for r in snapshot.pending_publications] == reservations
        assert any(
            event["event_type"] == "publication_refused"
            and event["payload"] == {
                "action": "pull_request", "configured_limit": 0, "observed_count": 1,
            }
            for event in map(json.loads, ledger.path.read_text().splitlines())
        )
        pilot.repo.create_pull.assert_not_called()
        pilot.repo.get_pulls.assert_not_called()
        return
    with pytest.raises(PilotError, match="outcome uncertain"):
        pilot.run(run.run_id)

    assert reservations == [reservations[0]] * 2
    assert pilot.ledger(run).restore().checkpoints["pr_attempted"] == reservations[0]
    pilot.repo.get_pulls.assert_not_called()
    pilot.repo.create_pull.assert_called_once()
    create_commit.assert_called_once()


@pytest.mark.parametrize("slow_step", ["rules", "budget_limits", "opening_ledger"])
def test_initial_setup_counts_against_active_runtime(pilot, monkeypatch, slow_step):
    pilot.budget = BudgetConfig(max_runtime_minutes=1)
    run = pilot.enqueue("docs/T-001", "docs/internal/welcome.md", "Updated\n", mode="autonomous")
    pilot.backlog.set_enabled(True, repo=pilot.repo.full_name)
    pilot.repo.get_branch.reset_mock()
    now = 0.0
    monkeypatch.setattr(pilot, "_clock", lambda: now)
    record_limits = pilot_module.RunLedger.record_budget_limits
    open_ledger = pilot.ledger

    def expire():
        nonlocal now
        now += 60

    if slow_step == "rules":
        pilot.verify_rules.side_effect = expire
    elif slow_step == "budget_limits":

        def slow_limits(ledger, limits):
            record_limits(ledger, limits)
            expire()

        monkeypatch.setattr(pilot_module.RunLedger, "record_budget_limits", slow_limits)
    else:

        def slow_open(item):
            expire()
            return open_ledger(item)

        monkeypatch.setattr(pilot, "ledger", slow_open)

    with pytest.raises(BudgetLimitError, match="max_runtime_minutes"):
        pilot.run(run.run_id)

    assert pilot.verify_rules.call_count == (1 if slow_step == "rules" else 0)
    pilot.repo.get_branch.assert_not_called()
    pilot_module.locked_preflight.assert_not_called()
    pilot.repo.create_pull.assert_not_called()
    snapshot = open_ledger(run).restore()
    assert not snapshot.approvals and not snapshot.pending_publications


def test_late_draft_response_requires_read_only_reconciliation(pilot, monkeypatch):
    pilot.budget = BudgetConfig(max_runtime_minutes=1, max_pull_requests=1)
    run = pilot.enqueue("docs/T-001", "docs/internal/welcome.md", "Updated\n", mode="autonomous")
    pilot.backlog.set_enabled(True, repo=pilot.repo.full_name)
    now = 0.0
    monkeypatch.setattr(pilot, "_clock", lambda: now)
    sha = "a" * 40
    monkeypatch.setattr(pilot, "_create_commit", Mock(return_value=sha))
    pilot.repo.create_git_ref.return_value = SimpleNamespace(object=SimpleNamespace(sha=sha))

    def late_draft(*, title, body, head, base, draft):
        nonlocal now
        now += 60
        pr = SimpleNamespace(
            number=17,
            draft=draft,
            body=body,
            head=SimpleNamespace(sha=sha, ref=head, repo=pilot.repo),
            base=SimpleNamespace(ref=base, repo=pilot.repo),
        )
        pilot.repo.get_pulls.return_value = [pr]
        return pr

    pilot.repo.create_pull.side_effect = late_draft
    with pytest.raises(BudgetLimitError, match="max_runtime_minutes.*reconcile"):
        pilot.run(run.run_id)

    snapshot = pilot.ledger(run).restore()
    assert snapshot.checkpoints["pr_attempted"] == snapshot.pending_publications[0].reservation_id
    assert not snapshot.pull_request_ids
    pilot.budget.max_pull_requests = 0
    assert pilot.run(run.run_id) == 17
    pilot.repo.create_pull.assert_called_once()
    pilot.repo.get_pulls.assert_called_once()


@pytest.mark.parametrize(
    ("field", "replacement"),
    [
        ("number", {}),
        ("number", {"number": 0}),
        ("number", {"number": -1}),
        ("number", {"number": True}),
        ("number", {"number": "17"}),
        ("head", {}),
    ],
    ids=["missing-number", "zero", "negative", "boolean", "string", "missing-head"],
)
def test_given_unconfirmed_draft_then_only_read_only_reconciliation_can_settle(
    pilot, monkeypatch, field, replacement
):
    pilot.budget = BudgetConfig(max_pull_requests=1)
    item = pilot.enqueue("docs/T-001", "docs/internal/welcome.md", "Updated\n", mode="autonomous")
    pilot.backlog.set_enabled(True, repo=pilot.repo.full_name)
    sha = "a" * 40
    monkeypatch.setattr(pilot, "_create_commit", Mock(return_value=sha))
    pilot.repo.get_git_ref.side_effect = None
    pilot.repo.get_git_ref.return_value = SimpleNamespace(object=SimpleNamespace(sha=sha))
    monkeypatch.setattr(pilot, "_create_draft", partial(DocsPilot._create_draft, pilot))
    repo = {"full_name": item.repo}
    branch = f"release-flow/docs-{item.run_id}"
    draft = {
        "draft": True,
        "body": pilot._marker(item, sha),
        "head": {"sha": sha, "ref": branch, "repo": repo},
        "base": {"ref": "main", "repo": repo},
        "number": 17,
    }
    incomplete = {key: value for key, value in draft.items() if key != field} | replacement
    post = Mock(return_value=incomplete)
    monkeypatch.setattr(pilot, "_post", post)

    with Github(base_url="http://127.0.0.1:1") as client:
        pilot.repo.requester = client.requester
        with pytest.raises(PilotError, match="reconcil"):
            pilot.run(item.run_id)
        snapshot = pilot.ledger(item).restore()
        marker = snapshot.checkpoints["pr_attempted"]
        assert [r.reservation_id for r in snapshot.pending_publications] == [marker]
        assert not snapshot.pull_request_ids

        pilot.repo.get_pulls.return_value = [
            pilot_module.PullRequest(client.requester, {}, incomplete, completed=True)
        ]
        with pytest.raises(PilotError, match="no second create"):
            pilot.run(item.run_id)
        assert pilot.ledger(item).restore().checkpoints["pr_attempted"] == marker

        pilot.repo.get_pulls.return_value = [
            pilot_module.PullRequest(client.requester, {}, draft, completed=True)
        ]
        assert pilot.run(item.run_id) == 17
        assert pilot.run(item.run_id) == 17

    post.assert_called_once()
    assert post.call_args.args[0] == "/pulls"
    assert pilot.repo.get_pulls.call_count == 2
    snapshot = pilot.ledger(item).restore()
    assert snapshot.pull_request_ids == ("17",)
    assert not snapshot.pending_publications


@pytest.mark.parametrize("stalled", [False, True])
def test_draft_post_uses_remaining_budget(pilot, monkeypatch, stalled):
    pilot.budget = BudgetConfig(max_runtime_minutes=1)
    item = pilot.enqueue("docs/T-001", "docs/internal/welcome.md", "Updated\n", mode="autonomous")
    pilot.backlog.set_enabled(True, repo=pilot.repo.full_name)
    ledger = pilot.ledger(item)
    ledger.record_usage(premium_requests=0, agent_calls=0, runtime_seconds=57)
    sha = "a" * 40
    monkeypatch.setattr(
        pilot_module,
        "prepare_candidate",
        Mock(return_value=pilot_module.Candidate(item.base_sha, "b" * 40, "c" * 40)),
    )
    monkeypatch.setattr(pilot, "_create_commit", Mock(return_value=sha))
    monkeypatch.setattr(pilot, "_create_draft", partial(DocsPilot._create_draft, pilot))
    pilot.repo.create_git_ref.return_value = SimpleNamespace(object=SimpleNamespace(sha=sha))
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    release = Event()
    received = []

    class DraftEndpoint(BaseHTTPRequestHandler):
        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            received.append((self.path, self.headers["Authorization"], payload))
            if stalled:
                release.wait(timeout=8)
                return
            repo = {"full_name": "owner/repo"}
            body = json.dumps({
                "number": 17,
                "draft": True,
                "body": payload["body"],
                "head": {"sha": sha, "ref": payload["head"], "repo": repo},
                "base": {"ref": payload["base"], "repo": repo},
            }).encode()
            self.send_response(201)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with ThreadingHTTPServer(("127.0.0.1", 0), DraftEndpoint) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        try:
            base_url = f"http://127.0.0.1:{server.server_port}"
            with Github(
                auth=Auth.Token("fixture-token"),
                base_url=base_url,
                timeout=30,
                retry=None,
            ) as client:
                pilot.repo.requester = client.requester
                pilot.repo.url = f"{base_url}/repos/owner/repo"
                started = time.monotonic()
                if stalled:
                    with pytest.raises(BudgetLimitError, match="max_runtime_minutes.*reconcile"):
                        pilot.run(item.run_id)
                else:
                    assert pilot.run(item.run_id) == 17
                assert time.monotonic() - started < 6
        finally:
            release.set()
            server.shutdown()
            thread.join()

    assert len(received) == 1
    path, auth, payload = received[0]
    assert path == "/repos/owner/repo/pulls"
    assert auth == "token fixture-token"
    assert payload["draft"] is True and item.run_id in payload["body"]
    snapshot = pilot.ledger(item).restore()
    if stalled:
        assert snapshot.checkpoints["pr_attempted"] == snapshot.pending_publications[0].reservation_id
        assert not snapshot.pull_request_ids
        with pytest.raises(PilotError, match="no second create"):
            pilot.run(item.run_id)
        pilot.repo.get_pulls.assert_called_once()
    else:
        assert snapshot.pull_request_ids == ("17",)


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


@pytest.mark.parametrize("reconcile", [False, True], ids=["fresh", "reconcile"])
def test_given_deadline_passes_during_pr_settlement_then_limit_is_reported(
    pilot, monkeypatch, reconcile
):
    pilot.budget = BudgetConfig(max_runtime_minutes=1, max_pull_requests=1)
    item = pilot.enqueue("docs/T-001", "docs/internal/welcome.md", "Updated\n", mode="autonomous")
    pilot.backlog.set_enabled(True, repo=pilot.repo.full_name)
    now = 0.0
    monkeypatch.setattr(pilot, "_clock", lambda: now)
    sha = "a" * 40
    monkeypatch.setattr(pilot, "_create_commit", Mock(return_value=sha))
    pilot.repo.create_git_ref.return_value = SimpleNamespace(object=SimpleNamespace(sha=sha))

    def create_draft(*, title, body, head, base, draft):
        pr = SimpleNamespace(
            number=17,
            draft=draft,
            body=body,
            head=SimpleNamespace(sha=sha, ref=head, repo=pilot.repo),
            base=SimpleNamespace(ref=base, repo=pilot.repo),
        )
        if reconcile:
            pilot.repo.get_pulls.return_value = [pr]
            raise TimeoutError
        return pr

    pilot.repo.create_pull.side_effect = create_draft
    if reconcile:
        with pytest.raises(PilotError, match="uncertain"):
            pilot.run(item.run_id)
        assert not pilot.ledger(item).restore().pull_request_ids

    settle = RunLedger.record_publication_created

    def slow_settle(ledger, **kwargs):
        nonlocal now
        settle(ledger, **kwargs)
        now += 61

    monkeypatch.setattr(RunLedger, "record_publication_created", slow_settle)
    with pytest.raises(BudgetLimitError) as error:
        pilot.run(item.run_id)
    assert error.value.limit_name == "max_runtime_minutes"

    snapshot = pilot.ledger(item).restore()
    assert snapshot.pull_request_ids == ("17",)
    assert not snapshot.pending_publications
    assert pilot.run(item.run_id) == 17
    pilot.repo.create_pull.assert_called_once()
    assert pilot.repo.get_pulls.call_count == int(reconcile)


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


def _sleeping_preflight(workspace, *, timeout, **_):
    pilot_module._run(
        workspace,
        (sys.executable, "-c", "import time; time.sleep(30)"),
        env=dict(os.environ),
        timeout=timeout,
    )


@pytest.mark.parametrize(
    ("timeout", "runtime_seconds", "expected", "unexpected"),
    [
        (60, 3, "max_runtime_minutes", "preparation limit"),
        (3, 60, "3-second preparation limit", "max_runtime_minutes"),
    ],
)
def test_given_started_subprocess_times_out_then_error_names_binding_limit(
    source, monkeypatch, timeout, runtime_seconds, expected, unexpected
):
    monkeypatch.setattr("release_flow.pilot.locked_preflight", _sleeping_preflight)
    now = 100.0
    with pytest.raises(PilotError) as raised:
        prepare_candidate(
            source,
            git(source, "rev-parse", "HEAD"),
            "docs/internal/welcome.md",
            "New\n",
            timeout=timeout,
            task_ref="docs/T-001",
            clock=lambda: now,
            runtime_deadline=now + runtime_seconds,
        )
    message = str(raised.value)
    assert expected in message and "timed out" in message
    assert unexpected not in message


def test_given_preparation_cap_expires_with_runtime_left_then_budget_is_not_blamed(
    source, monkeypatch
):
    now = 0.0
    real_run = pilot_module._run

    def slow_run(cwd, args, *, timeout, **kwargs):
        nonlocal now
        result = real_run(cwd, args, timeout=30, **kwargs)
        if "clone" in args:
            now += 11
        return result

    monkeypatch.setattr("release_flow.pilot._run", slow_run)
    preflight = Mock()
    monkeypatch.setattr("release_flow.pilot.locked_preflight", preflight)
    with pytest.raises(PilotError) as raised:
        prepare_candidate(
            source,
            git(source, "rev-parse", "HEAD"),
            "docs/internal/welcome.md",
            "New\n",
            timeout=10,
            task_ref="docs/T-001",
            clock=lambda: now,
            runtime_deadline=100,
        )
    assert "10-second preparation limit" in str(raised.value)
    assert "max_runtime_minutes" not in str(raised.value)
    preflight.assert_not_called()


@pytest.mark.parametrize(
    ("timeout", "runtime_deadline", "expected", "unexpected"),
    [
        (10, 20, "10-second preparation limit", "max_runtime_minutes"),
        (20, 10, "max_runtime_minutes", "preparation limit"),
    ],
)
def test_given_one_step_crosses_both_deadlines_then_earlier_deadline_is_named(
    source, monkeypatch, timeout, runtime_deadline, expected, unexpected
):
    now = 0.0
    real_run = pilot_module._run

    def slow_run(cwd, args, *, timeout, **kwargs):
        nonlocal now
        result = real_run(cwd, args, timeout=30, **kwargs)
        if "clone" in args:
            now += 25
        return result

    monkeypatch.setattr("release_flow.pilot._run", slow_run)
    with pytest.raises(PilotError) as raised:
        prepare_candidate(
            source,
            git(source, "rev-parse", "HEAD"),
            "docs/internal/welcome.md",
            "New\n",
            timeout=timeout,
            task_ref="docs/T-001",
            clock=lambda: now,
            runtime_deadline=runtime_deadline,
        )
    assert expected in str(raised.value)
    assert unexpected not in str(raised.value)


@pytest.mark.parametrize("late_step", ["write-tree", "cleanup"])
def test_given_deadline_passes_at_end_of_preparation_then_late_candidate_is_not_saved(
    pilot, monkeypatch, late_step
):
    pilot.budget = BudgetConfig(max_runtime_minutes=1)
    run = pilot.enqueue("docs/T-001", "docs/internal/welcome.md", "Updated\n", mode="human")
    pilot.backlog.set_enabled(True, repo=pilot.repo.full_name)
    now = 0.0
    monkeypatch.setattr(pilot, "_clock", lambda: now)
    monkeypatch.setattr("release_flow.pilot.locked_preflight", Mock())
    real_run = pilot_module._run

    def slow_run(cwd, args, *, timeout, **kwargs):
        nonlocal now
        result = real_run(cwd, args, timeout=30, **kwargs)
        if late_step in args:
            now += 120
        return result

    class SlowCleanup(pilot_module.TemporaryDirectory):
        def __exit__(self, *exc):
            nonlocal now
            result = super().__exit__(*exc)
            if late_step == "cleanup":
                now += 120
            return result

    monkeypatch.setattr("release_flow.pilot._run", slow_run)
    monkeypatch.setattr("release_flow.pilot.TemporaryDirectory", SlowCleanup)
    with pytest.raises(PilotError, match="max_runtime_minutes"):
        pilot.run(run.run_id)
    checkpoints = pilot.ledger(run).restore().checkpoints
    assert "candidate" not in checkpoints
    pilot.repo.create_pull.assert_not_called()


def test_given_runtime_deadline_passes_during_preflight_setup_then_suite_never_starts(
    source, monkeypatch
):
    now = 0.0
    real_environment = pilot_module._isolated_environment
    real_subprocess_popen = subprocess.Popen
    launched = []

    def slow_environment(home):
        nonlocal now
        if (home.parent / "work").exists():
            now += 50  # Environment setup inside locked_preflight crosses the deadline.
        return real_environment(home)

    def recording_run(args, **kwargs):
        if tuple(args) == LOCKED_PREFLIGHT:
            launched.append(args)
        return real_subprocess_popen(args, **kwargs)

    monkeypatch.setattr("release_flow.pilot._isolated_environment", slow_environment)
    monkeypatch.setattr("release_flow.pilot.subprocess.Popen", recording_run)
    with pytest.raises(PilotError) as raised:
        prepare_candidate(
            source,
            git(source, "rev-parse", "HEAD"),
            "docs/internal/welcome.md",
            "New\n",
            timeout=600,
            task_ref="docs/T-001",
            clock=lambda: now,
            runtime_deadline=30,
        )
    assert "max_runtime_minutes" in str(raised.value)
    assert "could not start" in str(raised.value)
    assert launched == []


def test_given_deadline_passes_before_preflight_reads_clock_then_cutoff_is_not_reanchored(
    source, monkeypatch
):
    now = 0.0
    real_preflight = pilot_module.locked_preflight
    real_subprocess_popen = subprocess.Popen
    launched = []

    def delayed_preflight(workspace, **kwargs):
        nonlocal now
        now += 50  # Pause after bounded() but before locked_preflight reads the clock.
        return real_preflight(workspace, **kwargs)

    def recording_run(args, **kwargs):
        if tuple(args) == LOCKED_PREFLIGHT:
            launched.append(args)
        return real_subprocess_popen(args, **kwargs)

    monkeypatch.setattr("release_flow.pilot.locked_preflight", delayed_preflight)
    monkeypatch.setattr("release_flow.pilot.subprocess.Popen", recording_run)
    with pytest.raises(PilotError) as raised:
        prepare_candidate(
            source,
            git(source, "rev-parse", "HEAD"),
            "docs/internal/welcome.md",
            "New\n",
            timeout=600,
            task_ref="docs/T-001",
            clock=lambda: now,
            runtime_deadline=30,
        )
    assert "max_runtime_minutes" in str(raised.value)
    assert "could not start" in str(raised.value)
    assert launched == []


@pytest.mark.parametrize(
    ("step", "timeout", "runtime_deadline", "reason"),
    [
        ("clone", 600, 60, "max_runtime_minutes"),
        ("checkout", 60, 120, "60-second preparation limit"),
    ],
)
def test_given_deadline_passes_before_git_launch_then_command_does_not_start(
    source, monkeypatch, step, timeout, runtime_deadline, reason
):
    base = git(source, "rev-parse", "HEAD")
    now = 0.0
    real_run = pilot_module._run
    launch = Mock(wraps=subprocess.Popen)

    def delayed_run(cwd, args, **kwargs):
        nonlocal now
        if step in args:
            now += 60  # Pause after bounded() computes the relative timeout.
        return real_run(cwd, args, **kwargs)

    monkeypatch.setattr(pilot_module, "_run", delayed_run)
    monkeypatch.setattr(pilot_module.subprocess, "Popen", launch)
    with pytest.raises(PilotError) as raised:
        prepare_candidate(
            source,
            base,
            "docs/internal/welcome.md",
            "New\n",
            timeout=timeout,
            task_ref="docs/T-001",
            clock=lambda: now,
            runtime_deadline=runtime_deadline,
        )
    assert [call.args[0] for call in launch.call_args_list if step in call.args[0]] == []
    assert reason in str(raised.value)
    assert "could not start" in str(raised.value)


def test_given_deadline_passes_at_candidate_handoff_then_candidate_is_not_saved(
    pilot, monkeypatch
):
    pilot.budget = BudgetConfig(max_runtime_minutes=1)
    run = pilot.enqueue("docs/T-001", "docs/internal/welcome.md", "Updated\n", mode="human")
    pilot.backlog.set_enabled(True, repo=pilot.repo.full_name)
    now = 0.0
    monkeypatch.setattr(pilot, "_clock", lambda: now)

    def late_prepare(_source, base, *_args, **_kwargs):
        nonlocal now
        now += 120  # Preparation returned in time; the deadline passes before saving.
        return pilot_module.Candidate(base, "b" * 40, "c" * 40)

    monkeypatch.setattr("release_flow.pilot.prepare_candidate", late_prepare)
    with pytest.raises((PilotError, BudgetLimitError), match="max_runtime_minutes"):
        pilot.run(run.run_id)
    snapshot = pilot.ledger(run).restore()
    assert "candidate" not in snapshot.checkpoints
    assert snapshot.iteration_count == 0
    pilot.repo.create_pull.assert_not_called()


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
        parsed = subprocess.run(
            ["git", "interpret-trailers", "--parse"],
            input=message, capture_output=True, text=True, check=True,
        ).stdout.splitlines()
        assert f"Refs: {run.task_ref}" in parsed and f"Run-ID: {run.run_id}" in parsed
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


def test_given_command_times_out_then_spawned_children_are_stopped(tmp_path):
    pid_file = tmp_path / "child.pid"
    script = (
        "import subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"open({str(pid_file)!r}, 'w').write(str(child.pid))\n"
        "time.sleep(60)\n"
    )
    with pytest.raises(pilot_module.CommandTimeout):
        pilot_module._run(tmp_path, (sys.executable, "-c", script), env=dict(os.environ), timeout=2)
    child = int(pid_file.read_text())
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        status = subprocess.run(
            ["ps", "-o", "stat=", "-p", str(child)],
            text=True,
            capture_output=True,
            timeout=2,
            check=False,
        )
        # A killed orphan may still have a PID until it is reaped.
        if status.returncode == 1 and not (status.stdout.strip() or status.stderr.strip()):
            break
        status.check_returncode()
        if status.stdout.lstrip().startswith("Z"):
            break
        time.sleep(0.1)
    else:
        os.kill(child, 9)
        pytest.fail("Spawned child outlived the command timeout")


def test_given_deadline_passes_during_task_ref_write_then_candidate_is_not_saved(
    pilot, monkeypatch
):
    pilot.budget = BudgetConfig(max_runtime_minutes=1)
    run = pilot.enqueue("docs/T-001", "docs/internal/welcome.md", "Updated\n", mode="human")
    pilot.backlog.set_enabled(True, repo=pilot.repo.full_name)
    now = 0.0
    monkeypatch.setattr(pilot, "_clock", lambda: now)
    monkeypatch.setattr(
        "release_flow.pilot.prepare_candidate",
        lambda _source, base, *_a, **_k: pilot_module.Candidate(base, "b" * 40, "c" * 40),
    )
    real_record = pilot_module.RunLedger.record_checkpoint

    def slow_record(self, name, value):
        nonlocal now
        result = real_record(self, name, value)
        if name == "task_ref":
            now += 120  # The durable write itself crosses the runtime deadline.
        return result

    monkeypatch.setattr(pilot_module.RunLedger, "record_checkpoint", slow_record)
    with pytest.raises((PilotError, BudgetLimitError), match="max_runtime_minutes"):
        pilot.run(run.run_id)
    checkpoints = pilot.ledger(run).restore().checkpoints
    assert "candidate" not in checkpoints
    pilot.repo.create_pull.assert_not_called()


def test_given_launch_consumes_remaining_budget_then_child_gets_no_extra_time(
    tmp_path, monkeypatch
):
    now = 0.0
    real_popen = subprocess.Popen
    waits = []

    class SlowLaunch(real_popen):
        def __init__(self, *args, **kwargs):
            nonlocal now
            super().__init__(*args, **kwargs)
            now += 30  # Process startup alone uses the rest of the runtime budget.

        def communicate(self, input=None, timeout=None):
            waits.append(timeout)
            return super().communicate(input, timeout=timeout)

    monkeypatch.setattr(pilot_module.subprocess, "Popen", SlowLaunch)
    started = time.monotonic()
    with pytest.raises(pilot_module.CommandTimeout):
        pilot_module._run(
            tmp_path,
            (sys.executable, "-c", "import time; time.sleep(30)"),
            env=dict(os.environ),
            timeout=600,
            deadline=30,
            clock=lambda: now,
        )
    assert time.monotonic() - started < 10
    assert waits and waits[0] == pilot_module._CLEANUP_SECONDS


def test_given_child_pipes_stay_open_after_kill_then_cleanup_is_bounded(tmp_path, monkeypatch):
    waits = []

    class StuckPipes(subprocess.Popen):
        def communicate(self, input=None, timeout=None):
            waits.append(timeout)
            raise subprocess.TimeoutExpired(self.args, timeout)

    monkeypatch.setattr(pilot_module.subprocess, "Popen", StuckPipes)
    with pytest.raises(pilot_module.CommandTimeout):
        pilot_module._run(
            tmp_path, (sys.executable, "-c", "pass"), env=dict(os.environ), timeout=1
        )
    assert waits == [1, pilot_module._CLEANUP_SECONDS]


def test_given_deadline_passes_during_candidate_write_then_next_attempt_reprepares(
    pilot, monkeypatch
):
    pilot.budget = BudgetConfig(max_runtime_minutes=1)
    run = pilot.enqueue("docs/T-001", "docs/internal/welcome.md", "Updated\n", mode="human")
    pilot.backlog.set_enabled(True, repo=pilot.repo.full_name)
    now = 0.0
    monkeypatch.setattr(pilot, "_clock", lambda: now)
    prepared = []

    def prepare(_source, base, *_a, **_k):
        prepared.append(base)
        return pilot_module.Candidate(base, "b" * 40, "c" * 40)

    monkeypatch.setattr("release_flow.pilot.prepare_candidate", prepare)
    real_record = pilot_module.RunLedger.record_checkpoint

    def slow_record(self, name, value):
        nonlocal now
        result = real_record(self, name, value)
        if name == "candidate" and len(prepared) == 1:
            now += 120  # The candidate's own durable write crosses the deadline.
        return result

    monkeypatch.setattr(pilot_module.RunLedger, "record_checkpoint", slow_record)
    with pytest.raises((PilotError, BudgetLimitError), match="max_runtime_minutes"):
        pilot.run(run.run_id)
    snapshot = pilot.ledger(run).restore()
    assert snapshot.iteration_count == 0
    pilot.repo.create_pull.assert_not_called()

    assert pilot.run(run.run_id) is None  # Fresh attempt awaits human approval.
    assert len(prepared) == 2  # The late candidate was not trusted.
    assert pilot.ledger(run).restore().iteration_count == 1


@pytest.mark.parametrize("mode", ["human", "autonomous"])
def test_given_deadline_passes_during_iteration_write_then_approval_does_not_start(
    pilot, monkeypatch, mode
):
    pilot.budget = BudgetConfig(max_runtime_minutes=1)
    run = pilot.enqueue("docs/T-001", "docs/internal/welcome.md", "Updated\n", mode=mode)
    pilot.backlog.set_enabled(True, repo=pilot.repo.full_name)
    now = 0.0
    monkeypatch.setattr(pilot, "_clock", lambda: now)
    record_iteration_start = pilot_module.RunLedger.record_iteration_start

    def slow_iteration_start(ledger):
        nonlocal now
        record_iteration_start(ledger)
        now += 60

    monkeypatch.setattr(pilot_module.RunLedger, "record_iteration_start", slow_iteration_start)

    with pytest.raises(BudgetLimitError, match="max_runtime_minutes"):
        pilot.run(run.run_id)

    snapshot = pilot.ledger(run).restore()
    assert snapshot.iteration_count == 1
    assert "approval_pending" not in snapshot.checkpoints
    assert not snapshot.approvals
    assert not snapshot.pending_publications
    assert not any(call[0].startswith("create_") for call in pilot.repo.mock_calls)


def test_given_deadline_passes_during_approval_pending_write_then_limit_is_reported(
    pilot, monkeypatch
):
    pilot.budget = BudgetConfig(max_runtime_minutes=1)
    item = pilot.enqueue("docs/T-001", "docs/internal/welcome.md", "Updated\n", mode="human")
    pilot.backlog.set_enabled(True, repo=pilot.repo.full_name)
    now = 0.0
    monkeypatch.setattr(pilot, "_clock", lambda: now)
    real_record = pilot_module.RunLedger.record_checkpoint

    def slow_record(ledger, name, value):
        nonlocal now
        real_record(ledger, name, value)
        if name == "approval_pending":
            now += 60

    monkeypatch.setattr(pilot_module.RunLedger, "record_checkpoint", slow_record)
    with pytest.raises(BudgetLimitError, match="max_runtime_minutes"):
        pilot.run(item.run_id)

    snapshot = pilot.ledger(item).restore()
    assert "approval_pending" in snapshot.checkpoints
    assert not snapshot.approvals
    assert not snapshot.pending_publications
    assert not any(call[0].startswith("create_") for call in pilot.repo.mock_calls)


@pytest.mark.parametrize(("runtime_minutes", "prior_seconds"), [(0, 0), (1, 60)])
def test_given_saved_candidate_is_approved_then_exhausted_runtime_still_blocks_publication(
    pilot, monkeypatch, runtime_minutes, prior_seconds
):
    run = pilot.enqueue("docs/T-001", "docs/internal/welcome.md", "Updated\n", mode="human")
    pilot.backlog.set_enabled(True, repo=pilot.repo.full_name)
    assert pilot.run(run.run_id) is None
    tree = pilot.ledger(run).restore().checkpoints["approval_pending"]
    pilot.approve(run.run_id, tree, approved=True)
    if prior_seconds:
        pilot.ledger(run).record_usage(
            premium_requests=1, agent_calls=1, runtime_seconds=prior_seconds
        )
    reopened = DocsPilot(
        pilot.source,
        Backlog(pilot.backlog.directory),
        pilot.repo,
        "main",
        BudgetConfig(max_runtime_minutes=runtime_minutes),
    )
    monkeypatch.setattr(reopened, "verify_rules", Mock())

    with pytest.raises(BudgetLimitError, match="max_runtime_minutes"):
        reopened.run(run.run_id)

    snapshot = reopened.ledger(run).restore()
    assert snapshot.budget_limits["max_runtime_minutes"] == runtime_minutes
    assert snapshot.iteration_count == 1
    assert snapshot.approvals[0].approved
    assert not snapshot.pending_publications
    assert not any(call[0].startswith("create_") for call in pilot.repo.mock_calls)


@pytest.mark.parametrize("slow_step", ["approval", "blob", "rules", "commit", "branch_lookup"])
def test_given_deadline_passes_after_approval_then_no_branch_or_draft_is_created(
    pilot, monkeypatch, slow_step
):
    pilot.budget = BudgetConfig(max_runtime_minutes=1)
    run = pilot.enqueue("docs/T-001", "docs/internal/welcome.md", "Updated\n", mode="autonomous")
    pilot.backlog.set_enabled(True, repo=pilot.repo.full_name)
    now = 0.0
    monkeypatch.setattr(pilot, "_clock", lambda: now)
    sha = "a" * 40

    def expire(result=None):
        nonlocal now
        now += 60
        return result

    def candidate():
        return json.loads(pilot.ledger(run).restore().checkpoints["candidate"])

    record_approval = pilot_module.RunLedger.record_approval

    def slow_approval(ledger, **kwargs):
        record_approval(ledger, **kwargs)
        if slow_step == "approval":
            expire()

    monkeypatch.setattr(pilot_module.RunLedger, "record_approval", slow_approval)

    def blob(content, encoding):
        result = SimpleNamespace(sha=candidate()["blob"])
        return expire(result) if slow_step == "blob" else result

    def commit(message, *, tree, parents):
        result = SimpleNamespace(sha=sha, tree=tree)
        return expire(result) if slow_step == "commit" else result

    rules_calls = 0

    def rules():
        nonlocal rules_calls
        rules_calls += 1
        if slow_step == "rules" and rules_calls == 2:
            expire()

    def ref_lookup(_name):
        if slow_step == "branch_lookup":
            expire()
        raise GithubException(404, {"message": "Not Found"})

    pilot.repo.create_git_blob.side_effect = blob
    pilot.repo.create_git_tree.side_effect = lambda entries, base_tree: SimpleNamespace(
        sha=candidate()["tree"]
    )
    pilot.repo.create_git_commit.side_effect = commit
    pilot.repo.get_git_ref.side_effect = ref_lookup
    pilot.verify_rules.side_effect = rules

    with pytest.raises(BudgetLimitError, match="max_runtime_minutes"):
        pilot.run(run.run_id)

    snapshot = pilot.ledger(run).restore()
    assert snapshot.approvals[0].approved
    assert "pr_attempted" not in snapshot.checkpoints
    pilot.repo.create_git_ref.assert_not_called()
    pilot.repo.create_pull.assert_not_called()
    if slow_step == "approval":
        pilot.repo.create_git_blob.assert_not_called()
    if slow_step == "blob":
        pilot.repo.create_git_tree.assert_not_called()


@pytest.mark.parametrize(("cap", "deadline_in", "bound"), [(0.5, 100, False), (30, 0.5, True)])
def test_given_cleanup_crosses_deadline_then_timeout_keeps_the_limit_that_fired(
    tmp_path, monkeypatch, cap, deadline_in, bound
):
    now = 0.0
    real_reap = pilot_module._reap

    def slow_reap(process):
        nonlocal now
        now += 1000  # Cleanup outlasts both limits.
        real_reap(process)

    monkeypatch.setattr(pilot_module, "_reap", slow_reap)
    # Expire the wait immediately; only the fake clock decides which limit was nearer.
    monkeypatch.setattr(
        pilot_module.subprocess.Popen,
        "communicate",
        lambda self, input=None, timeout=None: (_ for _ in ()).throw(
            subprocess.TimeoutExpired(self.args, timeout)
        ),
    )
    with pytest.raises(pilot_module.CommandTimeout) as raised:
        pilot_module._run(
            tmp_path,
            (sys.executable, "-c", "import time; time.sleep(30)"),
            env=dict(os.environ),
            timeout=cap,
            deadline=now + deadline_in,
            clock=lambda: now,
        )
    assert raised.value.deadline_bound is bound


def test_given_git_cap_fires_before_cleanup_crosses_cutoff_then_cap_is_named(
    source, monkeypatch
):
    now = 0.0
    real_run = pilot_module._run

    def capped_clone(cwd, args, *, timeout, **kwargs):
        nonlocal now
        if "clone" in args:
            assert timeout == 30
            now += 95  # The cap fired; cleanup then crossed the 100-second cutoff.
            raise pilot_module.CommandTimeout("git clone timed out", deadline_bound=False)
        return real_run(cwd, args, timeout=timeout, **kwargs)

    monkeypatch.setattr(pilot_module, "_run", capped_clone)
    with pytest.raises(pilot_module.CommandTimeout) as raised:
        prepare_candidate(
            source,
            git(source, "rev-parse", "HEAD"),
            "docs/internal/welcome.md",
            "New\n",
            timeout=600,
            task_ref="docs/T-001",
            clock=lambda: now,
            runtime_deadline=100,
        )
    assert str(raised.value) == "git clone timed out"


@pytest.mark.parametrize("stalled_step", ["rules", "ref_lookup"])
def test_given_stalled_github_call_then_run_stops_at_runtime_deadline(
    pilot, monkeypatch, stalled_step
):
    pilot.budget = BudgetConfig(max_runtime_minutes=1)
    item = pilot.enqueue("docs/T-001", "docs/internal/welcome.md", "Updated\n", mode="autonomous")
    pilot.backlog.set_enabled(True, repo=pilot.repo.full_name)
    pilot.ledger(item).record_usage(premium_requests=0, agent_calls=0, runtime_seconds=57)
    candidate = pilot_module.Candidate(item.base_sha, "b" * 40, "c" * 40)
    monkeypatch.setattr(pilot_module, "prepare_candidate", Mock(return_value=candidate))
    release = Event()
    sha = "a" * 40

    def step(name, result=None):
        def call(*_args, **_kwargs):
            if name == stalled_step:
                release.wait(timeout=8)
            if isinstance(result, Exception):
                raise result
            return result
        return call

    rules_calls = 0

    def rules():
        nonlocal rules_calls
        rules_calls += 1
        if rules_calls == 2:
            step("rules")()

    pilot.verify_rules.side_effect = rules
    pilot.repo.get_git_commit.side_effect = step("base", SimpleNamespace(sha="d" * 40, tree=SimpleNamespace(sha="e" * 40)))
    pilot.repo.create_git_blob.side_effect = step("blob", SimpleNamespace(sha=candidate.blob))
    pilot.repo.create_git_tree.side_effect = step("tree", SimpleNamespace(sha=candidate.tree))
    pilot.repo.create_git_commit.side_effect = step(
        "commit", SimpleNamespace(sha=sha, tree=SimpleNamespace(sha=candidate.tree))
    )
    pilot.repo.get_git_ref.side_effect = step(
        "ref_lookup", GithubException(404, {"message": "Not Found"})
    )
    pilot.repo.create_git_ref.side_effect = step(
        "ref", SimpleNamespace(object=SimpleNamespace(sha=sha))
    )
    started = time.monotonic()
    try:
        with pytest.raises(BudgetLimitError, match="max_runtime_minutes"):
            pilot.run(item.run_id)
        assert time.monotonic() - started < 6
    finally:
        release.set()
    assert "pr_attempted" not in pilot.ledger(item).restore().checkpoints
    pilot.repo.create_pull.assert_not_called()


def test_given_locked_pause_database_when_checked_then_runtime_deadline_is_enforced(pilot):
    pilot.backlog.set_enabled(True, repo=pilot.repo.full_name)
    ledger = RunLedger("pause-lock", directory=pilot.backlog.directory)
    ledger.record_usage(premium_requests=0, agent_calls=0, runtime_seconds=59.5)
    budget = BudgetManager(BudgetConfig(max_runtime_minutes=1), ledger)
    with sqlite3.connect(pilot.backlog.path) as lock:
        lock.execute("BEGIN EXCLUSIVE")
        started = time.monotonic()
        try:
            with pytest.raises(BudgetLimitError, match="max_runtime_minutes"):
                pilot._require_enabled(budget)
            assert time.monotonic() - started < 2
        finally:
            lock.rollback()


def test_given_pause_lock_after_pr_marker_then_request_is_not_sent(pilot, monkeypatch):
    pilot.budget = BudgetConfig(max_runtime_minutes=1)
    item = pilot.enqueue("docs/T-001", "docs/internal/welcome.md", "Updated\n", mode="autonomous")
    pilot.backlog.set_enabled(True, repo=pilot.repo.full_name)
    pilot.ledger(item).record_usage(premium_requests=0, agent_calls=0, runtime_seconds=58.5)
    sha = "a" * 40
    monkeypatch.setattr(pilot, "_create_commit", Mock(return_value=sha))
    pilot.repo.create_git_ref.return_value = SimpleNamespace(object=SimpleNamespace(sha=sha))
    record_checkpoint = RunLedger.record_checkpoint
    lock = sqlite3.connect(pilot.backlog.path)

    def marker(ledger, name, value):
        record_checkpoint(ledger, name, value)
        if name == "pr_attempted":
            lock.execute("BEGIN EXCLUSIVE")

    monkeypatch.setattr(RunLedger, "record_checkpoint", marker)
    try:
        with pytest.raises(BudgetLimitError, match="max_runtime_minutes"):
            pilot.run(item.run_id)
    finally:
        lock.rollback()
        lock.close()
    snapshot = pilot.ledger(item).restore()
    assert "pr_attempted" not in snapshot.checkpoints
    assert len(snapshot.pending_publications) == 1
    pilot.repo.create_pull.assert_not_called()


@pytest.mark.parametrize("stalled_field", ["base_sha", "tree_sha", "ref_sha"])
def test_given_lazy_github_field_stalls_when_read_then_runtime_deadline_is_enforced(
    pilot, stalled_field
):
    ledger = RunLedger("lazy-read", directory=pilot.backlog.directory)
    ledger.record_usage(premium_requests=0, agent_calls=0, runtime_seconds=59.5)
    budget = BudgetManager(BudgetConfig(max_runtime_minutes=1), ledger)
    item = pilot.enqueue("docs/T-001", "docs/internal/welcome.md", "Updated\n", mode="autonomous")
    candidate = pilot_module.Candidate(item.base_sha, "b" * 40, "c" * 40)
    release = Event()

    class Lazy:
        @property
        def sha(self):
            release.wait(timeout=5)
            return "a" * 40

    pilot.repo.get_git_commit.return_value = SimpleNamespace(
        sha="a" * 40,
        tree=Lazy() if stalled_field == "tree_sha" else SimpleNamespace(sha="a" * 40),
    )
    if stalled_field == "base_sha":
        pilot.repo.get_git_commit.return_value = Lazy()
    pilot.repo.get_git_ref.side_effect = None
    pilot.repo.get_git_ref.return_value = SimpleNamespace(object=Lazy())
    started = time.monotonic()
    try:
        with pytest.raises(BudgetLimitError, match="max_runtime_minutes"):
            if stalled_field == "ref_sha":
                pilot._ensure_branch("test", "a" * 40, budget)
            else:
                pilot._create_commit(item, candidate, budget)
        assert time.monotonic() - started < 2
    finally:
        release.set()
    pilot.repo.create_git_blob.assert_not_called()


def test_given_github_error_after_cutoff_then_budget_stop_is_reported(pilot, monkeypatch):
    pilot.budget = BudgetConfig(max_runtime_minutes=1)
    item = pilot.enqueue("docs/T-001", "docs/internal/welcome.md", "Updated\n", mode="autonomous")
    pilot.backlog.set_enabled(True, repo=pilot.repo.full_name)
    now = 0.0
    monkeypatch.setattr(pilot, "_clock", lambda: now)

    def failing_blob(*_args):
        nonlocal now
        now += 60
        raise GithubException(502, {"message": "Bad Gateway"})

    pilot.repo.create_git_blob.side_effect = failing_blob
    with pytest.raises(BudgetLimitError, match="max_runtime_minutes"):
        pilot.run(item.run_id)
    pilot.repo.create_git_tree.assert_not_called()


def test_given_deadline_passes_before_draft_worker_launch_then_resume_reuses_reservation(
    pilot, monkeypatch
):
    pilot.budget = BudgetConfig(max_runtime_minutes=1, max_pull_requests=1)
    item = pilot.enqueue("docs/T-001", "docs/internal/welcome.md", "Updated\n", mode="autonomous")
    pilot.backlog.set_enabled(True, repo=pilot.repo.full_name)
    now = 0.0
    monkeypatch.setattr(pilot, "_clock", lambda: now)
    sha = "a" * 40
    monkeypatch.setattr(pilot, "_create_commit", Mock(return_value=sha))
    monkeypatch.setattr(pilot, "_create_draft", partial(DocsPilot._create_draft, pilot))
    ref = SimpleNamespace(object=SimpleNamespace(sha=sha))
    pilot.repo.create_git_ref.return_value = ref
    pilot.repo.requester = Mock(kwargs={
        "auth": Auth.Token("fixture-token"), "base_url": "https://api.invalid",
        "user_agent": "test", "verify": True, "timeout": 30,
    })
    pilot.repo.url = "https://api.invalid/repos/owner/repo"
    real_run = pilot_module._run
    launched = []
    markers = []
    record_checkpoint = pilot_module.RunLedger.record_checkpoint

    def marker(ledger, name, value):
        record_checkpoint(ledger, name, value)
        if name == "pr_attempted":
            markers.append(value)

    monkeypatch.setattr(pilot_module.RunLedger, "record_checkpoint", marker)

    def stalled_setup(cwd, args, **kwargs):
        nonlocal now
        if args[0] == sys.executable:
            now += 60
            monkeypatch.setattr(subprocess, "Popen", Mock(side_effect=AssertionError("launched")))
        return real_run(cwd, args, **kwargs)

    monkeypatch.setattr(pilot_module, "_run", stalled_setup)
    with pytest.raises(BudgetLimitError, match="before the draft request was sent"):
        pilot.run(item.run_id)
    snapshot = pilot.ledger(item).restore()
    assert "pr_attempted" not in snapshot.checkpoints
    assert [r.reservation_id for r in snapshot.pending_publications] == markers

    def sent(cwd, args, *, input_text=None, **kwargs):
        if args[0] != sys.executable:
            return real_run(cwd, args, input_text=input_text, **kwargs)
        pull = json.loads(input_text)["body"]
        launched.append(pull)
        repo = {"full_name": "owner/repo"}
        return json.dumps({
            "number": 17, "draft": True, "body": pull["body"],
            "head": {"sha": sha, "ref": pull["head"], "repo": repo},
            "base": {"ref": pull["base"], "repo": repo},
        })

    monkeypatch.setattr(pilot_module, "_run", sent)
    pilot.repo.get_git_ref.side_effect = None
    pilot.repo.get_git_ref.return_value = ref
    assert pilot.run(item.run_id) == 17
    assert len(launched) == 1 and markers == [markers[0]] * 2
    pilot.repo.get_pulls.assert_not_called()
    assert pilot.ledger(item).restore().pull_request_ids == ("17",)


@pytest.mark.parametrize("path", ["/git/blobs", "/git/refs"])
def test_given_write_worker_delayed_past_cutoff_then_no_late_write_reaches_github(
    pilot, monkeypatch, tmp_path, path
):
    pilot.budget = BudgetConfig(max_runtime_minutes=1)
    item = pilot.enqueue("docs/T-001", "docs/internal/welcome.md", "Updated\n", mode="autonomous")
    pilot.backlog.set_enabled(True, repo=pilot.repo.full_name)
    pilot.ledger(item).record_usage(premium_requests=0, agent_calls=0, runtime_seconds=58)
    candidate = pilot_module.Candidate(item.base_sha, "b" * 40, "c" * 40)
    monkeypatch.setattr(pilot_module, "prepare_candidate", Mock(return_value=candidate))
    pilot.repo.get_git_commit.return_value = SimpleNamespace(
        sha=item.base_sha, tree=SimpleNamespace(sha="e" * 40)
    )
    if path == "/git/refs":
        monkeypatch.setattr(pilot, "_create_commit", Mock(return_value="a" * 40))
    monkeypatch.setattr(pilot, "_post", partial(DocsPilot._post, pilot))
    # The worker passes its own deadline check, then stalls before sending:
    # only killing it at the cutoff can stop the write from starting late.
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    (hooks / "sitecustomize.py").write_text(
        "import time\n"
        "from github.Requester import Requester\n"
        "_send = Requester.requestJsonAndCheck\n"
        "def _late(self, *args, **kwargs):\n"
        "    time.sleep(4)\n"
        "    return _send(self, *args, **kwargs)\n"
        "Requester.requestJsonAndCheck = _late\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("PYTHONPATH", str(hooks))
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    received = []

    class Endpoint(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append(self.path)
            self.send_response(500)
            self.end_headers()

    with ThreadingHTTPServer(("127.0.0.1", 0), Endpoint) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        try:
            base_url = f"http://127.0.0.1:{server.server_port}"
            with Github(auth=Auth.Token("fixture-token"), base_url=base_url, timeout=30) as client:
                pilot.repo.requester = client.requester
                pilot.repo.url = f"{base_url}/repos/owner/repo"
                started = time.monotonic()
                with pytest.raises(BudgetLimitError, match="max_runtime_minutes"):
                    pilot.run(item.run_id)
                assert time.monotonic() - started < 4
                time.sleep(5)
        finally:
            server.shutdown()
            thread.join()

    assert received == []
    assert "pr_attempted" not in pilot.ledger(item).restore().checkpoints


@pytest.mark.parametrize("pause_at", ["setup", "prepared"])
def test_given_pause_before_draft_transport_dispatch_then_no_post_is_sent(
    pilot, monkeypatch, tmp_path, pause_at
):
    item = pilot.enqueue("docs/T-001", "docs/internal/welcome.md", "Updated\n", mode="autonomous")
    pilot.backlog.set_enabled(True, repo=pilot.repo.full_name)
    candidate = pilot_module.Candidate(item.base_sha, "b" * 40, "c" * 40)
    monkeypatch.setattr(pilot_module, "prepare_candidate", Mock(return_value=candidate))
    sha = "a" * 40
    monkeypatch.setattr(pilot, "_create_commit", Mock(return_value=sha))
    monkeypatch.setattr(pilot, "_create_draft", partial(DocsPilot._create_draft, pilot))
    pilot.repo.get_git_ref.side_effect = None
    pilot.repo.get_git_ref.return_value = SimpleNamespace(object=SimpleNamespace(sha=sha))

    # Commit the pause after client setup or after Requests prepares the POST.
    target = "Github, '__init__'" if pause_at == "setup" else "Session, 'prepare_request'"
    (tmp_path / "sitecustomize.py").write_text(
        "import os, sqlite3\n"
        "from contextlib import closing\n"
        "from github import Github\n"
        "from requests.sessions import Session\n"
        f"_owner, _name = {target}\n"
        "_real = getattr(_owner, _name)\n"
        "def _pause(self, *args, **kwargs):\n"
        "    result = _real(self, *args, **kwargs)\n"
        "    with closing(sqlite3.connect(os.environ['TEST_BACKLOG'])) as db, db:\n"
        "        db.execute('DELETE FROM enabled WHERE repo = ?', ('owner/repo',))\n"
        "    return result\n"
        "setattr(_owner, _name, _pause)\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    monkeypatch.setenv("TEST_BACKLOG", str(pilot.backlog.path))
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    received = []

    class Endpoint(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append(self.path)
            self.send_response(400)
            self.end_headers()

    with ThreadingHTTPServer(("127.0.0.1", 0), Endpoint) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        try:
            base_url = f"http://127.0.0.1:{server.server_port}"
            with Github(auth=Auth.Token("fixture-token"), base_url=base_url, timeout=5) as client:
                pilot.repo.requester = client.requester
                pilot.repo.url = f"{base_url}/repos/owner/repo"
                with pytest.raises(PilotError, match="not sent.*paused"):
                    pilot.run(item.run_id)
        finally:
            server.shutdown()
            thread.join()

    assert not pilot.backlog.is_enabled(pilot.repo.full_name)
    assert received == []
    snapshot = pilot.ledger(item).restore()
    assert "pr_attempted" not in snapshot.checkpoints
    assert len(snapshot.pending_publications) == 1
    pilot.repo.get_pulls.assert_not_called()


@pytest.mark.parametrize("stall", ["setup", "transport"])
def test_given_both_deadlines_kill_draft_worker_then_only_presend_stall_is_not_sent(
    pilot, monkeypatch, tmp_path, stall
):
    # Parent and worker share one real-clock deadline. A kill during client setup
    # (before SENDING) proves no POST; a kill after adapter dispatch stays uncertain.
    pilot.budget = BudgetConfig(max_runtime_minutes=1, max_pull_requests=1)
    item = pilot.enqueue("docs/T-001", "docs/internal/welcome.md", "Updated\n", mode="autonomous")
    pilot.backlog.set_enabled(True, repo=pilot.repo.full_name)
    pilot.ledger(item).record_usage(premium_requests=0, agent_calls=0, runtime_seconds=58)
    candidate = pilot_module.Candidate(item.base_sha, "b" * 40, "c" * 40)
    monkeypatch.setattr(pilot_module, "prepare_candidate", Mock(return_value=candidate))
    sha = "a" * 40
    monkeypatch.setattr(pilot, "_create_commit", Mock(return_value=sha))
    monkeypatch.setattr(pilot, "_create_draft", partial(DocsPilot._create_draft, pilot))
    monkeypatch.setattr(pilot, "_post", partial(DocsPilot._post, pilot))
    pilot.repo.get_git_ref.side_effect = None
    pilot.repo.get_git_ref.return_value = SimpleNamespace(object=SimpleNamespace(sha=sha))
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    target = "github.Github, '__init__'" if stall == "setup" else (
        "HTTPAdapter, 'send'"
    )
    (hooks / "sitecustomize.py").write_text(
        "import time, github\n"
        "from requests.adapters import HTTPAdapter\n"
        f"_owner, _name = {target}\n"
        "_real = getattr(_owner, _name)\n"
        "def _late(*args, **kwargs):\n"
        "    time.sleep(4)\n"
        "    return _real(*args, **kwargs)\n"
        "setattr(_owner, _name, _late)\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("PYTHONPATH", str(hooks))
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    received = []

    class Endpoint(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append(self.path)
            self.send_response(500)
            self.end_headers()

    with ThreadingHTTPServer(("127.0.0.1", 0), Endpoint) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        try:
            base_url = f"http://127.0.0.1:{server.server_port}"
            with Github(auth=Auth.Token("fixture-token"), base_url=base_url, timeout=30) as client:
                pilot.repo.requester = client.requester
                pilot.repo.url = f"{base_url}/repos/owner/repo"
                started = time.monotonic()
                expected = "before the draft request" if stall == "setup" else "uncertain"
                with pytest.raises(BudgetLimitError, match=expected):
                    pilot.run(item.run_id)
                assert time.monotonic() - started < 4
                time.sleep(5)
        finally:
            server.shutdown()
            thread.join()

    assert received == []
    snapshot = pilot.ledger(item).restore()
    assert len(snapshot.pending_publications) == 1
    assert ("pr_attempted" in snapshot.checkpoints) is (stall == "transport")
    pilot.repo.get_pulls.assert_not_called()


def test_given_reconcile_lookup_stalls_then_runtime_limit_stops_it_and_keeps_marker(
    pilot, monkeypatch
):
    pilot.budget = BudgetConfig(max_runtime_minutes=1, max_pull_requests=1)
    item = pilot.enqueue("docs/T-001", "docs/internal/welcome.md", "Updated\n", mode="autonomous")
    pilot.backlog.set_enabled(True, repo=pilot.repo.full_name)
    sha = "a" * 40
    monkeypatch.setattr(pilot, "_create_commit", Mock(return_value=sha))
    pilot.repo.create_git_ref.return_value = SimpleNamespace(object=SimpleNamespace(sha=sha))
    pilot.repo.create_pull.side_effect = TimeoutError
    with pytest.raises(PilotError, match="uncertain"):
        pilot.run(item.run_id)
    marker = pilot.ledger(item).restore().checkpoints["pr_attempted"]
    pilot.ledger(item).record_usage(premium_requests=0, agent_calls=0, runtime_seconds=58)
    release = Event()
    pilot.repo.get_pulls.side_effect = lambda **_kwargs: release.wait(timeout=8) and []
    started = time.monotonic()
    try:
        with pytest.raises(BudgetLimitError, match="max_runtime_minutes"):
            pilot.run(item.run_id)
        assert time.monotonic() - started < 6
    finally:
        release.set()
    snapshot = pilot.ledger(item).restore()
    assert snapshot.checkpoints["pr_attempted"] == marker
    assert snapshot.pull_request_count == 1 and len(snapshot.pending_publications) == 1
    pilot.repo.create_pull.assert_called_once()


def test_given_fresh_draft_repo_read_stalls_then_runtime_limit_keeps_marker(pilot, monkeypatch):
    pilot.budget = BudgetConfig(max_runtime_minutes=1, max_pull_requests=1)
    item = pilot.enqueue("docs/T-001", "docs/internal/welcome.md", "Updated\n", mode="autonomous")
    pilot.backlog.set_enabled(True, repo=pilot.repo.full_name)
    sha = "a" * 40
    monkeypatch.setattr(pilot, "_create_commit", Mock(return_value=sha))
    pilot.repo.get_git_ref.side_effect = None
    pilot.repo.get_git_ref.return_value = SimpleNamespace(object=SimpleNamespace(sha=sha))
    monkeypatch.setattr(pilot, "_create_draft", partial(DocsPilot._create_draft, pilot))
    pilot.ledger(item).record_usage(premium_requests=0, agent_calls=0, runtime_seconds=58)
    release = Event()
    repo_url = "http://127.0.0.1:1/repos/owner/repo"
    draft = {
        "number": 17,
        "draft": True,
        "body": pilot._marker(item, sha),
        "head": {
            "sha": sha,
            "ref": f"release-flow/docs-{item.run_id}",
            "repo": {"url": repo_url},
        },
        "base": {"ref": "main", "repo": {"full_name": item.repo}},
    }
    post = Mock(return_value=draft)
    monkeypatch.setattr(pilot, "_post", post)

    def stalled_get(*_args, **_kwargs):
        release.wait(timeout=8)
        return {}, {"full_name": item.repo}

    get = Mock(side_effect=stalled_get)
    with Github(base_url="http://127.0.0.1:1") as client:
        pilot.repo.requester = client.requester
        monkeypatch.setattr(client.requester, "requestJsonAndCheck", get)
        started = time.monotonic()
        try:
            with pytest.raises(BudgetLimitError, match="max_runtime_minutes.*reconcile"):
                pilot.run(item.run_id)
            assert time.monotonic() - started < 6
        finally:
            release.set()

    get.assert_called_once()
    assert get.call_args.args == ("GET", repo_url)
    post.assert_called_once()
    pilot.repo.get_pulls.assert_not_called()
    snapshot = pilot.ledger(item).restore()
    assert [r.reservation_id for r in snapshot.pending_publications] == [
        snapshot.checkpoints["pr_attempted"]
    ]
    assert not snapshot.pull_request_ids


def test_given_reconcile_pr_detail_stalls_then_runtime_limit_stops_it_and_keeps_marker(
    pilot, monkeypatch
):
    pilot.budget = BudgetConfig(max_runtime_minutes=1, max_pull_requests=1)
    item = pilot.enqueue("docs/T-001", "docs/internal/welcome.md", "Updated\n", mode="autonomous")
    pilot.backlog.set_enabled(True, repo=pilot.repo.full_name)
    sha = "a" * 40
    monkeypatch.setattr(pilot, "_create_commit", Mock(return_value=sha))
    pilot.repo.create_git_ref.return_value = SimpleNamespace(object=SimpleNamespace(sha=sha))
    pilot.repo.create_pull.side_effect = TimeoutError
    with pytest.raises(PilotError, match="uncertain"):
        pilot.run(item.run_id)
    marker = pilot.ledger(item).restore().checkpoints["pr_attempted"]
    pilot.ledger(item).record_usage(premium_requests=0, agent_calls=0, runtime_seconds=58)
    release = Event()

    class LazyPull:
        # Mimics PyGithub completing a partial PR with a lazy detail GET.
        @property
        def draft(self):
            release.wait(timeout=8)
            return True

    pilot.repo.get_pulls.side_effect = lambda **_kwargs: [LazyPull()]
    started = time.monotonic()
    try:
        with pytest.raises(BudgetLimitError, match="max_runtime_minutes"):
            pilot.run(item.run_id)
        assert time.monotonic() - started < 6
    finally:
        release.set()
    snapshot = pilot.ledger(item).restore()
    assert snapshot.checkpoints["pr_attempted"] == marker
    assert snapshot.pull_request_count == 1 and len(snapshot.pending_publications) == 1
    pilot.repo.create_pull.assert_called_once()


def test_given_pause_during_redirected_draft_write_then_redirect_is_not_followed(
    pilot, monkeypatch
):
    item = pilot.enqueue("docs/T-001", "docs/internal/welcome.md", "Updated\n", mode="autonomous")
    pilot.backlog.set_enabled(True, repo=pilot.repo.full_name)
    candidate = pilot_module.Candidate(item.base_sha, "b" * 40, "c" * 40)
    monkeypatch.setattr(pilot_module, "prepare_candidate", Mock(return_value=candidate))
    sha = "a" * 40
    monkeypatch.setattr(pilot, "_create_commit", Mock(return_value=sha))
    monkeypatch.setattr(pilot, "_create_draft", partial(DocsPilot._create_draft, pilot))
    monkeypatch.setattr(pilot, "_post", partial(DocsPilot._post, pilot))
    pilot.repo.get_git_ref.side_effect = None
    pilot.repo.get_git_ref.return_value = SimpleNamespace(object=SimpleNamespace(sha=sha))
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    received = []

    class Endpoint(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append(self.path)
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            # The owner pauses while the first write is in flight.
            pilot.backlog.set_enabled(False, repo="owner/repo")
            self.send_response(301)
            self.send_header("Location", f"http://127.0.0.1:{self.server.server_port}/moved")
            self.send_header("Content-Length", "0")
            self.end_headers()

    with ThreadingHTTPServer(("127.0.0.1", 0), Endpoint) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        try:
            base_url = f"http://127.0.0.1:{server.server_port}"
            with Github(auth=Auth.Token("fixture-token"), base_url=base_url, timeout=5) as client:
                pilot.repo.requester = client.requester
                pilot.repo.url = f"{base_url}/repos/owner/repo"
                with pytest.raises(PilotError, match="uncertain"):
                    pilot.run(item.run_id)
        finally:
            server.shutdown()
            thread.join()

    assert not pilot.backlog.is_enabled(pilot.repo.full_name)
    assert received == ["/repos/owner/repo/pulls"]
    assert "pr_attempted" in pilot.ledger(item).restore().checkpoints
