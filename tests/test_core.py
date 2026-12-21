"""
Comprehensive unit tests for core.py module.
"""

import json
import pytest
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch, MagicMock, AsyncMock
import asyncio

from release_flow.approval import ApprovalPolicy
from release_flow.core import (
    _sanitize_branch_name,
    _sanitize_input,
    _validate_repo_name,
    _validate_path,
    ReleaseFlow,
    ReleaseFlowError,
    ConfigurationError,
    GitOperationError,
    CopilotError,
    PROperationError,
    copilot_session,
)
from release_flow.budget import BudgetLimitError, BudgetManager
from release_flow.config import BudgetConfig, ReleaseFlowConfig
from release_flow.ledger import RunLedger


class TestSanitization:
    """Tests for sanitization functions."""
    
    def test_sanitize_branch_name_normal(self):
        """Test normal branch name sanitization."""
        assert _sanitize_branch_name("feature/test") == "feature/test"
        assert _sanitize_branch_name("bugfix-123") == "bugfix-123"
    
    def test_sanitize_branch_name_injection_prevention(self):
        """Test branch name injection prevention."""
        result = _sanitize_branch_name("test; rm -rf /")
        assert ";" not in result
        assert "rm" in result  # The words remain, but not as a command
        
        result = _sanitize_branch_name("test`whoami`")
        assert "`" not in result
        
        result = _sanitize_branch_name("test$(whoami)")
        assert "$" not in result
        assert "(" not in result
    
    def test_sanitize_branch_name_path_traversal(self):
        """Test branch name path traversal prevention."""
        result = _sanitize_branch_name("test/../../../etc/passwd")
        assert ".." not in result
    
    def test_sanitize_branch_name_length_limit(self):
        """Test branch name length limiting."""
        long_name = "a" * 200
        result = _sanitize_branch_name(long_name)
        assert len(result) <= 100
    
    def test_sanitize_branch_name_edge_cases(self):
        """Test branch name edge cases."""
        assert _sanitize_branch_name("") == ""
        result = _sanitize_branch_name("///")
        # Multiple slashes should be preserved but reduced
        assert result in ["/", "//", "///"]
        assert _sanitize_branch_name("---") == ""  # Consecutive dashes removed
    
    def test_sanitize_input_normal(self):
        """Test normal input sanitization."""
        assert _sanitize_input("Hello World") == "Hello World"
        assert _sanitize_input("Test\nLine") == "Test\nLine"
        assert _sanitize_input("Tab\there") == "Tab\there"
    
    def test_sanitize_input_control_characters(self):
        """Test control character removal."""
        result = _sanitize_input("test\x00null\x01control")
        assert "\x00" not in result
        assert "\x01" not in result
        assert "testnullcontrol" == result
    
    def test_sanitize_input_length_limit(self):
        """Test input length limiting."""
        long_input = "a" * 2000
        result = _sanitize_input(long_input, max_length=100)
        assert len(result) == 100
    
    def test_sanitize_input_type_validation(self):
        """Test input type validation."""
        with pytest.raises(ValueError, match="Input must be a string"):
            _sanitize_input(123)
        
        with pytest.raises(ValueError, match="Input must be a string"):
            _sanitize_input(None)
        
        with pytest.raises(ValueError, match="Input must be a string"):
            _sanitize_input([])


