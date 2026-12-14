"""Append-only per-run JSON Lines ledger for usage and external actions."""

from __future__ import annotations

import json
import math
import os
import re
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_VERSION = 1
_RUN_ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}\Z")
_EVENT_TYPES = {
    "iteration_started",
    "usage",
    "reservation",
    "call_usage",
    "usage_unknown",
    "issue_created",
    "pull_request_created",
    "approval",
}


class LedgerCorruptionError(ValueError):
    """Raised when a ledger cannot be safely restored."""


@dataclass(frozen=True)
class ApprovalRecord:
    """A persisted approval decision."""

    action: str
    approved: bool
    actor: str


@dataclass(frozen=True)
class CallReservation:
    """Persisted allowance held while an agent call is in flight."""

    reservation_id: str
    premium_requests: float
    agent_calls: int
    runtime_seconds: float


@dataclass(frozen=True)
class LedgerSnapshot:
    """Aggregated state restored from a run ledger."""

    premium_requests: float = 0.0
    agent_calls: int = 0
    runtime_seconds: float = 0.0
    issue_ids: tuple[str, ...] = ()
    pull_request_ids: tuple[str, ...] = ()
    approvals: tuple[ApprovalRecord, ...] = ()
    pending_reservations: tuple[CallReservation, ...] = ()
    usage_unknown: bool = False
    first_event_timestamp: str | None = None
    iteration_count: int = 0

    @property
    def issue_count(self) -> int:
        """Return the number of unique issue identifiers recorded."""
        return len(self.issue_ids)

    @property
    def pull_request_count(self) -> int:
        """Return the number of unique pull request identifiers recorded."""
        return len(self.pull_request_ids)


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
        self._lock = threading.Lock()
        self._write_failed = False
        self._events = self._read_events()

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

        with self._lock:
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

    def record_pull_request(self, pull_request_id: str) -> None:
        """Persist a created pull request identifier before taking another action."""
        self._record_identifier("pull_request_created", pull_request_id)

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

    def restore(self) -> LedgerSnapshot:
        """Aggregate persisted events into state suitable for resuming a run."""
        premium_requests = 0.0
        agent_calls = 0
        runtime_seconds = 0.0
        issue_ids: list[str] = []
        pull_request_ids: list[str] = []
        approvals: list[ApprovalRecord] = []
        pending_reservations: dict[str, CallReservation] = {}
        reservation_ids: set[str] = set()
        usage_unknown = False
        iteration_count = 0

        for event in self._events:
            if event.event_type == "iteration_started":
                iteration_count += 1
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
                usage_unknown = True
            elif event.event_type == "issue_created":
                issue_ids.append(_payload_text(event.payload, "identifier"))
            elif event.event_type == "pull_request_created":
                pull_request_ids.append(_payload_text(event.payload, "identifier"))
            else:
                approvals.append(
                    ApprovalRecord(
                        action=_payload_text(event.payload, "action"),
                        approved=_payload_bool(event.payload, "approved"),
                        actor=_payload_text(event.payload, "actor"),
                    )
                )

        return LedgerSnapshot(
            premium_requests=premium_requests,
            agent_calls=agent_calls,
            runtime_seconds=runtime_seconds,
            issue_ids=tuple(issue_ids),
            pull_request_ids=tuple(pull_request_ids),
            approvals=tuple(approvals),
            pending_reservations=tuple(pending_reservations.values()),
            usage_unknown=usage_unknown,
            first_event_timestamp=self._events[0].timestamp if self._events else None,
            iteration_count=iteration_count,
        )

    def _record_reservation_result(
        self,
        event_type: str,
        reservation_id: str,
        payload: dict[str, object],
    ) -> None:
        _validate_nonempty_text("reservation_id", reservation_id)
        payload["reservation_id"] = reservation_id.strip()
        with self._lock:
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
        with self._lock:
            if any(
                event.event_type == event_type and event.payload["identifier"] == value
                for event in self._events
            ):
                raise ValueError(f"{event_type} identifier already recorded: {value}")
            self._append_locked(event_type, {"identifier": value})

    def _append(self, event_type: str, payload: dict[str, object]) -> None:
        with self._lock:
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
        "issue_created": {"identifier"},
        "pull_request_created": {"identifier"},
        "approval": {"action", "approved", "actor"},
    }[event_type]
    if set(payload) != expected_fields:
        raise LedgerCorruptionError(f"{path}:{sequence}: payload fields do not match event")

    if event_type == "usage":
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
    elif event_type == "approval" and (
        not _is_nonempty_text(payload["action"])
        or type(payload["approved"]) is not bool
        or not _is_nonempty_text(payload["actor"])
    ):
        raise LedgerCorruptionError(f"{path}:{sequence}: invalid approval values")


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
