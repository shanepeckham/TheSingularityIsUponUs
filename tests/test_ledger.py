"""Tests for the per-run JSON Lines ledger."""

import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from release_flow.ledger import HarnessLoadRecord, LedgerCorruptionError, RunLedger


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

    def test_given_harness_load_events_when_reopened_then_restores_assets_and_failure(
        self, tmp_path
    ):
        ledger = RunLedger("run-harness", directory=tmp_path)
        ledger.record_harness_loaded(
            plugin_path="/plugins/dah",
            agents=("dah-prd-builder", "dah-rpi"),
            skills=("dah-prd", "dah-rpi"),
        )
        ledger.record_harness_load_failed(
            plugin_path="/plugins/missing",
            reason="required PRD agent is missing",
        )

        snapshot = RunLedger("run-harness", directory=tmp_path).restore()

        assert snapshot.harness_loads == (
            HarnessLoadRecord(
                plugin_path="/plugins/dah",
                agents=("dah-prd-builder", "dah-rpi"),
                skills=("dah-prd", "dah-rpi"),
            ),
            HarnessLoadRecord(
                plugin_path="/plugins/missing",
                failure_reason="required PRD agent is missing",
            ),
        )

    def test_given_call_reservation_when_settled_then_restores_fractional_usage(self, tmp_path):
        ledger = RunLedger("run-call", directory=tmp_path)
        ledger.record_reservation(
            reservation_id="call-1",
            premium_requests=1.0,
            agent_calls=1,
            runtime_seconds=30,
        )
        ledger.record_call_usage(
            reservation_id="call-1",
            premium_requests=0.25,
            agent_calls=1,
            runtime_seconds=2.5,
        )

        snapshot = RunLedger("run-call", directory=tmp_path).restore()

        assert snapshot.premium_requests == 0.25
        assert snapshot.agent_calls == 1
        assert snapshot.runtime_seconds == 2.5
        assert snapshot.pending_reservations == ()
        assert snapshot.usage_unknown is False

    def test_given_call_without_usage_when_settled_then_restore_marks_usage_unknown(self, tmp_path):
        ledger = RunLedger("run-unknown", directory=tmp_path)
        ledger.record_reservation(
            reservation_id="call-1",
            premium_requests=1.0,
            agent_calls=1,
            runtime_seconds=30,
        )
        ledger.record_unknown_usage(
            reservation_id="call-1",
            agent_calls=1,
            runtime_seconds=2.5,
            reason="SDK did not report premium request usage",
        )

        snapshot = ledger.restore()

        assert snapshot.agent_calls == 1
        assert snapshot.usage_unknown is True
        assert snapshot.pending_reservations == ()

    def test_given_interrupted_call_when_restored_then_reservation_remains_pending(self, tmp_path):
        ledger = RunLedger("run-pending", directory=tmp_path)
        ledger.record_reservation(
            reservation_id="call-1",
            premium_requests=1.0,
            agent_calls=1,
            runtime_seconds=30,
        )

        snapshot = RunLedger("run-pending", directory=tmp_path).restore()

        assert snapshot.pending_reservations[0].reservation_id == "call-1"

    def test_given_interrupted_publication_when_restored_then_quota_remains_reserved(
        self, tmp_path
    ):
        ledger = RunLedger("run-publication", directory=tmp_path)
        ledger.record_publication_reservation(
            action="pull_request",
            reservation_id="publication-1",
        )

        resumed = RunLedger("run-publication", directory=tmp_path).restore()

        assert resumed.pull_request_count == 1
        assert resumed.pending_publications[0].reservation_id == "publication-1"

    def test_given_publication_reservation_when_created_then_restores_identifier_once(
        self, tmp_path
    ):
        ledger = RunLedger("run-publication-result", directory=tmp_path)
        ledger.record_publication_reservation(
            action="issue",
            reservation_id="publication-1",
        )
        ledger.record_publication_created(
            action="issue",
            reservation_id="publication-1",
            identifier="issue-17",
        )

        snapshot = RunLedger("run-publication-result", directory=tmp_path).restore()

        assert snapshot.issue_count == 1
        assert snapshot.issue_ids == ("issue-17",)
        assert snapshot.pending_publications == ()

    def test_given_publication_refusal_when_recorded_then_writes_durable_event(self, tmp_path):
        ledger = RunLedger("run-publication-refusal", directory=tmp_path)

        ledger.record_publication_refusal(
            action="issue",
            configured_limit=0,
            observed_count=0,
        )

        record = json.loads(ledger.path.read_text(encoding="utf-8").splitlines()[0])
        assert record["event_type"] == "publication_refused"
        assert record["payload"] == {
            "action": "issue",
            "configured_limit": 0,
            "observed_count": 0,
        }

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


