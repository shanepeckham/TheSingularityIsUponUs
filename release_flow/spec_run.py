"""Run the DAH RPI loop for a spec in a local target checkout and open one draft PR."""

import asyncio
import base64
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Coroutine, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from github import GithubException, InputGitTreeElement
from github.PullRequest import PullRequest
from github.Repository import Repository

from .approval import _matches_path_pattern
from .backlog import Backlog, WorkItem
from .budget import BudgetManager, unresolved_usage_error
from .config import BudgetConfig
from .ledger import RunLedger
from .pilot import PilotError, _isolated_environment, _run

if TYPE_CHECKING:
    from copilot.generated.session_events import SessionEvent

LANE = "spec-run"
_APPROVAL = "publish_spec_draft"
_SHA = re.compile(r"[0-9a-f]{40}\Z")
_SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z")
_MAX_SPEC_BYTES = 256 * 1024
_MAX_FILES = 200
_MAX_FILE_BYTES = 1024 * 1024
TRANSCRIPT_NAME = "transcript.jsonl"
# Changes here could weaken the review and CI gates that keep merge human-owned.
DENIED_PATHS = (
    ".git/**",
    ".github/workflows/**",
    ".github/CODEOWNERS",
    "CODEOWNERS",
    "docs/CODEOWNERS",
    ".release-flow/**",
)
_TEST_ENV = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "UV_CACHE_DIR", "JAVA_HOME", "GOPATH")

Agent = Callable[[Path, str, BudgetManager], Coroutine[Any, Any, str]]


@dataclass(frozen=True)
class SpecRequest:
    """Owner inputs captured immutably at intake."""

    spec: str
    allowed_paths: tuple[str, ...]
    test_command: tuple[str, ...]

    @classmethod
    def load(cls, text: str) -> "SpecRequest":
        data = json.loads(text)
        return cls(data["spec"], tuple(data["allowed_paths"]), tuple(data["test_command"]))


@dataclass(frozen=True)
class SpecCandidate:
    """Content-addressed evidence for the tested change set."""

    base: str
    tree: str
    files: tuple[str, ...]


def spec_slug(spec_path: str) -> str:
    """Derive the DAH spec slug used in Refs trailers."""
    parts = PurePosixPath(spec_path).parts
    if len(parts) >= 3 and parts[0] == "specs" and _SLUG.fullmatch(parts[1]):
        return parts[1]
    slug = re.sub(r"[^a-z0-9]+", "-", PurePosixPath(spec_path).stem.casefold()).strip("-")
    if not slug:
        raise PilotError("Cannot derive a spec slug from the spec file name")
    return slug


def resolve_spec(source: Path, spec: str | Path) -> tuple[str, str]:
    """Return the repo-relative path and text of a Markdown spec inside the checkout."""
    root = source.resolve()
    given = Path(spec).expanduser()
    resolved = (given if given.is_absolute() else root / given).resolve()
    try:
        relative = resolved.relative_to(root).as_posix()
    except ValueError as error:
        raise PilotError(f"Spec must be inside the target checkout {root}") from error
    if relative.split("/", 1)[0] in {".git", ".release-flow"}:
        raise PilotError("Spec must not live in Git or Release Flow state")
    if resolved.suffix.casefold() != ".md" or not resolved.is_file():
        raise PilotError("Spec must be an existing Markdown (.md) file")
    data = resolved.read_bytes()
    if not data.strip() or len(data) > _MAX_SPEC_BYTES:
        raise PilotError("Spec must be nonempty and at most 256 KiB")
    return relative, data.decode("utf-8")


