"""Operator read models and preflight for the local Mission Control UI."""

from __future__ import annotations

import errno
import html
import json
import os
import re
import shlex
import sqlite3
import stat
import subprocess
from collections import Counter
from collections.abc import Iterable
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING

from github import GithubException
from markdown_it import MarkdownIt

from .backlog import CANCELLED, WorkItem
from .budget import BudgetLimitError
from .config import MAX_FILE_MIB
from .harness import (
    DEFAULT_HARNESS,
    HARNESS_ADAPTERS,
    HVE_AGENT,
    HVE_HARNESS,
    HVE_REVIEWER,
    HVE_SPEC_AGENT,
    HarnessPluginError,
)
from .ledger import LedgerCorruptionError, LedgerSnapshot, OnboardingRecord, RunLedger
from .pilot import PilotError
from .spec_run import (
    DEFAULT_AGENT,
    DEFAULT_REVIEWER,
    DEFAULT_SPEC_AGENT,
    GENERATED_SPEC_NAME,
    LANE,
    MERGE_APPROVAL,
    MIB,
    SPEC_APPROVAL,
    FUSION_CHOICES,
    FileSizeError,
    FusionUnavailableError,
    SpecRequest,
    _excerpt,
    failed_candidate_review,
    generated_spec_target,
    inspect_target,
    list_specs,
    parse_allowed_paths,
    parse_test_command,
    read_transcript,
    repair_history,
    repair_progress_blocker,
    resolve_spec,
    spec_cancellation_reason,
    spec_slug,
)

if TYPE_CHECKING:
    from .dashboard import Dashboard


_RUN_FILES = {
    "spec": ("Generated specification", GENERATED_SPEC_NAME),
    "diff": ("Candidate diff", "candidate.patch"),
    "research": ("Research", "research.md"),
    "plan": ("Implementation plan", "plan.md"),
    "implementation": ("Implementation log", "log.md"),
    "agent-review": ("Harness review", "review.md"),
    "validation": ("Validation output", "validation.txt"),
}
_ARTIFACT_STAGES = {
    "spec": "Spec",
    "spec_summary": "Spec",
    "research": "Research",
    "plan": "Plan",
    "diff": "Implement",
    "implementation": "Implement",
    "agent_summary": "Implement",
    "commit_preview": "Approval",
    "validation": "Test",
    "agent-review": "Review",
    "review": "Review",
}
_WORKSPACE_ARTIFACTS = frozenset({"research", "plan", "implementation", "agent-review"})
_MARKDOWN_ARTIFACTS = frozenset({
    "spec", "input", "prompt", "research", "plan", "implementation", "agent-review",
    "spec_summary", "agent_summary", "decisions",
})
_MARKDOWN = MarkdownIt("commonmark", {"html": False}).enable(
    ["table", "strikethrough"]
).disable("image")
_FRONT_MATTER = re.compile(r"\A---\r?\n(.*?)\r?\n---(?:\r?\n|$)", re.DOTALL)
_LIMIT = 256 * 1024
DEFAULT_MODEL_CHOICE = "fusion:high"
_ADVICE = {
    "stale_base": "Open a new run with the saved input against the current base.",
    "github_permissions": "Check the GitHub token's repository access, then resume.",
    "merge_policy": "Review repository rules. If a draft exists, open it in GitHub for review.",
    "paused": "Allow spec runs before resuming.",
    "fusion_unavailable": (
        "Copilot Fusion is not available for this session. Prepare a new run that chooses a"
        " named model for it."
    ),
    "unknown_usage": "Record verified usage or queue a linked replacement. Raising the budget does not clear this block.",
    "incomplete_call": "Wait if another controller is still running. Otherwise reconcile the call or queue a linked replacement.",
    "review_failed": (
        "This is an independent review, not a request for your approval. "
        "The candidate cannot be approved or published until it passes review. "
        "Review the findings and prepare a repair with a new budget, or reject and cancel the run."
    ),
}


def operator_excerpt(text: str, limit: int = 2000) -> str:
    """Redact known credentials before persisting diagnostics or returning them to the UI."""
    for key in ("GITHUB_TOKEN", "GH_TOKEN", "COPILOT_GITHUB_TOKEN"):
        if token := os.environ.get(key):
            text = text.replace(token, "[redacted]")
    return _excerpt(text, limit)


def artifact_content(
    key: str, label: str, text: str, *, truncated: bool = False
) -> dict[str, object]:
    result: dict[str, object] = {"label": label, "text": text, "truncated": truncated}
    if key in _MARKDOWN_ARTIFACTS:
        metadata = ""
        if match := _FRONT_MATTER.match(text):
            metadata = (
                "<details><summary>Document metadata</summary><pre>"
                f"{html.escape(match.group(1))}</pre></details>"
            )
            text = text[match.end():]
        result["rendered"] = metadata + _MARKDOWN.render(text)
    return result