class TestValidation:
    """Tests for validation functions."""
    
    def test_validate_repo_name_valid(self):
        """Test valid repository names."""
        assert _validate_repo_name("owner/repo")
        assert _validate_repo_name("microsoft/vscode")
        assert _validate_repo_name("user123/my-repo.test")
    
    def test_validate_repo_name_invalid_format(self):
        """Test invalid repository name formats."""
        with pytest.raises(ValueError, match="Invalid repository format"):
            _validate_repo_name("invalid")
        
        with pytest.raises(ValueError, match="Invalid repository format"):
            _validate_repo_name("no-slash")
        
        with pytest.raises(ValueError, match="Invalid repository format"):
            _validate_repo_name("owner/")
        
        with pytest.raises(ValueError, match="Invalid repository format"):
            _validate_repo_name("/repo")
    
    def test_validate_repo_name_injection(self):
        """Test repository name injection prevention."""
        with pytest.raises(ValueError, match="Invalid repository format"):
            _validate_repo_name("owner/repo; rm -rf /")
        
        with pytest.raises(ValueError, match="Invalid repository format"):
            _validate_repo_name("owner/repo`whoami`")
    
    def test_validate_repo_name_empty(self):
        """Test empty repository name validation."""
        with pytest.raises(ValueError, match="non-empty string"):
            _validate_repo_name("")
        
        with pytest.raises(ValueError, match="non-empty string"):
            _validate_repo_name(None)
    
    def test_validate_path_valid(self):
        """Test valid path validation."""
        current = Path.cwd()
        result = _validate_path(current)
        assert result.is_absolute()
        assert result == current.resolve()
    
    def test_validate_path_traversal_prevention(self):
        """Test path traversal prevention."""
        base = Path("/tmp/test")
        malicious = Path("/etc/passwd")
        
        with pytest.raises(ValueError, match="outside"):
            _validate_path(malicious, base_path=base)


class TestReleaseFlowInit:
    """Tests for ReleaseFlow initialization."""
    
    @patch('release_flow.core.Github')
    @patch('release_flow.core._ensure_github')
    @patch.dict('os.environ', {'GITHUB_TOKEN': 'test_token'}, clear=True)
    def test_init_with_valid_config(self, mock_ensure, mock_github_class, tmp_path):
        """Test initialization with valid configuration."""
        mock_github = Mock()
        mock_repo = Mock()
        mock_github.get_repo.return_value = mock_repo
        mock_github_class.return_value = mock_github
        
        config = ReleaseFlowConfig(
            repo="owner/repo",
            local_path=tmp_path,
            github_token="test_token"
        )
        
        flow = ReleaseFlow(config)
        
        assert flow.repo == "owner/repo"
        assert flow.github_token == "test_token"
        assert flow.local_path.is_absolute()
        gitignore = (tmp_path / ".gitignore").read_text(encoding="utf-8")
        assert ".release-flow/" in gitignore
        assert "prompts.txt" not in gitignore
    
    @patch.dict('os.environ', {'GITHUB_TOKEN': 'test_token'}, clear=True)
    def test_init_with_invalid_repo(self):
        """Test initialization with invalid repository raises error during config creation."""
        # The error should be raised by ReleaseFlowConfig, not ReleaseFlow
        with pytest.raises(ValueError, match="Invalid repository format"):
            config = ReleaseFlowConfig(
                repo="invalid-repo",
                local_path=Path.cwd(),
                github_token="test_token"
            )
    
    @patch.dict('os.environ', {}, clear=True)
    def test_init_without_token(self):
        """Test initialization without GitHub token."""
        config = ReleaseFlowConfig(
            repo="owner/repo",
            local_path=Path.cwd(),
            github_token=None
        )
        
        with pytest.raises(ConfigurationError, match="GITHUB_TOKEN not set"):
            ReleaseFlow(config)
    
    @patch('release_flow.core.Github')
    @patch('release_flow.core._ensure_github')
    @patch.dict('os.environ', {'GITHUB_TOKEN': 'test_token'}, clear=True)
    def test_init_with_dict_config(self, mock_ensure, mock_github_class, tmp_path):
        """Test initialization with dictionary configuration."""
        mock_github = Mock()
        mock_repo = Mock()
        mock_github.get_repo.return_value = mock_repo
        mock_github_class.return_value = mock_github
        
        config_dict = {
            "repo": "owner/repo",
            "local_path": tmp_path,
            "github_token": "test_token"
        }
        
        flow = ReleaseFlow(config_dict)
        assert flow.repo == "owner/repo"


