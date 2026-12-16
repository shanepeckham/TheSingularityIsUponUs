"""Loopback-only browser controls for the docs pilot and spec-run lane."""

import base64
import hashlib
import json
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
from threading import Lock
from urllib.parse import parse_qs, urlencode, urlsplit

from github import Auth, Github, GithubException

from .backlog import Backlog, WorkItem
from .budget import BudgetLimitError, unresolved_usage_error
from .config import BudgetConfig
from .harness import HarnessPluginError
from .ledger import LedgerCorruptionError, LedgerSnapshot, RunLedger
from .pilot import LANE, DocsPilot, PilotError
from .pilot_metrics import collect_baseline
from .spec_run import LANE as SPEC_LANE
from .spec_run import (
    TRANSCRIPT_NAME,
    CopilotAgent,
    SpecRequest,
    SpecRun,
    list_specs,
    read_transcript,
    resolve_spec,
    spec_slug,
)

_MAX_PATCH_VIEW = 256 * 1024
_MAX_CONVERSATION = 300
_ERRORS = (PilotError, BudgetLimitError, ValueError, OSError, sqlite3.Error)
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
            if (start) start.hidden = blocked;
        }
        const labels = {done: "Done", current: "In progress", blocked: "Blocked",
                        pending: "Not started"};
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
        or {"candidate", "pr_attempted"}.intersection(state.checkpoints)
    ):
        return None  # Review, publication and reconciliation don't start an agent call.
    return unresolved_usage_error(state)


def _spec_details(state: LedgerSnapshot, *, failed: bool = False) -> dict[str, str]:
    activity = state.spec_activity
    model = activity.get("model")
    requested = activity.get("requested_model")
    blocker = _spec_resume_error(state)
    if blocker and blocker.limit_name == "incomplete_call":
        explanation = (
            "Another attempt is blocked by an incomplete call reservation. "
            "If the call is still running, wait for it to finish."
        )
    else:
        explanation = str(blocker) if blocker else ""
    if blocker and state.unknown_usage_reasons:
        explanation += " Recorded reason: " + "; ".join(state.unknown_usage_reasons.values())
    return {
        "step": activity.get("step", "No step reported"),
        "model": model
        or (f"{requested} (requested; not yet reported)" if requested else "Not reported"),
        "agent": activity.get("agent", "No subagent event reported"),
        "recent": "\n".join(state.recent_spec_activity) or "No events recorded",
        "blocker": (
            f"{explanation} Increasing the budget will not clear this block." if explanation else ""
        ),
        "stage_note": _stage_view(state, failed=failed or bool(explanation))[1],
    }


STAGES = ("Research", "Plan", "Implement", "Test", "Approval", "Draft PR")
_STAGE_LABELS = {
    "done": "Done",
    "current": "In progress",
    "blocked": "Blocked",
    "pending": "Not started",
}
_PHASE_STAGE = {"research": 0, "plan": 1, "implement": 2, "review": 2, "done": 2}
_AGENT_STEPS = {"Starting Copilot session", "Running DAH RPI in Copilot"}
_TEST_STEPS = {"Checking candidate paths", "Running validation command"}