def explain_failure(error: BaseException) -> tuple[str, str]:
    """Return a stable failure code and an operator-readable, redacted explanation."""
    if isinstance(error, GithubException):
        message = error.data.get("message") if isinstance(error.data, dict) else None
        reason = f"GitHub returned HTTP {error.status}"
        if isinstance(message, str) and message:
            reason += f" ({operator_excerpt(message, 200)})"
            if error.status == 403 and message.startswith("Resource not accessible by"):
                return "github_permissions", reason + (
                    ". The GitHub token cannot write to this repository: grant it Contents and"
                    " Pull requests read and write, then select Start / resume."
                )
        return "github", reason + "."
    if isinstance(error, BudgetLimitError):
        return error.limit_name, operator_excerpt(str(error))
    if isinstance(error, FileSizeError):
        return "file_size", operator_excerpt(str(error))
    if isinstance(error, FusionUnavailableError):
        return "fusion_unavailable", operator_excerpt(str(error))
    if isinstance(error, (PilotError, HarnessPluginError, ValueError, OSError, sqlite3.Error)):
        reason = operator_excerpt(str(error))
        if reason.startswith("Base branch advanced"):
            return "stale_base", reason
        if reason.startswith("Auto-merge blocked"):
            return "merge_policy", reason
        if "runs are paused" in reason:
            return "paused", reason
        return "stopped", reason
    return "unexpected", f"The worker stopped unexpectedly ({type(error).__name__})."


class UnknownRun(ValueError):
    """The ID does not identify a run owned by this dashboard."""


def _onboarding_loops(
    records: tuple[OnboardingRecord, ...],
) -> list[list[OnboardingRecord]]:
    loops: list[list[OnboardingRecord]] = []
    by_invocation: dict[str, list[OnboardingRecord]] = {}
    legacy: list[OnboardingRecord] = []
    for record in records:
        if record.stage == "assessment":
            continue
        if record.invocation:
            if record.invocation not in by_invocation:
                by_invocation[record.invocation] = []
                loops.append(by_invocation[record.invocation])
            by_invocation[record.invocation].append(record)
            continue
        if not legacy or record.stage in {"loop_start", "onboarding"} or legacy[-1].stage == "stop":
            legacy = []
            loops.append(legacy)
        legacy.append(record)
    return loops


def _onboarding_stop_code(items: tuple[str, ...]) -> str:
    if len(items) > 1:
        return items[1]
    prefix = items[0].partition(":")[0]
    if prefix.startswith("budget "):
        return "budget"
    code = prefix.replace(" ", "_")
    return code if code in {
        "unconfirmed_command", "control_refused", "backlog_empty", "awaiting_approval",
        "delivery_refused", "backlog_conflict", "max_cycles",
    } else "other"


def _onboarding_events(records: Iterable[OnboardingRecord]) -> list[dict[str, object]]:
    return [{"stage": r.stage, "cycle": r.cycle, "items": list(r.items)} for r in records]