def create_publication_flow(
    tmp_path,
    *,
    max_issues=5,
    max_pull_requests=3,
):
    config = ReleaseFlowConfig(
        repo="owner/repo",
        local_path=tmp_path,
        approval_mode="human",
        budget=BudgetConfig(
            max_issues=max_issues,
            max_pull_requests=max_pull_requests,
        ),
    )
    flow = object.__new__(ReleaseFlow)
    flow.config = config
    flow.run_id = "quota-test"
    flow.ledger = RunLedger("quota-test", directory=tmp_path)
    flow.budget_manager = BudgetManager(config.budget, flow.ledger)
    flow.approval_policy = Mock(mode="human")
    flow.approval_policy.authorize.return_value = True
    flow.approval_policy.authorize_protected_changes.return_value = True
    flow.gh_repo = Mock()
    flow.operator = SimpleNamespace()
    flow.capture_candidate_diff = Mock(return_value="")
    flow.get_candidate_changed_files = Mock(return_value=[])
    return flow


def test_capture_candidate_diff_includes_untracked_files(tmp_path):
    flow = object.__new__(ReleaseFlow)
    flow.local_path = tmp_path
    flow.run_git("init")
    flow.run_git("config", "user.email", "test@example.com")
    flow.run_git("config", "user.name", "Test")
    (tmp_path / "tracked.py").write_text("value = 1\n", encoding="utf-8")
    flow.run_git("add", "tracked.py")
    flow.run_git("commit", "-m", "initial")
    (tmp_path / "new.py").write_text("value = 2\n", encoding="utf-8")

    candidate_diff = flow.capture_candidate_diff()

    assert "new.py" in candidate_diff
    assert "+value = 2" in candidate_diff


def test_get_candidate_changed_files_includes_renames_and_paths_with_spaces(tmp_path):
    flow = object.__new__(ReleaseFlow)
    flow.local_path = tmp_path
    flow.run_git("init")
    flow.run_git("config", "user.email", "test@example.com")
    flow.run_git("config", "user.name", "Test")
    (tmp_path / "tracked.py").write_text("value = 1\n", encoding="utf-8")
    flow.run_git("add", "tracked.py")
    flow.run_git("commit", "-m", "initial")
    flow.run_git("mv", "tracked.py", "pyproject.toml")
    spaced_path = tmp_path / "new dir" / "new file.py"
    spaced_path.parent.mkdir()
    spaced_path.write_text("value = 2\n", encoding="utf-8")

    flow.capture_candidate_diff()

    assert set(flow.get_candidate_changed_files()) == {
        "tracked.py",
        "pyproject.toml",
        "new dir/new file.py",
    }


def test_run_prepublication_tests_returns_command_and_result(tmp_path):
    flow = object.__new__(ReleaseFlow)
    flow.local_path = tmp_path
    completed = SimpleNamespace(
        returncode=1,
        stdout="1 failed",
        stderr="failure details",
    )
    with patch("release_flow.core.subprocess.run", return_value=completed) as run:
        evidence = flow.run_prepublication_tests()

    assert run.call_args.args[0][-2:] == ["-v", "--tb=short"]
    assert run.call_args.kwargs["cwd"] == tmp_path
    assert "Exit code: 1" in evidence
    assert "1 failed" in evidence
    assert "failure details" in evidence


def configure_ci_results(
    flow,
    *,
    head_sha,
    check_runs=(),
    total_statuses=0,
    status_state=None,
):
    pull_request = SimpleNamespace(
        head=SimpleNamespace(sha=head_sha, ref="feature/test"),
        merge=Mock(),
    )
    commit = Mock()
    commit.get_check_runs.return_value = list(check_runs)
    commit.get_combined_status.return_value = SimpleNamespace(
        total_count=total_statuses,
        state=status_state,
    )
    flow.gh_repo.get_pull.return_value = pull_request
    flow.gh_repo.get_commit.return_value = commit
    return pull_request, commit


