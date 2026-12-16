"""Verify persistent intake across controller restarts."""

import subprocess

import pytest

from release_flow.backlog import Backlog, BacklogMissingError


def test_normalized_follow_up_is_not_requeued_after_completion(tmp_path):
    backlog = Backlog(tmp_path)
    item = backlog.enqueue("owner/repo", "Update   the guide")
    assert backlog.transition(item.run_id, previous="queued", state="running", execution_id="run")
    assert backlog.transition(item.run_id, previous="running", state="done")

    reopened = Backlog(tmp_path)
    repeated = reopened.enqueue("OWNER/repo", "update the guide")

    assert repeated.run_id == item.run_id
    assert repeated.execution_id == "run"
    assert reopened.list("owner/repo", "prompt", state="queued") == []
    assert len(reopened.list("owner/repo", "prompt")) == 1


def test_state_dir_is_git_ignored_and_a_removed_database_fails_loudly(tmp_path):
    subprocess.run(("git", "init", "-q", str(tmp_path)), check=True)
    backlog = Backlog(tmp_path / ".release-flow")
    backlog.enqueue("owner/repo", "spec")
    status = subprocess.run(
        ("git", "-C", str(tmp_path), "status", "--porcelain", "--untracked-files=all"),
        capture_output=True,
        text=True,
        check=True,
    )
    assert status.stdout == ""

    backlog.path.unlink()
    with pytest.raises(BacklogMissingError, match="git stash"):
        backlog.list("owner/repo", "prompt")
    assert not backlog.path.exists()
