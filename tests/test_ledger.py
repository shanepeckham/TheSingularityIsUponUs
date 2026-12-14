"""Tests for the per-run JSON Lines ledger."""

import json

import pytest

from release_flow.ledger import LedgerCorruptionError, RunLedger


class TestRunLedger:
    def test_given_new_run_when_restored_then_returns_empty_state(self, tmp_path):
        ledger = RunLedger("run-1", directory=tmp_path)

        snapshot = ledger.restore()

        assert snapshot.premium_requests == 0
        assert snapshot.agent_calls == 0
        assert snapshot.runtime_seconds == 0
        assert snapshot.issue_count == 0
        assert snapshot.pull_request_count == 0
        assert snapshot.approvals == ()

    def test_given_recorded_events_when_reopened_then_restores_run_state(self, tmp_path):
        ledger = RunLedger("run-2", directory=tmp_path)
        ledger.record_usage(premium_requests=3, agent_calls=2, runtime_seconds=12.5)
        ledger.record_usage(premium_requests=1, agent_calls=1, runtime_seconds=4)
        ledger.record_issue("issue-17")
        ledger.record_pull_request("pr-23")
        ledger.record_approval(action="publish_pr", approved=True, actor="reviewer")
        ledger.record_approval(action="merge_pr", approved=False, actor="reviewer")

        resumed = RunLedger("run-2", directory=tmp_path)
        snapshot = resumed.restore()

        assert snapshot.premium_requests == 4
        assert snapshot.agent_calls == 3
        assert snapshot.runtime_seconds == 16.5
        assert snapshot.issue_ids == ("issue-17",)
        assert snapshot.pull_request_ids == ("pr-23",)
        assert [(item.action, item.approved, item.actor) for item in snapshot.approvals] == [
            ("publish_pr", True, "reviewer"),
            ("merge_pr", False, "reviewer"),
        ]

    def test_given_recorded_events_when_appended_then_writes_durable_jsonl(self, tmp_path):
        ledger = RunLedger("run-3", directory=tmp_path)
        ledger.record_issue("issue-31")
        ledger.record_pull_request("pr-42")

        lines = ledger.path.read_text(encoding="utf-8").splitlines()
        records = [json.loads(line) for line in lines]

        assert [record["sequence"] for record in records] == [1, 2]
        assert all(record["run_id"] == "run-3" for record in records)
        assert [record["event_type"] for record in records] == [
            "issue_created",
            "pull_request_created",
        ]

    @pytest.mark.parametrize(
        ("premium_requests", "agent_calls", "runtime_seconds"),
        [
            (-1, 0, 0),
            (0, -1, 0),
            (0, 0, -0.1),
            (True, 0, 0),
            (0, 1.5, 0),
            (0, 0, float("nan")),
            (0, 0, 10**1000),
        ],
    )
    def test_given_invalid_usage_when_recorded_then_raises_value_error(
        self, tmp_path, premium_requests, agent_calls, runtime_seconds
    ):
        ledger = RunLedger("run-4", directory=tmp_path)

        with pytest.raises(ValueError):
            ledger.record_usage(
                premium_requests=premium_requests,
                agent_calls=agent_calls,
                runtime_seconds=runtime_seconds,
            )

        assert not ledger.path.exists()

    def test_given_duplicate_identifier_when_recorded_then_raises_value_error(self, tmp_path):
        ledger = RunLedger("run-5", directory=tmp_path)
        ledger.record_pull_request("pr-12")

        with pytest.raises(ValueError, match="already recorded"):
            ledger.record_pull_request("pr-12")

        assert ledger.restore().pull_request_ids == ("pr-12",)

    def test_given_incomplete_final_record_when_resumed_then_fails_closed(self, tmp_path):
        ledger_path = tmp_path / "run-6.jsonl"
        ledger_path.write_text('{"sequence": 1}', encoding="utf-8")

        with pytest.raises(LedgerCorruptionError, match="final record is incomplete"):
            RunLedger("run-6", directory=tmp_path)

    def test_given_invalid_utf8_when_resumed_then_raises_corruption_error(self, tmp_path):
        (tmp_path / "run-7.jsonl").write_bytes(b"\xff\n")

        with pytest.raises(LedgerCorruptionError, match="not valid UTF-8"):
            RunLedger("run-7", directory=tmp_path)

    @pytest.mark.parametrize("content", ["not-json\n", "{}\n"])
    def test_given_invalid_record_when_resumed_then_raises_corruption_error(
        self, tmp_path, content
    ):
        (tmp_path / "run-8.jsonl").write_text(content, encoding="utf-8")

        with pytest.raises(LedgerCorruptionError):
            RunLedger("run-8", directory=tmp_path)

    def test_given_unsafe_run_id_when_created_then_raises_value_error(self, tmp_path):
        with pytest.raises(ValueError, match="run_id"):
            RunLedger("../outside", directory=tmp_path)

    def test_given_append_failure_when_recording_then_disables_writer(self, tmp_path, monkeypatch):
        ledger = RunLedger("run-9", directory=tmp_path)

        def fail_fsync(_descriptor):
            raise OSError("sync failed")

        monkeypatch.setattr("release_flow.ledger.os.fsync", fail_fsync)

        with pytest.raises(OSError, match="sync failed"):
            ledger.record_issue("issue-9")

        with pytest.raises(RuntimeError, match="prior append failure"):
            ledger.record_issue("issue-10")
