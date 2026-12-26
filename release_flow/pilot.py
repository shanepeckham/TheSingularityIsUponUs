"""Publish reviewed-scope Markdown proposals without running an agent on the host."""

import base64
import json
import math
import os
import sqlite3
import re
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, TypeVar
from urllib.parse import quote

from github import Auth, GithubException
from github.GithubException import BadAttributeException, IncompletableObject
from github.PullRequest import PullRequest
from github.Repository import Repository

from ._pilot_write import NOT_SENT, SENDING
from .backlog import Backlog, WorkItem, validate_task_ref
from .budget import BudgetLimitError, BudgetManager
from .config import BudgetConfig
from .ledger import RunLedger

LANE = "internal-docs"
REQUIRED_CHECK = "Locked preflight"
LOCKED_PREFLIGHT = (
    "uv",
    "run",
    "--locked",
    "--extra",
    "dev",
    "pytest",
    "tests",
    "test_security.py",
    "-q",
    "--override-ini",
    "addopts=",
    "-p",
    "pytest_asyncio.plugin",
)
_DOC_PATH = re.compile(
    r"docs/internal/(?:[a-zA-Z0-9][a-zA-Z0-9_-]*/)*[a-zA-Z0-9][a-zA-Z0-9_-]*\.md"
)
_SHA = re.compile(r"[0-9a-f]{40}\Z")
_APPROVAL = "publish_docs_draft"
_MAX_PROPOSAL_BYTES = 128 * 1024
_CLEANUP_SECONDS = 5
_PR_UNCERTAIN = "Draft PR outcome uncertain; rerun to reconcile, not to recreate"
_T = TypeVar("_T")


PREPARATION_LIMIT_SECONDS = 600


class PilotError(RuntimeError):
    """A pilot gate refused work or requires owner intervention."""


class RequestNotSent(PilotError):
    """A command or request was refused before anything was sent."""


class CommandTimeout(PilotError):
    """A command could not start or finish within its time limit.

    ``deadline_bound`` records, before cleanup, whether the absolute deadline
    rather than the per-command cap set the limit that expired.
    """

    def __init__(self, message: str, *, deadline_bound: bool) -> None:
        super().__init__(message)
        self.deadline_bound = deadline_bound


class CommandNotStarted(CommandTimeout, RequestNotSent):
    """The deadline passed before a command's process was launched."""


@dataclass(frozen=True)
class Candidate:
    """Content-addressed evidence for an isolated, preflighted proposal."""

    base: str
    tree: str
    blob: str


def _validate_proposal(path: str, text: str) -> None:
    if not _DOC_PATH.fullmatch(path):
        raise PilotError("Pilot only accepts Markdown files under docs/internal/")
    if (
        not text.strip()
        or len(text.encode("utf-8")) > _MAX_PROPOSAL_BYTES
        or any(ord(char) < 32 and char not in "\t\r\n" for char in text)
    ):
        raise PilotError("Proposal must be nonempty UTF-8 Markdown of at most 128 KiB")


