"""Append-only per-run JSON Lines ledger for usage and external actions."""

from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import threading
from contextlib import closing, contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Mapping, cast

SCHEMA_VERSION = 1
_RUN_ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}\Z")
_EVENT_TYPES = {
    "budget_limits",
    "iteration_started",
    "usage",
    "reservation",
    "call_usage",
    "usage_unknown",
    "usage_verified",
    "issue_created",
    "pull_request_created",
    "publication_reserved",
    "publication_created",
    "publication_released",
    "publication_refused",
    "approval",
    "checkpoint",
    "pr_attempt_not_sent",
    "harness_loaded",
    "harness_load_failed",
    "spec_activity",
    "onboarding",
    "file_check",
    "blocker",
    "decision",
    "decision_outcome",
    "blocker_resolved",
}
BUDGET_LIMIT_FIELDS = frozenset(
    {
        "max_premium_requests",
        "max_agent_calls",
        "max_runtime_minutes",
        "max_iterations",
        "max_issues",
        "max_pull_requests",
    }
)
FILE_TYPES = frozenset({"file", "symlink", "submodule", "special file"})
SESSION_ROLES = ("spec", "implement", "review")
# Role-scoped model kinds ("model:spec") survive iteration starts so every session stays visible.
SPEC_ACTIVITY_KINDS = frozenset(
    {"step", "requested_model", "model", "agent", "phase", "actor"}
    | {f"{kind}:{role}" for kind in ("requested_model", "model") for role in SESSION_ROLES}
)
ONBOARDING_STAGES = frozenset(
    {"assessment", "loop_start", "onboarding", "backlog", "cycle_start",
     "delivery", "reassessment", "stop"}
)


class LedgerCorruptionError(ValueError):
    """Raised when a ledger cannot be safely restored."""


@dataclass(frozen=True)
class OnboardingRecord:
    """One onboarding loop stage: the cycle it ran in and the IDs it touched."""

    stage: str
    cycle: int
    items: tuple[str, ...]
    invocation: str = ""


@dataclass(frozen=True)
class BlockerRecord:
    """A durable record of a condition requiring an explicit resolution."""

    identifier: str
    kind: str
    stage: str
    reason: str
    requirements: tuple[str, ...]
    evidence: tuple[str, ...]
    options: tuple[str, ...]
    recommended: str
    tree: str
    status: str = "open"
    timestamp: str = ""
    sequence: int = 0


@dataclass(frozen=True)
class DecisionRecord:
    """A durable, write-ahead record of an action selected for a blocker."""

    identifier: str
    blocker: str
    action: str
    actor: str
    reason: str
    policy: str
    tree: str
    evidence: tuple[str, ...]
    budget: dict[str, float]
    outcome: str = "pending"
    result: str = ""
    timestamp: str = ""
    sequence: int = 0
    completed_at: str = ""


@dataclass(frozen=True)
class ApprovalRecord:
    """A persisted approval decision."""

    action: str
    approved: bool
    actor: str


@dataclass(frozen=True)
class HarnessLoadRecord:
    """Harness assets loaded for a session, or the reason loading failed."""

    plugin_path: str
    agents: tuple[str, ...] = ()
    skills: tuple[str, ...] = ()
    failure_reason: str | None = None


@dataclass(frozen=True)
class CallReservation:
    """Persisted allowance held while an agent call is in flight."""

    reservation_id: str
    premium_requests: float
    agent_calls: int
    runtime_seconds: float


@dataclass(frozen=True)
class PublicationReservation:
    """Persisted quota held while an issue or pull request is being created."""

    reservation_id: str
    action: str


@dataclass(frozen=True)
class LedgerSnapshot:
    """Aggregated state restored from a run ledger."""

    premium_requests: float = 0.0
    agent_calls: int = 0
    runtime_seconds: float = 0.0
    issue_ids: tuple[str, ...] = ()
    pull_request_ids: tuple[str, ...] = ()
    pending_publications: tuple[PublicationReservation, ...] = ()
    approvals: tuple[ApprovalRecord, ...] = ()
    blockers: tuple[BlockerRecord, ...] = ()
    decisions: tuple[DecisionRecord, ...] = ()
    harness_loads: tuple[HarnessLoadRecord, ...] = ()
    pending_reservations: tuple[CallReservation, ...] = ()
    usage_unknown: bool = False
    unknown_usage_reasons: dict[str, str] = field(default_factory=dict)
    first_event_timestamp: str | None = None
    iteration_count: int = 0
    checkpoints: dict[str, str] = field(default_factory=dict)
    spec_activity: dict[str, str] = field(default_factory=dict)
    recent_spec_activity: tuple[str, ...] = ()
    onboarding: tuple[OnboardingRecord, ...] = ()
    file_check: dict[str, object] | None = None
    """Latest publication file check: the tree, its byte limit and the files it refused."""
    budget_limits: dict[str, int] | None = None
    """Lowest recorded limit per budget field, or None for a legacy ledger."""

    @property
    def issue_count(self) -> int:
        """Return created issues plus unresolved issue reservations."""
        return len(self.issue_ids) + sum(
            reservation.action == "issue" for reservation in self.pending_publications
        )

    @property
    def pull_request_count(self) -> int:
        """Return created pull requests plus unresolved reservations."""
        return len(self.pull_request_ids) + sum(
            reservation.action == "pull_request" for reservation in self.pending_publications
        )


@dataclass(frozen=True)
class _LedgerEvent:
    sequence: int
    timestamp: str
    event_type: str
    payload: dict[str, object]


