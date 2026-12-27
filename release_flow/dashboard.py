"""Loopback-only browser controls for the docs pilot and spec-run lane."""

import base64
import hashlib
import json
import logging
import os
import secrets
import shlex
import sqlite3
from collections.abc import Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock, Thread
from urllib.parse import parse_qs, urlencode, urlsplit

from github import Auth, Github, GithubException

from .backlog import CANCELLED, Backlog, WorkItem
from .budget import BudgetLimitError, unresolved_usage_error
from .config import BudgetConfig
from .dashboard_api import MissionControl, UnknownRun, explain_failure, operator_excerpt
from .harness import HARNESS_ADAPTERS, HarnessPlugin, HarnessPluginError, discover_plugins
from .ledger import LedgerCorruptionError, LedgerSnapshot, RunLedger
from .pilot import LANE, DocsPilot, PilotError
from .pilot_metrics import collect_baseline
from .spec_run import LANE as SPEC_LANE
from .spec_run import (
    TRANSCRIPT_NAME,
    DEFAULT_AGENT,
    DEFAULT_REVIEWER,
    DEFAULT_SPEC_AGENT,
    GENERATED_SPEC_NAME,
    LEGACY_FILE_BLOCK,
    MERGE_APPROVAL,
    MIB,
    SPEC_APPROVAL,
    FileBlock,
    candidate_review_pending,
    SpecRequest,
    SpecRun,
    cancel_spec_run,
    copilot_factory,
    inspect_target,
    list_models,
    list_specs,
    read_transcript,
    repair_history,
    resolve_spec,
    saved_file_block,
    spec_cancellation_reason,
    spec_slug,
)

logger = logging.getLogger(__name__)
_MAX_PATCH_VIEW = 256 * 1024
_MAX_CONVERSATION = 300
_ERRORS = (PilotError, BudgetLimitError, HarnessPluginError, ValueError, OSError, sqlite3.Error)
_STATUS_SCRIPT = """
function setStatus(id, value) {
    const element = document.getElementById(id);
    if (element.textContent !== value) element.textContent = value;
}

async function updateStatus() {
    try {
        const response = await fetch(new URL("/status", window.location.origin), {
            cache: "no-store",
            redirect: "error",
            signal: AbortSignal.timeout(5000)
        });
        if (response.status === 401) throw new Error("Open the dashboard and sign in again.");
        if (!response.ok && response.status !== 409) {
            throw new Error(`Dashboard returned HTTP ${response.status}.`);
        }
        const status = await response.json();
        if (!response.ok) throw new Error(status.error);
        setStatus("spec-activity", status.spec);
        setStatus("docs-activity", status.docs);
        for (const [field, value] of Object.entries(status.spec_details ?? {})) {
            const id = `spec-${field}-${status.spec_run_id}`;
            if (document.getElementById(id)) setStatus(id, value);
        }
        if (status.spec_details) {
            const blocked = Boolean(status.spec_details.blocker);
            const blocker = document.getElementById(`spec-blocker-${status.spec_run_id}`);
            const start = document.getElementById(`spec-start-${status.spec_run_id}`);
            if (blocker) blocker.hidden = !blocked;
            if (start) start.hidden = blocked || Boolean(status.spec_running);
        }
        const labels = {done: "Done", current: "In progress", blocked: "Blocked",
                        cancelled: "Cancelled", pending: "Not started"};
        (status.spec_stages ?? []).forEach((state, index) => {
            const stage = document.getElementById(`spec-stage-${index}-${status.spec_run_id}`);
            if (!stage || stage.dataset.state === state) return;
            stage.dataset.state = state;
            stage.querySelector(".stage-state").textContent = labels[state] ?? state;
            if (state === "current" || state === "blocked") {
                stage.setAttribute("aria-current", "step");
            } else {
                stage.removeAttribute("aria-current");
            }
        });
        setStatus("live-status",
            "Run status updates automatically. Refresh for recovery actions, candidates or PR links.");
    } catch (error) {
        setStatus("live-status", `Live status unavailable. ${error.message}`);
    } finally {
        setTimeout(updateStatus, 2000);
    }
}

updateStatus();
"""
_STATUS_SCRIPT_HASH = base64.b64encode(hashlib.sha256(_STATUS_SCRIPT.encode()).digest()).decode()
_STYLE = """
* { box-sizing: border-box }
body { background: #101927; color: #eef4ff; font: 1rem/1.5 system-ui, sans-serif;
       margin: 0 auto; max-width: 76rem; padding: 1.5rem }
h1, h2, h3 { line-height: 1.2; margin-top: 0 }
small { color: #c4d2e7 }
section, article { background: #1a283b; border: 1px solid #536984; border-radius: .75rem;
                   padding: 1.2rem; margin-block: 1rem }
a { color: #b0dbff } button, input, select, textarea { font: inherit; max-width: 100% }
button { background: #b0dbff; border: 1px solid #b0dbff; border-radius: .35rem;
         color: #132234; cursor: pointer; padding: .45rem .8rem }
button.stop { background: #ffcece; border-color: #ffcece }
:focus-visible { outline: 3px solid #ffdc80; outline-offset: 3px }
input, select, textarea { background: #101927; border: 1px solid #8398b2; color: inherit;
                          border-radius: .3rem; padding: .4rem; width: 100% }
label { display: block; margin-bottom: .65rem }
textarea { min-height: 10rem } pre { white-space: pre-wrap; overflow-wrap: anywhere }
.grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 22rem), 1fr));
        gap: 1rem }
.actions { display: flex; flex-wrap: wrap; align-items: end; gap: .6rem }
.notice { border-left: .3rem solid #b0dbff; padding: .5rem 1rem }
.run-meta { background: #101927; border-radius: .35rem; padding: .75rem }
.run-meta dt { color: #b0dbff; font-weight: 600 }
.run-meta dd { margin: 0 0 .45rem; overflow-wrap: anywhere }
.stages { display: flex; flex-wrap: wrap; gap: .4rem; list-style: none; margin: 0 0 .75rem;
          padding: 0 }
.stages li { border: 2px solid #536984; border-radius: 2rem; padding: .25rem .8rem;
             color: #c4d2e7 }
.stages li + li::before { content: "→"; margin-right: .4rem; color: #8398b2 }
.stages li[data-state="done"] { border-color: #8fd6a8; color: #d9f5e3 }
.stages li[data-state="current"] { background: #ffdc80; border-color: #ffdc80; color: #132234;
                                   font-weight: 700 }
.stages li[data-state="blocked"] { background: #ffcece; border-color: #ffcece; color: #132234;
                                   font-weight: 700 }
.stage-state { font-size: .8em }
.conversation { list-style: none; padding: 0; margin: 0 }
.conversation li { border-left: .25rem solid #536984; margin: .4rem 0; padding: .2rem .7rem }
.conversation li[data-type="assistant.message"] { border-color: #b0dbff }
.conversation li[data-type^="tool."] { border-color: #8fd6a8 }
.conversation li[data-type^="subagent."], .conversation li[data-type="skill.invoked"] {
    border-color: #ffdc80 }
.conversation li[data-type="session.error"] { border-color: #ffcece }
.conversation pre { background: #101927; margin: .3rem 0; max-height: 18rem; overflow: auto;
                    padding: .4rem }
.preview pre { background: #101927; max-height: 28rem; overflow: auto; padding: .75rem }
"""


def _spec_resume_error(state: LedgerSnapshot) -> BudgetLimitError | None:
    if (
        state.pull_request_ids
        or state.pending_publications
        or "pr_attempted" in state.checkpoints
        or ("candidate" in state.checkpoints and not candidate_review_pending(state.checkpoints))
    ):
        return None  # Publication and reconciliation don't start an agent call.
    return unresolved_usage_error(state)


def _execution_evidence(state: LedgerSnapshot) -> str:
    if not state.first_event_timestamp:
        return "No execution recorded."
    return (
        f"Iterations started: {state.iteration_count}. Agent calls recorded: {state.agent_calls}."
    )


def _spec_details(
    state: LedgerSnapshot,
    *,
    failed: bool = False,
    cancelled: bool = False,
    running: bool = False,
    generated: bool = False,
) -> dict[str, str]:
    activity = state.spec_activity
    model = activity.get("model")
    requested = activity.get("requested_model")
    # A running call holds its own reservation open; that is progress, not a blocker.
    blocker = None if running else _spec_resume_error(state)
    if blocker and blocker.limit_name == "incomplete_call":
        explanation = (
            "Another attempt is blocked by an incomplete call reservation. "
            "If the call is still running, wait for it to finish."
        )
    else:
        explanation = str(blocker) if blocker else ""
    if blocker and state.unknown_usage_reasons:
        explanation += " Recorded reason: " + "; ".join(state.unknown_usage_reasons.values())
    if explanation:
        explanation = (
            f"Previous blocker: {explanation}"
            if cancelled
            else f"{explanation} Increasing the budget will not clear this block."
        )
    return {
        "step": activity.get("step", "No step reported"),
        "model": model
        or (f"{requested} (requested; not yet reported)" if requested else "Not reported"),
        "agent": activity.get("agent", "No subagent event reported"),
        "recent": "\n".join(state.recent_spec_activity) or "No events recorded",
        "evidence": _execution_evidence(state),
        "blocker": explanation,
        "stage_note": _stage_view(
            state, failed=failed or bool(explanation), cancelled=cancelled, generated=generated
        )[1],
    }