class TestPublicationQuotas:
    def test_given_issue_quota_is_zero_when_creation_requested_then_refuses_and_records(
        self, tmp_path
    ):
        flow = create_publication_flow(tmp_path, max_issues=0)

        with pytest.raises(BudgetLimitError, match="max_issues"):
            flow.create_issue("title", "body")

        flow.gh_repo.create_issue.assert_not_called()
        refusal = json.loads(flow.ledger.path.read_text(encoding="utf-8").splitlines()[0])
        assert refusal["event_type"] == "publication_refused"
        assert refusal["payload"]["action"] == "issue"

    def test_given_issue_quota_available_when_issue_created_then_refuses_the_next_issue(
        self, tmp_path
    ):
        flow = create_publication_flow(tmp_path, max_issues=1)
        flow.gh_repo.create_issue.return_value = SimpleNamespace(number=23)

        assert flow.create_issue("title", "body") == 23
        with pytest.raises(BudgetLimitError, match="max_issues"):
            flow.create_issue("another title", "another body")

        flow.gh_repo.create_issue.assert_called_once_with(title="title", body="body")
        snapshot = RunLedger("quota-test", directory=tmp_path).restore()
        assert snapshot.issue_count == 1
        assert snapshot.issue_ids == ("23",)

    def test_given_github_rejects_issue_when_creation_fails_then_releases_quota(
        self, tmp_path, monkeypatch
    ):
        class GithubRejected(Exception):
            status = 422

        monkeypatch.setattr("release_flow.core.GithubException", GithubRejected)
        flow = create_publication_flow(tmp_path, max_issues=1)
        flow.gh_repo.create_issue.side_effect = GithubRejected("invalid issue")

        with pytest.raises(ReleaseFlowError, match="Failed to create issue"):
            flow.create_issue("title", "body")

        assert flow.ledger.restore().issue_count == 0

    def test_given_issue_creation_outcome_is_unknown_when_retried_then_reservation_blocks(
        self, tmp_path, monkeypatch
    ):
        class GithubRejected(Exception):
            status = 422

        monkeypatch.setattr("release_flow.core.GithubException", GithubRejected)
        flow = create_publication_flow(tmp_path, max_issues=1)
        flow.gh_repo.create_issue.side_effect = TimeoutError("request timed out")

        with pytest.raises(TimeoutError, match="request timed out"):
            flow.create_issue("title", "body")
        with pytest.raises(BudgetLimitError, match="max_issues"):
            flow.create_issue("title", "body")

        assert flow.gh_repo.create_issue.call_count == 1
        assert flow.ledger.restore().issue_count == 1

    def test_given_pull_request_quota_is_reached_when_creation_requested_then_refuses(
        self, tmp_path
    ):
        flow = create_publication_flow(tmp_path, max_pull_requests=1)
        flow.gh_repo.create_pull.return_value = SimpleNamespace(
            number=17,
            html_url="https://example.test/pull/17",
        )

        assert flow.create_pull_request("branch", "prompt", "summary") == 17
        with pytest.raises(BudgetLimitError, match="max_pull_requests"):
            flow.create_pull_request("branch-2", "prompt", "summary")

        flow.gh_repo.create_pull.assert_called_once()
        snapshot = RunLedger("quota-test", directory=tmp_path).restore()
        assert snapshot.pull_request_count == 1
        assert snapshot.pull_request_ids == ("17",)