def list_specs(source: Path, limit: int = 500) -> list[str]:
    """List tracked and untracked Markdown files the operator may pick as a spec."""
    try:
        output = subprocess.run(
            (
                "git",
                "-C",
                str(source),
                "ls-files",
                "-z",
                "--cached",
                "--others",
                "--exclude-standard",
            ),
            capture_output=True,
            check=True,
            timeout=10,
        ).stdout.decode("utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError) as error:
        raise PilotError(
            f"Cannot list Markdown files in {source}; is it a Git checkout?"
        ) from error
    specs = sorted(
        {
            path
            for path in output.split("\0")
            if path.casefold().endswith(".md")
            and not {".git", ".release-flow", "node_modules"}.intersection(path.split("/"))
            and (source / path).is_file()
        }
    )
    return specs[:limit]


def parse_allowed_paths(value: str | list[str] | tuple[str, ...]) -> tuple[str, ...]:
    """Parse owner globs; reject absolute, parent, and empty patterns."""
    items = value.replace(",", "\n").splitlines() if isinstance(value, str) else list(value)
    patterns = tuple(dict.fromkeys(item.strip() for item in items if item.strip()))
    if not patterns:
        raise PilotError("Specify at least one allowed path glob, for example src/**")
    for pattern in patterns:
        if pattern.startswith("/") or ".." in PurePosixPath(pattern).parts or "\\" in pattern:
            raise PilotError(f"Allowed path {pattern!r} must be relative to the repository")
    return patterns


def parse_test_command(value: str | list[str] | tuple[str, ...]) -> tuple[str, ...]:
    """Split the owner's test command without invoking a shell."""
    command = tuple(shlex.split(value) if isinstance(value, str) else value)
    if not command:
        raise PilotError("Specify the test command that must pass before publication")
    return command


def _test_environment() -> dict[str, str]:
    env = {name: os.environ[name] for name in _TEST_ENV if name in os.environ}
    env.setdefault("PATH", os.defpath)
    return env


def build_prompt(repo: str, item: WorkItem, request: SpecRequest) -> str:
    """Ask DAH RPI to deliver the spec within the owner's limits."""
    slug = spec_slug(item.path)
    return f"""You are working in an isolated clone of {repo}. The specification is `{item.path}`.

Use the Disciplined AI Harness RPI workflow in auto mode to deliver this specification:
research, plan, implement with tests, and review. Keep DAH artifacts in `specs/{slug}/`
(create it with `python3 -m dah new {slug}` if it does not exist) and cite `{slug}/T-###`
task IDs in `log.md`.

Limits enforced by the controller; a change outside them stops the run:
- Change only files matching: {", ".join(request.allowed_paths)}, plus `specs/{slug}/**`.
- Never change CI workflows, CODEOWNERS, or Git configuration.
- Do not push, open pull requests, or contact GitHub. The controller publishes a draft.
- The controller runs `{shlex.join(request.test_command)}`; it must pass.

If a decision or evidence is missing, record the blocker in `specs/{slug}/state.json`
and stop instead of guessing. Finish with a short summary of changes and evidence.
"""


def _record_sdk_activity(ledger: RunLedger, event: "SessionEvent") -> None:
    kind, data = event.type.value, event.data
    model = {
        "session.start": data.selected_model,
        "session.model_change": data.new_model,
        "assistant.usage": data.model,
    }.get(kind)
    if model and model.strip():
        ledger.record_spec_activity("model", model)
    action = {
        "subagent.started": "Started",
        "subagent.completed": "Completed",
        "subagent.failed": "Failed",
    }.get(kind)
    if action and data.agent_name:
        ledger.record_spec_activity("agent", f"{action}: {data.agent_name}")


_DAH_PHASES = frozenset({"research", "plan", "implement", "review", "done"})
_SECRET = re.compile(
    r"(gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
    r"(?i:bearer|token|password|secret|api[_-]?key)\s*[:=]\s*\S+)"
)
_TRANSCRIPT_ENTRIES = 2000
_TRANSCRIPT_TEXT = 2000


def _excerpt(value: object, limit: int = _TRANSCRIPT_TEXT) -> str:
    text = value if isinstance(value, str) else json.dumps(value, default=str, sort_keys=True)
    text = _SECRET.sub("[redacted]", text.strip())
    return text if len(text) <= limit else text[:limit] + " … [truncated]"


class Transcript:
    """Append a bounded, redacted view of SDK conversation events for operator review."""

    def __init__(self, path: Path, workspace: Path, ledger: RunLedger) -> None:
        self.path = path
        self.workspace = workspace
        self.ledger = ledger
        self.phase = ""
        self.entries = 0
        self.tools: dict[str, str] = {}
        self.started = time.time()
        self.checked = 0.0
        self.lock = threading.Lock()

    def _current_phase(self) -> str:
        """Read the DAH phase the agent records in its spec state; never guess it."""
        now = time.monotonic()
        if now - self.checked < 1:
            return self.phase
        self.checked = now
        newest: tuple[float, str] | None = None
        for state in self.workspace.glob("specs/*/state.json"):
            try:
                modified = state.stat().st_mtime
                if modified < self.started or (newest and modified <= newest[0]):
                    continue
                phase = json.loads(state.read_text(encoding="utf-8")).get("phase")
            except (OSError, ValueError, AttributeError):
                continue
            if isinstance(phase, str) and phase in _DAH_PHASES:
                newest = (modified, phase)
        if newest and newest[1] != self.phase:
            self.phase = newest[1]
            self.ledger.record_spec_activity("phase", self.phase)
        return self.phase

    def _describe(self, kind: str, data: Any) -> tuple[str, str] | None:
        if kind == "user.message":
            return "Controller prompt", _excerpt(data.content or "")
        if kind == "assistant.message" and data.content:
            return "Assistant", _excerpt(data.content)
        if kind == "tool.execution_start" and data.tool_name:
            if data.tool_call_id:
                self.tools[data.tool_call_id] = data.tool_name
            arguments = "" if data.arguments is None else _excerpt(data.arguments, 600)
            return f"Tool call: {data.tool_name}", arguments
        if kind == "tool.execution_complete":
            name = self.tools.pop(data.tool_call_id or "", "tool")
            outcome = "failed" if data.success is False else "completed"
            result = getattr(data.result, "content", None) or getattr(data.error, "message", None)
            text = result or (data.error if isinstance(data.error, str) else "")
            return f"Tool {outcome}: {name}", _excerpt(text or "", 600)
        if kind.startswith("subagent.") and (data.agent_display_name or data.agent_name):
            action = kind.split(".", 1)[1].capitalize()
            return f"Subagent {action}: {data.agent_display_name or data.agent_name}", ""
        if kind == "skill.invoked" and data.name:
            return f"Skill invoked: {data.name}", ""
        if kind == "session.error":
            return "Session error", _excerpt(data.message or "")
        return None

    def record(self, event: "SessionEvent") -> None:
        """Persist one display entry; failures here must not stop the agent session."""
        try:
            with self.lock:
                if self.entries > _TRANSCRIPT_ENTRIES:
                    return
                described = self._describe(event.type.value, event.data)
                if described is None:
                    return
                title, text = described
                self.entries += 1
                if self.entries > _TRANSCRIPT_ENTRIES:
                    title, text = "Transcript limit reached", "Later events are not recorded."
                entry = {
                    "time": event.timestamp.isoformat() if event.timestamp else "",
                    "phase": self._current_phase(),
                    "type": event.type.value,
                    "title": title[:200],
                    "text": text,
                }
                with self.path.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(entry, sort_keys=True) + "\n")
        except (OSError, ValueError, AttributeError):
            pass


