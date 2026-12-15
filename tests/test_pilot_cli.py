"""Verify selection of the repository operated on by the pilot."""

from unittest.mock import Mock

import pytest

from release_flow.pilot_cli import main


def test_given_explicit_repo_when_dashboard_starts_then_uses_target_checkout(tmp_path, monkeypatch):
    serve = Mock()
    monkeypatch.setattr("release_flow.dashboard.serve", serve)
    monkeypatch.setenv("GITHUB_REPO_OWNER", "old-owner")
    monkeypatch.setenv("GITHUB_REPO_NAME", "old-repo")

    main(["--repo", "new-owner/project", "--path", str(tmp_path), "dashboard", "--port", "9876"])

    source, backlog, repo, branch, port = serve.call_args.args
    assert source == tmp_path.resolve()
    assert backlog.directory == tmp_path.resolve() / ".release-flow"
    assert (repo, branch, port) == ("new-owner/project", "main", 9876)


def test_given_missing_repo_when_pilot_starts_then_reports_configuration_error(
    tmp_path, monkeypatch
):
    monkeypatch.delenv("GITHUB_REPO_OWNER", raising=False)
    monkeypatch.delenv("GITHUB_REPO_NAME", raising=False)

    with pytest.raises(SystemExit) as error:
        main(["--path", str(tmp_path), "status"])

    assert error.value.code == 2


def test_given_environment_repo_when_dashboard_starts_then_uses_it(tmp_path, monkeypatch):
    serve = Mock()
    monkeypatch.setattr("release_flow.dashboard.serve", serve)
    monkeypatch.setenv("GITHUB_REPO_OWNER", "owner")
    monkeypatch.setenv("GITHUB_REPO_NAME", "project")

    main(["--path", str(tmp_path), "--main-branch", "trunk", "dashboard"])

    assert serve.call_args.args[2:] == ("owner/project", "trunk", 8765)