class TestCIGates:
    def test_given_successful_check_runs_when_waiting_then_passes_current_head(
        self, tmp_path
    ):
        flow = create_publication_flow(tmp_path)
        configure_ci_results(
            flow,
            head_sha="head-1",
            check_runs=[SimpleNamespace(status="completed", conclusion="success")],
        )

        assert flow.wait_for_checks(17) is True
        flow.gh_repo.get_commit.assert_called_once_with("head-1")

    def test_given_no_ci_when_waiting_then_fails_closed(self, tmp_path):
        flow = create_publication_flow(tmp_path)
        configure_ci_results(flow, head_sha="head-1")

        assert flow.wait_for_checks(17) is False

    def test_given_unknown_check_conclusion_when_waiting_then_fails_closed(self, tmp_path):
        flow = create_publication_flow(tmp_path)
        configure_ci_results(
            flow,
            head_sha="head-1",
            check_runs=[SimpleNamespace(status="completed", conclusion="skipped")],
        )

        assert flow.wait_for_checks(17) is False

    def test_given_failed_commit_status_when_waiting_then_fails_even_if_checks_pass(
        self, tmp_path
    ):
        flow = create_publication_flow(tmp_path)
        configure_ci_results(
            flow,
            head_sha="head-1",
            check_runs=[SimpleNamespace(status="completed", conclusion="success")],
            total_statuses=1,
            status_state="failure",
        )

        assert flow.wait_for_checks(17) is False

    def test_given_successful_commit_status_without_check_runs_when_waiting_then_passes(
        self, tmp_path
    ):
        flow = create_publication_flow(tmp_path)
        configure_ci_results(
            flow,
            head_sha="head-1",
            total_statuses=1,
            status_state="success",
        )

        assert flow.wait_for_checks(17) is True

    def test_given_pending_checks_when_wait_disabled_then_fails_immediately(self, tmp_path):
        flow = create_publication_flow(tmp_path)
        flow.config.pr.wait_for_ci = False
        configure_ci_results(
            flow,
            head_sha="head-1",
            check_runs=[SimpleNamespace(status="in_progress", conclusion=None)],
        )

        assert flow.wait_for_checks(17) is False

    def test_given_pending_checks_when_timeout_expires_then_fails(self, tmp_path, monkeypatch):
        flow = create_publication_flow(tmp_path)
        flow.config.pr.ci_timeout = 1
        configure_ci_results(
            flow,
            head_sha="head-1",
            check_runs=[SimpleNamespace(status="in_progress", conclusion=None)],
        )
        elapsed = [0.0]
        monkeypatch.setattr("release_flow.core.time.monotonic", lambda: elapsed[0])
        monkeypatch.setattr(
            "release_flow.core.time.sleep",
            lambda seconds: elapsed.__setitem__(0, elapsed[0] + seconds),
        )

        assert flow.wait_for_checks(17) is False

    def test_given_head_changes_after_checks_when_waiting_then_checks_new_head(
        self, tmp_path
    ):
        flow = create_publication_flow(tmp_path)
        first_pr = SimpleNamespace(head=SimpleNamespace(sha="head-1"))
        second_pr = SimpleNamespace(head=SimpleNamespace(sha="head-2"))
        first_commit = Mock()
        first_commit.get_check_runs.return_value = [
            SimpleNamespace(status="completed", conclusion="success")
        ]
        first_commit.get_combined_status.return_value = SimpleNamespace(
            total_count=0,
            state=None,
        )
        second_commit = Mock()
        second_commit.get_check_runs.return_value = [
            SimpleNamespace(status="completed", conclusion="success")
        ]
        second_commit.get_combined_status.return_value = SimpleNamespace(
            total_count=0,
            state=None,
        )
        flow.gh_repo.get_pull.side_effect = [
            first_pr,
            second_pr,
            second_pr,
            second_pr,
        ]
        flow.gh_repo.get_commit.side_effect = [first_commit, second_commit]

        assert flow.wait_for_checks(17) is True
        assert [call.args[0] for call in flow.gh_repo.get_commit.call_args_list] == [
            "head-1",
            "head-2",
        ]

    def test_given_passing_ci_when_merge_response_confirms_merged_then_returns_true(
        self, tmp_path
    ):
        flow = create_publication_flow(tmp_path)
        flow.config.pr.delete_branch_after_merge = False
        pull_request, _ = configure_ci_results(
            flow,
            head_sha="head-1",
            check_runs=[SimpleNamespace(status="completed", conclusion="success")],
        )
        pull_request.merge.return_value = SimpleNamespace(merged=True)

        assert flow.merge_pull_request(17, auto_merge=True) is True

        pull_request.merge.assert_called_once()
        assert pull_request.merge.call_args.kwargs["sha"] == "head-1"

    def test_given_merge_response_does_not_confirm_merged_when_merge_requested_then_fails(
        self, tmp_path
    ):
        flow = create_publication_flow(tmp_path)
        pull_request, _ = configure_ci_results(
            flow,
            head_sha="head-1",
            check_runs=[SimpleNamespace(status="completed", conclusion="success")],
        )
        pull_request.merge.return_value = SimpleNamespace(merged=False)

        assert flow.merge_pull_request(17, auto_merge=True) is False
        flow.gh_repo.get_git_ref.assert_not_called()

    def test_given_ci_fails_when_merge_requested_then_does_not_call_github_merge(
        self, tmp_path
    ):
        flow = create_publication_flow(tmp_path)
        pull_request = SimpleNamespace(
            head=SimpleNamespace(sha="head-1"),
            merge=Mock(),
        )
        flow.gh_repo.get_pull.return_value = pull_request
        flow.wait_for_checks = Mock(return_value=False)

        assert flow.merge_pull_request(17, auto_merge=True) is False
        pull_request.merge.assert_not_called()

    def test_given_head_changes_after_ci_when_merge_requested_then_does_not_merge(
        self, tmp_path
    ):
        flow = create_publication_flow(tmp_path)
        original_pr = SimpleNamespace(
            head=SimpleNamespace(sha="head-1"),
            merge=Mock(),
        )
        updated_pr = SimpleNamespace(head=SimpleNamespace(sha="head-2"))
        flow.gh_repo.get_pull.side_effect = [original_pr, updated_pr]
        flow.wait_for_checks = Mock(return_value=True)

        assert flow.merge_pull_request(17, auto_merge=True) is False
        original_pr.merge.assert_not_called()