def read_transcript(path: Path, limit: int = _TRANSCRIPT_ENTRIES + 1) -> list[dict[str, str]]:
    """Return well-formed transcript entries, skipping a partially written final line."""
    entries: list[dict[str, str]] = []
    try:
        with path.open(encoding="utf-8") as handle:
            for line in handle:
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if isinstance(entry, dict):
                    entries.append({key: str(entry.get(key, "")) for key in _TRANSCRIPT_KEYS})
                if len(entries) >= limit:
                    break
    except OSError:
        return []
    return entries


_TRANSCRIPT_KEYS = ("time", "phase", "type", "title", "text")


class CopilotAgent:
    """Run one budgeted Copilot SDK session with the DAH plugin loaded."""

    def __init__(
        self, plugin_path: Path | None, *, model: str | None = None, timeout: float = 3600
    ) -> None:
        self.plugin_path = plugin_path
        self.model = model
        self.timeout = timeout

    async def __call__(self, workspace: Path, prompt: str, budget: BudgetManager) -> str:
        from copilot.client import CopilotClient

        from .harness import load_harness_plugin

        options: dict[str, object] = {"working_directory": str(workspace)}
        budget.ledger.record_spec_activity("step", "Starting Copilot session")
        if self.model:
            options["model"] = self.model
            budget.ledger.record_spec_activity("requested_model", self.model)
        if self.plugin_path is not None:
            plugin = load_harness_plugin(self.plugin_path)
            options.update(plugin.session_options())
            budget.ledger.record_harness_loaded(
                plugin_path=str(plugin.root),
                agents=plugin.agent_names,
                skills=plugin.skill_names,
            )
        local_cli = Path(sys.prefix) / "copilot-cli/node_modules/.bin/copilot"
        cli = os.environ.get("COPILOT_CLI_PATH") or (
            str(local_cli) if local_cli.is_file() else "copilot"
        )
        # A cached CLI update can switch RPC protocols even with a pinned executable.
        client: Any = CopilotClient(
            {"cli_path": cli, "env": {**os.environ, "COPILOT_AUTO_UPDATE": "false"}}
        )
        try:
            try:
                await client.start()
            except (FileNotFoundError, ValueError, RuntimeError) as error:
                raise PilotError(
                    f"Copilot CLI startup failed: {error}. "
                    "Check COPILOT_CLI_PATH and SDK compatibility. "
                    "For SDK 0.1.22 use @github/copilot@0.0.403."
                ) from error
            session: Any = await client.create_session(options)
            try:
                transcript = Transcript(
                    workspace.parent / TRANSCRIPT_NAME, workspace, budget.ledger
                )

                def observe(event: "SessionEvent") -> None:
                    _record_sdk_activity(budget.ledger, event)
                    transcript.record(event)

                unsubscribe = session.on(observe)
                try:
                    budget.ledger.record_spec_activity("step", "Running DAH RPI in Copilot")
                    response = await budget.send_and_wait(session, prompt, timeout=self.timeout)
                finally:
                    unsubscribe()
            finally:
                await session.destroy()
        finally:
            await client.stop()
        data = getattr(response, "data", response)
        return str(getattr(data, "content", data) or "")


