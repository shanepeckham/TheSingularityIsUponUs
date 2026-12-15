"""Verify persistent intake across controller restarts."""

from release_flow.backlog import Backlog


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