SPEC_STAGE = "Spec"
STAGES = ("Research", "Plan", "Implement", "Test", "Review", "Approval", "Draft PR", "Merge")
_STAGE_LABELS = {
    "done": "Done",
    "current": "In progress",
    "blocked": "Blocked",
    "cancelled": "Cancelled",
    "pending": "Not started",
}
_PHASE_STAGE = {"research": 0, "plan": 1, "implement": 2, "review": 2, "done": 2}
_TEST_STEPS = {"Checking candidate paths", "Running validation command"}
_MERGE_STEPS = ("Marking PR ready", "Waiting for GitHub checks", "Squash-merging", "Auto-merge")


def stage_names(generated: bool) -> tuple[str, ...]:
    return (SPEC_STAGE, *STAGES) if generated else STAGES


def _stage_view(
    state: LedgerSnapshot,
    *,
    failed: bool = False,
    cancelled: bool = False,
    generated: bool = False,
) -> tuple[list[str], str]:
    """Derive stage states; prompt runs gain a leading Spec stage."""
    if not generated:
        return _implementation_stages(state, failed=failed, cancelled=cancelled)
    checkpoints = state.checkpoints
    decisions = [a.approved for a in state.approvals if a.action == SPEC_APPROVAL]
    waiting = "spec_approval_pending" in checkpoints and not decisions
    if "generated_spec" in checkpoints and not waiting and all(decisions):
        states, note = _implementation_stages(state, failed=failed, cancelled=cancelled)
        return ["done", *states], note
    later = ["pending"] * len(STAGES)
    if cancelled:
        return [CANCELLED, *later], (
            "Cancelled. This run cannot be resumed. Saved evidence is still available."
        )
    if decisions:
        return ["blocked", *later], "The generated spec was denied. Queue a refined prompt."
    if waiting:
        return ["current", *later], "Spec written. Waiting for spec approval before implementing."
    step = state.spec_activity.get("step", "")
    if not step:
        return ["pending", *later], "Not started."
    note = f"{step}."
    if failed:
        return ["blocked", *later], note + " The run stopped here; see the blocker or lane status."
    return ["current", *later], note


def _implementation_stages(
    state: LedgerSnapshot, *, failed: bool = False, cancelled: bool = False
) -> tuple[list[str], str]:
    """Derive stage states from saved controller steps, checkpoints and the reported DAH phase."""
    checkpoints = state.checkpoints
    step = state.spec_activity.get("step", "")
    phase = state.spec_activity.get("phase", "")
    approvals = [a for a in state.approvals if a.action != SPEC_APPROVAL]
    denied = bool(approvals) and not approvals[-1].approved
    current: int | None
    if "merged" in checkpoints:
        number = state.pull_request_ids[0] if state.pull_request_ids else "?"
        return ["done"] * len(STAGES), f"PR #{number} merged."
    if state.pull_request_ids:
        number = state.pull_request_ids[0]
        if step.startswith(_MERGE_STEPS) or failed:
            current, note = 7, f"Draft PR #{number} created. {step}."
        else:
            states = ["done"] * (len(STAGES) - 1) + ["pending"]
            return states, f"Draft PR #{number} created. Merge is human-owned for this run."
    elif "pr_attempted" in checkpoints or step == "Preparing draft publication":
        current, note = 6, "Publishing the approved candidate as a draft PR."
    elif denied:
        current, note, failed = 5, "Publication was denied.", True
    elif "candidate" in checkpoints:
        if step.startswith("Reviewing with") or (
            step == "Starting Copilot session" and "review" not in checkpoints
        ):
            current, note = 4, f"{step}."
        elif approvals:
            current, note = 6, "Candidate approved. Resume the run to publish the draft."
        else:
            current, note = 5, "Candidate tested. Waiting for a publication decision."
            if step.startswith("Review verdict"):
                note = f"{step}. " + note
    elif step in _TEST_STEPS:
        current, note = 3, f"{step}."
    elif step == "Starting Copilot session" or step.startswith("Running ") or phase:
        current = _PHASE_STAGE.get(phase, 0)
        note = (
            f"Agent reports phase: {phase}."
            if phase
            else f"{step or 'The agent is running'}; the phase is not reported yet."
        )
    elif step:
        current, note = 0, f"{step}."
    else:
        current, note = None, "Not started."
    states = [
        "pending" if current is None or index > current else "done" for index in range(len(STAGES))
    ]
    if cancelled:
        if current is not None:
            states[current] = CANCELLED
        note = "Cancelled. This run cannot be resumed. Saved evidence is still available."
    elif current is not None:
        states[current] = "blocked" if failed else "current"
        if failed:
            note += " The run stopped here; see the blocker or lane status."
    return states, note


def _generated(item: WorkItem) -> bool:
    """Report whether a spec run writes its spec from a prompt; unreadable items do not."""
    try:
        return bool(SpecRequest.load(item.text).prompt)
    except (KeyError, TypeError, ValueError, PilotError):
        return False


# The largest form (prompt → spec → implement with start) posts 18 fields.
_MAX_FORM_FIELDS = 32
_MISSION_ASSETS = {
    "/": ("index.html", "text/html"),
    "/assets/mission-control.css": ("mission-control.css", "text/css"),
    "/assets/mission-control.js": ("mission-control.js", "text/javascript"),
}
_MISSION_ACTIONS = {
    "/spec/enable",
    "/spec/pause",
    "/spec/run",
    "/spec/decide",
    "/spec/verify-usage",
    "/spec/resubmit",
    "/spec/repair-review",
    "/spec/cancel",
    "/spec/blocker",
    "/spec/resume-decision",
}