class RunLedger:
    """Persist run usage and decisions to an append-only JSONL file.

    Args:
        run_id: Stable identifier used to resume the same run.
        directory: Directory containing run ledgers; defaults to
            ``.release-flow``.

    Raises:
        ValueError: If ``run_id`` is not a safe filename component.
        LedgerCorruptionError: If an existing ledger contains invalid data.
    """

    def __init__(self, run_id: str, *, directory: Path = Path(".release-flow")) -> None:
        if not isinstance(run_id, str) or not _RUN_ID_PATTERN.fullmatch(run_id):
            raise ValueError("run_id must be 1-128 letters, digits, underscores, or hyphens")

        self.run_id = run_id
        self.path = Path(directory) / f"{run_id}.jsonl"
        self._lock = threading.RLock()
        self._events_locked = False
        self._write_failed = False
        self._events: list[_LedgerEvent] = []
        if self.path.exists():
            with self._lifecycle_lock():
                pass

    def record_budget_limits(self, limits: Mapping[str, int]) -> None:
        """Record effective limits on start or when configuration changes on resume."""
        payload: dict[str, object] = dict(limits)
        _validate_payload("budget_limits", payload, self.path, len(self._events) + 1)
        with self._lifecycle_lock():
            previous = next(
                (event for event in reversed(self._events) if event.event_type == "budget_limits"),
                None,
            )
            if previous is None or previous.payload != payload:
                self._append_locked("budget_limits", payload)

    def record_usage(
        self,
        *,
        premium_requests: int | float,
        agent_calls: int,
        runtime_seconds: int | float,
    ) -> None:
        """Append usage totals for an action before the controller continues.

        Args:
            premium_requests: Premium requests consumed by the action.
            agent_calls: Agent calls consumed by the action.
            runtime_seconds: Runtime consumed by the action, in seconds.

        Raises:
            ValueError: If a usage value is negative or has an invalid type.
            OSError: If the ledger cannot be durably appended.
        """
        if not _is_nonnegative_number(premium_requests):
            raise ValueError("premium_requests must be a non-negative finite number")
        _validate_nonnegative_int("agent_calls", agent_calls)
        if not _is_nonnegative_number(runtime_seconds):
            raise ValueError("runtime_seconds must be a non-negative finite number")

        self._append(
            "usage",
            {
                "premium_requests": premium_requests,
                "agent_calls": agent_calls,
                "runtime_seconds": runtime_seconds,
            },
        )

    def record_iteration_start(self) -> None:
        """Persist the start of one bounded release-flow iteration."""
        self._append("iteration_started", {})

    def record_reservation(
        self,
        *,
        reservation_id: str,
        premium_requests: int | float,
        agent_calls: int,
        runtime_seconds: int | float,
    ) -> None:
        """Persist a call reservation before invoking the agent.

        Args:
            reservation_id: Unique identifier used to settle the reservation.
            premium_requests: Premium-request units held for the call.
            agent_calls: Agent calls held for the reservation.
            runtime_seconds: Runtime held for the call, in seconds.

        Raises:
            ValueError: If the reservation fields are invalid or its identifier
                has already been used.
            OSError: If the reservation cannot be durably appended.
        """
        _validate_nonempty_text("reservation_id", reservation_id)
        _validate_usage_values(premium_requests, agent_calls, runtime_seconds)
        reservation_id = reservation_id.strip()

        with self._lifecycle_lock():
            if any(
                event.event_type == "reservation"
                and event.payload["reservation_id"] == reservation_id
                for event in self._events
            ):
                raise ValueError(f"reservation_id already recorded: {reservation_id}")
            self._append_locked(
                "reservation",
                {
                    "reservation_id": reservation_id,
                    "premium_requests": premium_requests,
                    "agent_calls": agent_calls,
                    "runtime_seconds": runtime_seconds,
                },
            )

    def record_call_usage(
        self,
        *,
        reservation_id: str,
        premium_requests: int | float,
        agent_calls: int,
        runtime_seconds: int | float,
    ) -> None:
        """Settle a persisted reservation with measured usage."""
        self._record_reservation_result(
            "call_usage",
            reservation_id,
            {
                "reservation_id": reservation_id,
                "premium_requests": premium_requests,
                "agent_calls": agent_calls,
                "runtime_seconds": runtime_seconds,
            },
        )

    def record_unknown_usage(
        self,
        *,
        reservation_id: str,
        agent_calls: int,
        runtime_seconds: int | float,
        reason: str,
    ) -> None:
        """Settle a reservation when premium-request usage is unavailable."""
        _validate_nonnegative_int("agent_calls", agent_calls)
        _validate_nonnegative_number_value("runtime_seconds", runtime_seconds)
        _validate_nonempty_text("reason", reason)
        self._record_reservation_result(
            "usage_unknown",
            reservation_id,
            {
                "reservation_id": reservation_id,
                "agent_calls": agent_calls,
                "runtime_seconds": runtime_seconds,
                "reason": reason.strip(),
            },
        )

    def record_issue(self, issue_id: str) -> None:
        """Persist a created issue identifier before taking another action."""
        self._record_identifier("issue_created", issue_id)

    def verify_usage(self, reservation_id: str, premium_requests: float, evidence: str) -> None:
        """Append operator-verified spend without counting the call or runtime twice."""
        _validate_nonnegative_number_value("premium_requests", premium_requests)
        _validate_nonempty_text("evidence", evidence)
        with self._lifecycle_lock():
            if reservation_id not in self.restore().unknown_usage_reasons:
                raise ValueError("This call has no unresolved usage to verify.")
            self._append_locked(
                "usage_verified",
                {
                    "reservation_id": reservation_id,
                    "premium_requests": premium_requests,
                    "evidence": evidence.strip(),
                },
            )

    def record_pull_request(self, pull_request_id: str) -> None:
        """Persist a created pull request identifier before taking another action."""
        self._record_identifier("pull_request_created", pull_request_id)

    def record_publication_reservation(self, *, action: str, reservation_id: str) -> None:
        """Persist a quota reservation before requesting an external publication."""
        _validate_publication_action(action)
        _validate_nonempty_text("reservation_id", reservation_id)
        reservation_id = reservation_id.strip()
        with self._lifecycle_lock():
            if any(
                event.event_type == "publication_reserved"
                and event.payload["reservation_id"] == reservation_id
                for event in self._events
            ):
                raise ValueError(f"publication reservation already recorded: {reservation_id}")
            self._append_locked(
                "publication_reserved",
                {"action": action, "reservation_id": reservation_id},
            )

    def record_publication_created(
        self, *, action: str, reservation_id: str, identifier: str
    ) -> None:
        """Settle a publication reservation with the created GitHub identifier."""
        _validate_publication_action(action)
        _validate_nonempty_text("reservation_id", reservation_id)
        _validate_nonempty_text("identifier", identifier)
        reservation_id = reservation_id.strip()
        identifier = identifier.strip()
        with self._lifecycle_lock():
            self._ensure_pending_publication(action, reservation_id)
            identifier_event = "issue_created" if action == "issue" else "pull_request_created"
            if any(
                (event.event_type == identifier_event and event.payload["identifier"] == identifier)
                or (
                    event.event_type == "publication_created"
                    and event.payload["action"] == action
                    and event.payload["identifier"] == identifier
                )
                for event in self._events
            ):
                raise ValueError(f"{identifier_event} identifier already recorded: {identifier}")
            self._append_locked(
                "publication_created",
                {
                    "action": action,
                    "reservation_id": reservation_id,
                    "identifier": identifier,
                },
            )

    def release_publication_reservation(
        self, *, action: str, reservation_id: str, reason: str
    ) -> None:
        """Release quota only when the external service confirms no creation."""
        _validate_publication_action(action)
        _validate_nonempty_text("reservation_id", reservation_id)
        _validate_nonempty_text("reason", reason)
        reservation_id = reservation_id.strip()
        with self._lifecycle_lock():
            self._ensure_pending_publication(action, reservation_id)
            self._append_locked(
                "publication_released",
                {
                    "action": action,
                    "reservation_id": reservation_id,
                    "reason": reason.strip(),
                },
            )

    def record_publication_refusal(
        self, *, action: str, configured_limit: int, observed_count: int
    ) -> None:
        """Record a publication refused because its configured quota is exhausted."""
        _validate_publication_action(action)
        _validate_nonnegative_int("configured_limit", configured_limit)
        _validate_nonnegative_int("observed_count", observed_count)
        if observed_count < configured_limit:
            raise ValueError("observed_count must meet or exceed configured_limit")
        self._append(
            "publication_refused",
            {
                "action": action,
                "configured_limit": configured_limit,
                "observed_count": observed_count,
            },
        )

    def record_approval(self, *, action: str, approved: bool, actor: str) -> None:
        """Persist an approval or rejection decision.

        Args:
            action: External action covered by the decision.
            approved: Whether the action was approved.
            actor: Identity of the decision-maker.

        Raises:
            ValueError: If any field is invalid.
            OSError: If the ledger cannot be durably appended.
        """
        _validate_nonempty_text("action", action)
        _validate_nonempty_text("actor", actor)
        if type(approved) is not bool:
            raise ValueError("approved must be a boolean")

        self._append(
            "approval",
            {"action": action.strip(), "approved": approved, "actor": actor.strip()},
        )

    def record_blocker(
        self,
        *,
        identifier: str,
        kind: str,
        stage: str,
        reason: str,
        requirements: tuple[str, ...] = (),
        evidence: tuple[str, ...] = (),
        options: tuple[str, ...] = (),
        recommended: str = "",
        tree: str = "",
    ) -> BlockerRecord:
        """Durably record a blocker before requesting or taking a resolution action."""
        payload = _blocker_payload(
            identifier=identifier,
            kind=kind,
            stage=stage,
            reason=reason,
            requirements=requirements,
            evidence=evidence,
            options=options,
            recommended=recommended,
            tree=tree,
        )
        _validate_payload("blocker", payload, self.path, len(self._events) + 1)
        with self._lifecycle_lock():
            blockers, _ = _project_lifecycle(self._events, self.path)
            existing = blockers.get(identifier.strip())
            if existing is not None:
                previous = next(
                    event.payload
                    for event in self._events
                    if event.event_type == "blocker"
                    and event.payload["identifier"] == identifier.strip()
                )
                if previous == payload:
                    return existing
                raise ValueError(f"blocker identifier already recorded with different data: {identifier}")
            self._append_locked("blocker", payload)
            event = self._events[-1]
            return _blocker_record(event)

    def record_decision(
        self,
        *,
        identifier: str,
        blocker: str = "",
        action: str,
        actor: str,
        reason: str,
        policy: str,
        tree: str = "",
        evidence: tuple[str, ...] = (),
        budget: dict[str, float],
    ) -> DecisionRecord:
        """Durably record a selected action before it is performed."""
        payload = _decision_payload(
            identifier=identifier,
            blocker=blocker,
            action=action,
            actor=actor,
            reason=reason,
            policy=policy,
            tree=tree,
            evidence=evidence,
            budget=budget,
        )
        _validate_payload("decision", payload, self.path, len(self._events) + 1)
        with self._lifecycle_lock():
            blockers, decisions = _project_lifecycle(self._events, self.path)
            existing = decisions.get(identifier.strip())
            if existing is not None:
                previous = next(
                    event.payload
                    for event in self._events
                    if event.event_type == "decision"
                    and event.payload["identifier"] == identifier.strip()
                )
                if previous == payload:
                    return existing
                raise ValueError(f"decision identifier already recorded with different data: {identifier}")
            _validate_decision_reference(payload, blockers)
            if payload["blocker"] and any(
                decision.blocker == payload["blocker"] and decision.outcome == "pending"
                for decision in decisions.values()
            ):
                raise ValueError(f"blocker already has a pending decision: {blocker}")
            self._append_locked("decision", payload)
            return _decision_record(self._events[-1])

    def record_decision_outcome(self, identifier: str, *, outcome: str, result: str) -> None:
        """Persist the terminal outcome of a previously recorded decision."""
        if not isinstance(outcome, str) or outcome not in {"completed", "failed"}:
            raise ValueError("outcome must be 'completed' or 'failed'")
        if not isinstance(identifier, str) or not identifier.strip():
            raise ValueError("identifier must be non-empty text")
        if not isinstance(result, str):
            raise ValueError("result must be text")
        with self._lifecycle_lock():
            _, decisions = _project_lifecycle(self._events, self.path)
            decision = decisions.get(identifier.strip())
            if decision is None:
                raise ValueError(f"unknown decision: {identifier}")
            if decision.outcome != "pending":
                if decision.outcome == outcome and decision.result == result:
                    return
                raise ValueError(f"decision already has a conflicting terminal outcome: {identifier}")
            self._append_locked(
                "decision_outcome",
                {"identifier": identifier.strip(), "outcome": outcome, "result": result},
            )

    def resolve_blocker(self, identifier: str, *, status: str = "resolved") -> None:
        """Resolve or reject an open blocker after its decisions have completed."""
        if not isinstance(status, str) or status not in {"resolved", "rejected"}:
            raise ValueError("status must be 'resolved' or 'rejected'")
        if not isinstance(identifier, str) or not identifier.strip():
            raise ValueError("identifier must be non-empty text")
        with self._lifecycle_lock():
            blockers, decisions = _project_lifecycle(self._events, self.path)
            blocker = blockers.get(identifier.strip())
            if blocker is None:
                raise ValueError(f"unknown blocker: {identifier}")
            if blocker.status != "open":
                if blocker.status == status:
                    return
                raise ValueError(f"blocker already has a conflicting terminal status: {identifier}")
            if any(
                decision.blocker == identifier.strip() and decision.outcome == "pending"
                for decision in decisions.values()
            ):
                raise ValueError(f"blocker has pending decisions: {identifier}")
            self._append_locked(
                "blocker_resolved", {"identifier": identifier.strip(), "status": status}
            )

    @contextmanager
    def _lifecycle_lock(self) -> Iterator[None]:
        """Refresh state and serialize every read/check/append across writers."""
        with self._lock:
            if self._events_locked:
                yield
                return
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as lock_file:
                if os.name == "nt":
                    import msvcrt

                    # Keep the byte-range lock outside the append region.
                    lock_file.seek(1 << 60)
                    msvcrt.locking(lock_file.fileno(), msvcrt.LK_LOCK, 1)  # type: ignore[attr-defined]
                else:
                    import fcntl

                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
                try:
                    self._events = self._read_events()
                    self._events_locked = True
                    yield
                finally:
                    self._events_locked = False
                    if os.name == "nt":
                        lock_file.seek(1 << 60)
                        msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)  # type: ignore[attr-defined]
                    else:
                        fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)

    def record_spec_activity(self, kind: str, label: str) -> None:
        """Record a change in display metadata, not SDK message or tool content."""
        label = " ".join(label.split())[:160]
        with self._lifecycle_lock():
            if self.restore().spec_activity.get(kind) != label:
                self._append_locked("spec_activity", {"kind": kind, "label": label})

    def record_onboarding(self, event: Mapping[str, object]) -> None:
        """Record one onboarding loop stage with its cycle and finding or run IDs."""
        payload = {
            "stage": event["stage"],
            "cycle": event["cycle"],
            "items": list(event["items"]),  # type: ignore[call-overload]
        }
        if "invocation" in event:
            payload["invocation"] = event["invocation"]
        _validate_payload("onboarding", payload, self.path, 0)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # A target's ledger can also be written by a separate read-only assessment.
        with self._lifecycle_lock(), closing(
            sqlite3.connect(self.path.parent / "onboarding-ledger-lock.sqlite3")
        ) as lock, lock:
            lock.execute("BEGIN IMMEDIATE")
            self._events = self._read_events()
            self._append_locked("onboarding", payload)

    def record_checkpoint(self, name: str, value: str) -> None:
        """Persist immutable recovery evidence before acting on it."""
        _validate_nonempty_text("checkpoint name", name)
        _validate_nonempty_text("checkpoint value", value)
        with self._lifecycle_lock():
            existing = self.restore().checkpoints.get(name)
            if existing is None:
                self._append_locked("checkpoint", {"name": name, "value": value})
            elif existing != value:
                raise ValueError(f"Run checkpoint {name!r} cannot change")

    def record_pr_attempt_not_sent(self, reservation_id: str) -> None:
        """Close a write-ahead PR marker only when the request was never invoked."""
        with self._lifecycle_lock():
            if self.restore().checkpoints.get("pr_attempted") != reservation_id:
                raise ValueError("No matching PR attempt to mark as not sent")
            self._append_locked("pr_attempt_not_sent", {"reservation_id": reservation_id})

    def record_file_check(self, tree: str, limit: int, files: list[dict[str, object]]) -> None:
        """Record the latest publication file check; an empty list means it passed."""
        payload = {"tree": tree, "limit": limit, "files": files}
        if not _is_file_check(payload):
            raise ValueError("Invalid file check")
        self._append("file_check", payload)

    def record_harness_loaded(
        self,
        *,
        plugin_path: str,
        agents: tuple[str, ...] | list[str],
        skills: tuple[str, ...] | list[str],
    ) -> None:
        """Persist the Harness assets attached to a Copilot SDK session."""
        _validate_nonempty_text("plugin_path", plugin_path)
        if not _is_nonempty_text_list(agents) or not _is_nonempty_text_list(skills):
            raise ValueError("agents and skills must be non-empty sequences of non-empty text")
        self._append(
            "harness_loaded",
            {
                "plugin_path": plugin_path.strip(),
                "agents": [agent.strip() for agent in agents],
                "skills": [skill.strip() for skill in skills],
            },
        )

    def record_harness_load_failed(self, *, plugin_path: str, reason: str) -> None:
        """Persist why a configured Harness plugin could not be loaded."""
        _validate_nonempty_text("plugin_path", plugin_path)
        _validate_nonempty_text("reason", reason)
        self._append(
            "harness_load_failed",
            {"plugin_path": plugin_path.strip(), "reason": reason.strip()},
        )

    def restore(self) -> LedgerSnapshot:
        """Aggregate persisted events into state suitable for resuming a run."""
        with self._lifecycle_lock():
            return self._restore_locked()

    def _restore_locked(self) -> LedgerSnapshot:
        blockers, decisions = _project_lifecycle(self._events, self.path)
        premium_requests = 0.0
        agent_calls = 0
        runtime_seconds = 0.0
        issue_ids: list[str] = []
        pull_request_ids: list[str] = []
        pending_publications: dict[str, PublicationReservation] = {}
        publication_reservation_ids: set[str] = set()
        approvals: list[ApprovalRecord] = []
        checkpoints: dict[str, str] = {}
        harness_loads: list[HarnessLoadRecord] = []
        pending_reservations: dict[str, CallReservation] = {}
        reservation_ids: set[str] = set()
        unknown_usage_reasons: dict[str, str] = {}
        iteration_count = 0
        spec_activity: dict[str, str] = {}
        recent_spec_activity: list[str] = []
        onboarding: list[OnboardingRecord] = []
        file_check: dict[str, object] | None = None
        budget_limits: dict[str, int] | None = None

        for event in self._events:
            if event.event_type == "budget_limits":
                limits = {name: _payload_int(event.payload, name) for name in event.payload}
                if budget_limits is None:
                    budget_limits = limits
                else:
                    budget_limits = {
                        name: min(budget_limits[name], limit) for name, limit in limits.items()
                    }
            elif event.event_type == "iteration_started":
                iteration_count += 1
                spec_activity = {k: v for k, v in spec_activity.items() if ":" in k}
                recent_spec_activity.clear()
            elif event.event_type == "onboarding":
                onboarding.append(
                    OnboardingRecord(
                        str(event.payload["stage"]),
                        int(event.payload["cycle"]),  # type: ignore[call-overload]
                        tuple(event.payload["items"]),  # type: ignore[arg-type]
                        str(event.payload.get("invocation", "")),
                    )
                )
            elif event.event_type == "file_check":
                file_check = dict(event.payload)
            elif event.event_type == "spec_activity":
                kind = _payload_text(event.payload, "kind")
                label = _payload_text(event.payload, "label")
                spec_activity[kind] = label
                recent_spec_activity = [*recent_spec_activity[-5:], label]
            elif event.event_type == "usage":
                premium_requests += _payload_number(event.payload, "premium_requests")
                agent_calls += _payload_int(event.payload, "agent_calls")
                runtime_seconds += _payload_number(event.payload, "runtime_seconds")
            elif event.event_type == "reservation":
                reservation_id = _payload_text(event.payload, "reservation_id")
                if reservation_id in reservation_ids:
                    raise LedgerCorruptionError(
                        f"{self.path}: reservation identifier is duplicated"
                    )
                reservation_ids.add(reservation_id)
                pending_reservations[reservation_id] = CallReservation(
                    reservation_id=reservation_id,
                    premium_requests=_payload_number(event.payload, "premium_requests"),
                    agent_calls=_payload_int(event.payload, "agent_calls"),
                    runtime_seconds=_payload_number(event.payload, "runtime_seconds"),
                )
            elif event.event_type == "call_usage":
                reservation_id = _payload_text(event.payload, "reservation_id")
                if reservation_id not in pending_reservations:
                    raise LedgerCorruptionError(
                        f"{self.path}: call usage has no pending reservation"
                    )
                del pending_reservations[reservation_id]
                premium_requests += _payload_number(event.payload, "premium_requests")
                agent_calls += _payload_int(event.payload, "agent_calls")
                runtime_seconds += _payload_number(event.payload, "runtime_seconds")
            elif event.event_type == "usage_unknown":
                reservation_id = _payload_text(event.payload, "reservation_id")
                if reservation_id not in pending_reservations:
                    raise LedgerCorruptionError(
                        f"{self.path}: unknown usage has no pending reservation"
                    )
                del pending_reservations[reservation_id]
                agent_calls += _payload_int(event.payload, "agent_calls")
                runtime_seconds += _payload_number(event.payload, "runtime_seconds")
                unknown_usage_reasons[reservation_id] = _payload_text(event.payload, "reason")
            elif event.event_type == "usage_verified":
                reservation_id = _payload_text(event.payload, "reservation_id")
                if reservation_id not in unknown_usage_reasons:
                    raise LedgerCorruptionError(f"{self.path}: verified usage has no unknown call")
                del unknown_usage_reasons[reservation_id]
                premium_requests += _payload_number(event.payload, "premium_requests")
            elif event.event_type == "issue_created":
                issue_ids.append(_payload_text(event.payload, "identifier"))
            elif event.event_type == "pull_request_created":
                pull_request_ids.append(_payload_text(event.payload, "identifier"))
            elif event.event_type == "publication_reserved":
                reservation_id = _payload_text(event.payload, "reservation_id")
                if reservation_id in publication_reservation_ids:
                    raise LedgerCorruptionError(
                        f"{self.path}: publication reservation identifier is duplicated"
                    )
                publication_reservation_ids.add(reservation_id)
                pending_publications[reservation_id] = PublicationReservation(
                    reservation_id=reservation_id,
                    action=_payload_text(event.payload, "action"),
                )
            elif event.event_type == "publication_created":
                self._settle_publication(
                    event,
                    pending_publications,
                    issue_ids,
                    pull_request_ids,
                )
            elif event.event_type == "publication_released":
                self._release_publication(event, pending_publications)
            elif event.event_type == "publication_refused":
                continue
            elif event.event_type == "harness_loaded":
                harness_loads.append(
                    HarnessLoadRecord(
                        plugin_path=_payload_text(event.payload, "plugin_path"),
                        agents=tuple(_payload_text_list(event.payload, "agents")),
                        skills=tuple(_payload_text_list(event.payload, "skills")),
                    )
                )
            elif event.event_type == "harness_load_failed":
                harness_loads.append(
                    HarnessLoadRecord(
                        plugin_path=_payload_text(event.payload, "plugin_path"),
                        failure_reason=_payload_text(event.payload, "reason"),
                    )
                )
            elif event.event_type == "approval":
                approvals.append(
                    ApprovalRecord(
                        action=_payload_text(event.payload, "action"),
                        approved=_payload_bool(event.payload, "approved"),
                        actor=_payload_text(event.payload, "actor"),
                    )
                )
            elif event.event_type == "checkpoint":
                name = _payload_text(event.payload, "name")
                if name in checkpoints:
                    raise LedgerCorruptionError(f"{self.path}: checkpoint {name!r} is duplicated")
                checkpoints[name] = _payload_text(event.payload, "value")
            elif event.event_type == "pr_attempt_not_sent":
                reservation_id = _payload_text(event.payload, "reservation_id")
                if checkpoints.get("pr_attempted") != reservation_id:
                    raise LedgerCorruptionError(f"{self.path}: no matching unsent PR attempt")
                del checkpoints["pr_attempted"]

        return LedgerSnapshot(
            premium_requests=premium_requests,
            agent_calls=agent_calls,
            runtime_seconds=runtime_seconds,
            issue_ids=tuple(issue_ids),
            pull_request_ids=tuple(pull_request_ids),
            pending_publications=tuple(pending_publications.values()),
            approvals=tuple(approvals),
            blockers=tuple(blockers.values()),
            decisions=tuple(decisions.values()),
            harness_loads=tuple(harness_loads),
            pending_reservations=tuple(pending_reservations.values()),
            usage_unknown=bool(unknown_usage_reasons),
            unknown_usage_reasons=unknown_usage_reasons,
            first_event_timestamp=self._events[0].timestamp if self._events else None,
            iteration_count=iteration_count,
            checkpoints=checkpoints,
            spec_activity=spec_activity,
            recent_spec_activity=tuple(recent_spec_activity),
            onboarding=tuple(onboarding),
            file_check=file_check,
            budget_limits=budget_limits,
        )

    def _ensure_pending_publication(self, action: str, reservation_id: str) -> None:
        pending_action: str | None = None
        for event in self._events:
            if event.event_type == "publication_reserved":
                if event.payload["reservation_id"] == reservation_id:
                    pending_action = _payload_text(event.payload, "action")
            elif event.event_type in {"publication_created", "publication_released"}:
                if event.payload["reservation_id"] == reservation_id:
                    pending_action = None
        if pending_action != action:
            raise ValueError(f"no pending {action} publication reservation: {reservation_id}")

    def _settle_publication(
        self,
        event: _LedgerEvent,
        pending_publications: dict[str, PublicationReservation],
        issue_ids: list[str],
        pull_request_ids: list[str],
    ) -> None:
        reservation_id = _payload_text(event.payload, "reservation_id")
        action = _payload_text(event.payload, "action")
        reservation = pending_publications.get(reservation_id)
        if reservation is None or reservation.action != action:
            raise LedgerCorruptionError(
                f"{self.path}: publication result has no matching reservation"
            )
        del pending_publications[reservation_id]
        identifiers = issue_ids if action == "issue" else pull_request_ids
        identifier = _payload_text(event.payload, "identifier")
        if identifier in identifiers:
            raise LedgerCorruptionError(f"{self.path}: publication identifier is duplicated")
        identifiers.append(identifier)

    def _release_publication(
        self,
        event: _LedgerEvent,
        pending_publications: dict[str, PublicationReservation],
    ) -> None:
        reservation_id = _payload_text(event.payload, "reservation_id")
        action = _payload_text(event.payload, "action")
        reservation = pending_publications.get(reservation_id)
        if reservation is None or reservation.action != action:
            raise LedgerCorruptionError(
                f"{self.path}: publication release has no matching reservation"
            )
        del pending_publications[reservation_id]

    def _record_reservation_result(
        self,
        event_type: str,
        reservation_id: str,
        payload: dict[str, object],
    ) -> None:
        _validate_nonempty_text("reservation_id", reservation_id)
        payload["reservation_id"] = reservation_id.strip()
        with self._lifecycle_lock():
            pending_ids = {
                event.payload["reservation_id"]
                for event in self._events
                if event.event_type == "reservation"
            } - {
                event.payload["reservation_id"]
                for event in self._events
                if event.event_type in {"call_usage", "usage_unknown"}
            }
            if payload["reservation_id"] not in pending_ids:
                raise ValueError(f"no pending reservation: {payload['reservation_id']}")
            self._append_locked(event_type, payload)

    def _record_identifier(self, event_type: str, identifier: str) -> None:
        _validate_nonempty_text("identifier", identifier)
        value = identifier.strip()
        action = "issue" if event_type == "issue_created" else "pull_request"
        with self._lifecycle_lock():
            if any(
                (event.event_type == event_type and event.payload["identifier"] == value)
                or (
                    event.event_type == "publication_created"
                    and event.payload["action"] == action
                    and event.payload["identifier"] == value
                )
                for event in self._events
            ):
                raise ValueError(f"{event_type} identifier already recorded: {value}")
            self._append_locked(event_type, {"identifier": value})

    def _append(self, event_type: str, payload: dict[str, object]) -> None:
        with self._lifecycle_lock():
            self._append_locked(event_type, payload)

    def _append_locked(self, event_type: str, payload: dict[str, object]) -> None:
        if self._write_failed:
            raise RuntimeError("ledger cannot accept events after a prior append failure")

        event = _LedgerEvent(
            sequence=len(self._events) + 1,
            timestamp=datetime.now(timezone.utc).isoformat(),
            event_type=event_type,
            payload=payload,
        )
        record = {
            "schema_version": SCHEMA_VERSION,
            "run_id": self.run_id,
            "sequence": event.sequence,
            "timestamp": event.timestamp,
            "event_type": event.event_type,
            "payload": event.payload,
        }

        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as ledger_file:
                ledger_file.write(json.dumps(record, sort_keys=True, allow_nan=False) + "\n")
                ledger_file.flush()
                os.fsync(ledger_file.fileno())
        except OSError:
            self._write_failed = True
            raise

        self._events.append(event)

    def _read_events(self) -> list[_LedgerEvent]:
        try:
            content = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return []
        except UnicodeDecodeError as exc:
            raise LedgerCorruptionError(f"{self.path}: ledger is not valid UTF-8") from exc

        if content and not content.endswith("\n"):
            raise LedgerCorruptionError(f"{self.path}: final record is incomplete")

        events: list[_LedgerEvent] = []
        for sequence, line in enumerate(content.splitlines(), start=1):
            try:
                raw_record = json.loads(line)
            except json.JSONDecodeError as exc:
                raise LedgerCorruptionError(f"{self.path}:{sequence}: invalid JSON record") from exc
            events.append(self._decode_event(raw_record, sequence))
        return events

    def _decode_event(self, raw_record: object, expected_sequence: int) -> _LedgerEvent:
        if not isinstance(raw_record, dict) or not all(isinstance(key, str) for key in raw_record):
            raise LedgerCorruptionError(
                f"{self.path}:{expected_sequence}: record must be an object"
            )

        expected_keys = {
            "schema_version",
            "run_id",
            "sequence",
            "timestamp",
            "event_type",
            "payload",
        }
        if set(raw_record) != expected_keys:
            raise LedgerCorruptionError(
                f"{self.path}:{expected_sequence}: record fields do not match schema"
            )
        if (
            type(raw_record["schema_version"]) is not int
            or raw_record["schema_version"] != SCHEMA_VERSION
        ):
            raise LedgerCorruptionError(
                f"{self.path}:{expected_sequence}: unsupported schema version"
            )
        if raw_record["run_id"] != self.run_id:
            raise LedgerCorruptionError(
                f"{self.path}:{expected_sequence}: run_id does not match ledger"
            )
        if type(raw_record["sequence"]) is not int or raw_record["sequence"] != expected_sequence:
            raise LedgerCorruptionError(
                f"{self.path}:{expected_sequence}: sequence is not contiguous"
            )

        timestamp = raw_record["timestamp"]
        if not isinstance(timestamp, str) or not _is_timezone_aware_timestamp(timestamp):
            raise LedgerCorruptionError(
                f"{self.path}:{expected_sequence}: timestamp must be timezone-aware ISO format"
            )

        event_type = raw_record["event_type"]
        payload = raw_record["payload"]
        if not isinstance(event_type, str) or event_type not in _EVENT_TYPES:
            raise LedgerCorruptionError(f"{self.path}:{expected_sequence}: unknown event type")
        if not isinstance(payload, dict) or not all(isinstance(key, str) for key in payload):
            raise LedgerCorruptionError(
                f"{self.path}:{expected_sequence}: payload must be an object"
            )
        _validate_payload(event_type, payload, self.path, expected_sequence)

        return _LedgerEvent(
            sequence=expected_sequence,
            timestamp=timestamp,
            event_type=event_type,
            payload=payload,
        )