class SpecRun:
    """One spec, one isolated RPI execution, and at most one draft PR per run."""

    def __init__(
        self,
        source: Path,
        backlog: Backlog,
        repo: Repository,
        base: str,
        budget: BudgetConfig,
        *,
        agent: Agent | None = None,
        test_timeout: float = 1800,
    ) -> None:
        self.source = source.resolve()
        self.backlog = backlog
        self.repo = repo
        self.base = base
        self.budget = budget
        self.agent = agent
        self.test_timeout = test_timeout

    @property
    def switch(self) -> str:
        """Backlog key for this lane's pause switch, separate from the docs pilot."""
        return f"{self.repo.full_name}#{LANE}"

    def enqueue(
        self,
        spec: str | Path,
        *,
        allowed_paths: str | list[str] | tuple[str, ...],
        test_command: str | list[str] | tuple[str, ...],
        mode: str,
    ) -> WorkItem:
        """Snapshot the spec and run inputs without executing anything."""
        if mode not in {"human", "autonomous"}:
            raise ValueError("Approval mode must be human or autonomous")
        path, text = resolve_spec(self.source, spec)
        request = SpecRequest(
            text, parse_allowed_paths(allowed_paths), parse_test_command(test_command)
        )
        base_sha = self.repo.get_branch(self.base).commit.sha
        if not _SHA.fullmatch(base_sha):
            raise PilotError("GitHub did not return a valid base commit SHA")
        item = self.backlog.enqueue(
            self.repo.full_name,
            json.dumps(asdict(request), sort_keys=True),
            lane=LANE,
            path=path,
            mode=mode,
            base=self.base,
            base_sha=base_sha,
        )
        if item.mode != mode:
            raise PilotError("The same spec run is already queued with a different approval mode")
        return item

    def ledger(self, item: WorkItem) -> RunLedger:
        return RunLedger(item.run_id, directory=self.backlog.directory)

    def _blocked_run(self, item: WorkItem) -> RunLedger:
        ledger = self.ledger(item)
        state = ledger.restore()
        if (
            state.pull_request_ids
            or state.pending_publications
            or {"candidate", "pr_attempted"}.intersection(state.checkpoints)
            or not unresolved_usage_error(state)
        ):
            raise PilotError(
                "Only usage-blocked runs without a candidate or publication can be recovered here."
            )
        return ledger

    def verify_usage(
        self, run_id: str, reservation_id: str, premium_requests: float, evidence: str
    ) -> None:
        """Record spend attested by the local operator against a specific call."""
        item = self._item(run_id)
        with self._exclusive():
            if self.backlog.replacement(run_id):
                raise PilotError("This run has been superseded; use its replacement.")
            self._blocked_run(item).verify_usage(reservation_id, premium_requests, evidence)

    def resubmit(self, run_id: str) -> WorkItem:
        """Queue one linked replacement with the saved spec and the current base."""
        item = self._item(run_id)
        with self._exclusive():
            if replacement := self.backlog.replacement(run_id):
                return replacement
            self._blocked_run(item)
            base_sha = self.repo.get_branch(self.base).commit.sha
            if not _SHA.fullmatch(base_sha):
                raise PilotError("GitHub did not return a valid base commit SHA")
            return self.backlog.enqueue(
                item.repo,
                item.text,
                lane=LANE,
                path=item.path,
                mode=item.mode,
                base=item.base,
                base_sha=base_sha,
                retry_of=item.run_id,
            )

    def workspace(self, run_id: str) -> Path:
        return self.backlog.directory / "spec-runs" / run_id

    def patch_path(self, run_id: str) -> Path:
        return self.workspace(run_id) / "candidate.patch"

    def transcript_path(self, run_id: str) -> Path:
        return self.workspace(run_id) / TRANSCRIPT_NAME

    def _item(self, run_id: str) -> WorkItem:
        item = self.backlog.get(run_id)
        if (item.repo, item.lane, item.base) != (self.repo.full_name.casefold(), LANE, self.base):
            raise PilotError("Run belongs to a different repository, branch, or lane")
        return item

    @contextmanager
    def _exclusive(self) -> Iterator[None]:
        import fcntl

        repository = quote(self.repo.full_name.casefold(), safe="")
        lock_path = self.backlog.directory / f"spec-run-{repository}.lock"
        with lock_path.open("a", encoding="utf-8") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise PilotError(
                    "Another spec run is already active for this repository"
                ) from error
            yield

    def _require_enabled(self) -> None:
        if not self.backlog.is_enabled(self.switch):
            raise PilotError("Spec runs are paused; the owner must enable them")

    def verify_review_rule(self) -> None:
        """Require GitHub to enforce human review before merge of autonomous drafts."""
        _, rules = self.repo.requester.requestJsonAndCheck(
            "GET", f"{self.repo.url}/rules/branches/{quote(self.base, safe='')}"
        )
        if not isinstance(rules, list) or not any(
            rule.get("type") == "pull_request"
            and rule.get("parameters", {}).get("required_approving_review_count", 0) >= 1
            for rule in rules
        ):
            raise PilotError(
                f"Autonomous spec runs need a {self.base} rule requiring at least one "
                "approving review; use human mode or add the rule"
            )

    def approve(self, run_id: str, tree: str, *, approved: bool) -> None:
        """Record a decision for the exact pending tree."""
        item = self._item(run_id)
        with self._exclusive():
            ledger = self.ledger(item)
            snapshot = ledger.restore()
            if item.mode != "human" or snapshot.checkpoints.get("approval_pending") != tree:
                raise PilotError("No matching candidate awaits human approval")
            if any(record.action == _APPROVAL for record in snapshot.approvals):
                raise PilotError("The candidate already has a recorded decision")
            ledger.record_approval(action=_APPROVAL, approved=approved, actor="local-operator")
            if not approved:
                shutil.rmtree(self.workspace(run_id) / "work", ignore_errors=True)

    def run(self, run_id: str) -> int | None:
        """Prepare, wait for a decision, publish, or reconcile without duplicate creation."""
        item = self._item(run_id)
        with self._exclusive():
            if self.backlog.replacement(run_id):
                raise PilotError("This run has been superseded; use its replacement.")
            ledger = self.ledger(item)
            snapshot = ledger.restore()
            if snapshot.pull_request_ids:
                return int(snapshot.pull_request_ids[0])
            checkpoints = snapshot.checkpoints
            branch = f"release-flow/spec-{run_id}"
            sha = checkpoints.get("candidate_sha")
            if "pr_attempted" in checkpoints:
                return self._reconcile(item, ledger, branch, checkpoints["pr_attempted"], sha)
            if any(a.action == _APPROVAL and not a.approved for a in snapshot.approvals):
                raise PilotError("Human denied publication of this candidate")

            self._require_enabled()
            budget = BudgetManager(self.budget, ledger)
            if "candidate" in checkpoints:
                candidate = SpecCandidate(**json.loads(checkpoints["candidate"]))
                candidate = SpecCandidate(candidate.base, candidate.tree, tuple(candidate.files))
                self._verify_workspace(item, candidate)
            else:
                if self.repo.get_branch(self.base).commit.sha != item.base_sha:
                    raise PilotError("Base branch advanced; enqueue the spec again")
                budget.begin_iteration()
                ledger.record_checkpoint("spec", item.path)
                candidate = self._prepare(item, budget)
                ledger.record_checkpoint("candidate", json.dumps(asdict(candidate), sort_keys=True))

            if not self._authorized(item, ledger, candidate):
                ledger.record_spec_activity("step", "Waiting for candidate approval")
                return None
            ledger.record_spec_activity("step", "Preparing draft publication")
            if item.mode == "autonomous":
                self.verify_review_rule()
            pending = ledger.restore().pending_publications
            reservation = (
                pending[0].reservation_id if pending else budget.reserve_publication("pull_request")
            )
            if self.repo.get_branch(self.base).commit.sha != candidate.base:
                raise PilotError("Base branch advanced before publication; enqueue again")
            if sha is None:
                sha = self._create_commit(item, candidate)
                ledger.record_checkpoint("candidate_sha", sha)
            self._ensure_branch(branch, sha)
            self._require_enabled()
            ledger.record_checkpoint("pr_attempted", reservation)
            try:
                pr = self.repo.create_pull(
                    title=f"feat: implement {spec_slug(item.path)}",
                    body=self._body(item, candidate, sha),
                    head=branch,
                    base=self.base,
                    draft=True,
                )
            except (GithubException, TimeoutError, OSError) as error:
                raise PilotError(
                    "Draft PR outcome uncertain; rerun to reconcile, not to recreate"
                ) from error
            if pr.draft is not True or not self._matches_pr(pr, item, branch, sha):
                raise PilotError("GitHub did not confirm the expected draft; reconcile required")
            ledger.record_publication_created(
                action="pull_request", reservation_id=reservation, identifier=str(pr.number)
            )
            ledger.record_spec_activity("step", "Draft PR created")
            shutil.rmtree(self.workspace(run_id) / "work", ignore_errors=True)
            return pr.number

    def _git(self, workspace: Path, *args: str, timeout: float = 60) -> str:
        env = _isolated_environment(workspace.parent / "home")
        return _run(
            workspace,
            ("git", "-c", f"core.hooksPath={os.devnull}", *args),
            env=env,
            timeout=timeout,
        )

    def _tree_entries(
        self, workspace: Path, tree: str, paths: "list[str] | tuple[str, ...]", *flags: str
    ) -> list[str]:
        output = self._git(workspace, "ls-tree", "-r", "-z", *flags, tree, "--", *paths)
        return [entry for entry in output.split("\0") if entry]

    def _snapshot_tree(self, workspace: Path) -> str:
        self._git(workspace, "add", "--all")
        return self._git(workspace, "write-tree")

    def _prepare(self, item: WorkItem, budget: BudgetManager) -> SpecCandidate:
        if self.agent is None:
            raise PilotError("No agent is configured for spec runs")
        request = SpecRequest.load(item.text)
        budget.ledger.record_spec_activity("step", "Preparing isolated checkout")
        root = self.workspace(item.run_id)
        shutil.rmtree(root, ignore_errors=True)
        (root / "home").mkdir(parents=True)
        workspace = root / "work"
        _run(
            root,
            (
                "git",
                "clone",
                "--no-local",
                "--no-checkout",
                "--template=",
                "--",
                str(self.source),
                str(workspace),
            ),
            env=_isolated_environment(root / "home"),
            timeout=300,
        )
        try:
            self._git(workspace, "checkout", "--detach", item.base_sha)
        except PilotError as error:
            raise PilotError(
                f"Base {item.base_sha[:12]} is not in the local checkout; run git fetch there"
            ) from error
        # The agent must not be able to push into the owner's checkout.
        self._git(workspace, "remote", "remove", "origin")
        self._git(workspace, "config", "user.name", "Release Flow")
        self._git(workspace, "config", "user.email", "release-flow@users.noreply.github.com")
        (workspace / ".git/info").mkdir(parents=True, exist_ok=True)
        (workspace / ".git/info/exclude").write_text(".eval/\n", encoding="utf-8")
        spec_file = workspace / item.path
        for component in (Path(item.path), *Path(item.path).parents[:-1]):
            if (workspace / component).is_symlink():
                raise PilotError("Spec path in the base commit must not traverse a symlink")
        if not spec_file.is_file() or spec_file.read_text(encoding="utf-8") != request.spec:
            spec_file.parent.mkdir(parents=True, exist_ok=True)
            spec_file.write_text(request.spec, encoding="utf-8")

        if self.agent is None:
            raise PilotError("Set DAH_PLUGIN_PATH or --harness-plugin-path to run the RPI agent")
        prompt = build_prompt(self.repo.full_name, item, request)
        summary = asyncio.run(self.agent(workspace, prompt, budget))
        budget.ledger.record_checkpoint("agent_summary", summary[-4000:])

        budget.ledger.record_spec_activity("step", "Checking candidate paths")
        candidate = self._candidate(item, request, workspace)
        budget.ledger.record_spec_activity("step", "Running validation command")
        _run(workspace, request.test_command, env=_test_environment(), timeout=self.test_timeout)
        if self._snapshot_tree(workspace) != candidate.tree:
            raise PilotError("The test command changed tracked files; fix it to be read-only")
        self.patch_path(item.run_id).write_text(
            self._git(workspace, "diff", "--cached", "--no-renames", candidate.base),
            encoding="utf-8",
        )
        return candidate

    def _candidate(self, item: WorkItem, request: SpecRequest, workspace: Path) -> SpecCandidate:
        tree = self._snapshot_tree(workspace)
        changes = self._git(
            workspace, "diff", "--cached", "-z", "--name-only", "--no-renames", item.base_sha
        ).split("\0")
        changes = [path for path in changes if path]
        if not changes:
            raise PilotError("The agent produced no changes for this spec")
        if len(changes) > _MAX_FILES:
            raise PilotError(f"Change set exceeds {_MAX_FILES} files")
        allowed = (*request.allowed_paths, f"specs/{spec_slug(item.path)}/**", item.path)
        for path in changes:
            if any(_matches_path_pattern(path, pattern) for pattern in DENIED_PATHS):
                raise PilotError(f"Change to protected path {path} blocks publication")
            if not any(_matches_path_pattern(path, pattern) for pattern in allowed):
                raise PilotError(f"Change to {path} is outside the allowed paths")
        for entry in self._tree_entries(workspace, tree, changes, "-l"):
            meta, _ = entry.split("\t", 1)
            mode, kind, _, size = meta.split()
            if mode not in {"100644", "100755"} or kind != "blob" or int(size) > _MAX_FILE_BYTES:
                raise PilotError("Changes must be regular files of at most 1 MiB")
        return SpecCandidate(item.base_sha, tree, tuple(changes))

    def _verify_workspace(self, item: WorkItem, candidate: SpecCandidate) -> None:
        workspace = self.workspace(item.run_id) / "work"
        if not workspace.is_dir() or self._snapshot_tree(workspace) != candidate.tree:
            raise PilotError("Saved workspace no longer matches the tested candidate")

    def _authorized(self, item: WorkItem, ledger: RunLedger, candidate: SpecCandidate) -> bool:
        for approval in ledger.restore().approvals:
            if approval.action == _APPROVAL:
                return approval.approved
        if item.mode == "human":
            ledger.record_checkpoint("approval_pending", candidate.tree)
            return False
        ledger.record_approval(action=_APPROVAL, approved=True, actor="autonomous-spec-policy")
        return True

    def _create_commit(self, item: WorkItem, candidate: SpecCandidate) -> str:
        workspace = self.workspace(item.run_id) / "work"
        base = self.repo.get_git_commit(candidate.base)
        modes = {
            line.split("\t", 1)[1]: line.split()[0]
            for line in self._tree_entries(workspace, candidate.tree, candidate.files)
        }
        elements = []
        for path in candidate.files:
            self._require_enabled()
            if path not in modes:
                elements.append(InputGitTreeElement(path, "100644", "blob", sha=None))
                continue
            data = (workspace / path).read_bytes()
            blob = self.repo.create_git_blob(base64.b64encode(data).decode("ascii"), "base64")
            elements.append(InputGitTreeElement(path, modes[path], "blob", sha=blob.sha))
        tree = self.repo.create_git_tree(elements, base_tree=base.tree)
        if tree.sha != candidate.tree:
            raise PilotError("Uploaded tree differs from the tested candidate")
        self._require_enabled()
        slug = spec_slug(item.path)
        message = (
            f"feat: implement {slug}\n\nSpec: {item.path}\nRefs: {slug}\nRun-ID: {item.run_id}"
        )
        commit = self.repo.create_git_commit(message, tree=tree, parents=[base])
        if not _SHA.fullmatch(commit.sha) or commit.tree.sha != candidate.tree:
            raise PilotError("GitHub did not return the tested candidate commit")
        return commit.sha

    def _ensure_branch(self, branch: str, sha: str) -> None:
        try:
            ref = self.repo.get_git_ref(f"heads/{branch}")
        except GithubException as error:
            if error.status != 404:
                raise
            self._require_enabled()
            ref = self.repo.create_git_ref(f"refs/heads/{branch}", sha)
        if ref.object.sha != sha:
            raise PilotError("Spec-run branch does not point to the approved commit")

    def _reconcile(
        self, item: WorkItem, ledger: RunLedger, branch: str, reservation: str, sha: str | None
    ) -> int:
        owner = item.repo.split("/", 1)[0]
        pulls = list(self.repo.get_pulls(state="all", head=f"{owner}:{branch}", base=self.base))
        if (
            not sha
            or len(pulls) != 1
            or pulls[0].draft is not True
            or not self._matches_pr(pulls[0], item, branch, sha)
        ):
            raise PilotError("Draft PR outcome remains uncertain; no second create will be sent")
        number = pulls[0].number
        ledger.record_publication_created(
            action="pull_request", reservation_id=reservation, identifier=str(number)
        )
        return number

    @staticmethod
    def _marker(item: WorkItem, sha: str) -> str:
        return f"<!-- release-flow-spec:{item.run_id}:{sha} -->"

    def _matches_pr(self, pr: PullRequest, item: WorkItem, branch: str, sha: str) -> bool:
        return (
            self._marker(item, sha) in (pr.body or "").splitlines()
            and pr.head.sha == sha
            and pr.head.ref == branch
            and pr.base.ref == self.base
        )

    def _body(self, item: WorkItem, candidate: SpecCandidate, sha: str) -> str:
        request = SpecRequest.load(item.text)
        files = "".join(f"- `{path}`\n" for path in candidate.files)
        lineage = f"- Replaces run: `{item.retry_of}`\n" if item.retry_of else ""
        return (
            f"{self._marker(item, sha)}\n\n## Spec run (DAH RPI)\n\n"
            f"- Spec: `{item.path}`\n- Refs: `{spec_slug(item.path)}`\n- Run ID: `{item.run_id}`\n"
            f"{lineage}- Base tested: `{candidate.base}`\n- Candidate: `{sha}` (tree `{candidate.tree}`)\n"
            f"- Test command passed: `{shlex.join(request.test_command)}`\n"
            f"- Allowed paths: `{', '.join(request.allowed_paths)}`\n"
            f"- Approval: `{item.mode}`; draft only, human-owned merge.\n\n"
            f"### Changed files\n\n{files}"
        )
