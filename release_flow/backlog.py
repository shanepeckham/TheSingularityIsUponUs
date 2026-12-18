"""Persistent, repository-scoped intake for prompts and pilot proposals."""

import hashlib
import json
import re
import sqlite3
import uuid
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

_TASK_REF = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*/T-[0-9]{3,}\Z")
CANCELLED = "cancelled"


def validate_task_ref(value: str) -> str:
    """Validate a DAH spec/task reference before using it as evidence."""
    if not isinstance(value, str) or len(value) > 160 or not _TASK_REF.fullmatch(value):
        raise ValueError("Task reference must use <spec-slug>/T-###")
    return value


@dataclass(frozen=True)
class WorkItem:
    """An immutable proposal and the identity of its execution."""

    run_id: str
    repo: str
    lane: str
    task_ref: str
    path: str
    text: str
    mode: str
    base: str
    base_sha: str
    premium_requests: float | None
    state: str
    execution_id: str | None
    retry_of: str | None = None


class BacklogMissingError(sqlite3.DatabaseError):
    """The backlog database vanished after it was opened."""


@dataclass(frozen=True)
class DashboardAttempt:
    """Last scheduled operator attempt and its durable outcome."""

    state: str
    code: str
    message: str
    quota: int
    minutes: int
    premium: float
    file_mib: int = 1


