"""Fail-closed admission and usage accounting for agent calls."""

from __future__ import annotations

import asyncio
import json
import math
import threading
import time
import uuid
from types import MappingProxyType
from typing import Awaitable, Callable, Literal, Mapping, NoReturn, Protocol

from .config import BudgetConfig
from .ledger import BUDGET_LIMIT_FIELDS, LedgerSnapshot, RunLedger

PublicationAction = Literal["issue", "pull_request"]
PRIOR_BUDGET_CHECKPOINT = "prior_budget_baseline"
_UNSPECIFIED_BASELINE = float(0)


class BudgetLimitError(RuntimeError):
    """Raised when a configured limit prevents additional agent work.

    Args:
        limit_name: Budget field or fail-closed condition that stopped the call.
        message: User-facing explanation of why work was refused.
    """

    def __init__(self, limit_name: str, message: str) -> None:
        super().__init__(message)
        self.limit_name = limit_name


def unresolved_usage_error(snapshot: LedgerSnapshot) -> BudgetLimitError | None:
    """Explain why a run with unsettled usage cannot start another agent call."""
    if snapshot.pending_reservations:
        return BudgetLimitError(
            "incomplete_call",
            "Budget admission stopped: an incomplete call reservation remains "
            "in the ledger; usage cannot be safely determined.",
        )
    if snapshot.usage_unknown:
        return BudgetLimitError(
            "unknown_usage",
            "Budget admission stopped: unknown usage for premium requests; "
            "no further agent calls are allowed.",
        )
    return None


class AgentSession(Protocol):
    """Minimum Copilot session surface needed for budget tracking."""

    def on(self, handler: Callable[[object], None]) -> Callable[[], None]: ...

    async def send_and_wait(self, prompt: str, *, timeout: float) -> object: ...


class _UsageCapture:
    def __init__(self) -> None:
        self.reported_total: float | None = None
        self._user_cost: float | None = None
        self._invalid_user_cost = False

    def __call__(self, event: object) -> None:
        event_type = getattr(event, "type", None)
        kind = getattr(event_type, "value", event_type)
        data = getattr(event, "data", None)
        if kind == "session.usage_info":
            total = self._valid_cost(getattr(data, "total_premium_requests", None))
            if total is not None:
                self.reported_total = total
        elif kind == "assistant.usage" and getattr(data, "initiator", None) == "user":
            # The CLI's session total counts user-initiated requests, not follow-up tool turns.
            cost = self._valid_cost(getattr(data, "cost", None))
            if cost is None:
                self._invalid_user_cost = True
            else:
                total = (self._user_cost or 0.0) + cost
                if math.isfinite(total):
                    self._user_cost = total
                else:
                    self._invalid_user_cost = True

    @property
    def premium_requests(self) -> float | None:
        if self.reported_total is not None:
            return self.reported_total
        return None if self._invalid_user_cost else self._user_cost

    @staticmethod
    def _valid_cost(value: object) -> float | None:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        try:
            numeric_value = float(value)
        except OverflowError:
            return None
        return numeric_value if math.isfinite(numeric_value) and numeric_value >= 0 else None