class Dashboard:
    """Translate owner actions to the existing, gated pilot API."""

    def __init__(
        self,
        source: Path,
        backlog: Backlog,
        repo: str,
        base: str,
        *,
        plugin_path: Path | None = None,
        model: str | None = None,
        protected_paths: tuple[str, ...] = (),
    ) -> None:
        self.source = source
        self.plugin_path = plugin_path
        self.model = model
        self.protected_paths = protected_paths
        self.models: list[str] = []
        self.spec_switch = f"{repo}#{SPEC_LANE}"
        self.backlog = backlog
        self.repo = repo
        self.base = base
        self.token = secrets.token_hex(32)
        password = secrets.token_urlsafe(24)
        self.password = password
        self.authorization = b"Basic " + base64.b64encode(f"operator:{password}".encode())
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.lock = Lock()
        self.pause_revision = 0
        self.jobs: dict[str, tuple[str, Future[str]]] = {}
        self.legacy_blocks: dict[tuple[str, int], FileBlock | None] = {}

    @contextmanager
    def github(self) -> Iterator[Github]:
        token = os.environ.get("GITHUB_TOKEN")
        if not token:
            raise PilotError("Set GITHUB_TOKEN in the dashboard process for GitHub-backed actions.")
        with Github(auth=Auth.Token(token), retry=None, timeout=30) as client:
            yield client

    @contextmanager
    def pilot(self, budget: BudgetConfig | None = None) -> Iterator[DocsPilot]:
        with self.github() as client:
            yield DocsPilot(
                self.source,
                self.backlog,
                client.get_repo(self.repo),
                self.base,
                budget or BudgetConfig(max_issues=0, max_pull_requests=1),
            )

    @contextmanager
    def spec_runner(self, budget: BudgetConfig | None = None) -> Iterator[SpecRun]:
        with self.github() as client:
            yield SpecRun(
                self.source,
                self.backlog,
                client.get_repo(self.repo),
                self.base,
                budget or BudgetConfig(max_issues=0, max_pull_requests=1),
                agent_factory=copilot_factory(self.plugin_path, self.model),
                plugin_path=self.plugin_path,
                protected_paths=self.protected_paths,
            )

    def load_models(self) -> None:
        """Fill the named-model choices; on failure, Copilot Fusion remains selectable."""
        try:
            self.models = list_models()
        except Exception as error:  # noqa: BLE001 - suggestions are optional
            logger.info("Could not list Copilot models: %s", error)

    def plugins(self) -> list[HarnessPlugin]:
        return discover_plugins([self.plugin_path] if self.plugin_path else [])

    def run(self, run_id: str, budget: BudgetConfig) -> str:
        with self.pilot(budget) as pilot:
            number = pilot.run(run_id)
        return (
            f"Run {run_id}: draft #{number} recorded."
            if number
            else f"Run {run_id}: candidate prepared for human review."
        )

    def run_spec(self, run_id: str, budget: BudgetConfig) -> str:
        with self.spec_runner(budget) as runner:
            number = runner.run(run_id)
            run_id = runner.active_run_id
        state = RunLedger(run_id, directory=self.backlog.directory).restore()
        if "merged" in state.checkpoints:
            return f"Spec run {run_id}: PR #{number} merged."
        if "merge_approval_pending" in state.checkpoints and not any(
            approval.action == MERGE_APPROVAL for approval in state.approvals
        ):
            return f"Spec run {run_id}: PR #{number} is waiting for human merge approval."
        if number:
            return f"Spec run {run_id}: draft #{number} recorded."
        if "spec_approval_pending" in state.checkpoints and not any(
            approval.action == SPEC_APPROVAL for approval in state.approvals
        ):
            return f"Spec run {run_id}: waiting for generated spec approval."
        return f"Spec run {run_id}: candidate prepared for human review."

    def run_attempt(self, run_id: str, lane: str, budget: BudgetConfig, attempt_id: str) -> str:
        """Persist the result of a scheduled attempt before the worker becomes idle."""
        try:
            message = (self.run if lane == LANE else self.run_spec)(run_id, budget)
        except Exception as error:
            code, reason = explain_failure(error)
            self.backlog.finish_dashboard_attempt(run_id, attempt_id, code=code, message=reason)
            if code == "unexpected":
                logger.error("Run %s failed unexpectedly (%s)", run_id, type(error).__name__)
            raise
        self.backlog.finish_dashboard_attempt(run_id, attempt_id, code="", message=message or "")
        return message

    @staticmethod
    def run_budget(fields: dict[str, str]) -> BudgetConfig:
        budget = BudgetConfig(
            max_issues=0,
            # An unticked "Publish a draft PR" box is omitted from the form, meaning none.
            max_pull_requests=int(fields.get("quota") or 0),
            max_runtime_minutes=int(fields["minutes"]),
            **({"max_premium_requests": int(fields["premium"])} if fields.get("premium") else {}),
            **({"max_file_mib": int(fields["file_mib"])} if fields.get("file_mib") else {}),
        )
        if budget.max_pull_requests > 1:
            raise PilotError("Each run publishes at most one draft.")
        return budget

    def busy(self) -> bool:
        with self.lock:
            return any(not future.done() for _, future in self.jobs.values())

    def spec_job_state(self, run_id: str) -> str:
        with self.lock:
            job = self.jobs.get(SPEC_LANE)
        if job is not None and not job[1].done():
            active_id = job[0]
            seen = set()
            while active_id not in seen:
                if active_id == run_id:
                    return "running" if job[1].running() else "scheduled"
                seen.add(active_id)
                replacement = self.backlog.replacement(active_id)
                if replacement is None:
                    break
                active_id = replacement.run_id
        return ""

    def saved_spec_limits(self, run_id: str) -> dict[str, str]:
        """Continue with the original recorded allowance, never a replenished child budget."""
        item = self.backlog.get(run_id)
        history = repair_history(self.backlog, item)
        previous = self.backlog.dashboard_attempt(history.items[0].run_id)
        if previous is None:
            raise PilotError("Save this run's limits by starting it once before requesting continuation.")
        latest = self.backlog.dashboard_attempt(run_id) or previous
        return {
            "quota": str(previous.quota),
            "minutes": str(min(previous.minutes, int(history.runtime_limit // 60))),
            "premium": str(int(min(previous.premium, history.premium_limit))),
            "file_mib": str(latest.file_mib),
        }

    def schedule(self, run_id: str, lane: str, fields: dict[str, str]) -> None:
        is_docs = lane == LANE
        switch = self.repo if is_docs else self.spec_switch
        with self.lock:
            item = self.backlog.get(run_id)
            if (item.repo, item.lane, item.base) != (self.repo.casefold(), lane, self.base):
                raise PilotError("Run does not belong to this dashboard.")
            if item.state == CANCELLED:
                raise PilotError("This spec run was cancelled. Queue the spec again for a new run.")
            if lane == SPEC_LANE and self.backlog.replacement(run_id):
                raise PilotError("This run has been superseded; use its replacement.")
            if item.retry_of and not fields.get("premium", "").strip():
                raise PilotError("Enter a new premium request budget for the replacement run.")
            previous = self.backlog.dashboard_attempt(run_id)
            if not is_docs and previous and not fields.get("file_mib"):
                fields = {**fields, "file_mib": str(previous.file_mib)}
            budget = self.run_budget(fields)
            if any(not future.done() for _, future in self.jobs.values()):
                raise PilotError("A run is already active. Pause or wait for it to finish.")
            enabled = self.backlog.is_enabled(switch)
            if not is_docs or not enabled:
                snapshot = RunLedger(run_id, directory=self.backlog.directory).restore()
                if (
                    not enabled
                    and not snapshot.pull_request_ids
                    and "pr_attempted" not in snapshot.checkpoints
                ):
                    if is_docs:
                        raise PilotError("Docs pilot is paused. Verify rules and enable it first.")
                    raise PilotError("Spec runs are paused. Choose Allow spec runs first.")
                if not is_docs:
                    if SpecRequest.load(item.text).repair_of:
                        with self.spec_runner() as runner:
                            runner.guard_repair(item)
                    error = (
                        self.spec_usage_block(snapshot, SpecRequest.load(item.text))
                        if "candidate" in snapshot.checkpoints
                        else _spec_resume_error(snapshot)
                    )
                    if error:
                        raise error
                    block = self.file_block(item, snapshot)
                    if block and budget.max_file_mib * MIB <= block.limit:
                        raise PilotError(
                            "This run stopped at the file size limit. Raise the limit above "
                            f"{block.limit // MIB} MiB to resume, or remove the file and queue"
                            " the spec again."
                        )
                    if block and snapshot.file_check is None and block.tree:
                        # The new attempt replaces the legacy message, so save the block first.
                        RunLedger(run_id, directory=self.backlog.directory).record_file_check(
                            block.tree, block.limit, list(block.files)
                        )
            attempt_id = self.backlog.start_dashboard_attempt(
                run_id,
                quota=budget.max_pull_requests,
                minutes=budget.max_runtime_minutes,
                premium=budget.max_premium_requests,
                file_mib=budget.max_file_mib,
            )
            self.jobs[lane] = (
                run_id,
                self.worker.submit(self.run_attempt, run_id, lane, budget, attempt_id),
            )

    def enqueue_spec(self, fields: dict[str, str]) -> tuple[WorkItem, str | None]:
        """Queue a spec using the shared CLI/controller validation, optionally starting it."""
        prompt = fields.get("prompt", "").strip()
        spec = Path(fields.get("spec", "").strip())
        if prompt:
            target: str | Path = fields.get("slug", "").strip()
        elif str(spec) == ".":
            raise PilotError("Choose a spec document or enter a prompt.")
        else:
            target = spec if spec.is_absolute() else self.source / spec
        start = fields.get("start") == "1"
        if start and not self.backlog.is_enabled(self.spec_switch):
            raise PilotError(
                "Spec runs are paused. Choose Allow spec runs, or queue without starting."
            )
        plugin, _, agent = fields.get("agent", "").rpartition("::")
        with self.spec_runner() as runner:
            item = runner.enqueue(
                target,
                allowed_paths=fields["allowed"],
                test_command=fields["command"],
                mode=fields["mode"],
                plugin=plugin or None,
                agent=agent or None,
                model=fields.get("model", ""),
                spec_model=fields.get("spec_model", ""),
                review_model=fields.get("review_model", ""),
                require_code=fields.get("require_code") == "1",
                auto_review=fields.get("auto_review") == "1",
                reviewer=fields.get("reviewer") or None,
                auto_merge=fields.get("auto_merge") == "1",
                prompt=prompt,
                spec_agent=fields.get("spec_agent") or None,
                approve_spec=fields.get("approve_spec") == "1",
                harness=fields.get("harness") or None,
                max_repair_attempts=int(fields.get("max_repair_attempts", "3")),
                auto_repair=fields.get("auto_repair") == "1",
            )
        if start:
            budget = {
                "quota": fields.get("quota", "0"),
                "minutes": fields["minutes"],
                "premium": fields["premium"],
                "file_mib": fields.get("file_mib", ""),
            }
            try:
                self.schedule(item.run_id, SPEC_LANE, budget)
            except _ERRORS as error:
                return item, f"Queued spec {item.path} but did not start it: {error}"
            return item, None
        return item, f"Queued spec {item.path}: {item.run_id}"

    def perform_spec(self, action: str, fields: dict[str, str]) -> str | None:
        if action in {"/spec/blocker", "/spec/resume-decision"}:
            if self.busy():
                raise PilotError("Wait for the active run to stop before making a decision.")
            run_id = fields["run_id"]
            choice = fields.get("choice", "")
            limits = self.saved_spec_limits(run_id) if choice not in {"reject", "deny_merge"} else {}
            with self.spec_runner(self.run_budget(limits) if limits else None) as runner:
                if action == "/spec/resume-decision":
                    target = runner.resume_decision(run_id, fields["identifier"])
                else:
                    reason = fields.get("reason", "").strip()
                    if not reason or len(reason) > 1000:
                        raise PilotError("Enter a decision reason of 1–1000 characters.")
                    target = runner.decide_blocker(
                        run_id, fields["blocker"], choice, reason=reason,
                        spec=fields.get("spec", ""),
                    )
            if target is not None:
                try:
                    self.schedule(target, SPEC_LANE, limits)
                except _ERRORS as error:
                    with self.spec_runner() as runner:
                        runner.record_failure(target, error)
                    raise
                return f"Decision recorded. Continuing {target} with the saved cumulative limits."
            if choice == "deny_merge":
                return "Merge denied. The published PR remains open."
            return "Run rejected. Original specifications and decision evidence are retained."
        if action == "/spec/pause":
            with self.lock:
                self.backlog.set_enabled(False, repo=self.spec_switch)
            return "Spec runs paused. A step already in flight may still complete."
        if action == "/spec/enable":
            with self.lock:
                self.backlog.set_enabled(True, repo=self.spec_switch)
            return "Spec runs enabled. Autonomous runs still require a review rule to publish."
        if action == "/spec/enqueue":
            return self.enqueue_spec(fields)[1]
        if action == "/spec/decide":
            decision = fields["decision"]
            if decision not in {"approve", "deny"}:
                raise PilotError("Choose approve or deny.")
            approved = decision == "approve"
            with self.spec_runner() as runner:
                if fields.get("stage") == "spec":
                    runner.approve_spec(fields["run_id"], fields["tree"], approved=approved)
                    return (
                        "Spec approved. Start the run again to implement it."
                        if approved
                        else "Spec denied. Queue a refined prompt for a new run."
                    )
                if fields.get("stage") == "merge":
                    runner.approve_merge(fields["run_id"], fields["tree"], approved=approved)
                    return (
                        "Merge approved. Resume to check CI and merge."
                        if approved else "Merge denied. The pull request remains open."
                    )
                runner.approve(fields["run_id"], fields["tree"], approved=approved)
            return "Decision recorded. Resume the run to publish the approved candidate."
        if action == "/spec/verify-usage":
            evidence = fields["evidence"].strip()
            if not evidence or len(evidence) > 500:
                raise PilotError(
                    "Enter a short reference to verified billing evidence (1–500 characters)."
                )
            with self.spec_runner() as runner:
                runner.verify_usage(
                    fields["run_id"], fields["reservation"], float(fields["usage"]), evidence
                )
            return "Verified usage recorded. Review the run status before starting again."
        if action == "/spec/resubmit":
            with self.spec_runner() as runner:
                item = runner.resubmit(fields["run_id"])
            return f"Queued replacement {item.run_id}. Enter a new budget to start it."
        if action == "/spec/repair-review":
            if self.busy():
                raise PilotError("Wait for the active run to stop before preparing a repair.")
            with self.spec_runner() as runner:
                item = runner.repair_review(fields["run_id"])
            return f"Queued repair {item.run_id}. Enter a new budget to start it."
        if action == "/spec/cancel":
            run_id = fields["run_id"]
            with self.lock:
                job = self.jobs.get(SPEC_LANE)
                if job is not None and not job[1].done():
                    raise PilotError("Wait for the active spec run to stop before cancelling.")
                cancel_spec_run(self.backlog, self.repo, self.base, run_id)
            return f"Spec run {run_id} cancelled. Saved evidence is still available."
        if action == "/spec/run":
            self.schedule(fields["run_id"], SPEC_LANE, fields)
            return None
        raise PilotError("Unknown dashboard action.")

    def perform(self, action: str, fields: dict[str, str]) -> str | None:
        if action.startswith("/spec/"):
            return self.perform_spec(action, fields)
        if action == "/pause":
            with self.lock:
                self.pause_revision += 1
                self.backlog.set_enabled(False, repo=self.repo)
            return "Pilot paused. A GitHub request already in flight may still complete."
        if action == "/enable":
            with self.lock:
                revision = self.pause_revision
            with self.pilot() as pilot:
                pilot.verify_rules()
            with self.lock:
                if revision != self.pause_revision:
                    raise PilotError("A pause superseded this enable request.")
                self.backlog.set_enabled(True, repo=self.repo)
            return "Pilot enabled. Start a queued run when ready."
        if action == "/enqueue":
            with self.pilot() as pilot:
                cost = fields.get("cost", "")
                item = pilot.enqueue(
                    fields["task_ref"],
                    fields["path"],
                    fields["proposal"],
                    mode=fields["mode"],
                    premium_requests=float(cost) if cost else None,
                )
            return f"Queued {item.task_ref}: {item.run_id}"
        if action == "/decide":
            decision = fields["decision"]
            if decision not in {"approve", "deny"}:
                raise PilotError("Choose approve or deny.")
            with self.pilot() as pilot:
                pilot.approve(fields["run_id"], fields["tree"], approved=decision == "approve")
            return "Decision recorded. Approval does not publish; resume the run to proceed."
        if action == "/run":
            self.schedule(fields["run_id"], LANE, fields)
            return None
        raise PilotError("Unknown dashboard action.")

    def activity(self, lane: str) -> str:
        """Return this session's latest worker status for one lane."""
        with self.lock:
            job = self.jobs.get(lane)
        if job is None:
            return "No run started in this dashboard session."
        run_id, future = job
        if not future.done():
            return (
                f"Run {run_id} is in progress."
                if future.running()
                else f"Run {run_id} is waiting for the worker."
            )
        if lane == SPEC_LANE and self.backlog.get(run_id).state == CANCELLED:
            return f"Spec run {run_id} cancelled."
        error = future.exception()
        if error is None:
            return future.result()
        code, reason = explain_failure(error)
        if code == "unexpected":
            return f"Run {run_id} stopped unexpectedly ({type(error).__name__})."
        return f"Run {run_id} stopped: {reason}"

    def activities(self) -> dict[str, str]:
        """Return live worker status without contacting the target or GitHub."""
        if not self.source.is_dir():
            raise PilotError(f"Local checkout not found: {self.source}. Restart with --path.")
        if not self.backlog.path.is_file():
            raise PilotError(
                f"Run state not found: {self.backlog.path}. Restart with the saved --state-dir."
            )
        return {"spec": self.activity(SPEC_LANE), "docs": self.activity(LANE)}

    def live_status(self) -> dict[str, object]:
        """Include recent metadata for the spec run started by this dashboard."""
        with self.lock:
            job = self.jobs.get(SPEC_LANE)
        status: dict[str, object] = {**self.activities()}
        if job is not None:
            run_id, _ = job
            state = RunLedger(run_id, directory=self.backlog.directory).restore()
            item = self.backlog.get(run_id)
            cancelled = item.state == CANCELLED
            generated = _generated(item)
            failed = self.failed(run_id)
            running = self.running(run_id)
            details = _spec_details(
                state, failed=failed, cancelled=cancelled, running=running, generated=generated
            )
            details["events"] = self.event_summary(run_id)
            stages, _ = _stage_view(
                state,
                failed=failed or bool(details["blocker"]),
                cancelled=cancelled,
                generated=generated,
            )
            status.update(
                spec_run_id=run_id,
                spec_details=details,
                spec_stages=stages,
                spec_running=running,
            )
        return status

    def running(self, run_id: str) -> bool:
        """Report whether this session's worker is still executing the run."""
        with self.lock:
            job = self.jobs.get(SPEC_LANE)
        return job is not None and job[0] == run_id and not job[1].done()

    def failed(self, run_id: str) -> bool:
        """Report whether this session's worker stopped the run with an error."""
        with self.lock:
            job = self.jobs.get(SPEC_LANE)
        if job is None or job[0] != run_id or not job[1].done():
            return False
        return job[1].exception() is not None

    def spec_stages(
        self, state: LedgerSnapshot, *, generated: bool, failed: bool, cancelled: bool
    ) -> tuple[list[dict[str, str]], str]:
        states, note = _stage_view(state, generated=generated, failed=failed, cancelled=cancelled)
        return [
            {"name": name, "state": status, "label": _STAGE_LABELS[status]}
            for name, status in zip(stage_names(generated), states, strict=True)
        ], note

    def file_block(self, item: WorkItem, state: LedgerSnapshot) -> FileBlock | None:
        """Return the file gate block behind the run's latest failed attempt, if any."""
        attempt = self.backlog.dashboard_attempt(item.run_id)
        if attempt is None or attempt.state != "failed":
            return None
        check = state.file_check
        if check is not None:
            entries, limit = check["files"], check["limit"]
            if (
                not isinstance(entries, list) or type(limit) is not int
                or any(not isinstance(entry, dict) for entry in entries)
            ):
                raise PilotError("Saved file-check evidence has an invalid shape.")
            files = tuple(dict(entry) for entry in entries if isinstance(entry, dict))
            return FileBlock(limit, files) if files else None
        if not attempt.message.startswith(LEGACY_FILE_BLOCK):
            return None
        # Blocked before file checks were recorded: rebuild the list from the saved index once.
        key = (item.run_id, attempt.file_mib)
        if key not in self.legacy_blocks:
            workspace = self.backlog.directory / "spec-runs" / item.run_id / "work"
            try:
                block = (
                    saved_file_block(workspace, item.base_sha, attempt.file_mib * MIB)
                    if workspace.is_dir()
                    else None
                )
            except (OSError, PilotError):
                block = None
            self.legacy_blocks[key] = block
        return self.legacy_blocks[key]

    def spec_usage_block(
        self, state: LedgerSnapshot, request: SpecRequest
    ) -> BudgetLimitError | None:
        return _spec_resume_error(state)

    def transcript(self, run_id: str) -> Path:
        return self.backlog.directory / "spec-runs" / run_id / TRANSCRIPT_NAME

    def event_summary(self, run_id: str) -> str:
        try:
            with self.transcript(run_id).open("rb") as handle:
                count = sum(chunk.count(b"\n") for chunk in iter(lambda: handle.read(65536), b""))
        except OSError:
            count = 0
        if not count:
            return "No conversation events recorded yet."
        return f"{count} conversation events recorded. Refresh the page to read new ones."

    def conversation(self, run_id: str) -> str:
        """Group the run's transcript by reported DAH phase, newest entries kept."""
        entries = read_transcript(self.transcript(run_id))
        omitted = max(0, len(entries) - _MAX_CONVERSATION)
        groups: list[tuple[str, list[dict[str, str]]]] = []
        for entry in entries[omitted:]:
            label = entry["phase"].capitalize() or "Session start (phase not reported)"
            if not groups or groups[-1][0] != label:
                groups.append((label, []))
            groups[-1][1].append(entry)
        sections = []
        for index, (label, items) in enumerate(groups):
            rows = "".join(
                f'<li data-type="{escape(item["type"])}"><strong>{escape(item["title"])}</strong>'
                f' <small>{escape(item["time"])}</small>'
                + (f"<pre>{escape(item['text'])}</pre>" if item["text"] else "")
                + "</li>"
                for item in items
            )
            opened = " open" if index == len(groups) - 1 else ""
            sections.append(
                f"<details{opened}><summary>{escape(label)} · {len(items)} events</summary>"
                f'<ol class="conversation">{rows}</ol></details>'
            )
        note = f"<p><small>{omitted} earlier events not shown.</small></p>" if omitted else ""
        body = "".join(sections) or (
            "<p>No conversation recorded. Events appear here once the Copilot session starts.</p>"
        )
        return (
            f'<details><summary>Conversation · <span id="spec-events-{escape(run_id)}">'
            f"{escape(self.event_summary(run_id))}</span></summary>{note}{body}</details>"
        )

    def stage_graph(
        self,
        run_id: str,
        state: LedgerSnapshot,
        *,
        blocked: bool,
        cancelled: bool = False,
        generated: bool = False,
    ) -> str:
        states, note = _stage_view(state, failed=blocked, cancelled=cancelled, generated=generated)
        key = escape(run_id)
        items = "".join(
            f'<li id="spec-stage-{index}-{key}" data-state="{status}"'
            + (' aria-current="step"' if status in {"current", "blocked"} else "")
            + f'>{escape(name)} <span class="stage-state">{_STAGE_LABELS[status]}</span></li>'
            for index, (name, status) in enumerate(zip(stage_names(generated), states, strict=True))
        )
        return (
            f'<ol class="stages" aria-label="Run stages">{items}</ol>'
            f'<p id="spec-stage_note-{key}" role="status">{escape(note)}</p>'
        )

    def form(
        self,
        action: str,
        fields: str,
        button: str,
        *,
        hidden: dict[str, str] | None = None,
        style: str = "",
    ) -> str:
        inputs = {"csrf": self.token, **(hidden or {})}
        controls = "".join(
            f'<input type="hidden" name="{escape(name)}" value="{escape(value)}">'
            for name, value in inputs.items()
        )
        return (
            f'<form method="post" action="{action}">{controls}{fields}'
            f'<button class="{style}">{escape(button)}</button></form>'
        )

    def card(
        self, item: WorkItem, heading: str, details: str, *, enabled: bool, prefix: str = ""
    ) -> str:
        """Render one run with its pending decision, publication evidence, and resume form."""
        try:
            state = RunLedger(item.run_id, directory=self.backlog.directory).restore()
        except LedgerCorruptionError as error:
            return (
                f'<p class="notice">Cannot read run {escape(item.run_id)}: {escape(str(error))}</p>'
            )
        identity = {"run_id": item.run_id}
        cancelled = item.state == CANCELLED
        tree = state.checkpoints.get("approval_pending")
        spec_tree = state.checkpoints.get("spec_approval_pending")
        spec_decisions = [a for a in state.approvals if a.action == SPEC_APPROVAL]
        approvals = [
            a for a in state.approvals
            if a.action not in {SPEC_APPROVAL, MERGE_APPROVAL}
            and a.actor != "autonomous-spec-policy"
        ]
        merge_sha = state.checkpoints.get("merge_approval_pending")
        merge_decision = next((a for a in state.approvals if a.action == MERGE_APPROVAL), None)
        review = ""
        if spec_tree and not spec_decisions and not cancelled:
            review = (
                "<p>The generated spec is waiting for your decision. Read it below; approving"
                " lets the next start implement it.</p>"
                '<div class="actions">'
                + self.form(
                    f"{prefix}/decide",
                    "",
                    "Approve spec",
                    hidden={**identity, "tree": spec_tree, "decision": "approve", "stage": "spec"},
                )
                + self.form(
                    f"{prefix}/decide",
                    "",
                    "Deny spec",
                    hidden={**identity, "tree": spec_tree, "decision": "deny", "stage": "spec"},
                    style="stop",
                )
                + "</div>"
            )
        elif spec_decisions and not spec_decisions[-1].approved:
            review = "<p>Generated spec denied.</p>"
        elif tree and not approvals and not cancelled:
            review = (
                f"<p>Pending decision for candidate tree <code>{escape(tree)}</code>.</p>"
                '<div class="actions">'
                + self.form(
                    f"{prefix}/decide",
                    "",
                    "Approve candidate",
                    hidden={**identity, "tree": tree, "decision": "approve"},
                )
                + self.form(
                    f"{prefix}/decide",
                    "",
                    "Deny candidate",
                    hidden={**identity, "tree": tree, "decision": "deny"},
                    style="stop",
                )
                + "</div>"
            )
        elif approvals:
            review = (
                "<p>Publication approved.</p>"
                if approvals[-1].approved
                else "<p>Publication denied.</p>"
            )
        if prefix == "/spec":
            if merge_sha and not merge_decision and not cancelled:
                for decision in ("approve", "deny"):
                    review += self.form(
                        "/spec/decide", "", f"{decision.title()} merge",
                        hidden={**identity, "tree": merge_sha, "decision": decision, "stage": "merge"},
                    )
            elif merge_decision and not merge_decision.approved:
                review += "<p>Merge denied. The pull request remains open.</p>"
        prs = "".join(
            f'<p><a href="https://github.com/{escape(self.repo)}/pull/{number}">'
            f"Review PR #{number} in GitHub</a></p>"
            for number in state.pull_request_ids
            if number.isascii() and number.isdecimal()
        )
        attempted = "pr_attempted" in state.checkpoints
        if attempted and not prs:
            review += "<p>Publication outcome uncertain. Resume to reconcile, not recreate.</p>"
        spec_summary = state.checkpoints.get("spec_summary")
        if spec_summary:
            details += (
                "<details><summary>Spec agent summary</summary>"
                f"<pre>{escape(spec_summary)}</pre></details>"
            )
        summary = state.checkpoints.get("agent_summary")
        if summary:
            details += f"<details><summary>RPI agent summary</summary><pre>{escape(summary)}</pre></details>"
        spec_card = prefix == "/spec"
        replacement = self.backlog.replacement(item.run_id) if spec_card else None
        hidden_start = ""
        if spec_card:
            failed = self.failed(item.run_id)
            running = self.running(item.run_id)
            generated = _generated(item)
            metadata = _spec_details(
                state, failed=failed, cancelled=cancelled, running=running, generated=generated
            )
            run_key = escape(item.run_id)
            hidden_start = " hidden" if metadata["blocker"] or running else ""
            hidden_blocker = "" if metadata["blocker"] else " hidden"
            details = (
                self.stage_graph(
                    item.run_id,
                    state,
                    blocked=failed or bool(metadata["blocker"]),
                    cancelled=cancelled,
                    generated=generated,
                )
                + details
            )
            details += f"""<div class="run-meta"><dl>
<dt>Last reported step</dt><dd id="spec-step-{run_key}">{escape(metadata["step"])}</dd>
<dt>Model</dt><dd id="spec-model-{run_key}">{escape(metadata["model"])}</dd>
<dt>Latest subagent event</dt><dd id="spec-agent-{run_key}">{escape(metadata["agent"])}</dd>
</dl><details><summary>Recent activity</summary>
<pre id="spec-recent-{run_key}">{escape(metadata["recent"])}</pre></details>
{self.conversation(item.run_id)}
<p id="spec-blocker-{run_key}" class="notice" role="status"{hidden_blocker}>{escape(metadata["blocker"])}</p></div>"""
            if item.retry_of:
                details += f'<p>Replacement for <a href="#run-{escape(item.retry_of)}">{escape(item.retry_of)}</a>.</p>'
            if replacement:
                details += f'<p>Superseded by <a href="#run-{escape(replacement.run_id)}">{escape(replacement.run_id)}</a>.</p>'
            elif (cancelled and spec_cancellation_reason(state) is None) or (
                metadata["blocker"] and not cancelled
            ):
                details += self.form(
                    "/spec/resubmit",
                    "<p>Queue a linked replacement from the saved request and current base. "
                    "The original run and its workspace are kept. Enter a new budget on the replacement.</p>",
                    "Requeue saved request" if cancelled else "Re-submit blocked run",
                    hidden=identity,
                )
                for reservation in () if cancelled else state.unknown_usage_reasons:
                    details += self.form(
                        "/spec/verify-usage",
                        '<label>Verified premium requests <input name="usage" type="number"'
                        ' min="0" step="any" required></label>'
                        "<label>Billing evidence reference (no secrets) "
                        '<input name="evidence" maxlength="500" required></label>'
                        "<p>Only enter usage you verified for this call. Starting the same run again "
                        "rebuilds its isolated checkout.</p>",
                        "Record verified usage",
                        hidden={**identity, "reservation": reservation},
                    )
        evidence = _execution_evidence(state)
        if spec_card:
            evidence = f'<span id="spec-evidence-{escape(item.run_id)}">{evidence}</span>'
        run = ""
        if (
            (enabled or attempted)
            and not cancelled
            and (
                not prs
                or (
                    spec_card and "merged" not in state.checkpoints
                    and (
                        bool(merge_decision and merge_decision.approved)
                        or (
                            merge_decision is None
                            and "merge_approval_pending" not in state.checkpoints
                            and (
                                not state.checkpoints.get("ci", "").endswith(":success")
                                or (
                                    item.mode == "human"
                                    and SpecRequest.load(item.text).auto_merge
                                )
                            )
                        )
                    )
                )
            )
            and replacement is None
            and (not state.approvals or state.approvals[-1].approved)
        ):
            premium_value = "" if item.retry_of else "100"
            premium = (
                '<label>Premium request budget <input name="premium" type="number"'
                f' min="0" value="{premium_value}" required></label>'
                if prefix
                else ""
            )
            run = self.form(
                f"{prefix}/run",
                '<div class="actions"><label><input name="quota" type="checkbox" value="1"'
                " checked> Publish a draft PR</label>"
                '<label>Runtime limit (minutes) <input name="minutes" type="number"'
                f' min="0" value="120" required></label>{premium}</div>',
                "Reconcile" if attempted else "Start / resume",
                hidden=identity,
            )
            if spec_card:
                run = f'<div id="spec-start-{escape(item.run_id)}"{hidden_start}>{run}</div>'
        cancel = ""
        if spec_card and not cancelled and spec_cancellation_reason(state) is None:
            with self.lock:
                job = self.jobs.get(SPEC_LANE)
            if job is None or job[1].done():
                cancel = (
                    "<details><summary>Cancel run</summary>"
                    + self.form(
                        "/spec/cancel",
                        "<p>This run cannot be resumed after cancellation. Its logs and any "
                        "remaining workspace are kept.</p>",
                        "Cancel this run",
                        hidden=identity,
                        style="stop",
                    )
                    + "</details>"
                )
        return (
            f'<article id="run-{escape(item.run_id)}"><h3>{heading}</h3>'
            f"<p><code>{escape(item.path)}</code><br><small>Run {escape(item.run_id)}"
            f"<br>Base {escape(item.base_sha)}</small></p>"
            f"<p>{evidence}</p>{details}{review}{prs}{run}{cancel}</article>"
        )

    def rows(self, *, enabled: bool) -> str:
        rows = [
            self.card(
                item,
                f"{escape(item.task_ref)} · {escape(item.mode)}",
                f"<details><summary>Inspect queued Markdown</summary><pre>{escape(item.text)}"
                "</pre></details>",
                enabled=enabled,
            )
            for item in reversed(self.backlog.list(self.repo, LANE))
            if item.base == self.base
        ]
        return "".join(rows) or "<p>No proposals queued for this branch.</p>"

    def flow_fields(self, plugins: list[HarnessPlugin]) -> str:
        """Render agent, reviewer, model and flow controls for a new spec run."""
        groups = []
        reviewers: set[str] = set()
        names = [plugin.name for plugin in plugins]
        for plugin in plugins:
            label = plugin.name
            if names.count(plugin.name) > 1:
                label += f" ({plugin.root.name})"
            options = "".join(
                f'<option value="{escape(str(plugin.root))}::{escape(name)}"'
                f'{" selected" if name == DEFAULT_AGENT else ""}>{escape(name)}</option>'
                for name in plugin.agent_names
            )
            groups.append(f'<optgroup label="{escape(label)}">{options}</optgroup>')
            reviewers.update(plugin.agent_names)
        if not groups:
            groups.append(f'<option value="::{DEFAULT_AGENT}">{DEFAULT_AGENT}</option>')
        reviewer_options = "".join(
            f'<option{" selected" if name == DEFAULT_REVIEWER else ""}>{escape(name)}</option>'
            for name in sorted(reviewers or {DEFAULT_REVIEWER})
        )
        default_model = escape(self.model or "the SDK default")
        check = (
            '<label><input type="checkbox" name="{0}" value="1" style="width:auto"{1}> {2}</label>'
        )
        return (
            "<fieldset><legend>Flow</legend>"
            '<label>Implementing agent <select name="agent">'
            + "".join(groups)
            + "</select></label>"
            + '<label>Harness <select name="harness">'
            '<option value="">From the selected plugin (DAH by default)</option>'
            + "".join(
                f'<option value="{escape(name)}">{escape(name)}</option>'
                for name in sorted(HARNESS_ADAPTERS)
            )
            + "</select></label>"
            f'<label>Model (blank uses {default_model}) <input name="model" list="spec-models"'
            ' placeholder="e.g. claude-sonnet-4.5" autocomplete="off"></label>'
            + check.format(
                "require_code",
                " checked",
                "Require code changes (reject a candidate that only edits the spec)",
            )
            + "<p>Independent candidate review is required.</p>"
            + f'<label>Reviewer agent <select name="reviewer">{reviewer_options}</select></label>'
            + check.format(
                "auto_merge",
                "",
                "Request separate human approval to squash-merge after passing checks",
            )
            + "</fieldset>"
        )

    def spec_rows(self, *, enabled: bool) -> str:
        rows = []
        for item in reversed(self.backlog.list(self.repo, SPEC_LANE)):  # newest first
            if item.base != self.base:
                continue
            try:
                request = SpecRequest.load(item.text)
            except (KeyError, TypeError, ValueError, PilotError) as error:
                rows.append(
                    f'<p class="notice">Cannot read run {escape(item.run_id)}: {escape(str(error))}</p>'
                )
                continue
            details = (
                f"<p>Flow: <code>{escape(request.flow)}</code><br>Allowed paths: <code>{escape(', '.join(request.allowed_paths))}</code><br>"
                f"Test command: <code>{escape(shlex.join(request.test_command))}</code></p>"
            )
            if request.prompt:
                details += (
                    f"<details><summary>Operator prompt</summary><pre>{escape(request.prompt)}"
                    "</pre></details>"
                )
                written = self.backlog.directory / "spec-runs" / item.run_id / GENERATED_SPEC_NAME
                if written.is_file():
                    text = written.read_text(encoding="utf-8", errors="replace")
                    details += (
                        f"<details open><summary>Generated spec · <code>{escape(item.path)}"
                        f"</code></summary><pre>{escape(text)}</pre></details>"
                    )
                else:
                    details += f"<p>Spec <code>{escape(item.path)}</code> not written yet.</p>"
            else:
                details += (
                    f"<details><summary>Inspect queued spec</summary><pre>{escape(request.spec)}"
                    "</pre></details>"
                )
            patch = self.backlog.directory / "spec-runs" / item.run_id / "candidate.patch"
            if patch.is_file():
                with patch.open("rb") as handle:
                    content = handle.read(_MAX_PATCH_VIEW + 1)
                text = content[:_MAX_PATCH_VIEW].decode("utf-8", errors="replace")
                if len(content) > _MAX_PATCH_VIEW:
                    text += f"\n… truncated; full patch at {patch}"
                details += (
                    f"<details><summary>Review candidate patch</summary><pre>{escape(text)}"
                    "</pre></details>"
                )
            rows.append(
                self.card(
                    item,
                    f"{escape(spec_slug(item.path))} · {escape(item.mode)}",
                    details,
                    enabled=enabled,
                    prefix="/spec",
                )
            )
        return "".join(rows) or "<p>No spec runs queued for this branch.</p>"

    def page(
        self,
        notice: str = "",
        *,
        preview: str = "",
        baseline: dict[str, object] | None = None,
    ) -> str:
        activity = self.activities()
        enabled = self.backlog.is_enabled(self.repo)
        config = self.form(
            "/enqueue",
            '<label>DAH task reference <input name="task_ref" placeholder="docs-update/T-001" required></label>'
            '<label>Target path <input name="path" placeholder="docs/internal/guide.md" required></label>'
            '<label>Approval mode <select name="mode"><option value="human">Human approval</option>'
            '<option value="autonomous">Autonomous draft</option></select></label>'
            '<label>Measured authoring premium requests (optional) <input name="cost" type="number"'
            ' min="0" step="any"></label><label>Complete Markdown proposal'
            '<textarea name="proposal" required></textarea></label>',
            "Queue proposal",
        )
        spec_enabled = self.backlog.is_enabled(self.spec_switch)
        try:
            spec_files, files_error = list_specs(self.source), ""
        except PilotError as error:
            spec_files, files_error = [], str(error)
        try:
            profile = inspect_target(self.source)
            detected = "".join(
                f"<li><small>{escape(line)}</small></li>" for line in profile.evidence
            )
            detected = (
                f"<p><small>Detected from <code>{escape(str(self.source))}</code>; edit if"
                f" needed:</small></p><ul>{detected}</ul>"
            )
            allowed_value, command_value = "\n".join(profile.allowed_paths), profile.test_command
        except PilotError as error:
            detected, allowed_value, command_value = (
                f'<p class="notice">{escape(str(error))}</p>',
                "",
                "",
            )
        preview_path = preview_text = preview_error = ""
        if preview.strip():
            try:
                preview_path, preview_text = resolve_spec(self.source, preview.strip())
            except (PilotError, OSError, UnicodeDecodeError, ValueError) as error:
                preview_path, preview_error = "", f"Cannot preview {preview.strip()}: {error}"
        plugins = self.plugins()
        agent = (
            "Installed plugins: "
            + ", ".join(f"<code>{escape(plugin.name)}</code>" for plugin in plugins)
            if plugins
            else "<strong>No plugin found.</strong> Install one with <code>copilot plugin"
            " install</code>, set DAH_PLUGIN_PATH, or pass --harness-plugin-path."
        )
        flow = self.flow_fields(plugins)

        def run_fields(*, start: bool) -> str:
            return (
                '<label>Approval mode <select name="mode"><option value="human">Human approval'
                '</option><option value="autonomous">Autonomous draft (needs review rule)'
                "</option></select></label>"
                f"{flow}{detected}"
                "<label>Allowed paths (one glob per line; the spec folder is always allowed)"
                '<textarea name="allowed" rows="4" style="min-height:5rem" required'
                f' placeholder="src/**&#10;tests/**">{escape(allowed_value)}</textarea></label>'
                "<label>Test command (run in the isolated clone, no shell)"
                f' <input name="command" value="{escape(command_value)}" placeholder="npm test"'
                " required></label>"
                '<label><input type="checkbox" name="start" value="1" style="width:auto"'
                f'{" checked" if start else ""}> Start immediately'
                " (needs spec runs allowed)</label>"
                '<div class="actions"><label>Runtime limit (minutes) <input name="minutes"'
                ' type="number" min="0" value="120" required></label>'
                '<label>Premium request budget <input name="premium" type="number" min="0"'
                ' value="100" required></label></div>'
            )

        spec_form = self.form(
            "/spec/enqueue",
            '<label>Spec document (path in the target checkout) <input name="spec"'
            f' list="spec-files" value="{escape(preview_path)}"'
            ' placeholder="specs/my-feature/prd.md" required></label>'
            + run_fields(start=bool(preview_path and spec_enabled)),
            "Queue and start" if preview_path else "Queue spec run",
        )
        authors = sorted({name for plugin in plugins for name in plugin.agent_names}) or [
            DEFAULT_SPEC_AGENT
        ]
        author_options = "".join(
            f'<option{" selected" if name == DEFAULT_SPEC_AGENT else ""}>{escape(name)}</option>'
            for name in authors
        )
        prompt_form = self.form(
            "/spec/enqueue",
            "<label>What should be built? The spec agent turns this into"
            " <code>specs/&lt;name&gt;/prd.md</code>, then the implementing agent builds it"
            '<textarea name="prompt" rows="6" required maxlength="32768"'
            ' placeholder="Add a dark mode toggle to the settings screen that remembers the'
            ' choice between launches."></textarea></label>'
            '<label>Spec name (blank derives one from the prompt) <input name="slug"'
            ' pattern="[a-z0-9]+(-[a-z0-9]+)*" maxlength="60" placeholder="dark-mode-toggle"'
            ' autocomplete="off"></label>'
            f'<label>Spec-writing agent <select name="spec_agent">{author_options}</select>'
            "</label>"
            '<label><input type="checkbox" name="approve_spec" value="1" style="width:auto">'
            " Pause for my approval of the generated spec before implementing</label>"
            + run_fields(start=spec_enabled),
            "Write spec and implement",
        )
        options = "".join(
            f'<option value="{escape(path)}"{" selected" if path == preview_path else ""}>'
            f"{escape(path)}</option>"
            for path in spec_files
        )
        picker = (
            '<form method="get" action="/classic#spec-start"><label>Pick a Markdown spec in the target'
            f' checkout <select name="preview" required>{options}</select></label>'
            "<button>Preview spec</button></form>"
            if spec_files
            else f'<p class="notice">{escape(files_error or "No Markdown files found in the target checkout.")}</p>'
        )
        models = "".join(f'<option value="{escape(model)}">' for model in self.models)
        datalist = (
            f'<datalist id="spec-files">{options}</datalist>'
            f'<datalist id="spec-models">{models}</datalist>'
        )
        preview_panel = ""
        if preview_error:
            preview_panel = f'<p class="notice" role="alert">{escape(preview_error)}</p>'
        elif preview_path:
            preview_panel = (
                f'<div class="preview"><h4>Preview · <code>{escape(preview_path)}</code></h4>'
                f"<p><small>{len(preview_text.encode())} bytes. This is the exact text the agent"
                f" receives.</small></p><pre>{escape(preview_text)}</pre></div>"
            )
        if spec_enabled:
            switch_help = (
                "Spec runs are allowed. Pausing is the owner kill switch: it blocks new steps"
                " and publication, but a step already running may finish."
            )
            switch = self.form("/spec/pause", "", "Pause spec runs", style="stop")
        else:
            switch_help = (
                "Spec runs are paused. This owner kill switch starts paused so nothing runs"
                " against the target repo until you allow it. Queuing still works; Start"
                " appears on queued runs once allowed."
            )
            switch = self.form("/spec/enable", "", "Allow spec runs")
        spec_section = f"""<section id="spec-runs"><h2>Spec runs · {'Enabled' if spec_enabled else 'Paused'}</h2>
<p id="spec-activity" role="status">{escape(activity["spec"])}</p>
<p>{switch_help}</p>
<p>Point at a spec in the target checkout. The DAH RPI agent researches, plans, implements and
reviews in an isolated clone; the controller runs your test command, checks paths, and opens one
draft PR after an independent passing review. Autonomous runs leave their drafts unmerged.
A supervised run can request separate human approval to squash-merge the reviewed commit
after passing CI, subject to GitHub branch rules.</p><p>{agent}</p>
<div class="actions">{switch}
<form method="get" action="/classic#spec-runs"><button>Refresh spec run status</button></form></div>
<div class="grid"><div><h3 id="spec-prompt">Start from a prompt</h3>
<p>Describe the change. The selected spec agent writes a DAH PRD in the isolated clone, then the
implementing agent researches, plans, implements and tests it, and the run continues through
review, approval, draft PR and, if chosen, merge. The spec is committed with the code.</p>
{prompt_form}
<h3 id="spec-start">Start from a spec</h3>{picker}{preview_panel}
{spec_form}{datalist}</div>
<div><h3>Spec run queue and review</h3>{self.spec_rows(enabled=spec_enabled)}</div></div></section>"""
        metrics = ""
        if baseline is not None:
            labels = {
                "median_review_wait_hours": "Median review wait (hours)",
                "first_pass_ci_rate": "First-pass CI",
                "rework_rate": "Rework",
                "premium_requests_per_accepted_pr": "Premium requests per accepted PR",
            }
            values = []
            for key, label in labels.items():
                value = baseline.get(key)
                if not isinstance(value, (float, int)):
                    formatted = "Not measured"
                else:
                    formatted = f"{value:.0%}" if key.endswith("_rate") else f"{value:.2f}"
                values.append(f"<dt>{label}</dt><dd>{formatted}</dd>")
            evidence = escape(json.dumps(baseline, indent=2, allow_nan=False))
            metrics = (
                "<h3>Pilot baseline</h3><dl>" + "".join(values) + "</dl>"
                f"<details><summary>Samples and run evidence</summary><pre>{evidence}</pre></details>"
            )
        return f"""<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Release Flow · Operator</title><style>{_STYLE}</style>
<main><header><small>RELEASE FLOW · LOCAL OPERATOR</small><h1>Operator dashboard</h1>
<p>{escape(self.repo)} · {escape(self.base)}</p>
<p>Local checkout: <code>{escape(str(self.source))}</code></p>
</header>
{f'<p class="notice" role="status">{escape(notice)}</p>' if notice else ''}
<p id="live-status" role="status">Connecting to live run status.</p>
<noscript>Live status needs JavaScript. Use the refresh buttons to check progress.</noscript>
{spec_section}
<div class="grid"><section id="docs-pilot"><h2>Docs pilot controls · {'Enabled' if enabled else 'Paused'}</h2>
<p id="docs-activity" role="status">{escape(activity["docs"])}</p>
<p>Paused runs cannot start new preparation or publication. A request already in flight may finish.</p>
<div class="actions">{self.form('/enable', '', 'Verify rules and enable')}
{self.form('/pause', '', 'Stop / pause docs pilot', style='stop')}
<form method="get" action="/classic#docs-pilot"><button>Refresh docs pilot status</button></form></div>
<p>Drafts only. Review and merge remain human-owned in GitHub.</p>
<a href="/baseline">Load pilot metrics</a>
{metrics}</section>
<section><h2>Configure a docs proposal</h2>{config}</section></div>
<section><h2>Docs pilot queue and review</h2>{self.rows(enabled=enabled)}</section></main>
<script>{_STATUS_SCRIPT}</script></html>"""


def create_server(dashboard: Dashboard, port: int) -> ThreadingHTTPServer:
    """Bind the owner UI exclusively to IPv4 loopback."""

    mission = MissionControl(dashboard)

    class Handler(BaseHTTPRequestHandler):
        def setup(self) -> None:
            super().setup()
            self.connection.settimeout(10)

        def log_message(self, format: str, *args: object) -> None:
            pass

        def host_allowed(self) -> bool:
            return self.headers.get("Host") == f"127.0.0.1:{server.server_port}"

        def authenticate(self) -> bool:
            if secrets.compare_digest(
                self.headers.get("Authorization", "").encode(), dashboard.authorization
            ):
                return True
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="Release Flow local operator"')
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return False

        def send_page(self, markup: str, status: int = 200) -> None:
            self.send_body(markup, "text/html; charset=utf-8", status)

        def send_json(self, data: dict[str, object], status: int = 200) -> None:
            self.send_body(json.dumps(data), "application/json; charset=utf-8", status)

        def send_body(self, body: str, content_type: str, status: int = 200) -> None:
            payload = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "same-origin")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; "
                "base-uri 'none'; form-action 'self'; connect-src 'self'; "
                f"script-src 'self' 'sha256-{_STATUS_SCRIPT_HASH}'",
            )
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self) -> None:
            if not self.host_allowed():
                self.send_page("Invalid dashboard host.", 403)
                return
            if not self.authenticate():
                return
            url = urlsplit(self.path)
            try:
                if url.path in _MISSION_ASSETS and not (
                    url.path == "/" and "preview=" in url.query
                ):
                    name, mime = _MISSION_ASSETS[url.path]
                    content = (Path(__file__).parent / "web" / name).read_text(encoding="utf-8")
                    self.send_body(content, f"{mime}; charset=utf-8")
                elif url.path in {"/classic", "/"}:
                    query = parse_qs(url.query)
                    self.send_page(
                        dashboard.page(
                            query.get("notice", [""])[0], preview=query.get("preview", [""])[0]
                        )
                    )
                elif url.path == "/status":
                    self.send_json(dashboard.live_status())
                elif url.path == "/api/overview":
                    self.send_json(mission.overview())
                elif url.path == "/api/setup":
                    self.send_json(mission.setup())
                elif url.path == "/api/onboarding":
                    self.send_json(mission.onboarding())
                elif url.path == "/api/spec-preview":
                    path, text = resolve_spec(
                        dashboard.source, parse_qs(url.query).get("path", [""])[0]
                    )
                    self.send_json({"path": path, "text": text})
                elif url.path.startswith("/api/runs/"):
                    parts = url.path.removeprefix("/api/runs/").split("/")
                    if len(parts) == 1:
                        self.send_json(mission.run(parts[0]))
                    elif len(parts) == 3 and parts[1] == "artifacts":
                        self.send_json(mission.artifact(parts[0], parts[2]))
                    else:
                        self.send_json({"error": "Not found."}, 404)
                elif url.path == "/baseline":
                    with dashboard.pilot() as pilot:
                        baseline = collect_baseline(pilot)
                    self.send_page(dashboard.page(baseline=baseline))
                else:
                    self.send_page("Not found.", 404)
            except UnknownRun as error:
                self.send_json({"error": str(error)}, 404)
            except GithubException as error:
                if url.path.startswith("/api/"):
                    self.send_json({"error": explain_failure(error)[1]}, 502)
                else:
                    self.send_page(f"GitHub request failed (HTTP {error.status}).", 502)
            except _ERRORS as error:
                if url.path == "/status" or url.path.startswith("/api/"):
                    self.send_json({"error": operator_excerpt(str(error))}, 409)
                else:
                    self.send_page(escape(str(error)), 409)

        def do_POST(self) -> None:
            origin = self.headers.get("Origin")
            if not self.host_allowed() or origin not in (
                None,
                f"http://{self.headers.get('Host')}",
            ):
                self.send_page("Invalid dashboard origin.", 403)
                return
            if not self.authenticate():
                return
            api = self.path.startswith("/api/")
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 1200 * 1024:
                    raise ValueError("Invalid form length.")
                if self.headers.get_content_type() != "application/x-www-form-urlencoded":
                    raise ValueError("Unsupported form encoding.")
                submitted = parse_qs(
                    self.rfile.read(length).decode("ascii"),
                    max_num_fields=_MAX_FORM_FIELDS,
                    keep_blank_values=True,
                    errors="strict",
                )
                fields = {name: values[0] for name, values in submitted.items()}
                if not secrets.compare_digest(
                    fields.get("csrf", "").encode(), dashboard.token.encode()
                ):
                    if api:
                        self.send_json({"error": "Invalid dashboard form token."}, 403)
                    else:
                        self.send_page("Invalid dashboard form token.", 403)
                    return
                if api:
                    self.perform_api(fields)
                    return
                notice = dashboard.perform(self.path, fields)
            except GithubException as error:
                if api:
                    self.send_json({"error": explain_failure(error)[1]}, 502)
                else:
                    self.send_page(f"GitHub request failed (HTTP {error.status}).", 502)
                return
            except (KeyError, *_ERRORS) as error:
                if api:
                    self.send_json({"error": operator_excerpt(str(error))}, 400)
                else:
                    self.send_page(escape(str(error)), 400)
                return
            self.send_response(303)
            if notice is None:
                location = (
                    "/classic#spec-runs"
                    if self.path.startswith("/spec/")
                    else "/classic#docs-pilot"
                )
            else:
                location = "/classic?" + urlencode({"notice": notice})
            self.send_header("Location", location)
            self.end_headers()

        def perform_api(self, fields: dict[str, str]) -> None:
            action = self.path.removeprefix("/api")
            if action == "/preflight":
                self.send_json(mission.preflight(fields))
            elif action == "/spec/enqueue":
                budget = dashboard.run_budget(fields)
                item, notice = dashboard.enqueue_spec(fields)
                dashboard.backlog.save_dashboard_limits(
                    item.run_id,
                    quota=budget.max_pull_requests,
                    minutes=budget.max_runtime_minutes,
                    premium=budget.max_premium_requests,
                    file_mib=budget.max_file_mib,
                )
                ledger = RunLedger(item.run_id, directory=dashboard.backlog.directory)
                if "repair_policy" not in ledger.restore().checkpoints:
                    ledger.record_checkpoint("repair_policy", json.dumps({
                        "max_attempts": SpecRequest.load(item.text).max_repair_attempts,
                        "premium": budget.max_premium_requests,
                        "runtime": budget.max_runtime_minutes * 60,
                    }, sort_keys=True))
                self.send_json({"id": item.run_id, "notice": notice or "Run scheduled."})
            elif action in _MISSION_ACTIONS:
                notice = dashboard.perform(action, fields)
                run_id = fields.get("run_id")
                if action in {
                    "/spec/resubmit", "/spec/repair-review", "/spec/blocker", "/spec/resume-decision"
                } and run_id:
                    replacement = dashboard.backlog.replacement(run_id)
                    if replacement:
                        run_id = replacement.run_id
                self.send_json({"id": run_id, "notice": notice or "Run scheduled."})
            else:
                self.send_json({"error": "Not found."}, 404)

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    return server


def serve(
    source: Path,
    backlog: Backlog,
    repo: str,
    base: str,
    port: int,
    *,
    plugin_path: Path | None = None,
    model: str | None = None,
    protected_paths: tuple[str, ...] = (),
) -> None:
    """Run until interrupted; wait for any active operation on shutdown."""
    dashboard = Dashboard(
        source, backlog, repo, base, plugin_path=plugin_path, model=model,
        protected_paths=protected_paths,
    )
    Thread(target=dashboard.load_models, daemon=True).start()
    try:
        with create_server(dashboard, port) as server:
            print(f"Release Flow dashboard: http://127.0.0.1:{server.server_port}/", flush=True)
            print(
                f"Sign in as operator with this session password: {dashboard.password}", flush=True
            )
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                print("Closing dashboard; waiting for any active operation.", flush=True)
    finally:
        dashboard.worker.shutdown()
