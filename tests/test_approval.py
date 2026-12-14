from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from release_flow.approval import ApprovalPolicy
from release_flow.budget import BudgetManager
from release_flow.cli import create_parser
from release_flow.config import DEFAULT_PROTECTED_PATHS, ReleaseFlowConfig
from release_flow.core import ReleaseFlow, ReleaseFlowError
from release_flow.ledger import RunLedger


def create_approval_flow(tmp_path: Path, mode: str) -> ReleaseFlow:
    config = ReleaseFlowConfig(
        repo="owner/repo",
        local_path=tmp_path,
        approval_mode=mode,
    )
    flow = object.__new__(ReleaseFlow)
    flow.config = config
    flow.run_id = "approval-test"
    flow.ledger = RunLedger("approval-test", directory=tmp_path)
    flow.budget_manager = BudgetManager(config.budget, flow.ledger)
    flow.approval_policy = ApprovalPolicy(mode, flow.ledger)
    flow.gh_repo = Mock()
    return flow


def test_autonomous_mode_approves_publication_without_prompt_and_records_decisions(
    tmp_path, monkeypatch
):
    flow = create_approval_flow(tmp_path, "autonomous")
    flow.gh_repo.create_issue.return_value = SimpleNamespace(number=12)
    flow.gh_repo.create_pull.return_value = SimpleNamespace(
        number=13,
        html_url="https://example.test/pull/13",
    )
    monkeypatch.setattr("builtins.input", Mock(side_effect=AssertionError("unexpected prompt")))

    assert flow.create_issue("Issue", "Details") == 12
    assert flow.create_pull_request("feature/test", "Prompt", "Summary") == 13

    approvals = flow.ledger.restore().approvals
    assert [(item.action, item.approved, item.actor) for item in approvals] == [
        ("create_issue", True, "autonomous-policy"),
        ("create_pull_request", True, "autonomous-policy"),
    ]


@pytest.mark.parametrize(
    ("action", "invoke", "github_method", "publication_kind"),
    [
        (
            "create_issue",
            lambda flow: flow.create_issue("Issue", "Details"),
            "create_issue",
            "issue",
        ),
        (
            "create_pull_request",
            lambda flow: flow.create_pull_request("feature/test", "Prompt", "Summary"),
            "create_pull",
            "pull_request",
        ),
    ],
)
def test_human_rejection_skips_publication_and_releases_quota(
    tmp_path, monkeypatch, action, invoke, github_method, publication_kind
):
    flow = create_approval_flow(tmp_path, "human")
    monkeypatch.setattr("builtins.input", lambda prompt: "no")

    with pytest.raises(ReleaseFlowError, match="approval was rejected"):
        invoke(flow)

    getattr(flow.gh_repo, github_method).assert_not_called()
    snapshot = flow.ledger.restore()
    assert snapshot.issue_count == 0
    assert snapshot.pull_request_count == 0
    assert [(item.action, item.approved, item.actor) for item in snapshot.approvals] == [
        (action, False, "human")
    ]
    assert not any(
        reservation.action == publication_kind for reservation in snapshot.pending_publications
    )


def test_human_approval_allows_pull_request_creation(tmp_path, monkeypatch):
    flow = create_approval_flow(tmp_path, "human")
    flow.gh_repo.create_pull.return_value = SimpleNamespace(
        number=13,
        html_url="https://example.test/pull/13",
    )
    monkeypatch.setattr("builtins.input", lambda prompt: "yes")

    assert flow.create_pull_request("feature/test", "Prompt", "Summary") == 13
    assert flow.gh_repo.create_pull.call_count == 1
    assert flow.ledger.restore().approvals[0].approved is True


def test_human_approval_allows_issue_creation(tmp_path, monkeypatch):
    flow = create_approval_flow(tmp_path, "human")
    flow.gh_repo.create_issue.return_value = SimpleNamespace(number=12)
    monkeypatch.setattr("builtins.input", lambda prompt: "y")

    assert flow.create_issue("Issue", "Details") == 12
    assert flow.gh_repo.create_issue.call_count == 1
    assert flow.ledger.restore().approvals[0].approved is True


def test_autonomous_mode_never_merges_and_records_denial(tmp_path):
    flow = create_approval_flow(tmp_path, "autonomous")

    assert flow.merge_pull_request(17, auto_merge=True) is False

    flow.gh_repo.get_pull.assert_not_called()
    approval = flow.ledger.restore().approvals[0]
    assert (approval.action, approval.approved, approval.actor) == (
        "merge_pull_request",
        False,
        "autonomous-policy",
    )


def test_human_mode_records_approval_before_merging(tmp_path, monkeypatch):
    flow = create_approval_flow(tmp_path, "human")
    pull_request = SimpleNamespace(
        head=SimpleNamespace(sha="head-1", ref="feature/test"),
        merge=Mock(return_value=SimpleNamespace(merged=True)),
    )
    flow.gh_repo.get_pull.return_value = pull_request
    flow.wait_for_checks = Mock(return_value=True)
    flow.gh_repo.get_git_ref.return_value = SimpleNamespace(delete=Mock())
    monkeypatch.setattr("builtins.input", lambda prompt: "yes")

    assert flow.merge_pull_request(17, auto_merge=True) is True

    pull_request.merge.assert_called_once()
    assert pull_request.merge.call_args.kwargs["sha"] == "head-1"
    approval = flow.ledger.restore().approvals[0]
    assert (approval.action, approval.approved, approval.actor) == (
        "merge_pull_request",
        True,
        "human",
    )