class BudgetManager:
    """Reserve and settle each agent call against one run's budget.

    Args:
        config: Per-run limits for usage, calls, runtime, and iterations.
        ledger: Durable ledger shared by all agents in the run.
        clock: Monotonic clock used for elapsed runtime checks.
        attempt_started: Start time on ``clock`` if the caller began setup already.
        prior_premium_requests: Settled premium usage from earlier repair runs.
        prior_runtime_seconds: Active runtime from earlier repair runs.
    """

    PREMIUM_REQUEST_RESERVATION = 1.0

    def __init__(
        self,
        config: BudgetConfig,
        ledger: RunLedger,
        *,
        clock: Callable[[], float] = time.monotonic,
        attempt_started: float | None = None,
        prior_premium_requests: float = _UNSPECIFIED_BASELINE,
        prior_runtime_seconds: float = _UNSPECIFIED_BASELINE,
    ) -> None:
        """Create a manager and restore the run's elapsed-time baseline."""
        started = clock() if attempt_started is None else attempt_started
        snapshot = ledger.restore()
        requested = {name: getattr(config, name) for name in BUDGET_LIMIT_FIELDS}
        if snapshot.budget_limits is not None:
            requested = {
                name: min(value, snapshot.budget_limits[name]) for name, value in requested.items()
            }
        self._limits: Mapping[str, int] = MappingProxyType(requested)
        self._runtime_limit_seconds = self._limits["max_runtime_minutes"] * 60
        self.ledger = ledger
        self._clock = clock
        self._publication_lock = threading.Lock()
        stored = snapshot.checkpoints.get(PRIOR_BUDGET_CHECKPOINT)
        if stored is not None:
            try:
                baseline = json.loads(stored)
                if not isinstance(baseline, dict) or set(baseline) != {
                    "premium_requests",
                    "runtime_seconds",
                }:
                    raise ValueError("invalid baseline fields")
                prior_premium = _validate_baseline(baseline["premium_requests"])
                prior_runtime = _validate_baseline(baseline["runtime_seconds"])
            except (ValueError, TypeError, KeyError) as error:
                raise ValueError("Invalid persisted prior budget baseline") from error
            if (
                prior_premium_requests is not _UNSPECIFIED_BASELINE
                and _validate_baseline(prior_premium_requests) != prior_premium
            ) or (
                prior_runtime_seconds is not _UNSPECIFIED_BASELINE
                and _validate_baseline(prior_runtime_seconds) != prior_runtime
            ):
                raise ValueError("Prior budget baseline cannot change")
        else:
            prior_premium = _validate_baseline(prior_premium_requests)
            prior_runtime = _validate_baseline(prior_runtime_seconds)
        self._prior_premium_requests = prior_premium
        # Earlier attempts contribute recorded call time, not queue or approval waits.
        self._started_monotonic = started - max(0.0, snapshot.runtime_seconds) - prior_runtime
        ledger.record_budget_limits(self._limits)
        ledger.record_checkpoint(
            PRIOR_BUDGET_CHECKPOINT,
            json.dumps(
                {"premium_requests": prior_premium, "runtime_seconds": prior_runtime},
                sort_keys=True,
            ),
        )

    def reserve_publication(
        self, action: PublicationAction, *, reuse_unsent: str | None = None
    ) -> str:
        """Reserve one issue or pull request slot before calling GitHub.

        An unresolved reservation continues to count against its quota after
        restart. A caller that knows it has not sent the request can reuse the
        slot, but only if the existing count fits the current limit.
        """
        if action == "issue":
            limit_name = "max_issues"
            count_name = "issue_count"
        elif action == "pull_request":
            limit_name = "max_pull_requests"
            count_name = "pull_request_count"
        else:
            raise ValueError("action must be 'issue' or 'pull_request'")

        limit = self._limits[limit_name]
        with self._publication_lock:
            snapshot = self.ledger.restore()
            if reuse_unsent is not None and not any(
                reservation.reservation_id == reuse_unsent and reservation.action == action
                for reservation in snapshot.pending_publications
            ):
                raise ValueError(f"No matching {action} reservation to reuse")
            count = getattr(snapshot, count_name)
            requested_count = count if reuse_unsent is not None else count + 1
            if requested_count > limit:
                self.ledger.record_publication_refusal(
                    action=action,
                    configured_limit=limit,
                    observed_count=count,
                )
                raise BudgetLimitError(
                    limit_name,
                    f"Quota limit {limit_name} reached ({count} / {limit}); "
                    f"{action.replace('_', ' ')} creation was refused.",
                )

            if reuse_unsent is not None:
                return reuse_unsent
            reservation_id = uuid.uuid4().hex
            self.ledger.record_publication_reservation(
                action=action,
                reservation_id=reservation_id,
            )
            return reservation_id

    @property
    def clock(self) -> Callable[[], float]:
        """Return the monotonic clock used for runtime enforcement."""
        return self._clock

    @property
    def remaining_iterations(self) -> int:
        """Return the number of iterations still available in this run."""
        completed = self.ledger.restore().iteration_count
        return max(0, self._limits["max_iterations"] - completed)

    def remaining_runtime_seconds(self) -> float:
        """Return the remaining active runtime, or raise if it is exhausted."""
        return self._ensure_runtime(reservation_seconds=0)

    def runtime_deadline(self) -> float:
        """Return the absolute cutoff on ``clock``, or raise if already exhausted."""
        self._ensure_runtime(reservation_seconds=0)
        return self._started_monotonic + self._runtime_limit_seconds

    def begin_iteration(self) -> None:
        """Persist an iteration start after checking runtime and iteration caps."""
        snapshot = self.ledger.restore()
        if error := unresolved_usage_error(snapshot):
            raise error
        if snapshot.iteration_count + 1 > self._limits["max_iterations"]:
            raise BudgetLimitError(
                "max_iterations",
                "Budget limit max_iterations reached; no further iterations are allowed.",
            )
        self._ensure_runtime(reservation_seconds=0)
        self.ledger.record_iteration_start()

    async def send_and_wait(
        self,
        session: AgentSession,
        prompt: str,
        *,
        timeout: int | float,
    ) -> object:
        """Admit one SDK call, capture its billing events, and persist the result.

        A fixed 1.0 premium-request unit is reserved before each call. If the
        SDK does not report actual usage, the call is recorded as unknown and
        all later calls in the run are refused.

        Raises:
            BudgetLimitError: If admission fails or actual usage exceeds a limit.
            ValueError: If ``timeout`` is not a finite non-negative number.
            OSError: If the ledger cannot durably record admission or usage.
        """
        timeout = _validate_timeout(timeout)

        on = getattr(session, "on", None)
        if not callable(on):
            raise BudgetLimitError(
                "usage_tracking_unavailable",
                "Budget admission stopped: the SDK session cannot report usage events.",
            )

        usage = _UsageCapture()
        unsubscribe = on(usage)
        if not callable(unsubscribe):
            raise BudgetLimitError(
                "usage_tracking_unavailable",
                "Budget admission stopped: the SDK usage-event subscription cannot be removed.",
            )

        reservation_id: str | None = None
        call_started = 0.0
        try:
            snapshot = self.ledger.restore()
            self._ensure_admissible(snapshot, float(timeout))
            reservation_id = uuid.uuid4().hex
            self.ledger.record_reservation(
                reservation_id=reservation_id,
                premium_requests=self.PREMIUM_REQUEST_RESERVATION,
                agent_calls=1,
                runtime_seconds=float(timeout),
            )
            call_started = self._clock()
            try:
                response = await session.send_and_wait(prompt, timeout=timeout)
            except asyncio.CancelledError:
                self._settle_call(
                    reservation_id,
                    usage.reported_total,
                    call_started,
                    enforce_limits=False,
                )
                raise
            except Exception as error:
                self._settle_call(
                    reservation_id,
                    usage.reported_total,
                    call_started,
                    enforce_limits=False,
                )
                if usage.reported_total is None:
                    raise BudgetLimitError(
                        "unknown_usage",
                        "Budget admission stopped: the SDK call failed before "
                        "complete premium-request usage could be verified.",
                    ) from error
                raise

            self._settle_call(
                reservation_id,
                usage.premium_requests,
                call_started,
                enforce_limits=True,
            )
            return response
        finally:
            unsubscribe()

    async def run_unmeasured_call(
        self,
        call: Callable[[], Awaitable[object]],
        *,
        timeout: int | float,
    ) -> NoReturn:
        """Run an admitted fallback call and block later calls due to unknown usage.

        Raises:
            BudgetLimitError: If admission fails or the runtime limit is exceeded.
            ValueError: If ``timeout`` is not a finite non-negative number.
            OSError: If the ledger cannot durably record admission or usage.
        """
        timeout = _validate_timeout(timeout)
        snapshot = self.ledger.restore()
        self._ensure_admissible(snapshot, timeout)
        reservation_id = uuid.uuid4().hex
        self.ledger.record_reservation(
            reservation_id=reservation_id,
            premium_requests=self.PREMIUM_REQUEST_RESERVATION,
            agent_calls=1,
            runtime_seconds=timeout,
        )
        call_started = self._clock()
        try:
            await call()
        except asyncio.CancelledError:
            self.ledger.record_unknown_usage(
                reservation_id=reservation_id,
                agent_calls=1,
                runtime_seconds=max(0.0, self._clock() - call_started),
                reason="Fallback call has no premium-request usage telemetry",
            )
            raise
        except Exception as error:
            self.ledger.record_unknown_usage(
                reservation_id=reservation_id,
                agent_calls=1,
                runtime_seconds=max(0.0, self._clock() - call_started),
                reason="Fallback call has no premium-request usage telemetry",
            )
            raise BudgetLimitError(
                "unknown_usage",
                "Budget admission stopped: fallback usage cannot be determined.",
            ) from error

        self.ledger.record_unknown_usage(
            reservation_id=reservation_id,
            agent_calls=1,
            runtime_seconds=max(0.0, self._clock() - call_started),
            reason="Fallback call has no premium-request usage telemetry",
        )
        if self._clock() - self._started_monotonic > self._runtime_limit_seconds:
            raise BudgetLimitError(
                "max_runtime_minutes",
                "Budget limit max_runtime_minutes was exceeded during the fallback call.",
            )
        raise BudgetLimitError(
            "unknown_usage",
            "Budget admission stopped after fallback because premium-request usage "
            "cannot be determined.",
        )

    def _ensure_admissible(self, snapshot: LedgerSnapshot, timeout: float) -> None:
        if error := unresolved_usage_error(snapshot):
            raise error
        premium_limit = self._limits["max_premium_requests"]
        premium_used = self._prior_premium_requests + snapshot.premium_requests
        if premium_used + self.PREMIUM_REQUEST_RESERVATION > premium_limit:
            raise BudgetLimitError(
                "max_premium_requests",
                "Budget limit max_premium_requests would be exceeded by the "
                f"1.0-unit call reservation (used {premium_used:g}, "
                f"limit {premium_limit}).",
            )
        call_limit = self._limits["max_agent_calls"]
        if snapshot.agent_calls + 1 > call_limit:
            raise BudgetLimitError(
                "max_agent_calls",
                "Budget limit max_agent_calls would be exceeded by the next call "
                f"(used {snapshot.agent_calls}, limit {call_limit}).",
            )
        self._ensure_runtime(reservation_seconds=timeout)

    def _ensure_runtime(self, *, reservation_seconds: float) -> float:
        limit_seconds = self._runtime_limit_seconds
        elapsed_seconds = max(0.0, self._clock() - self._started_monotonic)
        if (
            limit_seconds <= 0
            or elapsed_seconds >= limit_seconds
            or elapsed_seconds + reservation_seconds > limit_seconds
        ):
            remaining_seconds = max(0.0, limit_seconds - elapsed_seconds)
            raise BudgetLimitError(
                "max_runtime_minutes",
                "Budget limit max_runtime_minutes would be exceeded "
                f"(elapsed {elapsed_seconds:.1f}s, reserved "
                f"{reservation_seconds:.1f}s, remaining {remaining_seconds:.1f}s).",
            )
        return limit_seconds - elapsed_seconds

    def _settle_call(
        self,
        reservation_id: str,
        premium_requests: float | None,
        call_started: float,
        *,
        enforce_limits: bool,
    ) -> None:
        runtime_seconds = max(0.0, self._clock() - call_started)
        if premium_requests is None:
            self.ledger.record_unknown_usage(
                reservation_id=reservation_id,
                agent_calls=1,
                runtime_seconds=runtime_seconds,
                reason="SDK did not provide complete, valid premium-request billing data",
            )
            if enforce_limits:
                raise BudgetLimitError(
                    "unknown_usage",
                    "Budget admission stopped: unknown usage; the SDK call completed "
                    "without reporting premium-request usage.",
                )
            return

        self.ledger.record_call_usage(
            reservation_id=reservation_id,
            premium_requests=premium_requests,
            agent_calls=1,
            runtime_seconds=runtime_seconds,
        )
        if not enforce_limits:
            return

        snapshot = self.ledger.restore()
        premium_limit = self._limits["max_premium_requests"]
        premium_used = self._prior_premium_requests + snapshot.premium_requests
        if premium_used >= premium_limit:
            raise BudgetLimitError(
                "max_premium_requests",
                "Budget limit max_premium_requests was exhausted by actual SDK usage "
                f"({premium_used:g} / {premium_limit}).",
            )
        call_limit = self._limits["max_agent_calls"]
        if snapshot.agent_calls >= call_limit:
            raise BudgetLimitError(
                "max_agent_calls",
                "Budget limit max_agent_calls was exhausted by the completed call "
                f"({snapshot.agent_calls} / {call_limit}).",
            )
        if self._clock() - self._started_monotonic >= self._runtime_limit_seconds:
            raise BudgetLimitError(
                "max_runtime_minutes",
                "Budget limit max_runtime_minutes was exhausted during the agent call.",
            )


def _validate_timeout(timeout: int | float) -> float:
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
        raise ValueError("timeout must be a non-negative finite number")
    try:
        numeric_timeout = float(timeout)
    except OverflowError as error:
        raise ValueError("timeout must be a non-negative finite number") from error
    if not math.isfinite(numeric_timeout) or numeric_timeout < 0:
        raise ValueError("timeout must be a non-negative finite number")
    return numeric_timeout


def _validate_baseline(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("Prior budget baseline must be a non-negative finite number")
    try:
        number = float(value)
    except OverflowError as error:
        raise ValueError("Prior budget baseline must be a non-negative finite number") from error
    if not math.isfinite(number) or number < 0:
        raise ValueError("Prior budget baseline must be a non-negative finite number")
    return number