@pytest.mark.asyncio
async def test_given_invalid_harness_plugin_when_iteration_starts_then_fails_before_sdk(
    tmp_path,
):
    flow = create_publication_flow(tmp_path)
    flow.config.harness_plugin_path = tmp_path / "missing-plugin"
    flow.budget_manager.begin_iteration = Mock()
    flow.initialize_copilot = AsyncMock()
    flow.close_copilot = AsyncMock()

    result = await flow.run_single_iteration("prompt")

    assert result["success"] is False
    assert "cannot be resolved" in result["error"]
    assert result["fatal_stop_reason"] == "harness_plugin_load"
    flow.budget_manager.begin_iteration.assert_not_called()
    flow.initialize_copilot.assert_not_awaited()
    failure = flow.ledger.restore().harness_loads[0]
    assert failure.failure_reason == result["error"]


@pytest.mark.asyncio
async def test_given_invalid_harness_plugin_in_continuous_mode_then_run_stops_immediately(
    tmp_path,
):
    flow = create_publication_flow(tmp_path)
    flow.config.harness_plugin_path = tmp_path / "missing-plugin"
    flow.config.continuous.max_iterations = 2
    flow.config.continuous.delay_between_runs = 0
    flow.config.operator.generate_prompts_before_run = True
    flow.operator = SimpleNamespace(run_full_assessment=AsyncMock())
    flow.budget_manager.begin_iteration = Mock()

    results = await flow.run_continuous()

    assert len(results) == 1
    assert results[0]["fatal_stop_reason"] == "harness_plugin_load"
    flow.operator.run_full_assessment.assert_not_awaited()
    flow.budget_manager.begin_iteration.assert_not_called()


@pytest.mark.asyncio
async def test_given_ci_fails_when_iteration_finishes_then_iteration_is_unsuccessful(
    tmp_path,
):
    flow = create_publication_flow(tmp_path)
    flow.budget_manager.begin_iteration = Mock()
    flow.initialize_copilot = AsyncMock()
    flow.ensure_clean_state = Mock()
    flow.create_branch = Mock(return_value="feature/test")
    flow.evaluate_and_implement = AsyncMock(
        return_value={"files_changed": ["file.py"], "summary": "change"}
    )
    flow.get_candidate_changed_files.return_value = ["file.py"]
    flow.commit_changes = Mock(return_value=True)
    flow.push_branch = Mock()
    flow.create_pull_request = Mock(return_value=17)
    flow.request_review = Mock()
    flow.wait_for_checks = Mock(return_value=False)
    flow.close_copilot = AsyncMock()
    flow.operator = SimpleNamespace(
        post_iteration_review=AsyncMock(return_value={"verdict": "PASS"})
    )
    flow.run_prepublication_tests = Mock(return_value="pytest exit code: 0")

    result = await flow.run_single_iteration("prompt")

    assert result["success"] is False
    assert "CI checks failed" in result["error"]
    flow.close_copilot.assert_awaited_once()