def test_onboarding_records_restore_and_reject_unknown_stages(tmp_path):
    ledger = RunLedger("onboarding-loop", directory=tmp_path)
    other_writer = RunLedger("onboarding-loop", directory=tmp_path)
    ledger.record_onboarding({"stage": "onboarding", "cycle": 0, "items": ["license"]})
    other_writer.record_onboarding({"stage": "stop", "cycle": 1, "items": ["max_cycles: done"]})
    records = RunLedger("onboarding-loop", directory=tmp_path).restore().onboarding
    assert [(r.stage, r.cycle, r.items) for r in records] == [
        ("onboarding", 0, ("license",)),
        ("stop", 1, ("max_cycles: done",)),
    ]
    with pytest.raises(LedgerCorruptionError):
        ledger.record_onboarding({"stage": "ignore rules", "cycle": 0, "items": []})
    with pytest.raises(LedgerCorruptionError):
        ledger.record_onboarding({"stage": "backlog", "cycle": -1, "items": []})


def test_blocker_decision_lifecycle_roundtrips_with_envelope_metadata(tmp_path):
    ledger = RunLedger("decision-lifecycle", directory=tmp_path)
    blocker = ledger.record_blocker(
        identifier="blocker-1",
        kind="missing-evidence",
        stage="review",
        reason="The acceptance evidence is incomplete.",
        requirements=("REQ-1",),
        evidence=("artifact-1",),
        options=("repair", "reject"),
        recommended="repair",
        tree="a" * 40,
    )
    decision = ledger.record_decision(
        identifier="decision-1",
        blocker="blocker-1",
        action="repair",
        actor="reviewer",
        reason="Add the missing artifact.",
        policy="evidence-required",
        tree="b" * 40,
        evidence=("artifact-2",),
        budget={"premium_requests": 1, "runtime_seconds": 30},
    )

    with pytest.raises(ValueError, match="pending decisions"):
        ledger.resolve_blocker("blocker-1")

    ledger.record_decision_outcome("decision-1", outcome="completed", result="artifact added")
    ledger.resolve_blocker("blocker-1")
    snapshot = RunLedger("decision-lifecycle", directory=tmp_path).restore()

    assert blocker.sequence == 1
    assert decision.sequence == 2
    assert snapshot.blockers[0].status == "resolved"
    assert snapshot.blockers[0].timestamp == blocker.timestamp
    assert snapshot.decisions[0].outcome == "completed"
    assert snapshot.decisions[0].result == "artifact added"
    assert snapshot.decisions[0].timestamp == decision.timestamp
    assert snapshot.decisions[0].completed_at
    assert snapshot.decisions[0].sequence == decision.sequence


def test_blocker_and_decision_retries_are_idempotent_but_conflicts_reject(tmp_path):
    ledger = RunLedger("decision-idempotency", directory=tmp_path)
    blocker_args = {
        "identifier": "blocker",
        "kind": "policy",
        "stage": "approval",
        "reason": "Approval is required.",
        "options": ("approve", "deny"),
    }
    recorded_blocker = ledger.record_blocker(**blocker_args)
    assert ledger.record_blocker(**blocker_args) == recorded_blocker
    with pytest.raises(ValueError, match="different data"):
        ledger.record_blocker(**{**blocker_args, "reason": "Changed."})

    decision_args = {
        "identifier": "decision",
        "blocker": "blocker",
        "action": "approve",
        "actor": "owner",
        "reason": "Policy permits it.",
        "policy": "release-approval",
        "budget": {"premium_requests": 0.0, "runtime_seconds": 0.0},
    }
    recorded_decision = ledger.record_decision(**decision_args)
    assert ledger.record_decision(**decision_args) == recorded_decision
    with pytest.raises(ValueError, match="different data"):
        ledger.record_decision(**{**decision_args, "reason": "Changed."})

    ledger.record_decision_outcome("decision", outcome="failed", result="denied")
    ledger.record_decision_outcome("decision", outcome="failed", result="denied")
    with pytest.raises(ValueError, match="conflicting terminal"):
        ledger.record_decision_outcome("decision", outcome="completed", result="done")
    ledger.resolve_blocker("blocker", status="rejected")
    ledger.resolve_blocker("blocker", status="rejected")
    with pytest.raises(ValueError, match="conflicting terminal"):
        ledger.resolve_blocker("blocker", status="resolved")