def _stage_view(state: LedgerSnapshot, *, failed: bool = False) -> tuple[list[str], str]:
    """Derive stage states from saved controller steps, checkpoints and the reported DAH phase."""
    if state.pull_request_ids:
        return ["done"] * len(STAGES), f"Draft PR #{state.pull_request_ids[0]} created."
    checkpoints = state.checkpoints
    step = state.spec_activity.get("step", "")
    phase = state.spec_activity.get("phase", "")
    denied = bool(state.approvals) and not state.approvals[-1].approved
    current: int | None
    if "pr_attempted" in checkpoints or step == "Preparing draft publication":
        current, note = 5, "Publishing the approved candidate as a draft PR."
    elif denied:
        current, note, failed = 4, "Publication was denied.", True
    elif "candidate" in checkpoints:
        if state.approvals:
            current, note = 5, "Candidate approved. Resume the run to publish the draft."
        else:
            current, note = 4, "Candidate tested. Waiting for a publication decision."
    elif step in _TEST_STEPS:
        current, note = 3, f"{step}."
    elif step in _AGENT_STEPS or phase:
        current = _PHASE_STAGE.get(phase, 0)
        note = (
            f"DAH reports phase: {phase}."
            if phase
            else "DAH RPI is running; the phase is not reported yet."
        )
    elif step:
        current, note = 0, f"{step}."
    else:
        current, note = None, "Not started."
    states = [
        "pending" if current is None or index > current else "done" for index in range(len(STAGES))
    ]
    if current is not None:
        states[current] = "blocked" if failed else "current"
        if failed:
            note += " The run stopped here; see the blocker or lane status."
    return states, note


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
    ) -> None:
        self.source = source
        self.plugin_path = plugin_path
        self.model = model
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
        agent = CopilotAgent(self.plugin_path, model=self.model) if self.plugin_path else None
        with self.github() as client:
            yield SpecRun(
                self.source,
                self.backlog,
                client.get_repo(self.repo),
                self.base,
                budget or BudgetConfig(max_issues=0, max_pull_requests=1),
                agent=agent,
            )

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
        return (
            f"Spec run {run_id}: draft #{number} recorded."
            if number
            else f"Spec run {run_id}: candidate prepared for human review."
        )

    def schedule(self, run_id: str, lane: str, fields: dict[str, str]) -> None:
        item = self.backlog.get(run_id)
        if (item.repo, item.lane, item.base) != (self.repo.casefold(), lane, self.base):
            raise PilotError("Run does not belong to this dashboard.")
        if lane == SPEC_LANE and self.backlog.replacement(run_id):
            raise PilotError("This run has been superseded; use its replacement.")
        if item.retry_of and not fields.get("premium", "").strip():
            raise PilotError("Enter a new premium request budget for the replacement run.")
        budget = BudgetConfig(
            max_issues=0,
            max_pull_requests=int(fields["quota"]),
            max_runtime_minutes=int(fields["minutes"]),
            **({"max_premium_requests": int(fields["premium"])} if fields.get("premium") else {}),
        )
        if budget.max_pull_requests > 1:
            raise PilotError("Each run publishes at most one draft.")
        is_docs = lane == LANE
        task = self.run if is_docs else self.run_spec
        switch = self.repo if is_docs else self.spec_switch
        with self.lock:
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
                if not is_docs and (error := _spec_resume_error(snapshot)):
                    raise error
            self.jobs[lane] = (run_id, self.worker.submit(task, run_id, budget))

    def perform_spec(self, action: str, fields: dict[str, str]) -> str | None:
        if action == "/spec/pause":
            with self.lock:
                self.backlog.set_enabled(False, repo=self.spec_switch)
            return "Spec runs paused. A step already in flight may still complete."
        if action == "/spec/enable":
            with self.lock:
                self.backlog.set_enabled(True, repo=self.spec_switch)
            return "Spec runs enabled. Autonomous runs still require a review rule to publish."
        if action == "/spec/enqueue":
            spec = Path(fields["spec"].strip())
            start = fields.get("start") == "1"
            if start and not self.backlog.is_enabled(self.spec_switch):
                raise PilotError(
                    "Spec runs are paused. Choose Allow spec runs, or queue without starting."
                )
            with self.spec_runner() as runner:
                item = runner.enqueue(
                    spec if spec.is_absolute() else self.source / spec,
                    allowed_paths=fields["allowed"],
                    test_command=fields["command"],
                    mode=fields["mode"],
                )
            if start:
                budget = {"quota": "1", "minutes": fields["minutes"], "premium": fields["premium"]}
                try:
                    self.schedule(item.run_id, SPEC_LANE, budget)
                except _ERRORS as error:
                    return f"Queued spec {item.path} ({item.run_id}) but did not start it: {error}"
                return None
            return f"Queued spec {item.path}: {item.run_id}"
        if action == "/spec/decide":
            decision = fields["decision"]
            if decision not in {"approve", "deny"}:
                raise PilotError("Choose approve or deny.")
            with self.spec_runner() as runner:
                runner.approve(fields["run_id"], fields["tree"], approved=decision == "approve")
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
            return "Verified usage recorded. Check the run card before starting again."
        if action == "/spec/resubmit":
            with self.spec_runner() as runner:
                item = runner.resubmit(fields["run_id"])
            return f"Queued replacement {item.run_id}. Enter a new budget to start it."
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
        error = future.exception()
        if error is None:
            return future.result()
        if isinstance(error, GithubException):
            return f"Run {run_id} stopped: GitHub returned HTTP {error.status}."
        if isinstance(error, (*_ERRORS, HarnessPluginError)):
            return f"Run {run_id} stopped: {error}"
        return f"Run {run_id} stopped unexpectedly ({type(error).__name__})."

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
            details = _spec_details(state, failed=self.failed(run_id))
            details["events"] = self.event_summary(run_id)
            stages, _ = _stage_view(state, failed=self.failed(run_id) or bool(details["blocker"]))
            status.update(spec_run_id=run_id, spec_details=details, spec_stages=stages)
        return status

    def failed(self, run_id: str) -> bool:
        """Report whether this session's worker stopped the run with an error."""
        with self.lock:
            job = self.jobs.get(SPEC_LANE)
        if job is None or job[0] != run_id or not job[1].done():
            return False
        return job[1].exception() is not None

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

    def stage_graph(self, run_id: str, state: LedgerSnapshot, *, blocked: bool) -> str:
        states, note = _stage_view(state, failed=blocked)
        key = escape(run_id)
        items = "".join(
            f'<li id="spec-stage-{index}-{key}" data-state="{status}"'
            + (' aria-current="step"' if status in {"current", "blocked"} else "")
            + f'>{escape(name)} <span class="stage-state">{_STAGE_LABELS[status]}</span></li>'
            for index, (name, status) in enumerate(zip(STAGES, states, strict=True))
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
        tree = state.checkpoints.get("approval_pending")
        review = ""
        if tree and not state.approvals:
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
        elif state.approvals:
            review = (
                "<p>Publication approved.</p>"
                if state.approvals[-1].approved
                else "<p>Publication denied.</p>"
            )
        prs = "".join(
            f'<p><a href="https://github.com/{escape(self.repo)}/pull/{number}">'
            f"Review PR #{number} in GitHub</a></p>"
            for number in state.pull_request_ids
            if number.isascii() and number.isdecimal()
        )
        attempted = "pr_attempted" in state.checkpoints
        if attempted and not prs:
            review += "<p>Publication outcome uncertain. Resume to reconcile, not recreate.</p>"
        summary = state.checkpoints.get("agent_summary")
        if summary:
            details += f"<details><summary>RPI agent summary</summary><pre>{escape(summary)}</pre></details>"
        spec_card = prefix == "/spec"
        replacement = self.backlog.replacement(item.run_id) if spec_card else None
        hidden_start = ""
        if spec_card:
            failed = self.failed(item.run_id)
            metadata = _spec_details(state, failed=failed)
            run_key = escape(item.run_id)
            hidden_start = " hidden" if metadata["blocker"] else ""
            hidden_blocker = "" if metadata["blocker"] else " hidden"
            details = (
                self.stage_graph(item.run_id, state, blocked=failed or bool(metadata["blocker"]))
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
            elif metadata["blocker"]:
                details += self.form(
                    "/spec/resubmit",
                    "<p>Queue a linked replacement from the saved spec and current base. "
                    "The original run and its workspace are kept. Enter a new budget on the replacement.</p>",
                    "Re-submit blocked run",
                    hidden=identity,
                )
                for reservation in state.unknown_usage_reasons:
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
        evidence = (
            f"Iterations started: {state.iteration_count}. Agent calls recorded: {state.agent_calls}."
            if state.first_event_timestamp
            else "No execution recorded."
        )
        run = ""
        if (
            (enabled or attempted)
            and not prs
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
                '<div class="actions"><label>Draft quota <input name="quota" type="number"'
                ' min="0" max="1" value="1" required></label>'
                '<label>Runtime limit (minutes) <input name="minutes" type="number"'
                f' min="0" value="120" required></label>{premium}</div>',
                "Reconcile" if attempted else "Start / resume",
                hidden=identity,
            )
            if spec_card:
                run = f'<div id="spec-start-{escape(item.run_id)}"{hidden_start}>{run}</div>'
        return (
            f'<article id="run-{escape(item.run_id)}"><h3>{heading}</h3>'
            f"<p><code>{escape(item.path)}</code><br><small>Run {escape(item.run_id)}"
            f"<br>Base {escape(item.base_sha)}</small></p>"
            f"<p>{evidence}</p>{details}{review}{prs}{run}</article>"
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
            for item in self.backlog.list(self.repo, LANE)
            if item.base == self.base
        ]
        return "".join(rows) or "<p>No proposals queued for this branch.</p>"

    def spec_rows(self, *, enabled: bool) -> str:
        rows = []
        for item in self.backlog.list(self.repo, SPEC_LANE):
            if item.base != self.base:
                continue
            try:
                request = SpecRequest.load(item.text)
            except (KeyError, TypeError, ValueError) as error:
                rows.append(
                    f'<p class="notice">Cannot read run {escape(item.run_id)}: {escape(str(error))}</p>'
                )
                continue
            details = (
                f"<p>Allowed paths: <code>{escape(', '.join(request.allowed_paths))}</code><br>"
                f"Test command: <code>{escape(shlex.join(request.test_command))}</code></p>"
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
        preview_path = preview_text = preview_error = ""
        if preview.strip():
            try:
                preview_path, preview_text = resolve_spec(self.source, preview.strip())
            except (PilotError, OSError, UnicodeDecodeError, ValueError) as error:
                preview_path, preview_error = "", f"Cannot preview {preview.strip()}: {error}"
        agent = (
            f"DAH plugin: <code>{escape(str(self.plugin_path))}</code>"
            if self.plugin_path
            else "<strong>No DAH plugin configured.</strong> Set DAH_PLUGIN_PATH or pass"
            " --harness-plugin-path before starting spec runs."
        )
        spec_form = self.form(
            "/spec/enqueue",
            '<label>Spec document (path in the target checkout) <input name="spec"'
            f' list="spec-files" value="{escape(preview_path)}"'
            ' placeholder="specs/my-feature/prd.md" required></label>'
            '<label>Approval mode <select name="mode"><option value="human">Human approval'
            '</option><option value="autonomous">Autonomous draft (needs review rule)</option>'
            "</select></label>"
            "<label>Allowed paths (one glob per line; the spec folder is always allowed)"
            '<textarea name="allowed" rows="4" style="min-height:5rem" required'
            ' placeholder="src/**&#10;tests/**"></textarea></label>'
            "<label>Test command (run in the isolated clone, no shell)"
            ' <input name="command" placeholder="pytest -q" required></label>'
            '<label><input type="checkbox" name="start" value="1" style="width:auto"'
            f'{" checked" if preview_path and spec_enabled else ""}> Start immediately'
            " (needs spec runs allowed)</label>"
            '<div class="actions"><label>Runtime limit (minutes) <input name="minutes"'
            ' type="number" min="0" value="120" required></label>'
            '<label>Premium request budget <input name="premium" type="number" min="0"'
            ' value="100" required></label></div>',
            "Queue and start" if preview_path else "Queue spec run",
        )
        options = "".join(
            f'<option value="{escape(path)}"{" selected" if path == preview_path else ""}>'
            f"{escape(path)}</option>"
            for path in spec_files
        )
        picker = (
            '<form method="get" action="/#spec-start"><label>Pick a Markdown spec in the target'
            f' checkout <select name="preview" required>{options}</select></label>'
            "<button>Preview spec</button></form>"
            if spec_files
            else f'<p class="notice">{escape(files_error or "No Markdown files found in the target checkout.")}</p>'
        )
        datalist = f'<datalist id="spec-files">{options}</datalist>'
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
draft PR. Merge stays human-owned.</p><p>{agent}</p>
<div class="actions">{switch}
<form method="get" action="/#spec-runs"><button>Refresh spec run status</button></form></div>
<div class="grid"><div><h3 id="spec-start">Start from a spec</h3>{picker}{preview_panel}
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
<form method="get" action="/#docs-pilot"><button>Refresh docs pilot status</button></form></div>
<p>Drafts only. Review and merge remain human-owned in GitHub.</p>
<a href="/baseline">Load pilot metrics</a>
{metrics}</section>
<section><h2>Configure a docs proposal</h2>{config}</section></div>
<section><h2>Docs pilot queue and review</h2>{self.rows(enabled=enabled)}</section></main>
<script>{_STATUS_SCRIPT}</script></html>"""


def create_server(dashboard: Dashboard, port: int) -> ThreadingHTTPServer:
    """Bind the owner UI exclusively to IPv4 loopback."""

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

        def send_body(self, body: str, content_type: str, status: int) -> None:
            payload = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "same-origin")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; "
                "base-uri 'none'; form-action 'self'; connect-src 'self'; "
                f"script-src 'sha256-{_STATUS_SCRIPT_HASH}'",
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
                if url.path == "/":
                    query = parse_qs(url.query)
                    self.send_page(
                        dashboard.page(
                            query.get("notice", [""])[0], preview=query.get("preview", [""])[0]
                        )
                    )
                elif url.path == "/status":
                    self.send_json(dashboard.live_status())
                elif url.path == "/baseline":
                    with dashboard.pilot() as pilot:
                        baseline = collect_baseline(pilot)
                    self.send_page(dashboard.page(baseline=baseline))
                else:
                    self.send_page("Not found.", 404)
            except GithubException as error:
                self.send_page(f"GitHub request failed (HTTP {error.status}).", 502)
            except _ERRORS as error:
                if url.path == "/status":
                    self.send_json({"error": str(error)}, 409)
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
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 1200 * 1024:
                    raise ValueError("Invalid form length.")
                if self.headers.get_content_type() != "application/x-www-form-urlencoded":
                    raise ValueError("Unsupported form encoding.")
                submitted = parse_qs(
                    self.rfile.read(length).decode("ascii"),
                    max_num_fields=12,
                    keep_blank_values=True,
                    errors="strict",
                )
                fields = {name: values[0] for name, values in submitted.items()}
                if not secrets.compare_digest(
                    fields.get("csrf", "").encode(), dashboard.token.encode()
                ):
                    self.send_page("Invalid dashboard form token.", 403)
                    return
                notice = dashboard.perform(self.path, fields)
            except GithubException as error:
                self.send_page(f"GitHub request failed (HTTP {error.status}).", 502)
                return
            except (KeyError, *_ERRORS) as error:
                self.send_page(escape(str(error)), 400)
                return
            self.send_response(303)
            if notice is None:
                location = "/#spec-runs" if self.path.startswith("/spec/") else "/#docs-pilot"
            else:
                location = "/?" + urlencode({"notice": notice})
            self.send_header("Location", location)
            self.end_headers()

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
) -> None:
    """Run until interrupted; wait for any active operation on shutdown."""
    dashboard = Dashboard(source, backlog, repo, base, plugin_path=plugin_path, model=model)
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