@pytest.mark.asyncio
async def test_given_operator_rejects_candidate_when_iteration_runs_then_publication_is_blocked(
    tmp_path,
):
    flow = create_publication_flow(tmp_path)
    flow.budget_manager.begin_iteration = Mock()
    flow.initialize_copilot = AsyncMock()
    flow.ensure_clean_state = Mock()
    flow.create_branch = Mock(return_value="feature/test")
    flow.evaluate_and_implement = AsyncMock(
        return_value={"files_changed": ["file.py"], "summary": "change"}
    )
    flow.get_candidate_changed_files.return_value = ["file.py"]
    flow.capture_candidate_diff = Mock(return_value="candidate diff")
    flow.run_prepublication_tests = Mock(return_value="pytest exit code: 0")
    flow.commit_changes = Mock(return_value=True)
    flow.push_branch = Mock()
    flow.create_pull_request = Mock(return_value=17)
    flow.close_copilot = AsyncMock()
    flow.operator = Mock()
    flow.operator.post_iteration_review = AsyncMock(
        return_value={
            "verdict": "FAIL",
            "evaluation": "Candidate does not meet the requirements.",
            "follow_up": [],
        }
    )

    result = await flow.run_single_iteration("prompt")

    assert result["success"] is False
    assert result["operator_verdict"] == "FAIL"
    flow.operator.post_iteration_review.assert_awaited_once()
    review_input = flow.operator.post_iteration_review.await_args.args[0]
    assert review_input["candidate_diff"] == "candidate diff"
    assert review_input["test_evidence"] == "pytest exit code: 0"
    flow.commit_changes.assert_not_called()
    flow.push_branch.assert_not_called()
    flow.create_pull_request.assert_not_called()