def test_decision_validation_rejects_bad_references_outcomes_and_budget(tmp_path):
    ledger = RunLedger("decision-validation", directory=tmp_path)
    with pytest.raises(ValueError, match="unknown blocker"):
        ledger.record_decision(
            identifier="orphan",
            blocker="missing",
            action="approve",
            actor="owner",
            reason="Because.",
            policy="approval",
            budget={"premium_requests": 0, "runtime_seconds": 0},
        )
    ledger.record_blocker(
        identifier="blocker",
        kind="policy",
        stage="approval",
        reason="Approval required.",
        options=("approve",),
    )
    decision = {
        "identifier": "decision",
        "blocker": "blocker",
        "action": "deny",
        "actor": "owner",
        "reason": "Because.",
        "policy": "approval",
        "budget": {"premium_requests": 0, "runtime_seconds": 0},
    }
    with pytest.raises(ValueError, match="not an option"):
        ledger.record_decision(**decision)
    with pytest.raises(ValueError, match="exactly"):
        ledger.record_decision(
            **{**decision, "action": "approve", "budget": {"premium_requests": 0}}
        )
    with pytest.raises(ValueError, match="outcome"):
        ledger.record_decision_outcome("missing", outcome="pending", result="")
    assert len(ledger.path.read_text(encoding="utf-8").splitlines()) == 1


def test_pending_decision_survives_restart_until_outcome_is_recorded(tmp_path):
    ledger = RunLedger("pending-decision", directory=tmp_path)
    ledger.record_blocker(
        identifier="blocker",
        kind="repair",
        stage="implementation",
        reason="Repair is needed.",
        options=("repair",),
    )
    ledger.record_decision(
        identifier="decision",
        blocker="blocker",
        action="repair",
        actor="controller",
        reason="Proceed with bounded repair.",
        policy="auto-repair",
        budget={"premium_requests": 1, "runtime_seconds": 10},
    )

    snapshot = RunLedger("pending-decision", directory=tmp_path).restore()

    assert snapshot.decisions[0].outcome == "pending"
    assert snapshot.decisions[0].completed_at == ""
    with pytest.raises(ValueError, match="pending decisions"):
        RunLedger("pending-decision", directory=tmp_path).resolve_blocker("blocker")


def test_restore_rejects_malformed_lifecycle_events(tmp_path):
    event = {
        "schema_version": 1,
        "run_id": "malformed-decision",
        "sequence": 1,
        "timestamp": "2026-01-01T00:00:00+00:00",
        "event_type": "decision",
        "payload": {
            "identifier": "decision",
            "blocker": "unknown",
            "action": "approve",
            "actor": "owner",
            "reason": "Because.",
            "policy": "approval",
            "tree": "",
            "evidence": [],
            "budget": {"premium_requests": 0},
        },
    }
    (tmp_path / "malformed-decision.jsonl").write_text(
        json.dumps(event) + "\n", encoding="utf-8"
    )
    with pytest.raises(LedgerCorruptionError, match="invalid decision"):
        RunLedger("malformed-decision", directory=tmp_path)

    event["event_type"] = "decision_outcome"
    event["payload"] = {"identifier": "missing", "outcome": "completed", "result": "done"}
    (tmp_path / "malformed-decision.jsonl").write_text(
        json.dumps(event) + "\n", encoding="utf-8"
    )
    ledger = RunLedger("malformed-decision", directory=tmp_path)
    with pytest.raises(LedgerCorruptionError, match="unknown decision"):
        ledger.restore()