class MissionControl:
    """Project saved controller evidence into JSON without running GitHub mutations."""

    def __init__(self, dashboard: Dashboard) -> None:
        self.dashboard = dashboard

    def item(self, run_id: str) -> WorkItem:
        board = self.dashboard
        try:
            item = board.backlog.get(run_id)
        except ValueError as error:
            raise UnknownRun("Run not found on this target.") from error
        if (item.repo, item.lane, item.base) != (board.repo.casefold(), LANE, board.base):
            raise UnknownRun("Run not found on this target.")
        return item

    def overview(self) -> dict[str, object]:
        board = self.dashboard
        enabled = board.backlog.is_enabled(board.spec_switch)
        runs = []
        for item in reversed(board.backlog.list(board.repo, LANE)):
            if item.base != board.base:
                continue
            try:
                state = RunLedger(item.run_id, directory=board.backlog.directory).restore()
                request = SpecRequest.load(item.text)
            except (KeyError, TypeError, ValueError, PilotError) as error:
                runs.append(
                    dict(
                        id=item.run_id,
                        title=self.title(item),
                        path=item.path,
                        status="failed",
                        attention=True,
                        reason=f"Cannot read saved run: {operator_excerpt(str(error))}",
                        next_action="Review the saved state; do not retry an unreadable run.",
                    )
                )
            else:
                runs.append(self.summary(item, state, request, enabled=enabled))
        return {
            "repo": board.repo,
            "base": board.base,
            "source": str(board.source),
            "csrf": board.token,
            "enabled": enabled,
            "busy": board.busy(),
            "runs": runs,
            "logical_runs": [run for run in runs if not run.get("replacement")],
        }

    def attempts(self, item: WorkItem) -> list[WorkItem]:
        seen = {item.run_id}
        while item.retry_of:
            parent = self.item(item.retry_of)
            if parent.run_id in seen:
                raise PilotError("The linked run history contains a cycle.")
            seen.add(parent.run_id)
            item = parent
        result = [item]
        seen = {item.run_id}
        while child := self.dashboard.backlog.replacement(item.run_id):
            child = self.item(child.run_id)
            if child.run_id in seen:
                raise PilotError("The linked run history contains a cycle.")
            result.append(child)
            seen.add(child.run_id)
            item = child
        return result

    def decision_audit(self, item: WorkItem) -> list[dict[str, object]]:
        records: list[dict[str, object]] = []
        for attempt in self.attempts(item):
            state = RunLedger(
                attempt.run_id, directory=self.dashboard.backlog.directory
            ).restore()
            blocks = {block.identifier: block for block in state.blockers}
            for decision in state.decisions:
                associated = blocks.get(decision.blocker)
                records.append({
                    **asdict(decision), "run_id": attempt.run_id,
                    "alternatives": list(associated.options) if associated else [],
                    "requirements": list(associated.requirements) if associated else [],
                })
        return records

    def specification(self, item: WorkItem) -> str:
        chain = self.attempts(item)
        position = next(i for i, attempt in enumerate(chain) if attempt.run_id == item.run_id)
        for attempt in reversed(chain[:position + 1]):
            request = SpecRequest.load(attempt.text)
            if saved := self.artifact_file(attempt, "spec"):
                return self.read_artifact_file(saved[0])[:_LIMIT].decode("utf-8", errors="replace")
            if request.spec:
                return request.spec
        raise UnknownRun("No frozen specification has been recorded yet.")

    def spec_overlay(self, item: WorkItem) -> str:
        lines = ["\n\n## Controller decision audit", ""]
        for attempt in self.attempts(item):
            state = RunLedger(
                attempt.run_id, directory=self.dashboard.backlog.directory
            ).restore()
            for block in state.blockers:
                lines.extend([
                    f"### {block.identifier}: {block.stage} ({block.status})",
                    "", block.reason, "",
                    f"- Attempt: `{attempt.run_id}`",
                    f"- Requirements: {', '.join(block.requirements) or 'Not recorded'}",
                    f"- Options: {', '.join(block.options)}",
                    f"- Recommended: {block.recommended or 'Human decision required'}",
                    f"- Evidence: {', '.join(block.evidence) or 'Not recorded'}",
                    "",
                ])
            blocks = {block.identifier: block for block in state.blockers}
            for decision in state.decisions:
                associated = blocks.get(decision.blocker)
                lines.extend([
                    f"### {decision.identifier}: {decision.action} ({decision.outcome})",
                    "",
                    f"- Attempt: `{attempt.run_id}`",
                    f"- Actor: {decision.actor}; policy: {decision.policy}",
                    f"- Recorded: {decision.timestamp}; completed: {decision.completed_at or 'Pending'}",
                    f"- Candidate: `{decision.tree}`",
                    f"- Alternatives: {', '.join(associated.options) if associated else 'Saved policy'}",
                    f"- Budget snapshot: `{json.dumps(decision.budget, sort_keys=True)}`",
                    f"- Evidence: {', '.join(decision.evidence)}",
                    "", decision.reason, "", decision.result, "",
                ])
        return "\n".join(lines)

    @staticmethod
    def title(item: WorkItem) -> str:
        name = spec_slug(item.path).replace("-", " ").capitalize()
        return f"{name} - {item.run_id}"

    def summary(
        self, item: WorkItem, state: LedgerSnapshot, request: SpecRequest, *, enabled: bool
    ) -> dict[str, object]:
        board = self.dashboard
        run_id = item.run_id
        job = board.spec_job_state(run_id)
        attempt = board.backlog.dashboard_attempt(run_id)
        replacement = board.backlog.replacement(run_id)
        checkpoints = state.checkpoints
        spec_decision = next((a for a in state.approvals if a.action == SPEC_APPROVAL), None)
        candidate_decision = next(
            (a for a in state.approvals if a.action not in {SPEC_APPROVAL, MERGE_APPROVAL}
             and a.actor != "autonomous-spec-policy"),
            None,
        )
        merge_decision = next((a for a in state.approvals if a.action == MERGE_APPROVAL), None)
        approval = None
        code = reason = next_action = ""
        status = "queued"
        running = job in {"running", "scheduled"}
        usage_error = None if running else board.spec_usage_block(state, request)
        failed_review = failed_candidate_review(state)
        publication_uncertain = "pr_attempted" in checkpoints and not state.pull_request_ids
        cancellation_reason = spec_cancellation_reason(state)
        if item.state == CANCELLED:
            status = "cancelled"
            if not replacement and not cancellation_reason:
                next_action = "Requeue the saved request for a new run against the current base."
        elif replacement:
            status, reason = "superseded", "A replacement run was queued."
        elif "merged" in checkpoints:
            status = "merged"
        elif running:
            status = job
        elif any(a is not None and not a.approved for a in (spec_decision, candidate_decision)):
            status, reason = "rejected", (
                "Generated spec denied."
                if spec_decision and not spec_decision.approved
                else "Candidate publication denied."
            )
        elif publication_uncertain:
            status, reason = "reconcile", "GitHub has not confirmed the draft PR outcome."
            next_action = "Reconcile the existing attempt; do not create a second PR."
        elif usage_error:
            status, (code, reason) = "blocked", explain_failure(usage_error)
            if state.unknown_usage_reasons:
                reason += " Recorded reason: " + operator_excerpt(
                    "; ".join(state.unknown_usage_reasons.values())
                )
        elif failed_review:
            status, code, reason = (
                "blocked", "review_failed", "The candidate review requested changes."
            )
        elif (
            attempt
            and attempt.state == "failed"
            and attempt.code not in {"unknown_usage", "incomplete_call"}
            and not (attempt.code == "paused" and enabled)
        ):
            status = "failed" if attempt.code == "unexpected" else "blocked"
            code, reason = attempt.code, attempt.message
        elif "spec_approval_pending" in checkpoints and not spec_decision:
            status, reason = "awaiting_spec", "Review the generated specification."
            approval = {"stage": "spec", "tree": checkpoints["spec_approval_pending"]}
        elif "approval_pending" in checkpoints and not candidate_decision:
            status, reason = "awaiting_candidate", "Review the tested candidate before publication."
            approval = {"stage": "candidate", "tree": checkpoints["approval_pending"]}
        elif "merge_approval_pending" in checkpoints and not merge_decision:
            status, reason = "awaiting_merge", "Review the published candidate before merging."
            approval = {"stage": "merge", "tree": checkpoints["merge_approval_pending"]}
        elif state.pull_request_ids:
            status = "published"
            reason = state.spec_activity.get("step", "Draft PR created.")
            if merge_decision and not merge_decision.approved:
                reason = "Merge denied. The pull request remains open."
            elif merge_decision:
                status, reason = "ready", "Merge approved. Resume to recheck CI and merge."
        elif attempt and attempt.state == "active":
            status = "interrupted"
            reason = "The last attempt did not finish and no worker for it is active here."
            next_action = "Confirm no other controller is running before resuming."
        elif checkpoints.keys() & {"generated_spec", "candidate"} or (
            attempt and attempt.state != "queued"
        ):
            status, reason = "ready", "Saved work is ready to resume."
        elif state.iteration_count or state.spec_activity:
            status, reason = "interrupted", "Execution was recorded, but no worker is active here."
            next_action = "Confirm no other controller is running before resuming."
        block = board.file_block(item, state) if status == "blocked" else None
        raise_limit = None
        if block:
            code, reason = "file_size", block.describe()
            regular = all(entry["type"] == "file" for entry in block.files)
            sizes = [entry["bytes"] for entry in block.files]
            if any(size is not None and type(size) is not int for size in sizes):
                raise PilotError("Saved file sizes must be integers.")
            largest = max((size for size in sizes if isinstance(size, int)), default=0)
            if regular and largest <= MAX_FILE_MIB * MIB:
                raise_limit = max(-(-largest // MIB), block.limit // MIB + 1)
        if code:
            next_action = _ADVICE.get(
                code, "Inspect the saved evidence, then resolve the issue before resuming."
            )
            if code.startswith("max_"):
                next_action = "Review consumption and configured limits before resuming."
            if code == "file_size":
                next_action = (
                    "Remove or shrink the listed files and queue the spec again"
                    + (
                        f", or raise this run's file size limit to {raise_limit} MiB and resume."
                        if raise_limit
                        else f". Files must be regular files of at most {MAX_FILE_MIB} MiB."
                    )
                )
        stages, stage_note = board.spec_stages(
            state,
            generated=bool(request.prompt) and not request.repair_of,
            failed=status in {"blocked", "failed", "interrupted", "reconcile"},
            cancelled=item.state == CANCELLED,
        )
        if code == "review_failed":
            for stage in stages:
                if stage["name"] == "Review":
                    stage.update(state="blocked", label="Changes requested")
                elif stage["name"] == "Approval":
                    stage.update(state="pending", label="Not started")
            stage_note = "The candidate review requested changes before approval."
        if not request.auto_review:
            for stage in stages:
                if stage["name"] == "Review":
                    stage.update(name="Agent review", state="skipped", label="Not enabled")
        pr = next((n for n in state.pull_request_ids if n.isascii() and n.isdecimal()), None)
        busy = board.busy()
        terminal = status in {"cancelled", "merged", "rejected", "superseded"}
        repair = None
        escalation = ""
        if request.repair_of or request.revision_of or code == "review_failed":
            try:
                history = repair_history(board.backlog, item)
                escalation = history.blocker(
                    next_attempt=code == "review_failed" or status == "cancelled"
                ) or repair_progress_blocker(board.backlog, history)
                repair = {
                    "root": history.items[0].run_id,
                    "attempts": history.attempts,
                    "max_attempts": history.max_attempts,
                    "premium": history.prior_premium + state.premium_requests,
                    "premium_limit": history.premium_limit,
                    "runtime": history.prior_runtime + state.runtime_seconds,
                    "runtime_limit": history.runtime_limit,
                    "escalation": escalation,
                }
            except PilotError as error:
                escalation = str(error)
                repair = {"escalation": escalation}
            if escalation and not busy and not terminal:
                status, reason = "blocked", escalation
                next_action = (
                    "Inspect the candidate diff, validation and controller review below. "
                    "Resolve the reported defect in a normal reviewed change, or reconcile unknown "
                    "usage. Starting another linked run will not reset these limits."
                )
        scoped = any(":" in kind for kind in state.spec_activity)
        # Runs recorded before per-session models kept only the latest session's model.
        legacy_model = None if scoped else state.spec_activity.get("model")
        blocks = [asdict(block) for block in state.blockers]
        current_block = next(
            (block for block in reversed(state.blockers) if block.status == "open"), None
        )
        if not any(stage["name"] == "Spec" for stage in stages):
            stages.insert(0, {"name": "Spec", "state": "done", "label": "Frozen input"})
        if current_block and not running and not terminal:
            reason = current_block.reason
            if current_block.kind != "approval_required":
                status = "blocked"
            next_action = (
                "Choose a recorded option in the specification decision card."
                if current_block.options else "Inspect the recorded evidence."
            )
            for stage in stages:
                if stage["name"] == current_block.stage:
                    stage.update(state="blocked", label="Decision required")
                elif stage["state"] == "blocked":
                    stage.update(state="pending", label="Waiting for decision")
        attempts = self.attempts(item)
        pending_ancestor = None
        for ancestor in attempts:
            ancestor_state = RunLedger(
                ancestor.run_id, directory=board.backlog.directory
            ).restore()
            open_blocks = {b.identifier for b in ancestor_state.blockers if b.status == "open"}
            for decision in ancestor_state.decisions:
                if decision.blocker in open_blocks and decision.outcome != "failed":
                    pending_ancestor = {"run_id": ancestor.run_id, **asdict(decision)}
                    break
            if pending_ancestor:
                break
        if pending_ancestor and not running and not terminal:
            status, reason = "blocked", "A saved decision needs reconciliation before engineering continues."
            next_action = "Resume the saved decision in the specification panel."
        return {
            "id": run_id,
            "title": self.title(item),
            "logical_title": self.title(attempts[0]),
            "logical_id": attempts[0].run_id,
            "active_attempt": attempts[-1].run_id,
            "attempts": [{"id": attempt.run_id, "path": attempt.path} for attempt in attempts],
            "policy": {"auto_repair": request.auto_repair, "max_attempts": request.max_repair_attempts},
            "pending_decision": pending_ancestor,
            "blockers": blocks,
            "decision_card": (
                {
                    **asdict(current_block),
                    "actionable": not running and not busy and (
                        not terminal or bool(pending_ancestor)
                    ),
                    "proposal": checkpoints.get(
                        f"blocker_proposal:{current_block.identifier}", ""
                    ),
                    "pending": [
                        asdict(decision) for decision in state.decisions
                        if decision.blocker == current_block.identifier
                        and decision.outcome != "failed"
                    ],
                } if current_block else None
            ),
            "path": item.path,
            "status": status,
            "reason": reason,
            "next_action": next_action,
            "review_findings": (
                operator_excerpt(failed_review["findings"], 8000)
                if code == "review_failed" and failed_review else ""
            ),
            "attention": status
            in {
                "awaiting_spec",
                "awaiting_candidate",
                "awaiting_merge",
                "blocked",
                "failed",
                "interrupted",
                "reconcile",
            },
            "stage": next(
                (stage["name"] for stage in stages if stage["state"] in {"current", "blocked"}), ""
            ),
            "stages": stages,
            "stage_note": stage_note,
            "step": state.spec_activity.get("step"),
            "agent": request.agent,
            "session_agent": state.spec_activity.get("actor"),
            "configured_model": request.model or board.model,
            "sessions": [
                {
                    "role": role,
                    "chosen": request.model_for(role) or board.model or "",
                    "requested": state.spec_activity.get(f"requested_model:{role}"),
                    "confirmed": state.spec_activity.get(f"model:{role}")
                    or (legacy_model if role == "implement" else None),
                }
                for role, used in (
                    ("spec", bool(request.prompt) and not request.repair_of),
                    ("implement", True),
                    ("review", request.auto_review),
                )
                if used
            ],
            "requested_model": state.spec_activity.get("requested_model"),
            "confirmed_model": state.spec_activity.get("model"),
            "subagent": state.spec_activity.get("agent"),
            "pr_url": f"https://github.com/{item.repo}/pull/{pr}" if pr else None,
            "replacement": replacement.run_id if replacement else None,
            "retry_of": item.retry_of,
            "repair": repair,
            "approval": approval,
            "resume": not busy
            and not pending_ancestor
            and not current_block
            and not escalation
            and not terminal
            and not approval
            and not usage_error
            and code not in {"stale_base", "file_size", "fusion_unavailable", "review_failed"}
            and (enabled or publication_uncertain)
            and (
                not pr
                or bool(merge_decision and merge_decision.approved)
                or (
                    merge_decision is None
                    and (
                        not checkpoints.get("ci", "").endswith(":success")
                        or (
                            item.mode == "human"
                            and request.auto_merge
                            and "merge_approval_pending" not in checkpoints
                        )
                    )
                )
            ),
            "file_block": (
                {"limit": block.limit, "files": [dict(entry) for entry in block.files]}
                if block
                else None
            ),
            "raise_limit": (
                {"file_mib": raise_limit, "max": MAX_FILE_MIB}
                if raise_limit and not busy and enabled
                else None
            ),
            "reconcile": publication_uncertain,
            "resubmit": not busy
            and not escalation
            and not replacement
            and (
                (status == "cancelled" and cancellation_reason is None)
                or (bool(usage_error) and not terminal)
            ),
            "new_run": code in {"stale_base", "fusion_unavailable"} or status == "rejected",
            "repair_review": (
                code == "review_failed" and not busy and not replacement
                and not escalation
                and cancellation_reason is None and "candidate_sha" not in checkpoints
            ),
            "cancel": not terminal and not busy and cancellation_reason is None,
            "reservations": (
                list(state.unknown_usage_reasons) if usage_error and not terminal else []
            ),
            "budget": {
                "premium": state.premium_requests,
                "runtime": state.runtime_seconds,
                "calls": state.agent_calls,
                "prs": state.pull_request_count,
                "unknown": state.usage_unknown,
                "in_flight": bool(state.pending_reservations),
                "limit": (
                    {
                        "quota": (state.budget_limits or {}).get(
                            "max_pull_requests", attempt.quota
                        ),
                        "minutes": (state.budget_limits or {}).get(
                            "max_runtime_minutes", attempt.minutes
                        ),
                        "premium": (state.budget_limits or {}).get(
                            "max_premium_requests", attempt.premium
                        ),
                        "file_mib": attempt.file_mib,
                    }
                    if attempt
                    else None
                ),
            },
        }

    def run(self, run_id: str) -> dict[str, object]:
        board = self.dashboard
        item = self.item(run_id)
        try:
            request = SpecRequest.load(item.text)
            state = RunLedger(run_id, directory=board.backlog.directory).restore()
        except (KeyError, TypeError, ValueError) as error:
            raise PilotError(f"Cannot read saved run: {operator_excerpt(str(error))}") from error
        events = read_transcript(board.transcript(run_id), limit=301)
        artifacts = []
        for key in _RUN_FILES:
            if saved := self.artifact_file(item, key):
                _, label = saved
                artifacts.append({"id": key, "label": label})
        if request.prompt:
            artifacts.insert(0, {"id": "prompt", "label": "Operator prompt"})
        else:
            artifacts.insert(0, {"id": "input", "label": "Queued specification"})
        artifacts.append({"id": "decisions", "label": "Specification and decision audit", "stage": "Spec"})
        for key, label in (
            ("spec_summary", "Spec agent summary"),
            ("agent_summary", "Implementation summary"),
            ("review", "Controller review"),
            ("commit_preview", "Verified publication message"),
        ):
            if key in state.checkpoints:
                artifacts.append({"id": key, "label": label})
        for artifact in artifacts:
            if stage := _ARTIFACT_STAGES.get(artifact["id"]):
                artifact["stage"] = stage
        return {
            **self.summary(
                item, state, request, enabled=board.backlog.is_enabled(board.spec_switch)
            ),
            "base_sha": item.base_sha,
            "mode": item.mode,
            "flow": request.flow,
            "plugin": request.plugin,
            "spec_agent": request.spec_agent if request.prompt and not request.repair_of else None,
            "reviewer": request.reviewer if request.auto_review else None,
            "command": shlex.join(request.test_command),
            "allowed": "\n".join(request.allowed_paths),
            "events": events[-300:],
            "events_truncated": len(events) > 300,
            "activity": state.recent_spec_activity,
            "artifacts": artifacts,
            "decisions": self.decision_audit(item),
            "legacy_approvals": [
                {"action": a.action, "approved": a.approved, "actor": a.actor}
                for a in state.approvals
            ],
        }

    def saved_file(self, run_id: str, name: str) -> Path | None:
        root = self.dashboard.backlog.directory.resolve()
        path = root / "spec-runs" / run_id / name
        return path if path.resolve() == path and path.is_file() else None

    def artifact_file(self, item: WorkItem, key: str) -> tuple[Path, str] | None:
        label, name = _RUN_FILES[key]
        if path := self.saved_file(item.run_id, name):
            return path, label
        if key in _WORKSPACE_ARTIFACTS:
            name = f"work/specs/{spec_slug(item.path)}/{name}"
            if path := self.saved_file(item.run_id, name):
                return path, f"{label} (working copy)"
        return None

    def read_artifact_file(self, path: Path) -> bytes:
        root = self.dashboard.backlog.directory.resolve()
        parts = path.relative_to(root).parts
        directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        try:
            directory = os.open(root, directory_flags)
            try:
                for part in parts[:-1]:
                    child = os.open(part, directory_flags, dir_fd=directory)
                    os.close(directory)
                    directory = child
                fd = os.open(
                    parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory
                )
                with os.fdopen(fd, "rb") as handle:
                    if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                        raise UnknownRun("Saved artifact not found.")
                    return handle.read(_LIMIT + 1)
            finally:
                os.close(directory)
        except OSError as error:
            if error.errno in {errno.ENOENT, errno.ELOOP, errno.ENOTDIR}:
                raise UnknownRun("Saved artifact not found.") from error
            raise

    def artifact(self, run_id: str, key: str) -> dict[str, object]:
        item = self.item(run_id)
        if key == "decisions":
            return {
                **artifact_content(
                    key, "Specification with controller decision audit",
                    self.specification(item) + self.spec_overlay(item),
                ),
                "immutable_source": True,
            }
        if key in _RUN_FILES:
            if saved := self.artifact_file(item, key):
                path, label = saved
                data = self.read_artifact_file(path)
                return artifact_content(
                    key, label, data[:_LIMIT].decode("utf-8", errors="replace"),
                    truncated=len(data) > _LIMIT,
                )
        elif key in {"prompt", "input"}:
            request = SpecRequest.load(item.text)
            if text := (request.prompt if key == "prompt" else self.specification(item)):
                return artifact_content(
                    key, "Operator prompt" if key == "prompt" else "Queued spec", text
                )
        elif key in {"spec_summary", "agent_summary", "review", "commit_preview"}:
            state = RunLedger(run_id, directory=self.dashboard.backlog.directory).restore()
            if recorded := state.checkpoints.get(key):
                text = recorded
                if key in {"review", "commit_preview"}:
                    review = json.loads(text)
                    text = json.dumps(review, indent=2)
                result = artifact_content(
                    key, key.replace("_", " ").capitalize(), operator_excerpt(text, 8000)
                )
                if key == "review" and isinstance(review.get("findings"), str):
                    details = "".join(
                        f"<dt>{label}</dt><dd>{html.escape(str(review.get(field) or 'Not recorded'))}</dd>"
                        for label, field in (
                            ("Verdict", "verdict"), ("Reviewer", "reviewer"), ("Candidate tree", "tree")
                        )
                    )
                    result["rendered"] = (
                        f"<dl>{details}</dl>" + _MARKDOWN.render(
                            operator_excerpt(review["findings"], 8000)
                        )
                    )
                return result
        raise UnknownRun("Saved artifact not found.")

    def onboarding(self, loop_id: str | None = None) -> dict[str, object]:
        """Return the latest loop and per-target history from the onboarding ledger."""
        from .onboarding import LANE as ONBOARDING_LANE
        from .onboarding import EvidenceStore, loop_ledger_id, rank_findings, state_directory

        board = self.dashboard
        loop_id = loop_id or loop_ledger_id(board.source)
        try:
            records = RunLedger(loop_id, directory=board.backlog.directory).restore().onboarding
        except LedgerCorruptionError:
            raise
        except ValueError as error:
            raise UnknownRun("Onboarding loop not found on this target.") from error
        store = EvidenceStore.load(state_directory(board.backlog.directory, board.source))
        states = {item.text: item.state for item in board.backlog.list(board.repo, ONBOARDING_LANE)}
        findings = rank_findings(store.findings)
        loops = _onboarding_loops(records)
        latest = loops[-1] if loops else []
        assessments = [r for r in records if r.stage == "assessment" and r.items]
        ranked = next(
            (r.items for r in reversed(latest) if r.stage == "backlog"),
            tuple(f.id for f in findings if f.text in states),
        )
        stop = next((r.items[0] for r in reversed(latest) if r.stage == "stop" and r.items), "")
        stops = Counter(
            _onboarding_stop_code(r.items)
            for r in records if r.stage == "stop" and r.items
        )
        outcomes = Counter(
            r.items[1] for r in records
            if r.stage == "reassessment" and len(r.items) == 2
            and r.items[1] in {"resolved", "unresolved"}
        )
        reassessed = outcomes["resolved"] + outcomes["unresolved"]
        return {
            "findings": [
                {
                    "id": finding.id,
                    "severity": finding.severity,
                    "text": finding.text,
                    "evidence": list(finding.evidence_ids),
                    "state": states.get(finding.text, ""),
                }
                for finding in findings
            ],
            "backlog": list(ranked),
            "cycles": max((r.cycle for r in latest), default=0),
            "stop_reason": stop,
            "events": _onboarding_events(records),
            "latest_events": _onboarding_events(latest),
            "metrics": {
                "loops": len(loops),
                "cycles": sum(max(r.cycle for r in loop) for loop in loops),
                "stop_reasons": dict(stops),
                "reassessed": reassessed,
                "resolved": outcomes["resolved"],
                "resolution_rate": outcomes["resolved"] / reassessed if reassessed else None,
                "read_only_assessments": len(assessments),
                "latest_read_only_contract": assessments[-1].items[0] if assessments else None,
                "current_findings": len(findings),
                "current_cited_findings": sum(
                    bool(f.evidence_ids) and all(ref in store.evidence for ref in f.evidence_ids)
                    for f in findings
                ),
            },
        }

    def setup(self) -> dict[str, object]:
        board = self.dashboard
        profile_error = ""
        try:
            profile = inspect_target(board.source)
            specs = list_specs(board.source)
            command, allowed, evidence = (
                profile.test_command,
                "\n".join(profile.allowed_paths),
                profile.evidence,
            )
        except PilotError as error:
            profile_error, specs, command, allowed, evidence = str(error), [], "", "", ()
        return {
            "specs": specs,
            "command": command,
            "allowed": allowed,
            "evidence": evidence,
            "error": profile_error,
            "models": board.models,
            "model": board.model or "",
            "fusion": [
                {"value": choice, "label": f"Copilot Fusion ({choice.partition(':')[2]})"}
                for choice in FUSION_CHOICES
            ],
            "default_model": board.model or DEFAULT_MODEL_CHOICE,
            "defaults": {
                "agent": DEFAULT_AGENT,
                "spec_agent": DEFAULT_SPEC_AGENT,
                "reviewer": DEFAULT_REVIEWER,
                "harness": DEFAULT_HARNESS,
            },
            "harnesses": sorted(HARNESS_ADAPTERS),
            "plugins": [
                {
                    "name": plugin.name, "root": str(plugin.root), "agents": plugin.agent_names,
                    "defaults": {
                        "agent": HVE_AGENT, "spec_agent": HVE_SPEC_AGENT, "reviewer": HVE_REVIEWER,
                    } if plugin.adapter == HVE_HARNESS else {},
                }
                for plugin in board.plugins()
            ],
        }

    def preflight(self, fields: dict[str, str]) -> dict[str, object]:
        """Check configuration and read GitHub policy; never execute tests or an agent."""
        board = self.dashboard
        checks: list[dict[str, str]] = []

        def check(name: str, state: str, detail: str) -> None:
            checks.append({"name": name, "state": state, "detail": detail})

        for name, field, validate, detail in (
            (
                "Test command",
                "command",
                parse_test_command,
                "Command accepted; tests were not run.",
            ),
            (
                "Allowed paths",
                "allowed",
                parse_allowed_paths,
                "Patterns accepted; paths are checked after implementation.",
            ),
        ):
            try:
                validate(fields.get(field, ""))
            except (ValueError, PilotError) as error:
                check(name, "failed", str(error))
            else:
                check(name, "detected", detail)
        try:
            board.run_budget(fields)
        except (ValueError, KeyError, PilotError) as error:
            check("Budget", "failed", str(error))
        else:
            check(
                "Budget", "passed", "Limits are valid; recorded usage is checked before each call."
            )
        root, _, agent = fields.get("agent", "").rpartition("::")
        authoring = bool(fields.get("prompt", "").strip())
        merge = fields.get("auto_merge") == "1"
        plugins = {str(plugin.root): plugin for plugin in board.plugins()}
        selected = plugins.get(root)
        names = [agent]
        if authoring:
            names.append(fields.get("spec_agent") or DEFAULT_SPEC_AGENT)
        names.append(fields.get("reviewer") or DEFAULT_REVIEWER)
        missing = [name for name in names if selected is None or name not in selected.agent_names]
        check(
            "Agents",
            "failed" if missing else "passed",
            (
                f"Not found in the selected plugin: {', '.join(missing)}"
                if missing
                else ", ".join(names)
            ),
        )
        for role, key, used in (
            ("Spec", "spec_model", authoring),
            ("Implement", "model", True),
            ("Review", "review_model", True),
        ):
            if not used:
                continue
            model = fields.get(key) or fields.get("model") or board.model or ""
            if model in FUSION_CHOICES:
                state, detail = "unverified", (
                    f"Copilot Fusion ({model.partition(':')[2]}) routes each turn; access is"
                    " confirmed when Copilot starts the session."
                )
            elif model in board.models:
                state, detail = "detected", f"{model} appears in the SDK model list."
            else:
                state = "unverified"
                detail = "Model access is confirmed only when Copilot starts the session."
            check(f"{role} model", state, detail)
        if authoring:
            try:
                path = generated_spec_target(
                    board.source, fields["prompt"].strip(), fields.get("slug", "")
                )
            except PilotError as error:
                check("Specification", "failed", str(error))
            else:
                check("Specification", "passed", f"The proposed spec path is {path}.")
        else:
            try:
                path, _ = resolve_spec(board.source, fields.get("spec", ""))
            except (PilotError, OSError, ValueError) as error:
                check("Specification", "failed", str(error))
            else:
                check("Specification", "passed", path)
        enabled = board.backlog.is_enabled(board.spec_switch)
        check(
            "Lane",
            "passed" if enabled else "unverified",
            "Spec runs allowed." if enabled else "Paused. Queueing is allowed; starting is not.",
        )
        try:
            local = subprocess.run(
                ("git", "rev-parse", "--verify", "HEAD"),
                cwd=board.source,
                capture_output=True,
                text=True,
                timeout=5,
                check=True,
            ).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            check("Checkout", "failed", "The configured checkout has no readable Git HEAD.")
        else:
            check("Checkout", "passed", "Local Git HEAD is readable.")
            try:
                with board.spec_runner() as runner:
                    remote = runner.repo.get_branch(board.base).commit.sha
                    if not re.fullmatch(r"[a-f0-9]{40}", remote):
                        raise PilotError("GitHub did not return a valid base commit SHA.")
                    if local == remote:
                        check("Base", "passed", "Local HEAD matches GitHub.")
                    else:
                        available = subprocess.run(
                            ("git", "cat-file", "-t", remote),
                            cwd=board.source,
                            capture_output=True,
                            text=True,
                            timeout=5,
                            check=False,
                        )
                        if available.returncode == 0 and available.stdout.strip() == "commit":
                            check("Base", "passed", "The pinned GitHub base commit exists locally.")
                        else:
                            check(
                                "Base",
                                "failed",
                                f"Fetch {board.base} into the configured checkout.",
                            )
                    if merge and fields.get("mode") == "autonomous":
                        check("Merge policy", "failed", "Autonomous runs never merge pull requests.")
                    elif merge:
                        blocker = runner.merge_policy_blocker()
                        check(
                            "Merge policy",
                            "failed" if blocker else "unverified",
                            blocker
                            or "No blocking review rule identified; merge is not guaranteed.",
                        )
                    elif fields.get("mode") == "autonomous":
                        runner.verify_review_rule()
                        check("Draft policy", "passed", "The base meets the autonomous draft gate.")
            except GithubException as error:
                check(
                    "GitHub / branch policy",
                    "failed",
                    f"GitHub rejected the read (HTTP {error.status}). Check repository access.",
                )
            except (PilotError, OSError, subprocess.SubprocessError) as error:
                check("GitHub / branch policy", "failed", explain_failure(error)[1])
        check(
            "GitHub write access",
            "unverified",
            "No write was attempted. GitHub enforces permissions and checks at publication.",
        )
        return {"checks": checks}