@pytest.mark.asyncio
async def test_given_protected_path_rejected_when_iteration_runs_then_publication_is_blocked(
    tmp_path, monkeypatch
):
    flow = create_publication_flow(tmp_path)
    flow.approval_policy = ApprovalPolicy(
        "human", flow.ledger, flow.config.protected_paths
    )
    flow.budget_manager.begin_iteration = Mock()
    flow.initialize_copilot = AsyncMock()
    flow.ensure_clean_state = Mock()
    flow.create_branch = Mock(return_value="feature/test")
    flow.evaluate_and_implement = AsyncMock(
        return_value={"files_changed": ["pyproject.toml"], "summary": "change"}
    )
    flow.get_candidate_changed_files.return_value = ["pyproject.toml"]
    flow.commit_changes = Mock(return_value=True)
    flow.push_branch = Mock()
    flow.create_pull_request = Mock(return_value=17)
    flow.close_copilot = AsyncMock()
    monkeypatch.setattr("builtins.input", lambda prompt: "no")

    result = await flow.run_single_iteration("prompt")

    assert result["success"] is False
    assert "approval was rejected" in result["error"]
    flow.commit_changes.assert_not_called()
    flow.push_branch.assert_not_called()
    flow.create_pull_request.assert_not_called()
    approval = flow.ledger.restore().approvals[0]
    assert (approval.action, approval.approved, approval.actor) == (
        "protected_path_change",
        False,
        "human",
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("continuous", [False, True])
@pytest.mark.parametrize("missing_operator", [False, True])
async def test_missing_judge_stops_before_work(tmp_path, continuous, missing_operator):
    flow = create_publication_flow(tmp_path)
    if missing_operator:
        flow.operator = None
    else:
        flow.config.operator.judge_after_iteration = False
        flow.operator.run_full_assessment = AsyncMock()
    flow.config.prompts = []
    flow.budget_manager.begin_iteration = Mock()
    flow.initialize_copilot = AsyncMock()
    flow.ensure_clean_state = Mock()
    flow.evaluate_and_implement = AsyncMock()
    flow.close_copilot = AsyncMock()

    if continuous:
        results = await flow.run_continuous()
        assert len(results) == 1
        result = results[0]
    else:
        result = await flow.run_single_iteration("prompt")

    assert not result["success"]
    assert "Operator judgement is required" in result["error"]
    flow.budget_manager.begin_iteration.assert_not_called()
    flow.initialize_copilot.assert_not_awaited()
    flow.ensure_clean_state.assert_not_called()
    flow.evaluate_and_implement.assert_not_awaited()
    if not missing_operator:
        flow.operator.run_full_assessment.assert_not_awaited()


@pytest.mark.asyncio
async def test_unattended_general_iteration_never_starts_the_sdk(tmp_path):
    flow = create_publication_flow(tmp_path)
    flow.config.approval_mode = "autonomous"
    flow.initialize_copilot = AsyncMock()
    flow.close_copilot = AsyncMock()

    result = await flow.run_single_iteration("prompt")

    assert not result["success"]
    assert "internal docs pilot" in result["error"]
    flow.initialize_copilot.assert_not_awaited()


def test_supervised_commit_has_git_recognized_task_and_run_trailers(tmp_path):
    flow = create_publication_flow(tmp_path)
    flow.local_path = tmp_path
    flow.config.task_ref = "agentic-sdlc/T-011"
    flow.run_git("init")
    flow.run_git("config", "user.email", "test@example.com")
    flow.run_git("config", "user.name", "Test")
    (tmp_path / "guide.md").write_text("New guide\n", encoding="utf-8")

    assert flow.commit_changes("Add guide", ["guide.md"])

    trailers = flow.run_git("log", "-1", "--format=%(trailers:only)").stdout.splitlines()
    assert "Refs: agentic-sdlc/T-011" in trailers
    assert "Run-ID: quota-test" in trailers
    assert flow.ledger.restore().checkpoints["task_ref"] == "agentic-sdlc/T-011"


@pytest.mark.asyncio
class TestCopilotSession:
    """Tests for Copilot session management."""
    
    async def test_copilot_session_context_manager(self):
        """Test copilot session context manager."""
        mock_flow = Mock()
        mock_flow.initialize_copilot = AsyncMock()
        mock_flow.close_copilot = AsyncMock()
        
        async with copilot_session(mock_flow) as flow:
            assert flow == mock_flow
            mock_flow.initialize_copilot.assert_called_once()
        
        mock_flow.close_copilot.assert_called_once()
    
    async def test_copilot_session_cleanup_on_error(self):
        """Test copilot session cleanup on error."""
        mock_flow = Mock()
        mock_flow.initialize_copilot = AsyncMock()
        mock_flow.close_copilot = AsyncMock()
        
        with pytest.raises(ValueError):
            async with copilot_session(mock_flow):
                raise ValueError("Test error")
        
        mock_flow.close_copilot.assert_called_once()


class TestExceptionHierarchy:
    """Tests for exception hierarchy."""
    
    def test_exception_inheritance(self):
        """Test exception inheritance structure."""
        assert issubclass(ConfigurationError, ReleaseFlowError)
        assert issubclass(GitOperationError, ReleaseFlowError)
        assert issubclass(CopilotError, ReleaseFlowError)
        assert issubclass(PROperationError, ReleaseFlowError)
        assert issubclass(ReleaseFlowError, Exception)
    
    def test_exception_messages(self):
        """Test exception messages."""
        error = ConfigurationError("Test config error")
        assert str(error) == "Test config error"
        
        error = GitOperationError("Test git error")
        assert str(error) == "Test git error"


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])