def _validate_payload(
    event_type: str,
    payload: dict[str, object],
    path: Path,
    sequence: int,
) -> None:
    expected_fields = {
        "budget_limits": BUDGET_LIMIT_FIELDS,
        "iteration_started": set(),
        "usage": {"premium_requests", "agent_calls", "runtime_seconds"},
        "reservation": {
            "reservation_id",
            "premium_requests",
            "agent_calls",
            "runtime_seconds",
        },
        "call_usage": {
            "reservation_id",
            "premium_requests",
            "agent_calls",
            "runtime_seconds",
        },
        "usage_unknown": {"reservation_id", "agent_calls", "runtime_seconds", "reason"},
        "usage_verified": {"reservation_id", "premium_requests", "evidence"},
        "issue_created": {"identifier"},
        "pull_request_created": {"identifier"},
        "publication_reserved": {"action", "reservation_id"},
        "publication_created": {"action", "reservation_id", "identifier"},
        "publication_released": {"action", "reservation_id", "reason"},
        "publication_refused": {"action", "configured_limit", "observed_count"},
        "approval": {"action", "approved", "actor"},
        "checkpoint": {"name", "value"},
        "pr_attempt_not_sent": {"reservation_id"},
        "harness_loaded": {"plugin_path", "agents", "skills"},
        "harness_load_failed": {"plugin_path", "reason"},
        "spec_activity": {"kind", "label"},
        "onboarding": {"stage", "cycle", "items"},
        "file_check": {"tree", "limit", "files"},
        "blocker": {
            "identifier",
            "kind",
            "stage",
            "reason",
            "requirements",
            "evidence",
            "options",
            "recommended",
            "tree",
        },
        "decision": {
            "identifier",
            "blocker",
            "action",
            "actor",
            "reason",
            "policy",
            "tree",
            "evidence",
            "budget",
        },
        "decision_outcome": {"identifier", "outcome", "result"},
        "blocker_resolved": {"identifier", "status"},
    }[event_type]
    if event_type == "onboarding" and "invocation" in payload:
        expected_fields = expected_fields | {"invocation"}
    if set(payload) != expected_fields:
        raise LedgerCorruptionError(f"{path}:{sequence}: payload fields do not match event")

    if event_type == "budget_limits":
        if not all(_is_nonnegative_int(value) for value in payload.values()):
            raise LedgerCorruptionError(f"{path}:{sequence}: invalid budget limits")
    elif event_type == "usage":
        if (
            not _is_nonnegative_number(payload["premium_requests"])
            or not _is_nonnegative_int(payload["agent_calls"])
            or not _is_nonnegative_number(payload["runtime_seconds"])
        ):
            raise LedgerCorruptionError(f"{path}:{sequence}: invalid usage values")
    elif event_type in {"reservation", "call_usage"}:
        if (
            not _is_nonempty_text(payload["reservation_id"])
            or not _is_nonnegative_number(payload["premium_requests"])
            or not _is_nonnegative_int(payload["agent_calls"])
            or not _is_nonnegative_number(payload["runtime_seconds"])
        ):
            raise LedgerCorruptionError(f"{path}:{sequence}: invalid reservation values")
    elif event_type == "usage_verified" and (
        not _is_nonempty_text(payload["reservation_id"])
        or not _is_nonnegative_number(payload["premium_requests"])
        or not _is_nonempty_text(payload["evidence"])
    ):
        raise LedgerCorruptionError(f"{path}:{sequence}: invalid verified usage values")
    elif event_type == "usage_unknown":
        if (
            not _is_nonempty_text(payload["reservation_id"])
            or not _is_nonnegative_int(payload["agent_calls"])
            or not _is_nonnegative_number(payload["runtime_seconds"])
            or not _is_nonempty_text(payload["reason"])
        ):
            raise LedgerCorruptionError(f"{path}:{sequence}: invalid unknown usage values")
    elif event_type in {"issue_created", "pull_request_created"}:
        if not _is_nonempty_text(payload["identifier"]):
            raise LedgerCorruptionError(f"{path}:{sequence}: identifier must be non-empty text")
    elif event_type in {"publication_reserved", "publication_created", "publication_released"}:
        if (
            not _is_publication_action(payload["action"])
            or not _is_nonempty_text(payload["reservation_id"])
            or (
                event_type == "publication_created" and not _is_nonempty_text(payload["identifier"])
            )
            or (event_type == "publication_released" and not _is_nonempty_text(payload["reason"]))
        ):
            raise LedgerCorruptionError(f"{path}:{sequence}: invalid publication values")
    elif event_type == "publication_refused":
        configured_limit = payload["configured_limit"]
        observed_count = payload["observed_count"]
        if (
            not _is_publication_action(payload["action"])
            or type(configured_limit) is not int
            or configured_limit < 0
            or type(observed_count) is not int
            or observed_count < configured_limit
        ):
            raise LedgerCorruptionError(f"{path}:{sequence}: invalid publication refusal values")
    elif event_type == "approval" and (
        not _is_nonempty_text(payload["action"])
        or type(payload["approved"]) is not bool
        or not _is_nonempty_text(payload["actor"])
    ):
        raise LedgerCorruptionError(f"{path}:{sequence}: invalid approval values")
    elif event_type == "file_check" and not _is_file_check(payload):
        raise LedgerCorruptionError(f"{path}:{sequence}: invalid file check values")
    elif event_type == "spec_activity" and (
        not isinstance(payload["kind"], str)
        or payload["kind"] not in SPEC_ACTIVITY_KINDS
        or not _is_nonempty_text(payload["label"])
    ):
        raise LedgerCorruptionError(f"{path}:{sequence}: invalid spec activity values")
    elif event_type == "onboarding" and (
        payload["stage"] not in ONBOARDING_STAGES
        or type(payload["cycle"]) is not int
        or payload["cycle"] < 0  # type: ignore[operator]
        or not isinstance(payload["items"], list)
        or not all(_is_nonempty_text(item) for item in payload["items"])
        or ("invocation" in payload and not _is_nonempty_text(payload["invocation"]))
    ):
        raise LedgerCorruptionError(f"{path}:{sequence}: invalid onboarding values")
    elif event_type == "checkpoint" and (
        not _is_nonempty_text(payload["name"]) or not _is_nonempty_text(payload["value"])
    ):
        raise LedgerCorruptionError(f"{path}:{sequence}: invalid checkpoint values")
    elif event_type == "pr_attempt_not_sent" and not _is_nonempty_text(payload["reservation_id"]):
        raise LedgerCorruptionError(f"{path}:{sequence}: invalid PR attempt reservation")
    elif event_type == "harness_loaded" and (
        not _is_nonempty_text(payload["plugin_path"])
        or not _is_nonempty_text_list(payload["agents"])
        or not _is_nonempty_text_list(payload["skills"])
    ):
        raise LedgerCorruptionError(f"{path}:{sequence}: invalid Harness asset values")
    elif event_type == "harness_load_failed" and (
        not _is_nonempty_text(payload["plugin_path"]) or not _is_nonempty_text(payload["reason"])
    ):
        raise LedgerCorruptionError(f"{path}:{sequence}: invalid Harness failure values")
    elif event_type == "blocker" and not _is_blocker_payload(payload):
        raise LedgerCorruptionError(f"{path}:{sequence}: invalid blocker values")
    elif event_type == "decision" and not _is_decision_payload(payload):
        raise LedgerCorruptionError(f"{path}:{sequence}: invalid decision values")
    elif event_type == "decision_outcome" and (
        not _is_nonempty_text(payload["identifier"])
        or not isinstance(payload["outcome"], str)
        or payload["outcome"] not in {"completed", "failed"}
        or not isinstance(payload["result"], str)
    ):
        raise LedgerCorruptionError(f"{path}:{sequence}: invalid decision outcome values")
    elif event_type == "blocker_resolved" and (
        not _is_nonempty_text(payload["identifier"])
        or not isinstance(payload["status"], str)
        or payload["status"] not in {"resolved", "rejected"}
    ):
        raise LedgerCorruptionError(f"{path}:{sequence}: invalid blocker resolution values")