def _run(
    cwd: Path,
    args: tuple[str, ...],
    *,
    env: dict[str, str],
    timeout: float,
    input_text: str | None = None,
    deadline: float | None = None,
    clock: Callable[[], float] = time.monotonic,
    not_sent_code: int | None = None,
    sent_marker: str | None = None,
) -> str:
    """Run one command; with ``sent_marker``, output lacking it proves nothing was sent."""
    cap = timeout
    deadline_bound = False
    if deadline is not None:
        # Recompute at launch so setup delays cannot leave a stale relative timeout.
        left = deadline - clock()
        if left <= 0:
            raise CommandNotStarted(
                f"{' '.join(args[:2])} could not start: deadline passed", deadline_bound=True
            )
        timeout = min(timeout, left)
    try:
        # A new session makes the child a process-group leader, so a timeout
        # also stops grandchildren (for example, the tools `uv run` spawns).
        process = subprocess.Popen(
            args,
            cwd=cwd,
            env=env,
            stdin=subprocess.PIPE if input_text is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
    except OSError as error:
        raise RequestNotSent(f"{' '.join(args[:2])} could not start: {error}") from error
    try:
        if deadline is not None:
            # Launch itself can be slow; never give the child more than what is left.
            left = deadline - clock()
            deadline_bound = left <= cap
            timeout = min(cap, left)
            if timeout <= 0:
                raise subprocess.TimeoutExpired(args, 0)
        stdout, stderr = process.communicate(input_text, timeout=timeout)
    except subprocess.TimeoutExpired as error:
        # Attribution was fixed when the wait began; cleanup time must not change it.
        _kill_process_group(process)
        output = _reap(process)
        if sent_marker is not None and output is not None and not _sent(output, sent_marker):
            raise CommandNotStarted(
                f"{' '.join(args[:2])} stopped before sending: {error}",
                deadline_bound=deadline_bound,
            ) from error
        raise CommandTimeout(
            f"{' '.join(args[:2])} could not complete: {error}", deadline_bound=deadline_bound
        ) from error
    except BaseException:
        _kill_process_group(process)
        _reap(process)
        raise
    finally:
        _kill_process_group(process)
    if not_sent_code is not None and process.returncode == not_sent_code:
        raise CommandNotStarted(
            f"{' '.join(args[:2])} stopped at the deadline before sending", deadline_bound=True
        )
    if process.returncode:
        details = (stderr or stdout or "").strip()[-2000:]
        if sent_marker is not None and not _sent(stdout or "", sent_marker):
            raise RequestNotSent(
                f"{' '.join(args[:2])} failed before sending (exit {process.returncode}): "
                f"{details}"
            )
        raise PilotError(
            f"{' '.join(args[:2])} failed (exit {process.returncode}): {details}"
        )
    if sent_marker is not None:
        stdout = "\n".join(line for line in stdout.splitlines() if line != sent_marker)
    return stdout.strip()


def _sent(stdout: str, marker: str) -> bool:
    return marker in stdout.splitlines()


def _reap(process: subprocess.Popen[str]) -> str | None:
    """Collect a killed child's stdout without letting stuck pipes extend the cutoff.

    Returns ``None`` when the output could not be collected completely.
    """
    try:
        stdout, _ = process.communicate(timeout=_CLEANUP_SECONDS)
    except (subprocess.TimeoutExpired, ValueError, OSError):
        return None
    return stdout or ""


def _kill_process_group(process: subprocess.Popen[str]) -> None:
    killpg = getattr(os, "killpg", None)
    if killpg is None:
        process.kill()
        return
    try:
        killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def _isolated_environment(home: Path) -> dict[str, str]:
    config = os.environ.get("UV_CONFIG_FILE")
    if config:
        config_path = Path(config).expanduser().resolve()
    else:
        config_home = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
        user_config = config_home.expanduser() / "uv" / "uv.toml"
        config_path = user_config.resolve() if user_config.is_file() else Path(os.devnull)
    env = {
        "PATH": os.environ.get("PATH", os.defpath),
        "HOME": str(home),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
        "UV_CONFIG_FILE": str(config_path),
        "UV_PYTHON_DOWNLOADS": "never",
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
    }
    for name in ("UV_DEFAULT_INDEX", "UV_INDEX_URL", "UV_INDEX", "UV_EXTRA_INDEX_URL"):
        if name in os.environ:
            env[name] = os.environ[name]
    return env


def locked_preflight(
    workspace: Path,
    *,
    timeout: float,
    clock: Callable[[], float] = time.monotonic,
    deadline: float | None = None,
) -> None:
    """Require the locked dev environment and explicit repository suite.

    ``deadline`` is an absolute cutoff on ``clock``; callers holding one must
    pass it so a delay before this call cannot re-anchor the cutoff later.
    """
    if deadline is None:
        deadline = clock() + timeout
    env = _isolated_environment(workspace.parent / "home")
    if cache := os.environ.get("UV_CACHE_DIR"):
        env["UV_CACHE_DIR"] = str(Path(cache).expanduser().resolve())
    _run(workspace, LOCKED_PREFLIGHT, env=env, timeout=timeout, deadline=deadline, clock=clock)


def prepare_candidate(
    source: Path,
    base: str,
    path: str,
    text: str,
    *,
    timeout: float,
    task_ref: str,
    clock: Callable[[], float] = time.monotonic,
    runtime_deadline: float | None = None,
) -> Candidate:
    """Test the committed base, then stage exactly one inert Markdown blob.

    ``timeout`` caps preparation from entry; ``runtime_deadline`` is the
    absolute budget cutoff on the same monotonic ``clock``.
    Expiry or a subprocess timeout names the binding limit.
    """
    preparation_deadline = clock() + timeout
    if runtime_deadline is not None and runtime_deadline <= preparation_deadline:
        cutoff = runtime_deadline
        reason = "Runtime budget expired during candidate preparation (max_runtime_minutes)"
    else:
        cutoff = preparation_deadline
        reason = f"Candidate preparation exceeded its {timeout:g}-second preparation limit"

    def remaining() -> float:
        left = cutoff - clock()
        if left <= 0:
            raise PilotError(reason)
        return left

    def bounded(action: Callable[[float], _T], limit: float | None = None) -> _T:
        left = remaining()
        seconds = min(left, limit) if limit is not None else left
        try:
            return action(seconds)
        except CommandTimeout as error:
            # A launch delay can make the global cutoff bind instead of the command cap;
            # _run decided which limit bound before cleanup could move the clock.
            if seconds < left and not error.deadline_bound:
                raise
            raise PilotError(f"{reason}: {error}") from error

    _validate_proposal(path, text)
    slug, task = validate_task_ref(task_ref).split("/")
    if not _SHA.fullmatch(base):
        raise PilotError("GitHub did not return a valid base commit SHA")
    with TemporaryDirectory(prefix="release-flow-docs-") as directory:
        root = Path(directory).resolve()
        home = root / "home"
        home.mkdir()
        env = _isolated_environment(home)
        workspace = root / "work"
        bounded(
            lambda seconds: _run(
                root,
                (
                    "git",
                    "clone",
                    "--no-local",
                    "--no-checkout",
                    "--template=",
                    "--",
                    str(source.resolve()),
                    str(workspace),
                ),
                env=env,
                timeout=seconds,
                deadline=cutoff,
                clock=clock,
            ),
            30,
        )

        def git(*args: str, input_text: str | None = None) -> str:
            return bounded(
                lambda seconds: _run(
                    workspace,
                    ("git", "-c", f"core.hooksPath={os.devnull}", *args),
                    env=env,
                    timeout=seconds,
                    input_text=input_text,
                    deadline=cutoff,
                    clock=clock,
                ),
                30,
            )

        git("checkout", "--detach", base)
        plan = git("show", f"{base}:specs/{slug}/plan.md")
        if not re.search(rf"(?m)^\s*-\s+\[[ xX]\]\s+{task}(?=\s|:)", plan):
            raise PilotError(f"DAH task {task_ref} is not in the protected base plan")
        destination = workspace / path

        def verify_path() -> None:
            for component in (Path(path), *Path(path).parents):
                entry = workspace / component
                if entry.is_symlink() or (
                    entry.exists()
                    and not (entry.is_file() if entry == destination else entry.is_dir())
                ):
                    raise PilotError(
                        "Pilot path must be a regular Markdown file with real directories"
                    )

        verify_path()
        existing = git("ls-tree", base, "--", path)
        if existing and not existing.startswith("100644 blob "):
            raise PilotError("Pilot only replaces regular non-executable Markdown files")

        bounded(
            lambda seconds: locked_preflight(
                workspace, timeout=seconds, clock=clock, deadline=cutoff
            )
        )
        # Test code comes from the current protected base, never from the proposal.
        if git("status", "--porcelain", "--untracked-files=normal"):
            raise PilotError("Locked preflight left the isolated checkout dirty")
        verify_path()
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(text.encode("utf-8"))
        git("add", "--", path)
        if git("diff", "--cached", "--name-only", "--no-renames", base) != path:
            raise PilotError("Candidate must change exactly the approved Markdown path")
        blob = git("rev-parse", f":{path}")
        if blob != git("hash-object", "--stdin", input_text=text):
            raise PilotError("Git filters changed the submitted Markdown blob")
        index_entry = git("ls-files", "-s", "--", path)
        if not index_entry.startswith(f"100644 {blob} 0\t"):
            raise PilotError("Candidate must use regular non-executable file mode")
        candidate = Candidate(base, git("write-tree"), blob)
        remaining()
    # Cleanup can also overrun; never return a candidate past either deadline.
    remaining()
    return candidate


class DocsPilot:
    """One proposal and at most one draft PR per durable pilot run."""

    def __init__(
        self,
        source: Path,
        backlog: Backlog,
        repo: Repository,
        base: str,
        budget: BudgetConfig,
    ) -> None:
        self.source = source
        self.backlog = backlog
        self.repo = repo
        self.base = base
        self.budget = budget
        self._clock = time.monotonic

    def enqueue(
        self,
        task_ref: str,
        path: str,
        text: str,
        *,
        mode: str,
        premium_requests: float | None = None,
    ) -> WorkItem:
        """Queue an immutable proposal without executing it or writing to GitHub."""
        _validate_proposal(path, text)
        validate_task_ref(task_ref)
        if mode not in {"human", "autonomous"}:
            raise ValueError("Approval mode must be human or autonomous")
        if premium_requests is not None and (
            not math.isfinite(premium_requests) or premium_requests < 0
        ):
            raise ValueError("Authoring premium requests must be finite and nonnegative")
        base_sha = self.repo.get_branch(self.base).commit.sha
        if not _SHA.fullmatch(base_sha):
            raise PilotError("GitHub did not return a valid base commit SHA")
        item = self.backlog.enqueue(
            self.repo.full_name,
            text,
            lane=LANE,
            task_ref=task_ref,
            path=path,
            mode=mode,
            base=self.base,
            base_sha=base_sha,
            premium_requests=premium_requests,
        )
        if item.mode != mode or item.premium_requests != premium_requests:
            raise PilotError("Duplicate proposal already has a different approval or usage record")
        return item

    def ledger(self, item: WorkItem) -> RunLedger:
        """Open the normal Release Flow ledger for this pilot work item."""
        return RunLedger(item.run_id, directory=self.backlog.directory)

    def _item(self, run_id: str) -> WorkItem:
        item = self.backlog.get(run_id)
        if (item.repo, item.lane, item.base) != (self.repo.full_name.casefold(), LANE, self.base):
            raise PilotError("Run belongs to a different repository, branch, or lane")
        return item

    @contextmanager
    def _exclusive(self) -> Iterator[None]:
        try:
            import fcntl
        except ImportError as error:
            raise PilotError("Pilot requires a POSIX host for durable run locking") from error
        repository = quote(self.repo.full_name.casefold(), safe="")
        lock_path = self.backlog.directory / f"pilot-{repository}.lock"
        with lock_path.open("a", encoding="utf-8") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise PilotError(
                    "Another pilot operation is already active for this repository"
                ) from error
            yield

    def _require_enabled(self, budget: BudgetManager) -> None:
        if not self._github(budget, lambda: self.backlog.is_enabled(self.repo.full_name)):
            raise PilotError("Docs pilot is paused; the owner must enable it")

    def verify_rules(self) -> None:
        """Require the expected active GitHub rules before making pilot writes."""
        _, rules = self.repo.requester.requestJsonAndCheck(
            "GET", f"{self.repo.url}/rules/branches/{quote(self.base, safe='')}"
        )
        if not isinstance(rules, list):
            raise PilotError("GitHub did not return effective base-branch rules")
        reviews = False
        checks = False
        for rule in rules:
            parameters = rule.get("parameters", {})
            if rule.get("type") == "pull_request":
                reviews |= (
                    parameters.get("required_approving_review_count", 0) >= 1
                    and parameters.get("require_code_owner_review") is True
                    and parameters.get("dismiss_stale_reviews_on_push") is True
                    and parameters.get("require_last_push_approval") is True
                )
            elif rule.get("type") == "required_status_checks":
                checks |= parameters.get("strict_required_status_checks_policy") is True and any(
                    check.get("context") == REQUIRED_CHECK and check.get("integration_id") == 15368
                    for check in parameters.get("required_status_checks", ())
                )
        if not (reviews and checks):
            raise PilotError(
                "GitHub base branch must require Locked preflight and code-owner reviews"
            )

    def approve(self, run_id: str, tree: str, *, approved: bool) -> None:
        """Record a human decision for the exact pending tree, never for a later edit."""
        item = self._item(run_id)
        with self._exclusive():
            ledger = self.ledger(item)
            snapshot = ledger.restore()
            if item.mode != "human" or snapshot.checkpoints.get("approval_pending") != tree:
                raise PilotError("No matching candidate awaits human approval")
            if any(record.action == _APPROVAL for record in snapshot.approvals):
                raise PilotError("The candidate already has a recorded decision")
            ledger.record_approval(action=_APPROVAL, approved=approved, actor="local-operator")

    def run(self, run_id: str) -> int | None:
        """Prepare, wait for a decision, publish, or reconcile without duplicate creation."""
        attempt_started = self._clock()
        item = self._item(run_id)
        with self._exclusive():
            ledger = self.ledger(item)
            snapshot = ledger.restore()
            if snapshot.pull_request_ids:
                return int(snapshot.pull_request_ids[0])
            checkpoints = snapshot.checkpoints
            branch = f"release-flow/docs-{run_id}"
            sha = checkpoints.get("candidate_sha")
            budget = BudgetManager(
                self.budget, ledger, clock=self._clock, attempt_started=attempt_started
            )
            if "pr_attempted" in checkpoints:
                # Read-only and bounded by the runtime limit; a timeout keeps the marker.
                return self._reconcile(
                    item, ledger, branch, checkpoints["pr_attempted"], sha, budget
                )

            self._require_enabled(budget)
            self._github(budget, self.verify_rules)
            self._github(budget, lambda: self._require_no_prior_submission(item))
            base = self._github(budget, lambda: self.repo.get_branch(self.base).commit.sha)
            if item.base_sha != base:
                raise PilotError("Protected base advanced; enqueue again against the new base")
            # A candidate is trusted only once a later iteration start, recorded after a
            # runtime check, commits it; a checkpoint whose write crossed the deadline is not.
            if "candidate" in checkpoints and snapshot.iteration_count:
                candidate = Candidate(**json.loads(checkpoints["candidate"]))
                if candidate.base != base:
                    raise PilotError("Saved candidate is not based on the queued base")
            else:
                if budget.remaining_iterations == 0:
                    raise PilotError("Pilot iteration budget is exhausted (max_iterations)")
                candidate = prepare_candidate(
                    self.source,
                    base,
                    item.path,
                    item.text,
                    timeout=PREPARATION_LIMIT_SECONDS,
                    task_ref=item.task_ref,
                    clock=budget.clock,
                    runtime_deadline=budget.runtime_deadline(),
                )
                # Never persist a candidate that finished after the runtime deadline.
                budget.remaining_runtime_seconds()
                ledger.record_checkpoint("task_ref", item.task_ref)
                # The task_ref write is durable I/O; recheck right before saving.
                budget.remaining_runtime_seconds()
                ledger.record_checkpoint("candidate", json.dumps(asdict(candidate), sort_keys=True))
                # The candidate write is durable I/O too; begin_iteration rechecks runtime
                # and its record is what makes the candidate eligible for reuse.
                budget.begin_iteration()
            # The iteration write can consume the remaining runtime, and a saved
            # candidate still needs to pass the resumed attempt's runtime check.
            budget.remaining_runtime_seconds()
            authorized = self._authorized(item, ledger, candidate)
            # Recording approval or the approval-wait checkpoint can consume runtime.
            budget.remaining_runtime_seconds()
            if not authorized:
                return None

            pending = ledger.restore().pending_publications
            reservation = budget.reserve_publication(
                "pull_request", reuse_unsent=pending[0].reservation_id if pending else None
            )
            if sha is None:
                sha = self._create_commit(item, candidate, budget)
                ledger.record_checkpoint("candidate_sha", sha)
            self._github(budget, self.verify_rules)
            if self._github(budget, lambda: self.repo.get_branch(self.base).commit.sha) != (
                candidate.base
            ):
                raise PilotError("Protected base advanced before publication")
            self._ensure_branch(branch, sha, budget)
            title = f"docs: update {Path(item.path).name}"
            body = self._body(item, candidate, sha)
            self._before_write(budget)
            ledger.record_checkpoint("pr_attempted", reservation)
            # A crash with only the marker is uncertain. Only a local refusal
            # before calling GitHub can make this reservation safe to retry.
            try:
                self._require_enabled(budget)
                deadline = budget.runtime_deadline()
            except (BudgetLimitError, PilotError, sqlite3.Error):
                ledger.record_pr_attempt_not_sent(reservation)
                raise
            try:
                pr = self._create_draft(
                    title=title,
                    body=body,
                    head=branch,
                    deadline=deadline,
                    clock=budget.clock,
                )
            except RequestNotSent as error:
                # The worker did not reach the send boundary; keep the reservation.
                ledger.record_pr_attempt_not_sent(reservation)
                if isinstance(error, CommandTimeout) and error.deadline_bound:
                    raise BudgetLimitError(
                        "max_runtime_minutes",
                        "Budget limit max_runtime_minutes expired before the draft request "
                        "was sent.",
                    ) from None
                raise PilotError(f"Draft request was not sent: {error}") from None
            except CommandTimeout as error:
                if error.deadline_bound:
                    raise BudgetLimitError(
                        "max_runtime_minutes",
                        f"Budget limit max_runtime_minutes expired during the draft request. "
                        f"{_PR_UNCERTAIN}",
                    ) from None
                raise PilotError(_PR_UNCERTAIN) from None
            except BudgetLimitError as error:
                raise BudgetLimitError(error.limit_name, f"{error} {_PR_UNCERTAIN}") from error
            except (GithubException, OSError, PilotError, ValueError):
                raise PilotError(_PR_UNCERTAIN) from None
            # Even a completed PR can lazily fetch its nested repositories.
            # A failure here cannot prove the draft request was not sent.
            try:
                number = self._github(budget, lambda: self._confirmed_pr_number(pr, item, branch, sha))
            except BudgetLimitError as error:
                raise BudgetLimitError(error.limit_name, f"{error} {_PR_UNCERTAIN}") from error
            except (GithubException, OSError, PilotError, ValueError):
                raise PilotError(_PR_UNCERTAIN) from None
            if number is None:
                raise PilotError(
                    "GitHub did not confirm the expected draft; reconciliation required"
                )
            ledger.record_publication_created(
                action="pull_request", reservation_id=reservation, identifier=str(number)
            )
            # Keep the known PR ID even if the durable write exhausted the budget.
            budget.remaining_runtime_seconds()
            return number

    def _require_no_prior_submission(self, item: WorkItem) -> None:
        for prior in self.backlog.list(item.repo, LANE):
            if prior.run_id != item.run_id and (prior.base, prior.task_ref, prior.path) == (
                item.base,
                item.task_ref,
                item.path,
            ):
                snapshot = self.ledger(prior).restore()
                if "pr_attempted" in snapshot.checkpoints:
                    raise PilotError(
                        f"Run {prior.run_id} already submitted this task and path; "
                        "reconcile or handle its PR before starting other work"
                    )

    def _authorized(self, item: WorkItem, ledger: RunLedger, candidate: Candidate) -> bool:
        for approval in ledger.restore().approvals:
            if approval.action == _APPROVAL:
                if not approval.approved:
                    raise PilotError("Human denied publication of this candidate")
                return True
        if item.mode == "human":
            ledger.record_checkpoint("approval_pending", candidate.tree)
            return False
        ledger.record_approval(action=_APPROVAL, approved=True, actor="autonomous-docs-policy")
        return True

    def _before_write(self, budget: BudgetManager) -> None:
        self._require_enabled(budget)
        budget.remaining_runtime_seconds()

    @staticmethod
    def _github(budget: BudgetManager, action: Callable[[], _T]) -> _T:
        """Run one read, but stop waiting for it at the runtime deadline.

        A budget stop takes precedence over the call's own error. Only reads use
        this path: a call still pending at the cutoff is abandoned on a daemon
        thread, so writes go through the killable ``_write`` worker instead.
        """
        deadline = budget.runtime_deadline()
        outcome: list[_T] = []
        failure: list[BaseException] = []
        done = threading.Event()

        def call() -> None:
            try:
                outcome.append(action())
            except BaseException as error:  # noqa: BLE001 - re-raised on the caller thread
                failure.append(error)
            finally:
                done.set()

        threading.Thread(target=call, name="release-flow-github", daemon=True).start()
        finished = done.wait(max(0.0, deadline - budget.clock()))
        budget.remaining_runtime_seconds()
        if not finished:
            raise BudgetLimitError(
                "max_runtime_minutes",
                "Budget limit max_runtime_minutes expired during a bounded read.",
            )
        if failure:
            raise failure[0]
        return outcome[0]

    def _create_draft(
        self, *, title: str, body: str, head: str, deadline: float, clock: Callable[[], float]
    ) -> PullRequest:
        pull = dict(title=title, body=body, head=head, base=self.base, draft=True)
        data = self._post("/pulls", pull, deadline=deadline, clock=clock)
        return PullRequest(self.repo.requester, {}, data, completed=True)

    def _post(
        self, path: str, body: dict[str, object], *, deadline: float, clock: Callable[[], float]
    ) -> dict[str, object]:
        # A socket timeout doesn't bound a whole HTTP exchange (e.g. a trickling
        # response), and a thread cannot be stopped. Kill a one-shot client at the
        # absolute deadline so nothing it would still send can start after cutoff.
        requester = self.repo.requester
        settings = requester.kwargs
        auth = settings["auth"]
        if not isinstance(auth, Auth.Token):
            raise RequestNotSent("Docs pilot writes require token authentication")
        worker = Path(__file__).resolve().with_name("_pilot_write.py")
        payload = {
            "token": auth.token,
            "settings": {
                key: settings[key] for key in ("base_url", "user_agent", "verify", "timeout")
            },
            "deadline": deadline,
            "backlog_uri": self.backlog.path.absolute().as_uri() + "?mode=ro",
            "repo": self.repo.full_name,
            "url": self.repo.url,
            "path": path,
            "body": body,
        }
        data = _run(
            worker.parent,
            (sys.executable, "-P", str(worker)),
            env=dict(os.environ),
            timeout=settings["timeout"],
            input_text=json.dumps(payload),
            deadline=deadline,
            clock=clock,
            not_sent_code=NOT_SENT,
            sent_marker=SENDING,
        )
        result = json.loads(data)
        if not isinstance(result, dict):
            raise ValueError("GitHub returned a non-object response")
        return result

    def _write(self, budget: BudgetManager, path: str, body: dict[str, object]) -> dict[str, Any]:
        """Send one Git data write, stopping (and killing) it at the runtime deadline."""
        self._before_write(budget)
        try:
            data = self._post(
                path, body, deadline=budget.runtime_deadline(), clock=budget.clock
            )
        except (GithubException, OSError, PilotError, ValueError) as error:
            # A budget stop takes precedence over the write's own failure.
            budget.remaining_runtime_seconds()
            if isinstance(error, CommandTimeout) and error.deadline_bound:
                raise BudgetLimitError(
                    "max_runtime_minutes",
                    "Budget limit max_runtime_minutes expired during a GitHub write.",
                ) from None
            raise PilotError(f"GitHub write {path} failed: {error}") from None
        budget.remaining_runtime_seconds()
        return data

    def _create_commit(self, item: WorkItem, candidate: Candidate, budget: BudgetManager) -> str:
        def base_shas() -> tuple[str, str]:
            base = self.repo.get_git_commit(candidate.base)
            return base.sha, base.tree.sha

        base_sha, base_tree_sha = self._github(budget, base_shas)
        encoded = base64.b64encode(item.text.encode("utf-8")).decode("ascii")
        blob = self._write(budget, "/git/blobs", {"content": encoded, "encoding": "base64"})
        if blob.get("sha") != candidate.blob:
            raise PilotError("Uploaded Markdown blob differs from the verified candidate")
        entry = {"path": item.path, "mode": "100644", "type": "blob", "sha": candidate.blob}
        tree = self._write(budget, "/git/trees", {"tree": [entry], "base_tree": base_tree_sha})
        if tree.get("sha") != candidate.tree:
            raise PilotError("Uploaded tree differs from the verified candidate")
        message = (
            f"docs: update {Path(item.path).name}\n\nRefs: {item.task_ref}\nRun-ID: {item.run_id}"
        )
        commit = self._write(
            budget,
            "/git/commits",
            {"message": message, "tree": candidate.tree, "parents": [base_sha]},
        )
        sha = commit.get("sha")
        if (
            not isinstance(sha, str)
            or not _SHA.fullmatch(sha)
            or (commit.get("tree") or {}).get("sha") != candidate.tree
        ):
            raise PilotError("GitHub did not return the verified candidate commit")
        return sha

    def _ensure_branch(self, branch: str, sha: str, budget: BudgetManager) -> None:
        ref_sha: object
        try:
            ref_sha = self._github(
                budget, lambda: self.repo.get_git_ref(f"heads/{branch}").object.sha
            )
        except GithubException as error:
            if error.status != 404:
                raise
            created = self._write(budget, "/git/refs", {"ref": f"refs/heads/{branch}", "sha": sha})
            ref_sha = (created.get("object") or {}).get("sha")
        if ref_sha != sha:
            raise PilotError("Pilot branch does not point to the approved commit")

    def _reconcile(
        self,
        item: WorkItem,
        ledger: RunLedger,
        branch: str,
        reservation: str,
        sha: str | None,
        budget: BudgetManager,
    ) -> int:
        owner = item.repo.split("/", 1)[0]

        def verified_number() -> int | None:
            # PyGithub may lazily GET missing PR fields, so resolve them under the deadline.
            pulls = list(
                self.repo.get_pulls(state="all", head=f"{owner}:{branch}", base=self.base)
            )
            if not sha or len(pulls) != 1:
                return None
            return self._confirmed_pr_number(pulls[0], item, branch, sha)

        number = self._github(budget, verified_number)
        if number is None:
            raise PilotError("Draft PR outcome remains uncertain; no second create will be sent")
        ledger.record_publication_created(
            action="pull_request", reservation_id=reservation, identifier=str(number)
        )
        budget.remaining_runtime_seconds()
        return number

    @staticmethod
    def _marker(item: WorkItem, sha: str) -> str:
        return f"<!-- release-flow-docs:{item.run_id}:{item.task_ref}:{sha} -->"

    def _confirmed_pr_number(
        self, pr: PullRequest, item: WorkItem, branch: str, sha: str
    ) -> int | None:
        try:
            if pr.draft is not True or not self._matches_pr(pr, item, branch, sha):
                return None
            number = pr.number
        except (BadAttributeException, IncompletableObject):
            return None
        return number if type(number) is int and number > 0 else None

    def _matches_pr(self, pr: PullRequest, item: WorkItem, branch: str, sha: str) -> bool:
        body = pr.body
        if not isinstance(body, str) or self._marker(item, sha) not in body.splitlines():
            return False
        head, base = pr.head, pr.base
        if head is None or base is None:
            return False
        if head.sha != sha or head.ref != branch or base.ref != self.base:
            return False
        for side in (head, base):
            repo = side.repo
            name = repo.full_name if repo is not None else None
            if not isinstance(name, str) or name.casefold() != item.repo:
                return False
        return True

    def _body(self, item: WorkItem, candidate: Candidate, sha: str) -> str:
        return (
            f"{self._marker(item, sha)}\n\n"
            "## Internal documentation pilot\n\n"
            f"- Refs: `{item.task_ref}`\n- Run ID: `{item.run_id}`\n"
            f"- Path: `{item.path}`\n- Base tested: `{candidate.base}`\n"
            f"- Candidate: `{sha}` (tree `{candidate.tree}`)\n"
            f"- Locked preflight passed: `{' '.join(LOCKED_PREFLIGHT)}`\n"
            f"- Publication policy: `{item.mode}`; draft only, human-owned merge.\n"
        )
