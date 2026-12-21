"""Publish reviewed-scope Markdown proposals without running an agent on the host."""

import base64
import json
import math
import os
import re
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote

from github import GithubException, InputGitTreeElement
from github.PullRequest import PullRequest
from github.Repository import Repository

from .backlog import Backlog, WorkItem, validate_task_ref
from .budget import BudgetManager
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


class PilotError(RuntimeError):
    """A pilot gate refused work or requires owner intervention."""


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
) -> str:
    try:
        result = subprocess.run(
            args,
            cwd=cwd,
            env=env,
            input=input_text,
            capture_output=True,
            check=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.CalledProcessError as error:
        details = (error.stderr or error.stdout or "").strip()[-2000:]
        raise PilotError(
            f"{' '.join(args[:2])} failed (exit {error.returncode}): {details}"
        ) from error
    except (OSError, subprocess.TimeoutExpired) as error:
        raise PilotError(f"{' '.join(args[:2])} could not complete: {error}") from error
    return result.stdout.strip()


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


def locked_preflight(workspace: Path, *, timeout: float) -> None:
    """Require the locked dev environment and explicit repository suite."""
    env = _isolated_environment(workspace.parent / "home")
    if cache := os.environ.get("UV_CACHE_DIR"):
        env["UV_CACHE_DIR"] = str(Path(cache).expanduser().resolve())
    _run(workspace, LOCKED_PREFLIGHT, env=env, timeout=timeout)


def prepare_candidate(
    source: Path,
    base: str,
    path: str,
    text: str,
    *,
    timeout: float,
    task_ref: str,
) -> Candidate:
    """Test the committed base, then stage exactly one inert Markdown blob."""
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
        _run(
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
            timeout=30,
        )

        def git(*args: str, input_text: str | None = None) -> str:
            return _run(
                workspace,
                ("git", "-c", f"core.hooksPath={os.devnull}", *args),
                env=env,
                timeout=30,
                input_text=input_text,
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

        locked_preflight(workspace, timeout=timeout)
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
        return Candidate(base, git("write-tree"), blob)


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

    def _require_enabled(self) -> None:
        if not self.backlog.is_enabled(self.repo.full_name):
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
        item = self._item(run_id)
        with self._exclusive():
            ledger = self.ledger(item)
            snapshot = ledger.restore()
            if snapshot.pull_request_ids:
                return int(snapshot.pull_request_ids[0])
            checkpoints = snapshot.checkpoints
            branch = f"release-flow/docs-{run_id}"
            sha = checkpoints.get("candidate_sha")
            if "pr_attempted" in checkpoints:
                return self._reconcile(item, ledger, branch, checkpoints["pr_attempted"], sha)

            self._require_enabled()
            self.verify_rules()
            self._require_no_prior_submission(item)
            budget = BudgetManager(self.budget, ledger)
            base = self.repo.get_branch(self.base).commit.sha
            if item.base_sha != base:
                raise PilotError("Protected base advanced; enqueue again against the new base")
            if "candidate" in checkpoints:
                candidate = Candidate(**json.loads(checkpoints["candidate"]))
                if candidate.base != base:
                    raise PilotError("Saved candidate is not based on the queued base")
            else:
                timeout = min(600, self.budget.max_runtime_minutes * 60)
                if budget.remaining_iterations == 0 or timeout == 0:
                    raise PilotError("Pilot iteration or runtime budget is exhausted")
                candidate = prepare_candidate(
                    self.source,
                    base,
                    item.path,
                    item.text,
                    timeout=timeout,
                    task_ref=item.task_ref,
                )
                ledger.record_checkpoint("task_ref", item.task_ref)
                ledger.record_checkpoint("candidate", json.dumps(asdict(candidate), sort_keys=True))

            if not ledger.restore().iteration_count:
                budget.begin_iteration()
            if not self._authorized(item, ledger, candidate):
                return None

            pending = ledger.restore().pending_publications
            reservation = (
                pending[0].reservation_id if pending else budget.reserve_publication("pull_request")
            )
            if sha is None:
                sha = self._create_commit(item, candidate)
                ledger.record_checkpoint("candidate_sha", sha)
            self.verify_rules()
            if self.repo.get_branch(self.base).commit.sha != candidate.base:
                raise PilotError("Protected base advanced before publication")
            self._ensure_branch(branch, sha)
            self._require_enabled()
            ledger.record_checkpoint("pr_attempted", reservation)
            try:
                pr = self.repo.create_pull(
                    title=f"docs: update {Path(item.path).name}",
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
                raise PilotError(
                    "GitHub did not confirm the expected draft; reconciliation required"
                )
            ledger.record_publication_created(
                action="pull_request", reservation_id=reservation, identifier=str(pr.number)
            )
            return pr.number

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

    def _create_commit(self, item: WorkItem, candidate: Candidate) -> str:
        base = self.repo.get_git_commit(candidate.base)
        self._require_enabled()
        encoded = base64.b64encode(item.text.encode("utf-8")).decode("ascii")
        blob = self.repo.create_git_blob(encoded, "base64")
        if blob.sha != candidate.blob:
            raise PilotError("Uploaded Markdown blob differs from the verified candidate")
        self._require_enabled()
        tree = self.repo.create_git_tree(
            [InputGitTreeElement(item.path, "100644", "blob", sha=blob.sha)],
            base_tree=base.tree,
        )
        if tree.sha != candidate.tree:
            raise PilotError("Uploaded tree differs from the verified candidate")
        self._require_enabled()
        message = (
            f"docs: update {Path(item.path).name}\n\nRefs: {item.task_ref}\nRun-ID: {item.run_id}"
        )
        commit = self.repo.create_git_commit(message, tree=tree, parents=[base])
        if not _SHA.fullmatch(commit.sha) or commit.tree.sha != candidate.tree:
            raise PilotError("GitHub did not return the verified candidate commit")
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
            raise PilotError("Pilot branch does not point to the approved commit")

    def _reconcile(
        self,
        item: WorkItem,
        ledger: RunLedger,
        branch: str,
        reservation: str,
        sha: str | None,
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
        return f"<!-- release-flow-docs:{item.run_id}:{item.task_ref}:{sha} -->"

    def _matches_pr(self, pr: PullRequest, item: WorkItem, branch: str, sha: str) -> bool:
        return (
            self._marker(item, sha) in (pr.body or "").splitlines()
            and pr.head.sha == sha
            and pr.head.ref == branch
            and pr.base.ref == self.base
            and all(
                side.repo and side.repo.full_name.casefold() == item.repo
                for side in (pr.head, pr.base)
            )
        )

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