_DECISION_BUDGET_FIELDS = frozenset({"premium_requests", "runtime_seconds"})
_TREE_PATTERN = re.compile(r"[0-9a-fA-F]{40}\Z")


def _blocker_payload(
    *,
    identifier: str,
    kind: str,
    stage: str,
    reason: str,
    requirements: tuple[str, ...],
    evidence: tuple[str, ...],
    options: tuple[str, ...],
    recommended: str,
    tree: str,
) -> dict[str, object]:
    text_fields = {
        "identifier": identifier,
        "kind": kind,
        "stage": stage,
        "reason": reason,
    }
    for name, value in text_fields.items():
        _validate_nonempty_text(name, value)
    if not isinstance(recommended, str):
        raise ValueError("recommended must be text")
    if not isinstance(tree, str) or (tree and not _TREE_PATTERN.fullmatch(tree)):
        raise ValueError("tree must be empty or a 40-character hexadecimal object ID")
    for name, values in (
        ("requirements", requirements),
        ("evidence", evidence),
        ("options", options),
    ):
        if not isinstance(values, (tuple, list)) or not all(_is_nonempty_text(item) for item in values):
            raise ValueError(f"{name} must contain only non-empty text")
    clean_options = [item.strip() for item in options]
    if len(clean_options) != len(set(clean_options)):
        raise ValueError("options must not contain duplicates")
    if recommended.strip() and recommended.strip() not in clean_options:
        raise ValueError("recommended must be one of options")
    return {
        "identifier": identifier.strip(),
        "kind": kind.strip(),
        "stage": stage.strip(),
        "reason": reason.strip(),
        "requirements": [item.strip() for item in requirements],
        "evidence": [item.strip() for item in evidence],
        "options": clean_options,
        "recommended": recommended.strip(),
        "tree": tree,
    }