def test_human_rejection_prevents_merge_and_is_recorded(tmp_path, monkeypatch):
    flow = create_approval_flow(tmp_path, "human")
    pull_request = SimpleNamespace(
        head=SimpleNamespace(sha="head-1", ref="feature/test"),
        merge=Mock(return_value=SimpleNamespace(merged=True)),
    )
    flow.gh_repo.get_pull.return_value = pull_request
    flow.wait_for_checks = Mock(return_value=True)
    monkeypatch.setattr("builtins.input", lambda prompt: "no")

    assert flow.merge_pull_request(17, auto_merge=True) is False

    pull_request.merge.assert_not_called()
    approval = flow.ledger.restore().approvals[0]
    assert (approval.action, approval.approved, approval.actor) == (
        "merge_pull_request",
        False,
        "human",
    )


def test_merge_is_blocked_if_head_changes_during_approval(tmp_path, monkeypatch):
    flow = create_approval_flow(tmp_path, "human")
    pull_request = SimpleNamespace(
        head=SimpleNamespace(sha="head-1", ref="feature/test"),
        merge=Mock(return_value=SimpleNamespace(merged=True)),
    )
    changed_pull_request = SimpleNamespace(head=SimpleNamespace(sha="head-2"))
    flow.gh_repo.get_pull.side_effect = [pull_request, changed_pull_request]
    flow.wait_for_checks = Mock(return_value=True)
    monkeypatch.setattr("builtins.input", lambda prompt: "yes")

    assert flow.merge_pull_request(17, auto_merge=True) is False

    pull_request.merge.assert_not_called()
    assert flow.gh_repo.get_pull.call_count == 2


def test_cli_and_config_select_approval_mode():
    parser = create_parser()

    assert parser.parse_args(["--prompt", "test"]).approval_mode == "autonomous"
    assert (
        parser.parse_args(["--prompt", "test", "--approval-mode", "human"]).approval_mode == "human"
    )

    with pytest.raises(ValueError, match="approval_mode"):
        ReleaseFlowConfig(approval_mode="automatic")


@pytest.mark.parametrize("mode", ["autonomous", "human"])
def test_protected_paths_require_human_approval_in_every_mode(tmp_path, monkeypatch, mode):
    flow = create_approval_flow(tmp_path, mode)
    monkeypatch.setattr("builtins.input", lambda prompt: "yes")

    assert flow.approval_policy.authorize_protected_changes(["release_flow/core.py", "README.md"])

    approval = flow.ledger.restore().approvals[0]
    assert (approval.action, approval.approved, approval.actor) == (
        "protected_path_change",
        True,
        "human",
    )


def test_unprotected_paths_do_not_prompt_or_record_approval(tmp_path, monkeypatch):
    flow = create_approval_flow(tmp_path, "autonomous")
    monkeypatch.setattr("builtins.input", Mock(side_effect=AssertionError("unexpected prompt")))

    assert flow.approval_policy.authorize_protected_changes(["README.md"])
    assert flow.ledger.restore().approvals == ()


def test_protected_path_globs_match_recursive_directories(tmp_path, monkeypatch):
    flow = create_approval_flow(tmp_path, "autonomous")
    flow.config.protected_paths = ["specs/**/state.json"]
    flow.approval_policy = ApprovalPolicy("autonomous", flow.ledger, flow.config.protected_paths)
    monkeypatch.setattr("builtins.input", lambda prompt: "yes")

    assert flow.approval_policy.authorize_protected_changes(["specs/agentic-sdlc/state.json"])
    approval = flow.ledger.restore().approvals[0]
    assert approval.action == "protected_path_change"


def test_single_star_does_not_match_across_directory_segments(tmp_path, monkeypatch):
    flow = create_approval_flow(tmp_path, "autonomous")
    flow.approval_policy = ApprovalPolicy("autonomous", flow.ledger, ["infra/*.bicep"])
    monkeypatch.setattr("builtins.input", Mock(side_effect=AssertionError("unexpected prompt")))

    assert flow.approval_policy.authorize_protected_changes(["infra/modules/network.bicep"])
    assert flow.ledger.restore().approvals == ()


def test_config_accepts_custom_relative_protected_path_patterns():
    config = ReleaseFlowConfig(protected_paths=["infra/**/*.bicep"])

    assert config.protected_paths == [
        *DEFAULT_PROTECTED_PATHS,
        "infra/**/*.bicep",
    ]


def test_config_keeps_required_protected_paths_when_custom_paths_are_empty():
    config = ReleaseFlowConfig(protected_paths=[])

    assert config.protected_paths == list(DEFAULT_PROTECTED_PATHS)


@pytest.mark.parametrize("pattern", ["", "../secrets", "/absolute/path", "a\\b"])
def test_config_rejects_invalid_protected_path_patterns(pattern):
    with pytest.raises(ValueError, match="protected_paths"):
        ReleaseFlowConfig(protected_paths=[pattern])
