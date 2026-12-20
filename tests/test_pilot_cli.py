"""Verify selection of the repository operated on by the pilot."""

from unittest.mock import MagicMock, Mock

import pytest

from release_flow.backlog import Backlog
from release_flow.pilot_cli import main
from release_flow.spec_run import LANE, SpecRequest
from tests.test_harness import create_hve_extension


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


def test_given_plugin_path_when_dashboard_starts_then_spec_runs_use_it(tmp_path, monkeypatch):
    serve = Mock()
    monkeypatch.setattr("release_flow.dashboard.serve", serve)
    monkeypatch.setenv("DAH_PLUGIN_PATH", str(tmp_path / "plugin"))

    main(["--repo", "owner/project", "--path", str(tmp_path), "dashboard"])

    assert serve.call_args.kwargs == {"plugin_path": tmp_path / "plugin", "model": None}


def test_spec_enable_and_pause_use_a_switch_separate_from_docs_pilot(tmp_path):
    common = ["--repo", "owner/project", "--path", str(tmp_path)]
    backlog = Backlog(tmp_path / ".release-flow")

    main([*common, "spec-enable"])
    assert backlog.is_enabled("owner/project#spec-run")
    assert not backlog.is_enabled("owner/project")
    main([*common, "spec-pause"])
    assert not backlog.is_enabled("owner/project#spec-run")


def test_spec_cancel_is_local_and_scoped_to_the_selected_branch(tmp_path, monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    common = ["--repo", "owner/project", "--path", str(tmp_path)]
    backlog = Backlog(tmp_path / ".release-flow")
    item = backlog.enqueue("owner/project", "spec", lane=LANE, base="trunk")

    with pytest.raises(SystemExit) as error:
        main([*common, "spec-cancel", item.run_id])
    assert error.value.code == 1
    assert backlog.get(item.run_id).state == "queued"

    main([*common, "--main-branch", "trunk", "spec-cancel", item.run_id])
    assert backlog.get(item.run_id).state == "cancelled"


def test_spec_enqueue_from_prompt_file_passes_prompt_and_spec_options(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "token")
    monkeypatch.setattr("release_flow.pilot_cli.Github", MagicMock())
    runner = Mock()
    monkeypatch.setattr("release_flow.pilot_cli.SpecRun", Mock(return_value=runner))
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("Add dark mode", encoding="utf-8")

    main(
        [
            "--repo", "owner/project", "--path", str(tmp_path), "spec-enqueue",
            "--prompt-file", str(prompt), "--slug", "dark-mode", "--spec-agent", "dah-prd-builder",
            "--agent", "custom-agent", "--reviewer", "custom-reviewer",
            "--approve-spec", "--allowed-paths", "src/**", "--test-command", "pytest -q",
            "--test-timeout-seconds", "600",
        ]
    )  # fmt: skip

    args, options = runner.enqueue.call_args
    assert args == ("dark-mode",) and options["prompt"] == "Add dark mode"
    assert options["spec_agent"] == "dah-prd-builder" and options["approve_spec"]
    assert options["test_timeout_seconds"] == 600
    assert options["agent"] == "custom-agent" and options["reviewer"] == "custom-reviewer"


@pytest.mark.parametrize(
    ("hve", "agent_override", "expected_roles"),
    [
        (False, [], ("dah-rpi", "dah-prd-builder", "dah-reviewer")),
        (True, [], ("rpi-agent", "release-flow-spec-author", "release-flow-reviewer")),
        (
            True,
            ["--agent", "rpi-agent"],
            ("rpi-agent", "release-flow-spec-author", "release-flow-reviewer"),
        ),
    ],
)
def test_spec_enqueue_defaults_roles_for_selected_harness(
    tmp_path, monkeypatch, hve, agent_override, expected_roles
):
    monkeypatch.setenv("GITHUB_TOKEN", "token")
    github = MagicMock()
    repo = github.return_value.__enter__.return_value.get_repo.return_value
    repo.full_name = "owner/project"
    repo.get_branch.return_value.commit.sha = "a" * 40
    monkeypatch.setattr("release_flow.pilot_cli.Github", github)
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("Add dark mode", encoding="utf-8")
    plugin = ["--plugin", str(create_hve_extension(tmp_path / "extension"))] if hve else []

    main(
        [
            "--repo", "owner/project", "--path", str(tmp_path), "spec-enqueue",
            "--prompt-file", str(prompt), "--allowed-paths", "src/**",
            "--test-command", "pytest -q", "--auto-review", *plugin, *agent_override,
        ]
    )  # fmt: skip

    item = Backlog(tmp_path / ".release-flow").list("owner/project", LANE)[0]
    request = SpecRequest.load(item.text)
    assert (request.agent, request.spec_agent, request.reviewer) == expected_roles