def _decision_payload(
    *,
    identifier: str,
    blocker: str,
    action: str,
    actor: str,
    reason: str,
    policy: str,
    tree: str,
    evidence: tuple[str, ...],
    budget: dict[str, float],
) -> dict[str, object]:
    for name, value in (
        ("identifier", identifier),
        ("action", action),
        ("actor", actor),
        ("reason", reason),
        ("policy", policy),
    ):
        _validate_nonempty_text(name, value)
    if not isinstance(blocker, str):
        raise ValueError("blocker must be text")
    if not isinstance(tree, str) or (tree and not _TREE_PATTERN.fullmatch(tree)):
        raise ValueError("tree must be empty or a 40-character hexadecimal object ID")
    if not isinstance(evidence, (tuple, list)) or not all(_is_nonempty_text(item) for item in evidence):
        raise ValueError("evidence must contain only non-empty text")
    if not isinstance(budget, dict) or set(budget) != _DECISION_BUDGET_FIELDS:
        raise ValueError("budget must contain exactly premium_requests and runtime_seconds")
    normalized_budget: dict[str, float] = {}
    for name in sorted(_DECISION_BUDGET_FIELDS):
        numeric_value = budget[name]
        if not _is_nonnegative_number(numeric_value):
            raise ValueError(f"budget.{name} must be a non-negative finite number")
        normalized_budget[name] = float(numeric_value)
    return {
        "identifier": identifier.strip(),
        "blocker": blocker.strip(),
        "action": action.strip(),
        "actor": actor.strip(),
        "reason": reason.strip(),
        "policy": policy.strip(),
        "tree": tree,
        "evidence": [item.strip() for item in evidence],
        "budget": normalized_budget,
    }