class Backlog:
    """Deduplicate intake atomically and retain completed and interrupted work."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = directory / "backlog.sqlite3"
        # Keep controller state out of the target checkout's git operations.
        ignore = directory / ".gitignore"
        if not ignore.exists():
            ignore.write_text("*\n", encoding="utf-8")
        with closing(self._connect(create=True)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS work (
                    run_id TEXT PRIMARY KEY, repo TEXT NOT NULL, lane TEXT NOT NULL,
                    task_ref TEXT NOT NULL, path TEXT NOT NULL, text TEXT NOT NULL,
                    mode TEXT NOT NULL, base TEXT NOT NULL, base_sha TEXT NOT NULL,
                    premium_requests REAL,
                    execution_id TEXT,
                    state TEXT NOT NULL DEFAULT 'queued', fingerprint TEXT NOT NULL,
                    UNIQUE (repo, lane, fingerprint)
                )
            """
            )
            db.execute("CREATE TABLE IF NOT EXISTS enabled (repo TEXT PRIMARY KEY)")
            if not any(row["name"] == "retry_of" for row in db.execute("PRAGMA table_info(work)")):
                db.execute("ALTER TABLE work ADD COLUMN retry_of TEXT")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS work_retry_of ON work(retry_of)")
            db.execute(
                """CREATE TABLE IF NOT EXISTS dashboard_attempt (
                    run_id TEXT PRIMARY KEY, attempt_id TEXT NOT NULL, state TEXT NOT NULL,
                    code TEXT NOT NULL, message TEXT NOT NULL, quota INTEGER NOT NULL,
                    minutes INTEGER NOT NULL, premium REAL NOT NULL
                )"""
            )
            columns = {row["name"] for row in db.execute("PRAGMA table_info(dashboard_attempt)")}
            if "file_mib" not in columns:
                db.execute(
                    "ALTER TABLE dashboard_attempt ADD COLUMN file_mib INTEGER NOT NULL DEFAULT 1"
                )

    def _connect(self, *, create: bool = False) -> sqlite3.Connection:
        if not create and (not self.path.is_file() or self.path.stat().st_size == 0):
            raise BacklogMissingError(
                f"Release Flow state {self.path} was removed or emptied while running, for"
                " example by git stash, clean, or pull in the target checkout. Restore it and"
                " restart the dashboard."
            )
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        return db

    def enqueue(
        self,
        repo: str,
        text: str,
        *,
        lane: str = "prompt",
        task_ref: str = "",
        path: str = "",
        mode: str = "human",
        base: str = "",
        base_sha: str = "",
        premium_requests: float | None = None,
        retry_of: str | None = None,
    ) -> WorkItem:
        """Return the existing entry for repeated intake, or queue new work."""
        normalized = " ".join(text.split()).casefold() if lane == "prompt" else text
        if not normalized:
            raise ValueError("Cannot queue empty work")
        if task_ref:
            validate_task_ref(task_ref)
        repo = repo.casefold()
        parts = [task_ref, path, base, base_sha, normalized]
        if retry_of is not None:
            parts.append(retry_of)
        identity = json.dumps(parts, ensure_ascii=True)
        fingerprint = hashlib.sha256(identity.encode()).hexdigest()
        with closing(self._connect()) as db, db:
            db.execute(
                """INSERT INTO work
                   (run_id, repo, lane, task_ref, path, text, mode, base, base_sha,
                    premium_requests, fingerprint, retry_of)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT DO NOTHING""",
                (
                    uuid.uuid4().hex,
                    repo,
                    lane,
                    task_ref,
                    path,
                    text,
                    mode,
                    base,
                    base_sha,
                    premium_requests,
                    fingerprint,
                    retry_of,
                ),
            )
            row = db.execute(
                """SELECT * FROM work WHERE repo=? AND lane=?
                   AND (fingerprint=? OR retry_of=?)""",
                (repo, lane, fingerprint, retry_of),
            ).fetchone()
            return self._item(row)

    def replacement(self, run_id: str) -> WorkItem | None:
        """Look up the sole replacement for a superseded run."""
        with closing(self._connect()) as db, db:
            row = db.execute("SELECT * FROM work WHERE retry_of=?", (run_id,)).fetchone()
        return self._item(row) if row is not None else None

    def start_dashboard_attempt(
        self, run_id: str, *, quota: int, minutes: int, premium: float, file_mib: int = 1
    ) -> str:
        """Record admission and the limits before dispatching to the worker."""
        attempt_id = uuid.uuid4().hex
        with closing(self._connect()) as db, db:
            db.execute(
                """INSERT OR REPLACE INTO dashboard_attempt
                   (run_id, attempt_id, state, code, message, quota, minutes, premium, file_mib)
                   VALUES (?, ?, 'active', '', '', ?, ?, ?, ?)""",
                (run_id, attempt_id, quota, minutes, premium, file_mib),
            )
        return attempt_id

    def save_dashboard_limits(
        self, run_id: str, *, quota: int, minutes: int, premium: int, file_mib: int = 1
    ) -> None:
        """Store limits for a queued run without replacing a previous attempt."""
        with closing(self._connect()) as db, db:
            db.execute(
                """INSERT INTO dashboard_attempt
                   (run_id, attempt_id, state, code, message, quota, minutes, premium, file_mib)
                   VALUES (?, '', 'queued', '', '', ?, ?, ?, ?)
                   ON CONFLICT(run_id) DO NOTHING""",
                (run_id, quota, minutes, premium, file_mib),
            )

    def finish_dashboard_attempt(
        self, run_id: str, attempt_id: str, *, code: str, message: str
    ) -> None:
        """Settle an attempt without overwriting a newer attempt's record."""
        with closing(self._connect()) as db, db:
            db.execute(
                """UPDATE dashboard_attempt SET state=?, code=?, message=?
                   WHERE run_id=? AND attempt_id=?""",
                ("failed" if code else "finished", code, message, run_id, attempt_id),
            )

    def dashboard_attempt(self, run_id: str) -> DashboardAttempt | None:
        """Read the last known operator attempt, including its available limits."""
        with closing(self._connect()) as db:
            row = db.execute(
                "SELECT state, code, message, quota, minutes, premium, file_mib "
                "FROM dashboard_attempt WHERE run_id=?",
                (run_id,),
            ).fetchone()
        return DashboardAttempt(*row) if row is not None else None

    def get(self, run_id: str) -> WorkItem:
        """Return one durable run by its identifier."""
        with closing(self._connect()) as db:
            row = db.execute("SELECT * FROM work WHERE run_id=?", (run_id,)).fetchone()
        if row is None:
            raise ValueError(f"No backlog entry for run {run_id}")
        return self._item(row)

    def list(self, repo: str, lane: str, *, state: str | None = None) -> list[WorkItem]:
        """List work in intake order for the selected repository and lane."""
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT * FROM work WHERE repo=? AND lane=? AND (? IS NULL OR state=?) ORDER BY rowid",
                (repo.casefold(), lane, state, state),
            )
            return [self._item(row) for row in rows]

    def transition(
        self,
        run_id: str,
        *,
        previous: str,
        state: str,
        execution_id: str | None = None,
    ) -> bool:
        """Claim or settle an entry only if its preceding state is unchanged."""
        with closing(self._connect()) as db, db:
            cursor = db.execute(
                "UPDATE work SET state=?, execution_id=COALESCE(?, execution_id) "
                "WHERE run_id=? AND state=?",
                (state, execution_id, run_id, previous),
            )
            return cursor.rowcount == 1

    def cancel(self, run_id: str) -> bool:
        """Retain a queued entry but release its intake fingerprint for a fresh run."""
        with closing(self._connect()) as db, db:
            cursor = db.execute(
                "UPDATE work SET state=?, fingerprint='cancelled:' || run_id "
                "WHERE run_id=? AND state='queued'",
                (CANCELLED, run_id),
            )
            return cursor.rowcount == 1

    def set_enabled(self, enabled: bool, *, repo: str) -> None:
        """Persist the operator's enable/pause decision."""
        with closing(self._connect()) as db, db:
            if enabled:
                db.execute("INSERT OR IGNORE INTO enabled VALUES (?)", (repo.casefold(),))
            else:
                db.execute("DELETE FROM enabled WHERE repo=?", (repo.casefold(),))

    def is_enabled(self, repo: str) -> bool:
        """Return whether the owner has enabled this repository's pilot."""
        with closing(self._connect()) as db:
            return (
                db.execute("SELECT 1 FROM enabled WHERE repo=?", (repo.casefold(),)).fetchone()
                is not None
            )

    @staticmethod
    def _item(row: sqlite3.Row) -> WorkItem:
        fields = dict(row)
        del fields["fingerprint"]
        return WorkItem(**fields)
