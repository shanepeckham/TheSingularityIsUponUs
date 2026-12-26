"""Tests for fail-closed per-run budget admission."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from copilot.generated.session_events import SessionEvent

from release_flow.budget import BudgetLimitError, BudgetManager
from release_flow.config import (
    BudgetConfig,
    CopilotConfig,
    OperatorConfig,
    ReleaseFlowConfig,
)
from release_flow.core import ReleaseFlow
from release_flow.judge import Operator
from release_flow.ledger import RunLedger


class FakeClock:
    def __init__(self):
        self.value = 0.0

    def __call__(self):
        return self.value

    def advance(self, seconds):
        self.value += seconds


class FakeSession:
    def __init__(
        self,
        clock,
        premium_requests=None,
        runtime_seconds=0,
        error=None,
        *,
        events=(),
    ):
        self.clock = clock
        self.premium_requests = premium_requests
        self.runtime_seconds = runtime_seconds
        self.error = error
        self.events = events
        self.handlers = set()
        self.send_calls = 0
        self.disconnected = False

    def on(self, handler):
        self.handlers.add(handler)
        return lambda: self.handlers.discard(handler)

    async def send_and_wait(self, message, *, timeout):
        self.send_calls += 1
        self.clock.advance(self.runtime_seconds)
        for event in self.events:
            for handler in tuple(self.handlers):
                handler(event)
        if self.premium_requests is not None:
            event = SimpleNamespace(
                type=SimpleNamespace(value="session.usage_info"),
                data=SimpleNamespace(total_premium_requests=self.premium_requests),
            )
            for handler in tuple(self.handlers):
                handler(event)
        if self.error is not None:
            raise self.error
        return SimpleNamespace(data=SimpleNamespace(content="completed"))

    async def disconnect(self):
        self.disconnected = True


def create_manager(tmp_path, clock, **budget):
    return BudgetManager(
        BudgetConfig(**budget),
        RunLedger("budget-test", directory=tmp_path),
        clock=clock,
    )


def test_new_run_persists_default_limits_before_admission(tmp_path):
    manager = create_manager(tmp_path, FakeClock())
    expected = {
        "max_premium_requests": 100,
        "max_agent_calls": 60,
        "max_runtime_minutes": 120,
        "max_iterations": 5,
        "max_issues": 5,
        "max_pull_requests": 3,
    }

    record = json.loads(manager.ledger.path.read_text(encoding="utf-8").splitlines()[0])
    assert record["event_type"] == "budget_limits"
    assert record["payload"] == expected
    reopened = RunLedger(manager.ledger.run_id, directory=tmp_path)
    assert reopened.restore().budget_limits == expected


def test_budget_audit_keeps_history_and_usage_across_resumes(tmp_path):
    ledger = RunLedger("legacy", directory=tmp_path)
    ledger.record_usage(premium_requests=0.25, agent_calls=1, runtime_seconds=2)
    ledger.record_issue("42")
    assert ledger.restore().budget_limits is None

    for max_issues in (3, 3, 1):
        reopened = RunLedger("legacy", directory=tmp_path)
        manager = BudgetManager(BudgetConfig(max_issues=max_issues), reopened)

    records = [json.loads(line) for line in ledger.path.read_text(encoding="utf-8").splitlines()]
    assert [r["payload"]["max_issues"] for r in records if r["event_type"] == "budget_limits"] == [
        3,
        1,
    ]
    snapshot = manager.ledger.restore()
    assert snapshot.budget_limits["max_issues"] == 1
    assert snapshot.premium_requests == 0.25
    assert snapshot.issue_ids == ("42",)
    with pytest.raises(BudgetLimitError, match="max_issues"):
        manager.reserve_publication("issue")


def test_quota_enforces_recorded_limit_after_caller_mutates_config(tmp_path):
    config = BudgetConfig(max_issues=1)
    ledger = RunLedger("immutable-budget", directory=tmp_path)
    manager = BudgetManager(config, ledger)
    config.max_issues = 2

    manager.reserve_publication("issue")
    with pytest.raises(BudgetLimitError, match=r"max_issues reached \(1 / 1\)"):
        manager.reserve_publication("issue")

    snapshot = ledger.restore()
    assert snapshot.budget_limits["max_issues"] == 1
    assert snapshot.issue_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("premium_used", "runtime_used", "expected_limit"),
    [(2, 0, "max_premium_requests"), (0, 60, "max_runtime_minutes")],
)
async def test_given_original_budget_when_resumed_with_higher_limits_then_usage_is_not_replenished(
    tmp_path, premium_used, runtime_used, expected_limit
):
    clock = FakeClock()
    ledger = RunLedger("original-budget", directory=tmp_path)
    BudgetManager(BudgetConfig(max_premium_requests=2, max_runtime_minutes=1), ledger, clock=clock)
    ledger.record_usage(premium_requests=premium_used, agent_calls=0, runtime_seconds=runtime_used)
    resumed = BudgetManager(
        BudgetConfig(max_premium_requests=100, max_runtime_minutes=120),
        RunLedger("original-budget", directory=tmp_path),
        clock=clock,
    )
    session = FakeSession(clock, premium_requests=0)

    with pytest.raises(BudgetLimitError, match=expected_limit):
        await resumed.send_and_wait(session, "prompt", timeout=1)
    assert session.send_calls == 0
    assert resumed.ledger.restore().budget_limits["max_premium_requests"] == 2
    assert resumed.ledger.restore().budget_limits["max_runtime_minutes"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "limit",
    ["max_premium_requests", "max_runtime_minutes", "max_agent_calls", "max_iterations",
     "max_issues", "max_pull_requests"],
)
async def test_given_reduced_budget_when_resumed_with_higher_limit_then_reduction_persists(
    tmp_path, limit
):
    clock = FakeClock()
    BudgetManager(BudgetConfig(), RunLedger("reduced", directory=tmp_path), clock=clock)
    BudgetManager(
        BudgetConfig(**{limit: 0}), RunLedger("reduced", directory=tmp_path), clock=clock
    )
    resumed = BudgetManager(BudgetConfig(), RunLedger("reduced", directory=tmp_path), clock=clock)

    with pytest.raises(BudgetLimitError, match=limit):
        if limit == "max_iterations":
            resumed.begin_iteration()
        elif limit in {"max_issues", "max_pull_requests"}:
            resumed.reserve_publication("issue" if limit == "max_issues" else "pull_request")
        else:
            await resumed.send_and_wait(FakeSession(clock, premium_requests=0), "prompt", timeout=1)
    assert resumed.ledger.restore().budget_limits[limit] == 0


def test_given_historically_inflated_limits_when_resumed_then_lowest_recorded_limits_win(tmp_path):
    ledger = RunLedger("historic-inflation", directory=tmp_path)
    low = {
        "max_premium_requests": 2, "max_runtime_minutes": 1, "max_agent_calls": 5,
        "max_iterations": 3, "max_issues": 1, "max_pull_requests": 1,
    }
    high = {name: 100 for name in low}
    ledger.record_budget_limits(low)
    ledger.record_budget_limits(high)

    resumed = BudgetManager(BudgetConfig(max_file_mib=10), RunLedger(
        "historic-inflation", directory=tmp_path
    ))
    assert resumed.ledger.restore().budget_limits == low
    assert "max_file_mib" not in resumed.ledger.restore().budget_limits


@pytest.mark.parametrize("value", [True, -1, float("inf"), float("nan"), "1"])
@pytest.mark.parametrize("field", ["prior_premium_requests", "prior_runtime_seconds"])
def test_given_invalid_prior_budget_when_constructing_then_refused(tmp_path, field, value):
    with pytest.raises(ValueError, match="baseline"):
        BudgetManager(BudgetConfig(), RunLedger("prior", directory=tmp_path), **{field: value})


@pytest.mark.asyncio
async def test_given_prior_usage_when_resumed_then_baseline_and_limits_remain(tmp_path):
    clock = FakeClock()
    config = BudgetConfig(max_premium_requests=3, max_runtime_minutes=1)
    ledger = RunLedger("prior", directory=tmp_path)
    manager = BudgetManager(
        config, ledger, clock=clock, prior_premium_requests=1.5, prior_runtime_seconds=30
    )
    await manager.send_and_wait(FakeSession(clock, premium_requests=0.75, runtime_seconds=5),
                                "prompt", timeout=10)

    resumed = BudgetManager(config, RunLedger("prior", directory=tmp_path), clock=clock)
    assert resumed.remaining_runtime_seconds() == 25
    assert resumed.ledger.restore().premium_requests == 0.75
    with pytest.raises(BudgetLimitError, match="max_premium_requests"):
        await resumed.send_and_wait(FakeSession(clock, premium_requests=0), "prompt", timeout=1)
    with pytest.raises(ValueError, match="cannot change"):
        BudgetManager(config, RunLedger("prior", directory=tmp_path), prior_premium_requests=0)
    with pytest.raises(ValueError, match="cannot change"):
        BudgetManager(config, RunLedger("prior", directory=tmp_path), prior_runtime_seconds=0)


@pytest.mark.parametrize(
    "baseline",
    ["not-json", '{"premium_requests": true, "runtime_seconds": 0}',
     '{"premium_requests": 0, "runtime_seconds": -1}'],
)
def test_given_corrupt_prior_baseline_when_resumed_then_refused(tmp_path, baseline):
    ledger = RunLedger("corrupt-prior", directory=tmp_path)
    ledger.record_checkpoint("prior_budget_baseline", baseline)
    with pytest.raises(ValueError, match="Invalid persisted prior budget baseline"):
        BudgetManager(BudgetConfig(), ledger)


@pytest.mark.asyncio
async def test_given_prior_usage_when_call_overruns_then_settled_usage_stops_run(tmp_path):
    clock = FakeClock()
    manager = BudgetManager(
        BudgetConfig(max_premium_requests=2),
        RunLedger("prior-overrun", directory=tmp_path),
        clock=clock,
        prior_premium_requests=0.5,
    )
    with pytest.raises(BudgetLimitError, match="max_premium_requests"):
        await manager.send_and_wait(FakeSession(clock, premium_requests=1.5), "prompt", timeout=1)
    assert manager.ledger.restore().premium_requests == 1.5


@pytest.mark.asyncio
async def test_given_unknown_child_usage_when_prior_baseline_restored_then_still_blocked(tmp_path):
    clock = FakeClock()
    config = BudgetConfig()
    manager = BudgetManager(
        config, RunLedger("prior-unknown", directory=tmp_path),
        clock=clock, prior_premium_requests=1,
    )
    with pytest.raises(BudgetLimitError, match="unknown usage"):
        await manager.send_and_wait(FakeSession(clock), "prompt", timeout=1)
    resumed = BudgetManager(config, RunLedger("prior-unknown", directory=tmp_path), clock=clock)
    with pytest.raises(BudgetLimitError, match="unknown usage"):
        await resumed.send_and_wait(FakeSession(clock, premium_requests=0), "prompt", timeout=1)


def test_given_interrupted_publication_when_manager_resumes_then_quota_stays_reserved(
    tmp_path,
):
    config = BudgetConfig(max_issues=1)
    ledger = RunLedger("publication-budget", directory=tmp_path)
    manager = BudgetManager(config, ledger)
    manager.reserve_publication("issue")

    resumed = BudgetManager(
        config,
        RunLedger("publication-budget", directory=tmp_path),
    )

    with pytest.raises(BudgetLimitError, match="max_issues"):
        resumed.reserve_publication("issue")

    assert resumed.ledger.restore().issue_count == 1


@pytest.mark.asyncio
async def test_given_usage_event_when_call_completes_then_settles_fractional_usage(tmp_path):
    clock = FakeClock()
    manager = create_manager(tmp_path, clock, max_premium_requests=2)
    session = FakeSession(clock, premium_requests=0.25, runtime_seconds=2.5)

    response = await manager.send_and_wait(session, "prompt", timeout=10)

    assert response.data.content == "completed"
    snapshot = manager.ledger.restore()
    assert snapshot.premium_requests == 0.25
    assert snapshot.agent_calls == 1
    assert snapshot.runtime_seconds == 2.5
    assert not snapshot.pending_reservations


def _wire_event(kind, **data):
    if kind == "assistant.usage":
        data.setdefault("model", "claude-haiku-4.5")
    return SessionEvent.from_dict(
        {
            "id": "00000000-0000-0000-0000-000000000001",
            "timestamp": "2026-12-16T10:00:00Z",
            "type": kind,
            "ephemeral": True,
            "data": data,
        }
    )


@pytest.mark.asyncio
async def test_given_cli_usage_events_when_calls_complete_then_only_user_costs_are_charged(
    tmp_path,
):
    clock = FakeClock()
    manager = create_manager(tmp_path, clock, max_premium_requests=5)
    session = FakeSession(
        clock,
        events=(
            _wire_event(
                "session.usage_info", tokenLimit=80000, currentTokens=400, messagesLength=2
            ),
            _wire_event("assistant.usage", initiator="user", cost=0.25),
            _wire_event("assistant.usage", initiator="agent", cost=2.0),
            _wire_event("assistant.usage", initiator="sub-agent", cost=3.0),
            _wire_event("assistant.usage", initiator="user", cost=0.5),
        ),
    )

    await manager.send_and_wait(session, "first", timeout=10)
    assert manager.ledger.restore().premium_requests == 0.75
    session.events = (_wire_event("assistant.usage", initiator="user", cost=0.0),)
    await manager.send_and_wait(session, "second", timeout=10)

    snapshot = manager.ledger.restore()
    assert snapshot.premium_requests == 0.75
    assert snapshot.agent_calls == 2
    assert not snapshot.usage_unknown


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("extra_data", "error"),
    [
        ({"initiator": "user"}, None),
        ({"initiator": "user", "cost": -1.0}, None),
        ({"initiator": "agent", "cost": 2.0}, TimeoutError("never reached idle")),
    ],
)
async def test_given_partial_cli_usage_when_call_ends_then_budget_stays_blocked(
    tmp_path, extra_data, error
):
    clock = FakeClock()
    manager = create_manager(tmp_path, clock)
    session = FakeSession(
        clock,
        events=(
            _wire_event("assistant.usage", initiator="user", cost=0.25),
            _wire_event("assistant.usage", **extra_data),
        ),
        error=error,
    )

    with pytest.raises(BudgetLimitError) as stopped:
        await manager.send_and_wait(session, "prompt", timeout=10)

    assert stopped.value.limit_name == "unknown_usage"
    assert manager.ledger.restore().usage_unknown


@pytest.mark.asyncio
async def test_given_premium_reservation_exceeds_limit_when_call_requested_then_refuses(
    tmp_path,
):
    clock = FakeClock()
    manager = create_manager(tmp_path, clock, max_premium_requests=0)
    session = FakeSession(clock, premium_requests=0.1)

    with pytest.raises(BudgetLimitError, match="max_premium_requests") as error:
        await manager.send_and_wait(session, "prompt", timeout=10)

    assert error.value.limit_name == "max_premium_requests"
    assert session.send_calls == 0


@pytest.mark.asyncio
async def test_given_usage_is_unknown_when_call_completes_then_stops_before_next_call(
    tmp_path,
):
    clock = FakeClock()
    manager = create_manager(tmp_path, clock, max_premium_requests=10)
    session = FakeSession(
        clock,
        events=(
            _wire_event(
                "session.usage_info", tokenLimit=80000, currentTokens=400, messagesLength=2
            ),
            _wire_event("assistant.usage", initiator="sub-agent", cost=2.0),
        ),
    )

    with pytest.raises(BudgetLimitError, match="unknown usage") as first_error:
        await manager.send_and_wait(session, "first", timeout=10)
    assert first_error.value.limit_name == "unknown_usage"
    with pytest.raises(BudgetLimitError, match="unknown usage") as error:
        await manager.send_and_wait(session, "second", timeout=10)

    assert error.value.limit_name == "unknown_usage"
    assert session.send_calls == 1
    assert manager.ledger.restore().usage_unknown is True


@pytest.mark.asyncio
async def test_given_actual_usage_exceeds_limit_when_call_completes_then_stops(tmp_path):
    clock = FakeClock()
    manager = create_manager(tmp_path, clock, max_premium_requests=1)
    session = FakeSession(clock, premium_requests=1.25)

    with pytest.raises(BudgetLimitError, match="max_premium_requests"):
        await manager.send_and_wait(session, "prompt", timeout=10)

    assert manager.ledger.restore().premium_requests == 1.25
    assert session.send_calls == 1


@pytest.mark.asyncio
async def test_given_actual_usage_exhausts_limit_when_call_completes_then_stops(tmp_path):
    clock = FakeClock()
    manager = create_manager(tmp_path, clock, max_premium_requests=1)
    session = FakeSession(clock, premium_requests=1)

    with pytest.raises(BudgetLimitError, match="max_premium_requests"):
        await manager.send_and_wait(session, "prompt", timeout=10)

    assert manager.ledger.restore().premium_requests == 1


@pytest.mark.asyncio
async def test_given_agent_call_limit_exhausted_when_call_completes_then_stops(tmp_path):
    clock = FakeClock()
    manager = create_manager(tmp_path, clock, max_agent_calls=1)
    session = FakeSession(clock, premium_requests=0.25)

    with pytest.raises(BudgetLimitError, match="max_agent_calls"):
        await manager.send_and_wait(session, "first", timeout=10)
    with pytest.raises(BudgetLimitError, match="max_agent_calls"):
        await manager.send_and_wait(session, "second", timeout=10)

    assert session.send_calls == 1


def test_given_iteration_limit_reached_when_iteration_started_then_refuses(tmp_path):
    clock = FakeClock()
    manager = create_manager(tmp_path, clock, max_iterations=1)

    manager.begin_iteration()
    with pytest.raises(BudgetLimitError, match="max_iterations"):
        manager.begin_iteration()

    assert manager.ledger.restore().iteration_count == 1
    assert RunLedger("budget-test", directory=tmp_path).restore().iteration_count == 1


@pytest.mark.asyncio
async def test_given_runtime_reservation_exceeds_limit_when_call_requested_then_refuses(
    tmp_path,
):
    manager = create_manager(tmp_path, FakeClock(), max_runtime_minutes=1)
    session = FakeSession(FakeClock(), premium_requests=0.1)

    with pytest.raises(BudgetLimitError, match="max_runtime_minutes"):
        await manager.send_and_wait(session, "prompt", timeout=61)

    assert session.send_calls == 0


@pytest.mark.asyncio
async def test_given_runtime_nearly_exhausted_when_next_call_reserved_then_refuses(tmp_path):
    clock = FakeClock()
    manager = create_manager(tmp_path, clock, max_runtime_minutes=1)
    session = FakeSession(clock, premium_requests=0.1, runtime_seconds=40)

    await manager.send_and_wait(session, "first", timeout=50)
    with pytest.raises(BudgetLimitError, match="max_runtime_minutes"):
        await manager.send_and_wait(session, "second", timeout=30)

    assert session.send_calls == 1


@pytest.mark.asyncio
async def test_given_idle_gap_before_resume_when_call_requested_then_only_active_time_counts(
    tmp_path,
):
    ledger = RunLedger("budget-test", directory=tmp_path)
    ledger.record_iteration_start()
    ledger.record_usage(premium_requests=0.1, agent_calls=1, runtime_seconds=30)
    ledger.path.write_text(
        ledger.path.read_text().replace('"timestamp": "20', '"timestamp": "19'),
        encoding="utf-8",
    )
    clock = FakeClock()
    clock.advance(100_000)
    manager = create_manager(tmp_path, clock, max_runtime_minutes=1)
    session = FakeSession(clock, premium_requests=0.1, runtime_seconds=5)

    await manager.send_and_wait(session, "resume", timeout=20)
    with pytest.raises(BudgetLimitError, match="max_runtime_minutes"):
        await manager.send_and_wait(session, "again", timeout=30)

    assert session.send_calls == 1


@pytest.mark.asyncio
async def test_given_runtime_limit_exhausted_by_call_when_call_completes_then_stops(tmp_path):
    clock = FakeClock()
    manager = create_manager(tmp_path, clock, max_runtime_minutes=1)
    session = FakeSession(clock, premium_requests=0.1, runtime_seconds=60)

    with pytest.raises(BudgetLimitError, match="max_runtime_minutes"):
        await manager.send_and_wait(session, "prompt", timeout=60)

    assert session.send_calls == 1


@pytest.mark.asyncio
async def test_given_interrupted_call_reservation_when_resumed_then_refuses_new_call(
    tmp_path,
):
    ledger = RunLedger("budget-test", directory=tmp_path)
    ledger.record_reservation(
        reservation_id="interrupted",
        premium_requests=1,
        agent_calls=1,
        runtime_seconds=30,
    )
    manager = BudgetManager(BudgetConfig(), ledger)
    session = FakeSession(FakeClock(), premium_requests=0.1)

    with pytest.raises(BudgetLimitError, match="incomplete call"):
        await manager.send_and_wait(session, "prompt", timeout=10)

    assert session.send_calls == 0


@pytest.mark.asyncio
async def test_given_core_budget_denial_when_evaluating_then_does_not_use_cli_fallback(
    tmp_path,
):
    clock = FakeClock()
    session = FakeSession(clock, premium_requests=0.1)
    flow = ReleaseFlow.__new__(ReleaseFlow)
    flow.local_path = tmp_path
    flow.config = SimpleNamespace(
        copilot=SimpleNamespace(model=None, timeout=10, fallback_to_cli=True)
    )
    flow.copilot_client = SimpleNamespace(create_session=AsyncMock(return_value=session))
    flow.budget_manager = create_manager(tmp_path, clock, max_agent_calls=0)
    flow._fallback_copilot_cli = AsyncMock()

    with pytest.raises(BudgetLimitError, match="max_agent_calls"):
        await flow.evaluate_and_implement("improve tests")

    flow._fallback_copilot_cli.assert_not_awaited()
    assert session.send_calls == 0
    assert session.disconnected is True


@pytest.mark.asyncio
async def test_given_sdk_error_at_call_limit_when_cli_fallback_requested_then_refuses_fallback(
    tmp_path,
):
    clock = FakeClock()
    session = FakeSession(clock, premium_requests=0.25, error=RuntimeError("SDK error"))
    flow = ReleaseFlow.__new__(ReleaseFlow)
    flow.local_path = tmp_path
    flow.config = SimpleNamespace(
        copilot=SimpleNamespace(model=None, timeout=10, fallback_to_cli=True)
    )
    flow.copilot_client = SimpleNamespace(create_session=AsyncMock(return_value=session))
    flow.budget_manager = create_manager(tmp_path, clock, max_agent_calls=1)
    flow._fallback_copilot_cli = AsyncMock()

    with pytest.raises(BudgetLimitError, match="max_agent_calls"):
        await flow.evaluate_and_implement("improve tests")

    flow._fallback_copilot_cli.assert_not_awaited()
    assert flow.budget_manager.ledger.restore().agent_calls == 1
    assert session.disconnected is True


@pytest.mark.asyncio
async def test_given_cli_fallback_is_admitted_when_usage_unknown_then_blocks_later_calls(
    tmp_path,
):
    clock = FakeClock()
    session = FakeSession(clock, premium_requests=0.25, error=RuntimeError("SDK error"))
    flow = ReleaseFlow.__new__(ReleaseFlow)
    flow.local_path = tmp_path
    flow.config = SimpleNamespace(
        copilot=SimpleNamespace(model=None, timeout=10, fallback_to_cli=True)
    )
    flow.copilot_client = SimpleNamespace(create_session=AsyncMock(return_value=session))
    flow.budget_manager = create_manager(tmp_path, clock, max_agent_calls=2)
    fallback_result = {"files_changed": [], "summary": "done", "recommendations": "task"}
    flow._fallback_copilot_cli = AsyncMock(return_value=fallback_result)

    with pytest.raises(BudgetLimitError, match="fallback"):
        await flow.evaluate_and_implement("improve tests")

    flow._fallback_copilot_cli.assert_awaited_once()
    snapshot = flow.budget_manager.ledger.restore()
    assert snapshot.agent_calls == 2
    assert snapshot.usage_unknown is True
    assert session.disconnected is True
    with pytest.raises(BudgetLimitError, match="unknown usage"):
        await flow.budget_manager.send_and_wait(session, "next", timeout=10)


@pytest.mark.asyncio
async def test_given_operator_budget_denial_when_sending_then_preserves_stop_reason(
    tmp_path,
):
    config = ReleaseFlowConfig(
        repo="owner/repo",
        local_path=tmp_path,
        copilot=CopilotConfig(model="agent-model"),
        operator=OperatorConfig(enabled=True, model="operator-model"),
        budget=BudgetConfig(max_agent_calls=0),
    )
    manager = BudgetManager(
        config.budget,
        RunLedger("operator-budget", directory=tmp_path),
        clock=FakeClock(),
    )
    session = FakeSession(FakeClock(), premium_requests=0.1)
    operator = Operator(config, budget_manager=manager)
    operator._init_copilot = AsyncMock()
    operator.copilot_client = SimpleNamespace(create_session=AsyncMock(return_value=session))

    with pytest.raises(BudgetLimitError, match="max_agent_calls"):
        await operator._send_prompt("assess")

    assert session.send_calls == 0
    assert session.disconnected is True


@pytest.mark.asyncio
async def test_given_iteration_budget_exhausted_when_run_starts_then_reports_limit(tmp_path):
    flow = ReleaseFlow.__new__(ReleaseFlow)
    flow.run_id = "run"
    flow.config = SimpleNamespace(on_error=None, approval_mode="human")
    flow.budget_manager = create_manager(tmp_path, FakeClock(), max_iterations=0)
    flow.close_copilot = AsyncMock()
    flow.operator = None

    result = await flow.run_single_iteration("task")

    assert result["success"] is False
    assert result["budget_stop_reason"] == "max_iterations"
    assert "max_iterations" in result["error"]


@pytest.mark.asyncio
async def test_given_continuous_run_reaches_iteration_cap_then_reports_limit(tmp_path):
    manager = create_manager(tmp_path, FakeClock(), max_iterations=1)
    flow = ReleaseFlow.__new__(ReleaseFlow)
    flow.config = SimpleNamespace(
        repo="owner/repo",
        approval_mode="human",
        prompts=["task"],
        continuous=SimpleNamespace(
            max_iterations=5,
            delay_between_runs=0,
            stop_on_failure=False,
        ),
        on_iteration_start=None,
        on_iteration_end=None,
        operator=SimpleNamespace(update_prompts_after_run=False),
    )
    flow.budget_manager = manager
    flow.operator = None
    flow.run_id = "run"
    flow._print_summary = Mock()

    async def run_iteration(prompt, auto_merge=False):
        manager.begin_iteration()
        return {"prompt": prompt, "success": True}

    flow.run_single_iteration = run_iteration

    results = await flow.run_continuous()

    assert len(results) == 1
    assert results[0]["budget_stop_reason"] == "max_iterations"