def _is_text_sequence(value: object) -> bool:
    return isinstance(value, list) and all(_is_nonempty_text(item) for item in value)


def _is_unique_text_sequence(value: object) -> bool:
    if not _is_text_sequence(value):
        return False
    texts = cast(list[str], value)
    return len(texts) == len(set(texts))


def _is_blocker_payload(payload: Mapping[str, object]) -> bool:
    options = payload["options"]
    recommended = payload["recommended"]
    tree = payload["tree"]
    return (
        all(_is_nonempty_text(payload[name]) for name in ("identifier", "kind", "stage", "reason"))
        and _is_text_sequence(payload["requirements"])
        and _is_text_sequence(payload["evidence"])
        and _is_unique_text_sequence(options)
        and isinstance(recommended, str)
        and (not recommended.strip() or recommended in cast(list[str], options))
        and isinstance(tree, str)
        and (not tree or bool(_TREE_PATTERN.fullmatch(tree)))
    )


def _is_decision_payload(payload: Mapping[str, object]) -> bool:
    budget = payload["budget"]
    tree = payload["tree"]
    return (
        _is_nonempty_text(payload["identifier"])
        and isinstance(payload["blocker"], str)
        and _is_nonempty_text(payload["action"])
        and _is_nonempty_text(payload["actor"])
        and _is_nonempty_text(payload["reason"])
        and _is_nonempty_text(payload["policy"])
        and isinstance(tree, str)
        and (not tree or bool(_TREE_PATTERN.fullmatch(tree)))
        and _is_text_sequence(payload["evidence"])
        and isinstance(budget, dict)
        and set(budget) == _DECISION_BUDGET_FIELDS
        and all(_is_nonnegative_number(value) for value in budget.values())
    )