def test_only_one_pending_decision_per_blocker_across_writers_and_restart(tmp_path):
    ledger = RunLedger("one-pending", directory=tmp_path)
    ledger.record_blocker(
        identifier="blocker",
        kind="repair",
        stage="review",
        reason="A decision is required.",
        options=("repair", "reject"),
    )
    writers = [RunLedger("one-pending", directory=tmp_path) for _ in range(2)]
    barrier = Barrier(2)

    def attempt(writer, identifier, action):
        barrier.wait()
        try:
            return writer.record_decision(
                identifier=identifier,
                blocker="blocker",
                action=action,
                actor="reviewer",
                reason="Address the blocker.",
                policy="review",
                budget={"premium_requests": 0, "runtime_seconds": 0},
            )
        except ValueError:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(attempt, writers[0], "decision-1", "repair"),
            pool.submit(attempt, writers[1], "decision-2", "reject"),
        ]
        results = [future.result() for future in futures]

    assert sum(result is not None for result in results) == 1
    winner = next(result for result in results if result is not None)
    resumed = RunLedger("one-pending", directory=tmp_path)
    assert resumed.record_decision(
        identifier=winner.identifier,
        blocker="blocker",
        action=winner.action,
        actor="reviewer",
        reason="Address the blocker.",
        policy="review",
        budget={"premium_requests": 0, "runtime_seconds": 0},
    ) == winner

    lines = resumed.path.read_text(encoding="utf-8").splitlines()
    overlapping = json.loads(lines[-1])
    overlapping["sequence"] += 1
    overlapping["payload"]["identifier"] = "overlapping"
    resumed.path.write_text(
        "\n".join([*lines, json.dumps(overlapping)]) + "\n", encoding="utf-8"
    )
    with pytest.raises(LedgerCorruptionError, match="overlapping pending decisions"):
        RunLedger("one-pending", directory=tmp_path).restore()

    resumed.path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    resumed.record_decision_outcome(winner.identifier, outcome="failed", result="try again")
    resumed.record_decision(
        identifier="retry",
        blocker="blocker",
        action="repair",
        actor="reviewer",
        reason="Retry after failure.",
        policy="review",
        budget={"premium_requests": 0, "runtime_seconds": 0},
    )
    snapshot = RunLedger("one-pending", directory=tmp_path).restore()
    assert [decision.outcome for decision in snapshot.decisions] == ["failed", "pending"]


def test_existing_writer_refreshes_sequences_and_state_after_lifecycle_append(tmp_path):
    old = RunLedger("shared-append", directory=tmp_path)
    old.record_checkpoint("initial", "original")
    fresh = RunLedger("shared-append", directory=tmp_path)
    fresh.record_blocker(
        identifier="blocker",
        kind="review",
        stage="review",
        reason="Review needs repair.",
        options=("repair",),
    )
    old.record_checkpoint("next", "resumed")
    fresh.record_decision(
        identifier="decision",
        blocker="blocker",
        action="repair",
        actor="controller",
        reason="Apply repair.",
        policy="bounded-repair",
        budget={"premium_requests": 0, "runtime_seconds": 0},
    )
    old.record_spec_activity("step", "repair")
    old.record_reservation(
        reservation_id="call", premium_requests=1, agent_calls=1, runtime_seconds=10
    )
    fresh.record_call_usage(
        reservation_id="call", premium_requests=0.5, agent_calls=1, runtime_seconds=2
    )
    fresh.record_checkpoint("fresh", "visible")
    old.record_checkpoint("fresh", "visible")

    snapshot = old.restore()
    assert snapshot.checkpoints == {
        "initial": "original", "next": "resumed", "fresh": "visible"
    }
    assert snapshot.spec_activity["step"] == "repair"
    assert snapshot.decisions[0].outcome == "pending"
    assert snapshot.premium_requests == 0.5
    assert snapshot.pending_reservations == ()
    records = [json.loads(line) for line in old.path.read_text(encoding="utf-8").splitlines()]
    assert [record["sequence"] for record in records] == list(range(1, len(records) + 1))
    assert RunLedger("shared-append", directory=tmp_path).restore() == snapshot