def _blocker_record(event: _LedgerEvent) -> BlockerRecord:
    payload = event.payload
    return BlockerRecord(
        identifier=str(payload["identifier"]),
        kind=str(payload["kind"]),
        stage=str(payload["stage"]),
        reason=str(payload["reason"]),
        requirements=tuple(payload["requirements"]),  # type: ignore[arg-type]
        evidence=tuple(payload["evidence"]),  # type: ignore[arg-type]
        options=tuple(payload["options"]),  # type: ignore[arg-type]
        recommended=str(payload["recommended"]),
        tree=str(payload["tree"]),
        timestamp=event.timestamp,
        sequence=event.sequence,
    )


def _decision_record(event: _LedgerEvent) -> DecisionRecord:
    payload = event.payload
    budget = payload["budget"]
    if not isinstance(budget, dict):
        raise LedgerCorruptionError("invalid decision budget")
    return DecisionRecord(
        identifier=str(payload["identifier"]),
        blocker=str(payload["blocker"]),
        action=str(payload["action"]),
        actor=str(payload["actor"]),
        reason=str(payload["reason"]),
        policy=str(payload["policy"]),
        tree=str(payload["tree"]),
        evidence=tuple(payload["evidence"]),  # type: ignore[arg-type]
        budget={name: float(value) for name, value in budget.items()},
        timestamp=event.timestamp,
        sequence=event.sequence,
    )


def _validate_decision_reference(
    payload: Mapping[str, object],
    blockers: Mapping[str, BlockerRecord],
) -> None:
    blocker_id = str(payload["blocker"])
    if not blocker_id:
        return
    blocker = blockers.get(blocker_id)
    if blocker is None:
        raise ValueError(f"decision references unknown blocker: {blocker_id}")
    if blocker.status != "open":
        raise ValueError(f"decision references non-open blocker: {blocker_id}")
    if payload["action"] not in blocker.options:
        raise ValueError(f"decision action is not an option for blocker: {blocker_id}")


def _project_lifecycle(
    events: list[_LedgerEvent],
    path: Path,
) -> tuple[dict[str, BlockerRecord], dict[str, DecisionRecord]]:
    blockers: dict[str, BlockerRecord] = {}
    decisions: dict[str, DecisionRecord] = {}
    for event in events:
        payload = event.payload
        if event.event_type == "blocker":
            blocker_record = _blocker_record(event)
            if blocker_record.identifier in blockers:
                raise LedgerCorruptionError(f"{path}: blocker identifier is duplicated")
            blockers[blocker_record.identifier] = blocker_record
        elif event.event_type == "decision":
            decision_record = _decision_record(event)
            if decision_record.identifier in decisions:
                raise LedgerCorruptionError(f"{path}: decision identifier is duplicated")
            try:
                _validate_decision_reference(payload, blockers)
            except ValueError as exc:
                raise LedgerCorruptionError(f"{path}: {exc}") from exc
            if decision_record.blocker and any(
                decision.blocker == decision_record.blocker and decision.outcome == "pending"
                for decision in decisions.values()
            ):
                raise LedgerCorruptionError(f"{path}: blocker has overlapping pending decisions")
            decisions[decision_record.identifier] = decision_record
        elif event.event_type == "decision_outcome":
            identifier = str(payload["identifier"])
            decision = decisions.get(identifier)
            if decision is None:
                raise LedgerCorruptionError(f"{path}: outcome references unknown decision")
            if decision.outcome != "pending":
                raise LedgerCorruptionError(f"{path}: decision has duplicate terminal outcomes")
            decisions[identifier] = replace(
                decision,
                outcome=str(payload["outcome"]),
                result=str(payload["result"]),
                completed_at=event.timestamp,
            )
        elif event.event_type == "blocker_resolved":
            identifier = str(payload["identifier"])
            blocker = blockers.get(identifier)
            if blocker is None:
                raise LedgerCorruptionError(f"{path}: resolution references unknown blocker")
            if blocker.status != "open":
                raise LedgerCorruptionError(f"{path}: blocker has duplicate resolutions")
            if any(
                decision.blocker == identifier and decision.outcome == "pending"
                for decision in decisions.values()
            ):
                raise LedgerCorruptionError(f"{path}: blocker resolved with pending decisions")
            blockers[identifier] = replace(blocker, status=str(payload["status"]))
    return blockers, decisions


def _is_nonempty_text_list(value: object) -> bool:
    return (
        isinstance(value, (list, tuple))
        and bool(value)
        and all(_is_nonempty_text(item) for item in value)
        and len(value) == len(set(value))
    )


def _payload_text_list(payload: dict[str, object], key: str) -> list[str]:
    value = payload[key]
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise LedgerCorruptionError(f"ledger payload field {key!r} must be a text list")
    return value


def _is_timezone_aware_timestamp(value: str) -> bool:
    try:
        timestamp = datetime.fromisoformat(value)
    except ValueError:
        return False
    return timestamp.tzinfo is not None and timestamp.utcoffset() is not None


def _is_nonnegative_int(value: object) -> bool:
    return type(value) is int and value >= 0


def _is_nonnegative_number(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        numeric_value = float(value)
    except OverflowError:
        return False
    return math.isfinite(numeric_value) and numeric_value >= 0


def _is_nonempty_text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _validate_nonnegative_int(name: str, value: int) -> None:
    if not _is_nonnegative_int(value):
        raise ValueError(f"{name} must be a non-negative integer")


def _validate_nonnegative_number_value(name: str, value: int | float) -> None:
    if not _is_nonnegative_number(value):
        raise ValueError(f"{name} must be a non-negative finite number")


def _validate_usage_values(
    premium_requests: int | float,
    agent_calls: int,
    runtime_seconds: int | float,
) -> None:
    _validate_nonnegative_number_value("premium_requests", premium_requests)
    _validate_nonnegative_int("agent_calls", agent_calls)
    _validate_nonnegative_number_value("runtime_seconds", runtime_seconds)


def _validate_nonempty_text(name: str, value: str) -> None:
    if not _is_nonempty_text(value):
        raise ValueError(f"{name} must be non-empty text")


def _is_publication_action(value: object) -> bool:
    return isinstance(value, str) and value in {"issue", "pull_request"}


def _validate_publication_action(value: str) -> None:
    if not _is_publication_action(value):
        raise ValueError("action must be 'issue' or 'pull_request'")


def _payload_int(payload: dict[str, object], name: str) -> int:
    value = payload[name]
    if type(value) is not int or value < 0:
        raise LedgerCorruptionError(f"invalid integer value for {name}")
    return value


def _payload_number(payload: dict[str, object], name: str) -> float:
    value = payload[name]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise LedgerCorruptionError(f"invalid numeric value for {name}")
    try:
        numeric_value = float(value)
    except OverflowError as exc:
        raise LedgerCorruptionError(f"invalid numeric value for {name}") from exc
    if not math.isfinite(numeric_value) or numeric_value < 0:
        raise LedgerCorruptionError(f"invalid numeric value for {name}")
    return numeric_value


def _payload_text(payload: dict[str, object], name: str) -> str:
    value = payload[name]
    if not isinstance(value, str) or not value.strip():
        raise LedgerCorruptionError(f"invalid text value for {name}")
    return value


def _payload_bool(payload: dict[str, object], name: str) -> bool:
    value = payload[name]
    if type(value) is not bool:
        raise LedgerCorruptionError(f"invalid boolean value for {name}")
    return value


def _is_file_check(payload: Mapping[str, object]) -> bool:
    files = payload["files"]
    return (
        _is_nonempty_text(payload["tree"])
        and type(payload["limit"]) is int
        and payload["limit"] > 0  # type: ignore[operator]
        and isinstance(files, list)
        and all(
            isinstance(entry, dict)
            and set(entry) == {"path", "bytes", "type"}
            and _is_nonempty_text(entry["path"])
            and entry["type"] in FILE_TYPES
            and (entry["bytes"] is None if entry["type"] != "file" else _is_nonnegative_int(entry["bytes"]))
            for entry in files
        )
    )
