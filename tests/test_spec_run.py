"""Verify the spec-run lane's isolation, gates, approval, and publication evidence."""

import asyncio
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from copilot.generated.session_events import SessionEvent
from github import GithubException

from release_flow.backlog import Backlog
from release_flow.budget import BudgetLimitError, BudgetManager
from release_flow.config import BudgetConfig
from release_flow.ledger import RunLedger
from release_flow.pilot import PilotError
from release_flow import spec_run
from release_flow.spec_run import (
    CopilotAgent,
    SpecRun,
    Transcript,
    _record_sdk_activity,
    cancel_spec_run,
    inspect_target,
    list_specs,
    parse_allowed_paths,
    prompt_slug,
    read_transcript,
    resolve_spec,
    spec_slug,
)
from tests.test_harness import create_hve_extension

PASS = f"{sys.executable} -c pass"


# Fields SDK 1.x requires on these event types but the tests do not exercise.
_REQUIRED_EVENT_FIELDS = {
    "assistant.message": {"messageId": "m1"},
    "assistant.usage": {"model": "test-model"},
    "subagent.started": {"agentDisplayName": "", "agentDescription": "", "toolCallId": "t1"},
    "subagent.completed": {"agentDisplayName": "", "toolCallId": "t1"},
    "skill.invoked": {"content": "", "path": ""},
}


def _event(kind, data, index=1):
    return SessionEvent.from_dict(
        {
            "id": f"00000000-0000-0000-0000-{index:012d}",
            "timestamp": "2026-12-16T09:40:00Z",
            "type": kind,
            "data": {**_REQUIRED_EVENT_FIELDS.get(kind, {}), **data},
        }
    )


def test_transcript_records_redacted_bounded_events_tagged_with_reported_phase(tmp_path):
    workspace = tmp_path / "workspace"
    (workspace / "specs/feat").mkdir(parents=True)
    ledger = RunLedger("spec", directory=tmp_path)
    transcript = Transcript(tmp_path / "transcript.jsonl", workspace, ledger)
    transcript.record(_event("assistant.message", {"content": "token=ghp_" + "a" * 30}))
    state = workspace / "specs/feat/state.json"
    state.write_text(json.dumps({"phase": "plan"}), encoding="utf-8")
    os.utime(state, (transcript.started + 5, transcript.started + 5))
    transcript.checked = 0
    for index, (kind, data) in enumerate(
        (
            ("tool.execution_start", {"toolName": "bash", "toolCallId": "c1", "arguments": {}}),
            ("tool.execution_complete", {"toolCallId": "c1", "success": False}),
            ("subagent.started", {"agentName": "dah-reviewer", "agentDisplayName": "Reviewer"}),
            ("skill.invoked", {"name": "dah-rpi"}),
            ("assistant.message", {"content": "x" * 5000}),
            ("assistant.usage", {"model": "ignored"}),
        ),
        start=2,
    ):
        transcript.record(_event(kind, data, index))

    entries = read_transcript(tmp_path / "transcript.jsonl")
    assert [entry["title"] for entry in entries] == [
        "Assistant",
        "Tool call: bash",
        "Tool failed: bash",
        "Subagent Started: Reviewer",
        "Skill invoked: dah-rpi",
        "Assistant",
    ]
    assert "ghp_" not in entries[0]["text"] and "[redacted]" in entries[0]["text"]
    assert entries[0]["phase"] == "" and {entry["phase"] for entry in entries[1:]} == {"plan"}
    assert entries[-1]["text"].endswith("[truncated]") and len(entries[-1]["text"]) < 2100
    assert ledger.restore().spec_activity["phase"] == "plan"


def test_transcript_stops_at_entry_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(spec_run, "_TRANSCRIPT_ENTRIES", 2)
    path = tmp_path / "transcript.jsonl"
    transcript = Transcript(path, tmp_path, RunLedger("spec", directory=tmp_path))
    for index in range(5):
        transcript.record(_event("assistant.message", {"content": "hello"}, index))
    titles = [entry["title"] for entry in read_transcript(path)]
    assert titles == ["Assistant", "Assistant", "Transcript limit reached"]
    assert [entry["title"] for entry in read_transcript(path, limit=2)] == titles[-2:]


def test_list_specs_offers_markdown_in_checkout_but_not_controller_or_vendor_files(source):
    for name in (".release-flow/runs/x.md", "node_modules/pkg/README.md", "notes.txt"):
        (source / name).parent.mkdir(parents=True, exist_ok=True)
        (source / name).write_text("ignored\n", encoding="utf-8")
    assert list_specs(source) == ["specs/feature/prd.md"]
    with pytest.raises(PilotError, match="Git checkout"):
        list_specs(source / "missing")


def test_inspect_target_suggests_repo_test_command_and_source_folders(source):
    profile = inspect_target(source)
    assert profile.test_command == "" and profile.allowed_paths == ("src/**",)
    assert "No test command detected" in profile.evidence[0]

    (source / "tests").mkdir()
    (source / "tests/test_app.py").write_text("", encoding="utf-8")
    (source / "pkg_a").mkdir()
    (source / "pkg_a/__init__.py").write_text("", encoding="utf-8")
    profile = inspect_target(source)
    assert profile.test_command == "python3 -m pytest -q"
    assert profile.allowed_paths == ("pkg_a/**", "src/**", "tests/**")

    package = {"scripts": {"test": "node --test tests/*.test.js"}}
    (source / "package.json").write_text(json.dumps(package), encoding="utf-8")
    (source / "node_modules/x").mkdir(parents=True)
    (source / "node_modules/x/test_x.py").write_text("", encoding="utf-8")
    profile = inspect_target(source)
    assert profile.test_command == "npm test"
    assert profile.evidence[0] == "package.json scripts.test: node --test tests/*.test.js"
    (source / "yarn.lock").write_text("", encoding="utf-8")
    assert inspect_target(source).test_command == "yarn test"

    package["scripts"]["test"] = 'echo "Error: no test specified" && exit 1'
    (source / "package.json").write_text(json.dumps(package), encoding="utf-8")
    assert inspect_target(source).test_command == "python3 -m pytest -q"


def test_sdk_activity_records_model_and_subagent_but_not_message_content(tmp_path):
    ledger = RunLedger("spec", directory=tmp_path)
    for kind, data in (
        ("assistant.usage", {"model": "reported-model"}),
        ("assistant.usage", {"model": "reported-model"}),
        ("subagent.started", {"agentName": "dah-reviewer"}),
        ("assistant.message", {"content": "not dashboard metadata"}),
        ("subagent.completed", {"agentName": "dah-reviewer"}),
    ):
        _record_sdk_activity(ledger, _event(kind, data))

    snapshot = RunLedger("spec", directory=tmp_path).restore()
    assert snapshot.spec_activity == {
        "model": "reported-model",
        "agent": "Completed: dah-reviewer",
    }
    assert snapshot.recent_spec_activity == (
        "reported-model",
        "Started: dah-reviewer",
        "Completed: dah-reviewer",
    )
    ledger.record_iteration_start()
    assert not ledger.restore().spec_activity


def test_fusion_session_records_routed_model_not_routing_label_per_session(tmp_path):
    ledger = RunLedger("spec", directory=tmp_path)

    def event(kind, **data):
        return SimpleNamespace(type=SimpleNamespace(value=kind), data=SimpleNamespace(**data))

    for item in (
        event("session.start", selected_model="fusion"),
        event("assistant.usage", model="gpt-6-luna"),
        event("session.model_change", new_model="auto"),
    ):
        _record_sdk_activity(ledger, item, "spec")
    ledger.record_iteration_start()
    _record_sdk_activity(ledger, event("assistant.usage", model="claude-x"), "implement")

    activity = ledger.restore().spec_activity
    assert activity == {"model:spec": "gpt-6-luna", "model:implement": "claude-x", "model": "claude-x"}


class _FusionSession:
    def __init__(self, calls, fail=False):
        self.calls, self.fail = calls, fail

    async def set_fusion_tier(self, tier):
        self.calls.append(("tier", tier))
        if self.fail:
            raise RuntimeError("Fusion is not enabled for this account")

    def on(self, observe):
        return lambda: None

    async def disconnect(self):
        self.calls.append(("disconnect",))


@pytest.mark.parametrize("fail", [False, True])
def test_fusion_choice_starts_on_fusion_and_sets_tier_before_the_first_prompt(
    tmp_path, monkeypatch, fail
):
    from copilot import CopilotClient

    calls = []

    async def create_session(self, **options):
        calls.append(("create", options["model"]))
        return _FusionSession(calls, fail)

    monkeypatch.setattr(CopilotClient, "start", AsyncMock())
    monkeypatch.setattr(CopilotClient, "stop", AsyncMock())
    monkeypatch.setattr(CopilotClient, "create_session", create_session)
    budget = AsyncMock()
    budget.ledger = RunLedger("spec", directory=tmp_path)
    budget.send_and_wait.side_effect = lambda *args, **kwargs: calls.append(("prompt",)) or "done"
    agent = CopilotAgent(None, model="fusion:max", role="review")
    workspace = tmp_path / "work"
    workspace.mkdir()

    if fail:
        with pytest.raises(spec_run.FusionUnavailableError, match="Copilot Fusion .max.") as error:
            asyncio.run(agent(workspace, "go", budget))
        assert "Choose a named model" in str(error.value)
        assert calls == [("create", "fusion"), ("tier", "max"), ("disconnect",)]
    else:
        asyncio.run(agent(workspace, "go", budget))
        assert calls == [("create", "fusion"), ("tier", "max"), ("prompt",), ("disconnect",)]
    assert budget.ledger.restore().spec_activity["requested_model:review"] == "fusion:max"


def test_spec_client_honours_cli_override_and_cleans_up_failed_handshake(
    tmp_path, monkeypatch
):
    from copilot import CopilotClient

    monkeypatch.setenv("COPILOT_CLI_PATH", "/opt/copilot")
    monkeypatch.setenv("COPILOT_AUTO_UPDATE", "true")
    clients = []

    async def failing_start(self):
        clients.append(self)
        raise RuntimeError("protocol mismatch")

    stop = AsyncMock()
    monkeypatch.setattr(CopilotClient, "start", failing_start)
    monkeypatch.setattr(CopilotClient, "stop", stop)
    budget = AsyncMock()
    budget.ledger = Mock()

    with pytest.raises(PilotError, match="COPILOT_CLI_PATH"):
        asyncio.run(CopilotAgent(None)(tmp_path, "test", budget))

    (client,) = clients
    assert client._connection.path == "/opt/copilot"
    assert client._options.env["COPILOT_AUTO_UPDATE"] == "false"
    assert os.environ["COPILOT_AUTO_UPDATE"] == "true"
    stop.assert_awaited_once()
    budget.send_and_wait.assert_not_awaited()


def git(path: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(path), *args], text=True).strip()


@pytest.fixture
def source(tmp_path):
    repo = tmp_path / "target"
    (repo / "src").mkdir(parents=True)
    git(repo, "init", "-q")
    git(repo, "config", "user.email", "test@example.com")
    git(repo, "config", "user.name", "Test")
    (repo / "src/app.py").write_text("VALUE = 1\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "base")
    spec = repo / "specs/feature/prd.md"
    spec.parent.mkdir(parents=True)
    spec.write_text("# Feature\n\nSet VALUE to 2.\n", encoding="utf-8")
    return repo


def agent_writing(files: dict[str, str]):
    calls = []

    async def agent(workspace, prompt, budget):
        calls.append((workspace, prompt))
        for name, text in files.items():
            (workspace / name).parent.mkdir(parents=True, exist_ok=True)
            (workspace / name).write_text(text, encoding="utf-8")
        return "Implemented."

    agent.calls = calls
    return agent


@pytest.fixture
def runner(source, tmp_path, monkeypatch):
    repo = Mock(full_name="owner/repo", url="https://api.github.com/repos/owner/repo")
    repo.get_branch.return_value = SimpleNamespace(
        commit=SimpleNamespace(sha=git(source, "rev-parse", "HEAD"))
    )
    repo.get_git_ref.side_effect = GithubException(404, {"message": "Not Found"})
    repo.get_pulls.return_value = []
    controller = SpecRun(
        source,
        Backlog(tmp_path / "state"),
        repo,
        "main",
        BudgetConfig(max_issues=0, max_pull_requests=1),
        agent=agent_writing(
            {"src/app.py": "VALUE = 2\n", "specs/feature/plan.md": "- [x] T-001\n"}
        ),
    )
    controller.backlog.set_enabled(True, repo=controller.switch)
    controller.agent_factory = lambda request, role: (
        passing_review if role == "review" else controller.agent
    )
    controller.check_grace = 0
    monkeypatch.setattr(controller, "_locked_install", Mock())
    run = spec_run._run

    def run_with_stubbed_uv(workspace, command, **kwargs):
        if command[:5] == ("uv", "run", "--locked", "--no-sync", "--"):
            command = command[5:]
        return run(workspace, command, **kwargs)

    monkeypatch.setattr(spec_run, "_run", run_with_stubbed_uv)
    return controller


def queue(runner, mode="human", allowed="src/**", command=PASS):
    return runner.enqueue(
        "specs/feature/prd.md", allowed_paths=allowed, test_command=command, mode=mode
    )


def block_usage(runner, item):
    ledger = runner.ledger(item)
    ledger.record_reservation(
        reservation_id="call", premium_requests=1, agent_calls=1, runtime_seconds=60
    )
    ledger.record_unknown_usage(
        reservation_id="call", agent_calls=1, runtime_seconds=30, reason="SDK did not report usage"
    )


def test_verified_usage_unblocks_run_without_double_counting(runner):
    item = queue(runner)
    block_usage(runner, item)
    with pytest.raises(ValueError, match="evidence"):
        runner.verify_usage(item.run_id, "call", 2, "")
    runner.verify_usage(item.run_id, "call", 2, "Verified billing record")
    with pytest.raises(PilotError, match="Only usage-blocked"):
        runner.verify_usage(item.run_id, "call", 2, "Verified billing record")

    state = runner.ledger(item).restore()
    assert not state.usage_unknown
    assert (state.premium_requests, state.agent_calls, state.runtime_seconds) == (2, 1, 30)
    assert runner.run(item.run_id) is None
    assert "candidate" in runner.ledger(item).restore().checkpoints


def test_resubmission_queues_one_replacement_and_preserves_original(runner):
    original = queue(runner)
    block_usage(runner, original)
    runner.workspace(original.run_id).mkdir(parents=True)
    replacement = runner.resubmit(original.run_id)
    assert runner.resubmit(original.run_id) == replacement
    assert replacement.run_id != original.run_id and replacement.retry_of == original.run_id
    assert (replacement.text, replacement.mode) == (original.text, original.mode)
    assert not runner.ledger(replacement).restore().first_event_timestamp
    assert runner.workspace(original.run_id).is_dir()
    with pytest.raises(PilotError, match="superseded"):
        runner.run(original.run_id)
    assert runner.ledger(original).restore().usage_unknown
    assert not runner.agent.calls


def test_given_failed_review_when_repaired_then_saved_tree_is_retested_and_reviewed(runner):
    async def failing_review(workspace, prompt, budget):
        return "RV-001: Fix VALUE.\nVERDICT: Iterate"

    item = queue(runner)
    runner.agent_factory = lambda request, role: (
        failing_review if role == "review" else runner.agent
    )
    with pytest.raises(PilotError, match="review did not pass"):
        runner.run(item.run_id)
    old_state = runner.ledger(item).restore()
    old_patch = runner.patch_path(item.run_id).read_bytes()
    original_workspace = runner.workspace(item.run_id) / "work"

    repaired_agent = agent_writing({"src/app.py": "VALUE = 3\n"})
    runner.agent_factory = lambda request, role: (
        passing_review if role == "review" else repaired_agent
    )
    replacement = runner.repair_review(item.run_id)
    assert runner.repair_review(item.run_id) == replacement
    assert replacement.retry_of == item.run_id
    assert runner.run(replacement.run_id) is None

    workspace, prompt = repaired_agent.calls[0]
    assert "RV-001: Fix VALUE." in prompt
    assert (workspace / "src/app.py").read_text() == "VALUE = 3\n"
    assert (workspace / "specs/feature/plan.md").read_text() == "- [x] T-001\n"
    assert (original_workspace / "src/app.py").read_text() == "VALUE = 2\n"
    assert runner.patch_path(item.run_id).read_bytes() == old_patch
    assert runner.ledger(item).restore().checkpoints == old_state.checkpoints
    repaired = runner.ledger(replacement).restore()
    assert json.loads(repaired.checkpoints["review"])["verdict"] == "Complete"
    assert "approval_pending" in repaired.checkpoints
    runner.repo.create_pull.assert_not_called()


def test_given_reviewed_candidate_when_repair_is_unsafe_then_it_is_refused(runner):
    async def failing_review(workspace, prompt, budget):
        return "Fix it.\nVERDICT: Iterate"

    item = queue(runner)
    runner.agent_factory = lambda request, role: (
        failing_review if role == "review" else runner.agent
    )
    with pytest.raises(PilotError, match="review did not pass"):
        runner.run(item.run_id)
    runner.repo.get_branch.return_value.commit.sha = "b" * 40
    with pytest.raises(PilotError, match="Base branch advanced"):
        runner.repair_review(item.run_id)
    runner.repo.get_branch.return_value.commit.sha = item.base_sha
    runner.ledger(item).record_checkpoint("pr_attempted", "reservation")
    with pytest.raises(PilotError, match="unpublished"):
        runner.repair_review(item.run_id)
    assert runner.backlog.replacement(item.run_id) is None


def test_given_cancelled_repair_when_requeued_then_it_uses_the_original_review(runner):
    async def failing_review(workspace, prompt, budget):
        return "RV-001: Fix VALUE.\nVERDICT: Iterate"

    item = queue(runner)
    runner.agent_factory = lambda request, role: (
        failing_review if role == "review" else runner.agent
    )
    with pytest.raises(PilotError, match="review did not pass"):
        runner.run(item.run_id)
    repair = runner.repair_review(item.run_id)
    cancel_spec_run(runner.backlog, runner.repo.full_name, runner.base, repair.run_id)
    replacement = runner.resubmit(repair.run_id)
    runner.agent_factory = lambda request, role: (
        passing_review if role == "review" else runner.agent
    )

    assert runner.run(replacement.run_id) is None
    assert "RV-001: Fix VALUE." in runner.agent.calls[-1][1]
    assert json.loads(runner.ledger(replacement).restore().checkpoints["review"])["verdict"] == "Complete"


def test_given_repair_limit_when_reached_then_new_repair_and_bypass_are_refused(runner):
    async def failing_review(workspace, prompt, budget):
        return "RV-001: Fix VALUE.\nVERDICT: Iterate"

    item = runner.enqueue(
        "specs/feature/prd.md", allowed_paths="src/**", test_command=PASS,
        mode="human", max_repair_attempts=1,
    )
    runner.agent_factory = lambda request, role: (
        failing_review if role == "review" else runner.agent
    )
    with pytest.raises(PilotError, match="review did not pass"):
        runner.run(item.run_id)
    repair = runner.repair_review(item.run_id)
    runner.agent = agent_writing({"src/app.py": "VALUE = 3\n"})
    with pytest.raises(PilotError, match="review did not pass"):
        runner.run(repair.run_id)
    with pytest.raises(PilotError, match="repair limit"):
        runner.repair_review(repair.run_id)
    cancel_spec_run(runner.backlog, runner.repo.full_name, runner.base, repair.run_id)
    with pytest.raises(PilotError, match="repair limit"):
        runner.resubmit(repair.run_id)


def test_given_two_unchanged_repairs_when_repair_requested_then_escalates(runner):
    async def failing_review(workspace, prompt, budget):
        return "RV-001: Fix VALUE.\nVERDICT: Iterate"

    item = queue(runner)
    runner.agent_factory = lambda request, role: (
        failing_review if role == "review" else runner.agent
    )
    for attempt in range(3):
        with pytest.raises(PilotError, match="review did not pass"):
            runner.run(item.run_id)
        if attempt < 2:
            item = runner.repair_review(item.run_id)
    with pytest.raises(PilotError, match="no product progress"):
        runner.repair_review(item.run_id)
    assert len(runner.backlog.list(item.repo, "prompt")) == 1


def test_given_failed_review_when_blocked_then_records_reason_and_valid_options(runner):
    async def failing_review(workspace, prompt, budget):
        return "AC-001: VALUE is incorrect.\nVERDICT: Iterate"

    runner.agent_factory = lambda request, role: (
        failing_review if role == "review" else runner.agent
    )
    item = queue(runner)
    with pytest.raises(PilotError):
        runner.run(item.run_id)
    block = runner.ledger(item).restore().blockers[-1]
    assert block.kind == "review_failed" and "VALUE is incorrect" in block.reason
    assert block.requirements == ("AC-001",)
    assert block.recommended == "repair"
    assert {"repair", "revise", "reject"} <= set(block.options)


@pytest.mark.parametrize("failure", ["review", "test"])
def test_given_auto_repair_when_failure_is_fixable_then_continues_with_audit(runner, failure):
    attempts = []

    async def implement(workspace, prompt, budget):
        value = 2 if not attempts else 3
        attempts.append(value)
        (workspace / "src/app.py").write_text(f"VALUE = {value}\n")
        return "Implemented."

    async def review(workspace, prompt, budget):
        return (
            "AC-001: Fix VALUE.\nVERDICT: Iterate"
            if failure == "review" and len(attempts) == 1 else "VERDICT: Complete"
        )

    command = PASS
    if failure == "test":
        command = (
            f'{sys.executable} -c "from pathlib import Path; '
            "assert Path('src/app.py').read_text().strip() != 'VALUE = 2'\""
        )
    runner.agent_factory = lambda request, role: review if role == "review" else implement
    runner.protected_paths = ()
    runner.repo.requester.requestJsonAndCheck.return_value = (
        {}, [{"type": "pull_request", "parameters": {"required_approving_review_count": 1}}],
    )
    item = runner.enqueue(
        "specs/feature/prd.md", allowed_paths="src/**", test_command=command,
        mode="autonomous", auto_repair=True,
    )
    publishing(runner)
    assert runner.run(item.run_id) == 9
    child = runner.backlog.replacement(item.run_id)
    assert child and runner.active_run_id == child.run_id and attempts == [2, 3]
    state = runner.ledger(item).restore()
    decision = next(d for d in state.decisions if d.action == "repair")
    assert decision.actor == "autonomous-policy" and decision.outcome == "completed"
    assert state.blockers[-1].status == "resolved"
    assert any(d.action == "publish" for d in runner.ledger(child).restore().decisions)


def test_given_requirement_block_when_revised_then_preserves_original_spec_and_budget(runner):
    item = queue(runner)
    runner.ledger(item).record_blocker(
        identifier="B-001", kind="decision_required", stage="Implement",
        reason="AC-001 does not specify the required value.", requirements=("AC-001",),
        options=("revise", "reject"),
    )
    revised = "# Feature\n\nSet VALUE to 3.\n"
    child_id = runner.decide_blocker(
        item.run_id, "B-001", "revise", reason="Specify the required value.", spec=revised,
    )
    child = runner.backlog.get(child_id)
    assert spec_run.SpecRequest.load(child.text).spec == revised
    assert spec_run.SpecRequest.load(item.text).spec != revised
    assert child.retry_of == item.run_id
    assert spec_run.repair_history(runner.backlog, child).items[0].run_id == item.run_id
    decision = runner.ledger(item).restore().decisions[-1]
    assert decision.action == "revise" and decision.outcome == "completed"
    assert runner.run(child.run_id) is None
    assert json.loads(runner.ledger(child).restore().checkpoints["review"])["verdict"] == "Complete"


def test_given_agent_question_when_run_is_autonomous_then_requires_explicit_decision(runner):
    runner.agent = agent_writing({
        "src/app.py": "VALUE = 2\n",
        "specs/feature/state.json": json.dumps({
            "blockers": [{
                "requires_decision": True, "reason": "AC-001 leaves VALUE unspecified.",
                "requirements": ["AC-001"], "proposed_spec": "# Feature\n\nSet VALUE to 3.\n",
            }],
        }),
    })
    item = runner.enqueue(
        "specs/feature/prd.md", allowed_paths="src/**", test_command=PASS,
        mode="autonomous", auto_repair=True,
    )
    with pytest.raises(PilotError, match="unspecified"):
        runner.run(item.run_id)
    block = runner.ledger(item).restore().blockers[-1]
    assert block.kind == "decision_required" and block.recommended == "apply_proposal"
    assert runner.backlog.replacement(item.run_id) is None
    calls = len(runner.agent.calls)
    with pytest.raises(PilotError, match="unspecified"):
        runner.run(item.run_id)
    assert len(runner.agent.calls) == calls


def test_given_requirement_block_when_input_is_requeued_then_no_decision_is_implied(runner):
    item = queue(runner)
    runner.ledger(item).record_blocker(
        identifier="B-question", kind="decision_required", stage="Spec",
        reason="Choose the required value.", options=("revise", "reject"),
    )
    assert queue(runner).run_id == item.run_id
    state = runner.ledger(item).restore()
    assert not state.decisions and state.blockers[-1].status == "open"
    assert runner.backlog.replacement(item.run_id) is None
    with pytest.raises(PilotError, match="Choose the required value"):
        runner.run(item.run_id)


def test_given_changed_prd_when_autonomous_then_requires_a_linked_spec_decision(runner):
    runner.agent = agent_writing({
        "src/app.py": "VALUE = 2\n",
        "specs/feature/prd.md": "# Changed requirement\n\nSet VALUE to 3.\n",
    })
    item = runner.enqueue(
        "specs/feature/prd.md", allowed_paths="src/**", test_command=PASS,
        mode="autonomous", auto_repair=True,
    )
    with pytest.raises(PilotError, match="approved specification"):
        runner.run(item.run_id)
    state = runner.ledger(item).restore()
    assert state.blockers[-1].kind == "decision_required"
    assert "apply_proposal" in state.blockers[-1].options
    assert "candidate" not in state.checkpoints and "repair_source" not in state.checkpoints
    assert runner.backlog.replacement(item.run_id) is None


def test_given_unknown_usage_when_auto_repair_enabled_then_no_attempt_is_spawned(runner):
    item = runner.enqueue(
        "specs/feature/prd.md", allowed_paths="src/**", test_command=PASS,
        mode="autonomous", auto_repair=True,
    )
    block_usage(runner, item)
    with pytest.raises(BudgetLimitError):
        runner.run(item.run_id)
    state = runner.ledger(item).restore()
    assert state.blockers[-1].kind == "unknown_usage"
    assert state.blockers[-1].options == ("reconcile", "reject")
    assert not state.decisions and runner.backlog.replacement(item.run_id) is None


def test_given_failed_validation_when_resumed_without_a_decision_then_evidence_is_unchanged(runner):
    item = runner.enqueue(
        "specs/feature/prd.md", allowed_paths="src/**",
        test_command=f'{sys.executable} -c "raise SystemExit(1)"',
        mode="human",
    )
    with pytest.raises(PilotError, match="failed"):
        runner.run(item.run_id)
    patch = runner.patch_path(item.run_id).read_bytes()
    validation = (runner.workspace(item.run_id) / "validation.txt").read_bytes()
    calls = len(runner.agent.calls)
    with pytest.raises(PilotError, match="failed"):
        runner.run(item.run_id)
    assert len(runner.agent.calls) == calls
    assert runner.patch_path(item.run_id).read_bytes() == patch
    assert (runner.workspace(item.run_id) / "validation.txt").read_bytes() == validation
    assert runner.ledger(item).restore().blockers[-1].status == "open"


def test_given_pending_revision_when_replacement_exists_then_resume_is_idempotent(runner):
    item = queue(runner)
    ledger = runner.ledger(item)
    ledger.record_blocker(
        identifier="B-pending", kind="decision_required", stage="Spec",
        reason="Specify VALUE.", options=("revise", "reject"),
    )
    revised = "# Feature\n\nVALUE must equal 3.\n"
    ledger.record_checkpoint("decision_input:D-pending", revised)
    ledger.record_decision(
        identifier="D-pending", blocker="B-pending", action="revise",
        actor="local-operator", reason="Resolve the required value.", policy="human-v1",
        budget={"premium_requests": 0.0, "runtime_seconds": 0.0},
    )
    child = runner._revise_request(item, revised)
    with pytest.raises(PilotError, match="pending reconciliation"):
        runner.run(child.run_id)
    assert runner.resume_decision(item.run_id, "D-pending") == child.run_id
    assert len(runner.backlog.list(item.repo, item.lane)) == 2
    assert ledger.restore().blockers[-1].status == "resolved"
    with pytest.raises(PilotError, match="already been reconciled"):
        runner.resume_decision(item.run_id, "D-pending")


def test_given_failed_review_when_approve_is_requested_then_refuses_override(runner):
    async def review(workspace, prompt, budget):
        return "AC-001 requires changes.\nVERDICT: Iterate"

    runner.agent_factory = lambda request, role: (
        agent_writing({"src/app.py": "VALUE = 2\n"})
        if role == "implement" else review
    )
    item = queue(runner)
    with pytest.raises(PilotError):
        runner.run(item.run_id)
    block = runner.ledger(item).restore().blockers[-1]
    with pytest.raises(PilotError, match="option"):
        runner.decide_blocker(item.run_id, block.identifier, "approve", reason="Ship anyway.")
    assert not runner.ledger(item).restore().approvals


def test_given_unchanged_auto_repairs_when_progress_stops_then_requires_a_spec_decision(runner):
    calls = []

    async def implement(workspace, prompt, budget):
        calls.append(workspace)
        (workspace / "src/app.py").write_text("VALUE = 2\n")
        return "Implemented."

    async def review(workspace, prompt, budget):
        return "AC-001 is not satisfied.\nVERDICT: Iterate"

    runner.agent_factory = lambda request, role: implement if role == "implement" else review
    item = runner.enqueue(
        "specs/feature/prd.md", allowed_paths="src/**", test_command=PASS,
        mode="autonomous", auto_repair=True,
    )
    with pytest.raises(PilotError, match="review"):
        runner.run(item.run_id)
    latest = runner.backlog.get(runner.active_run_id)
    block = runner.ledger(latest).restore().blockers[-1]
    assert len(calls) == 3 and block.kind == "repair_escalation"
    assert block.options == ("revise", "reject") and block.recommended == "revise"
    runner.repo.create_pull.assert_not_called()


def test_given_pending_rejection_when_cancelled_then_resume_only_closes_the_audit(runner):
    item = queue(runner)
    ledger = runner.ledger(item)
    ledger.record_blocker(
        identifier="B-reject", kind="decision_required", stage="Spec",
        reason="Wrong scope.", options=("reject",),
    )
    ledger.record_decision(
        identifier="D-reject", blocker="B-reject", action="reject",
        actor="local-operator", reason="Out of scope.", policy="human-v1",
        budget={"premium_requests": 0.0, "runtime_seconds": 0.0},
    )
    cancel_spec_run(runner.backlog, item.repo, item.base, item.run_id)
    assert runner.resume_decision(item.run_id, "D-reject") is None
    assert ledger.restore().blockers[-1].status == "rejected"
    assert ledger.restore().decisions[-1].outcome == "completed"
    runner.repo.create_pull.assert_not_called()


def test_given_pending_task_when_reviewing_then_controller_checks_are_not_review_blockers(runner):
    item = queue(runner)
    prompt = spec_run.build_review_prompt(item, spec_run.SpecRequest.load(item.text), "diff")
    assert "publication commit does not exist yet" in prompt
    assert "historical" in prompt
    assert "prior review" in prompt


def test_given_unknown_ancestor_usage_when_repair_admitted_then_no_agent_is_called(runner):
    item = queue(runner)
    repair = runner.backlog.enqueue(
        item.repo,
        spec_run.SpecRequest(
            **{**json.loads(item.text), "repair_of": item.run_id}
        ).dumps(),
        lane=item.lane, path=item.path, base=item.base, base_sha=item.base_sha,
        retry_of=item.run_id,
    )
    block_usage(runner, item)
    with pytest.raises(PilotError, match="ancestor usage"):
        runner.run(repair.run_id)
    assert not runner.agent.calls


def test_given_repair_history_when_usage_accumulates_then_root_limits_remain(runner):
    item = queue(runner)
    runner.ledger(item).record_checkpoint("repair_policy", json.dumps({
        "max_attempts": 3, "premium": 10, "runtime": 60,
    }))
    block_usage(runner, item)
    runner.verify_usage(item.run_id, "call", 10, "Measured ancestor SDK call")
    child = runner.backlog.enqueue(
        item.repo, spec_run.SpecRequest(
            **{**json.loads(item.text), "repair_of": item.run_id}
        ).dumps(),
        lane=item.lane, path=item.path, base=item.base, base_sha=item.base_sha,
        retry_of=item.run_id,
    )
    history = spec_run.repair_history(runner.backlog, child)
    assert history.max_attempts == 3 and history.premium_limit == 10
    assert history.runtime_limit == 60
    assert history.prior_premium == 10
    assert "cumulative premium-request" in history.blocker()


def test_given_blocked_run_when_cancelled_then_evidence_is_kept_and_intake_can_start_fresh(runner):
    item = queue(runner)
    block_usage(runner, item)
    runner.workspace(item.run_id).mkdir(parents=True)

    cancel_spec_run(runner.backlog, runner.repo.full_name, runner.base, item.run_id)
    cancel_spec_run(runner.backlog, runner.repo.full_name, runner.base, item.run_id)

    assert runner.backlog.get(item.run_id).state == "cancelled"
    assert runner.ledger(item).restore().usage_unknown
    assert runner.workspace(item.run_id).is_dir()
    with pytest.raises(PilotError, match="cancelled"):
        runner.run(item.run_id)
    with pytest.raises(PilotError, match="cancelled"):
        runner.verify_usage(item.run_id, "call", 2, "Verified billing record")
    replacement = runner.resubmit(item.run_id)
    assert replacement.retry_of == item.run_id and replacement.base_sha == item.base_sha
    cancel_spec_run(runner.backlog, runner.repo.full_name, runner.base, replacement.run_id)
    successor = runner.resubmit(replacement.run_id)
    assert successor.retry_of == replacement.run_id and successor.state == "queued"
    fresh = queue(runner)
    assert fresh.run_id != item.run_id and fresh.state == "queued"
    assert queue(runner).run_id == fresh.run_id
    assert not runner.agent.calls


def test_given_candidate_when_cancelled_then_approval_is_rejected_and_patch_remains(runner):
    item = queue(runner)
    assert runner.run(item.run_id) is None
    tree = runner.ledger(item).restore().checkpoints["approval_pending"]
    patch = runner.patch_path(item.run_id).read_bytes()

    with runner._exclusive(), pytest.raises(PilotError, match="already active"):
        cancel_spec_run(runner.backlog, runner.repo.full_name, runner.base, item.run_id)
    assert runner.backlog.get(item.run_id).state == "queued"
    cancel_spec_run(runner.backlog, runner.repo.full_name, runner.base, item.run_id)

    with pytest.raises(PilotError, match="cancelled"):
        runner.approve(item.run_id, tree, approved=True)
    assert runner.patch_path(item.run_id).read_bytes() == patch
    assert not runner.ledger(item).restore().approvals
    runner.repo.create_pull.assert_not_called()


def publishing(runner):
    sha = "a" * 40

    def candidate_tree():
        item = runner.backlog.list(runner.repo.full_name, "spec-run")[-1]
        return json.loads(runner.ledger(item).restore().checkpoints["candidate"])["tree"]

    runner.repo.create_git_blob.return_value = SimpleNamespace(sha="b" * 40)
    runner.repo.create_git_tree.side_effect = lambda elements, base_tree: SimpleNamespace(
        sha=candidate_tree()
    )
    runner.repo.create_git_commit.side_effect = lambda message, tree, parents: SimpleNamespace(
        sha=sha, tree=tree, message=message
    )
    runner.repo.create_git_ref.return_value = SimpleNamespace(object=SimpleNamespace(sha=sha))
    runner.repo.create_pull.side_effect = lambda **kw: SimpleNamespace(
        number=9,
        draft=kw["draft"],
        body=kw["body"],
        head=SimpleNamespace(sha=sha, ref=kw["head"]),
        base=SimpleNamespace(ref=kw["base"]),
    )
    runner.repo.get_commit.return_value.get_check_runs.return_value = [
        SimpleNamespace(status="completed", conclusion="success")
    ]
    runner.repo.get_commit.return_value.get_combined_status.return_value = SimpleNamespace(
        statuses=[], state="pending"
    )
    return sha


async def passing_review(workspace, prompt, budget):
    return "VERDICT: Complete"


def prompt_run(runner, spec_files, *, approve_spec=False, mode="human", slug=""):
    agents = {
        "spec": agent_writing(spec_files),
        "implement": agent_writing({"src/app.py": "VALUE = 2\n"}),
        "review": passing_review,
    }
    order = []

    def factory(request, role):
        order.append(role)
        return agents[role]

    runner.agent_factory = factory
    item = runner.enqueue(
        slug,
        prompt="Set VALUE to 2 and keep it configurable.",
        allowed_paths="src/**",
        test_command=PASS,
        mode=mode,
        approve_spec=approve_spec,
    )
    return item, agents, order


def test_prompt_run_writes_spec_then_implements_and_commits_both(runner, source):
    spec = {"specs/set-value/prd.md": "# Set VALUE\n\nFR-001: VALUE is 2.\n"}
    item, agents, order = prompt_run(runner, spec, slug="set-value")
    assert item.path == "specs/set-value/prd.md"

    assert runner.run(item.run_id) is None  # human mode stops at candidate approval
    assert order == ["spec", "implement", "review"]
    spec_prompt = agents["spec"].calls[0][1]
    assert "Set VALUE to 2 and keep it configurable." in spec_prompt
    assert "dah new set-value --with prd" in spec_prompt
    assert "implementing agent may change only files matching: src/**" in spec_prompt
    workspace, prompt = agents["implement"].calls[0]
    assert workspace == agents["spec"].calls[0][0] and "specs/set-value/prd.md" in prompt
    assert "follow-up in\n`specs/set-value/state.json`" in prompt
    checkpoints = runner.ledger(item).restore().checkpoints
    assert "generated_spec" in checkpoints and "spec_approval_pending" not in checkpoints
    assert runner.generated_spec_path(item.run_id).read_text().startswith("# Set VALUE")
    patch = runner.patch_path(item.run_id).read_text()
    assert "FR-001" in patch and "VALUE = 2" in patch
    assert not (source / "specs/set-value").exists()


def test_given_generated_spec_when_repairing_then_original_spec_is_reused(runner):
    async def failing_review(workspace, prompt, budget):
        return "RV-001: Improve VALUE.\nVERDICT: Iterate"

    item, agents, order = prompt_run(
        runner, {"specs/set-value/prd.md": "# Set VALUE\n"}, slug="set-value"
    )
    agents["review"] = failing_review
    with pytest.raises(PilotError, match="review did not pass"):
        runner.run(item.run_id)
    agents["implement"] = agent_writing({"src/app.py": "VALUE = 3\n"})
    agents["review"] = passing_review

    repair = runner.repair_review(item.run_id)
    assert runner.run(repair.run_id) is None
    assert order == ["spec", "implement", "review", "implement", "review"]
    workspace = runner.workspace(repair.run_id) / "work"
    assert (workspace / "specs/set-value/prd.md").read_text() == "# Set VALUE\n"
    assert "approval_pending" in runner.ledger(repair).restore().checkpoints


def test_prompt_run_spec_gate_waits_then_implements_only_after_approval(runner):
    spec = {"specs/set-value-to-2-and-keep/prd.md": "# Spec\n"}
    item, agents, order = prompt_run(runner, spec, approve_spec=True, mode="autonomous")
    assert item.path == "specs/set-value-to-2-and-keep/prd.md"  # derived from the prompt

    assert runner.run(item.run_id) is None
    tree = runner.ledger(item).restore().checkpoints["spec_approval_pending"]
    assert order == ["spec"]
    with pytest.raises(PilotError, match="generated spec"):
        runner.approve_spec(item.run_id, "0" * 40, approved=True)
    runner.approve_spec(item.run_id, tree, approved=True)
    approve_candidate(runner, item)
    runner.verify_review_rule = Mock()
    publishing(runner)
    assert runner.run(item.run_id) == 9
    assert order == ["spec", "implement", "review"] and len(agents["spec"].calls) == 1


def test_prompt_run_denied_spec_stops_before_implementation(runner):
    item, _, order = prompt_run(runner, {"specs/x/prd.md": "# Spec\n"}, approve_spec=True, slug="x")
    runner.run(item.run_id)
    tree = runner.ledger(item).restore().checkpoints["spec_approval_pending"]
    runner.approve_spec(item.run_id, tree, approved=False)
    with pytest.raises(PilotError, match="denied the generated spec"):
        runner.run(item.run_id)
    assert order == ["spec"]


def test_prompt_run_rejects_missing_spec_and_code_written_by_spec_agent(runner):
    item, _, order = prompt_run(runner, {"specs/x/notes.md": "x\n"}, slug="x")
    with pytest.raises(PilotError, match="did not write specs/x/prd.md"):
        runner.run(item.run_id)
    item, _, order = prompt_run(
        runner, {"specs/y/prd.md": "# Spec\n", "src/app.py": "VALUE = 3\n"}, slug="y"
    )
    with pytest.raises(PilotError, match="changed src/app.py"):
        runner.run(item.run_id)
    assert order == ["spec"]


def test_prompt_run_resume_after_refused_implementation_repeats_the_real_reason(runner):
    item, agents, order = prompt_run(runner, {"specs/x/prd.md": "# Spec\n"}, slug="x")
    agents["implement"] = agent_writing({"specs/x/state.json": '{"open": ["Q-001"]}\n'})
    with pytest.raises(PilotError, match="only specification files.*agent reported: Implemented"):
        runner.run(item.run_id)

    with pytest.raises(PilotError, match="Resuming cannot change.*only specification files"):
        runner.run(item.run_id)
    assert order == ["spec", "implement"]


def test_prompt_enqueue_validates_slug_and_existing_spec(runner):
    assert prompt_slug("Add a Dark-Mode toggle, please!") == "add-a-dark-mode-toggle-please"
    for slug, match in (("Bad Slug", "Spec name"), ("feature", "already exists")):
        with pytest.raises(PilotError, match=match):
            runner.enqueue(
                slug, prompt="Do it", allowed_paths="src/**", test_command=PASS, mode="human"
            )
    with pytest.raises(PilotError, match="prompt"):
        runner.enqueue("", allowed_paths="src/**", test_command=PASS, mode="human")


def test_spec_must_be_markdown_inside_the_target(source, tmp_path):
    outside = tmp_path / "outside.md"
    outside.write_text("# Outside\n", encoding="utf-8")
    (source / "link.md").symlink_to(outside)
    for spec in (outside, "link.md", "src/app.py", "../outside.md"):
        with pytest.raises(PilotError):
            resolve_spec(source, spec)
    path, text = resolve_spec(source, source / "specs/feature/prd.md")
    assert (path, spec_slug(path)) == ("specs/feature/prd.md", "feature")
    assert spec_slug("docs/My Feature.md") == "my-feature"
    with pytest.raises(PilotError):
        parse_allowed_paths("../secrets/**")


def test_human_run_isolates_source_and_waits_for_exact_approval(runner, source):
    before = git(source, "status", "--porcelain")
    item = queue(runner)
    assert runner.run(item.run_id) is None

    assert git(source, "status", "--porcelain") == before
    assert (source / "src/app.py").read_text() == "VALUE = 1\n"
    workspace, prompt = runner.agent.calls[0]
    assert workspace != source and "specs/feature/prd.md" in prompt and "src/**" in prompt
    with pytest.raises(subprocess.CalledProcessError):
        git(workspace, "remote", "get-url", "origin")
    checkpoints = runner.ledger(item).restore().checkpoints
    assert "VALUE = 2" in runner.patch_path(item.run_id).read_text()
    runner.repo.create_pull.assert_not_called()

    with pytest.raises(PilotError, match="candidate"):
        runner.approve(item.run_id, "0" * 40, approved=True)
    runner.approve(item.run_id, checkpoints["approval_pending"], approved=True)
    sha = publishing(runner)
    assert runner.run(item.run_id) == 9
    assert len(runner.agent.calls) == 1
    evidence = runner.workspace(item.run_id)
    assert not (evidence / "work").exists()
    assert (evidence / "plan.md").read_text(encoding="utf-8") == "- [x] T-001\n"
    assert (
        (evidence / "validation.txt").read_text(encoding="utf-8").startswith("Validation passed.")
    )
    message = runner.repo.create_git_commit.call_args.args[0]
    assert f"Run-ID: {item.run_id}\nRefs: feature/T-001\nCo-authored-by:" in message
    preview = json.loads(runner.ledger(item).restore().checkpoints["commit_preview"])
    assert preview["message"] == message and preview["verified"]
    assert preview["refs"] == ["T-001"]
    pull = runner.repo.create_pull.call_args.kwargs
    assert pull["draft"] is True and item.run_id in pull["body"] and sha in pull["body"]
    runner.repo.merge.assert_not_called()


def test_given_changed_remote_commit_message_when_publishing_then_no_branch_or_pr(runner):
    item = queue(runner)
    assert runner.run(item.run_id) is None
    tree = runner.ledger(item).restore().checkpoints["approval_pending"]
    runner.approve(item.run_id, tree, approved=True)
    sha = publishing(runner)
    runner.repo.create_git_commit.side_effect = lambda message, tree, parents: SimpleNamespace(
        sha=sha, tree=tree, message=message + "\nRefs: unrelated/T-999",
    )
    with pytest.raises(PilotError, match="tested candidate commit"):
        runner.run(item.run_id)
    runner.repo.create_git_ref.assert_not_called()
    runner.repo.create_pull.assert_not_called()


def test_file_gate_names_every_oversized_or_irregular_file_and_saves_the_block(runner):
    big = "x" * (1024 * 1024 + 1)
    runner.agent = agent_writing({"src/app.py": "VALUE = 2\n", "src/model.glb": big})
    item = queue(runner)
    original = runner.agent

    async def agent_with_symlink(workspace, prompt, budget):
        result = await original(workspace, prompt, budget)
        (workspace / "src/link").symlink_to("app.py")
        return result

    runner.agent = agent_with_symlink
    with pytest.raises(spec_run.FileSizeError) as raised:
        runner.run(item.run_id)

    message = str(raised.value)
    assert "retry" not in runner.ledger(item).restore().blockers[-1].options
    assert "2 changed files cannot be published under the 1 MiB file size limit" in message
    assert "src/model.glb is 1.0 MiB" in message and "src/link is a symlink" in message
    check = dict(runner.ledger(item).restore().file_check)
    assert check.pop("tree")
    assert check == {
        "limit": 1024 * 1024,
        "files": [
            {"path": "src/link", "bytes": None, "type": "symlink"},
            {"path": "src/model.glb", "bytes": 1024 * 1024 + 1, "type": "file"},
        ],
    }


def test_raised_file_limit_rechecks_saved_work_without_calling_the_agent_again(runner):
    runner.agent = agent_writing({"src/app.py": "VALUE = 2\n", "src/model.glb": "x" * 9656532})
    item = queue(runner)
    with pytest.raises(spec_run.FileSizeError, match="9.2 MiB"):
        runner.run(item.run_id)
    with pytest.raises(spec_run.FileSizeError):
        runner.run(item.run_id)

    runner.budget = BudgetConfig(max_issues=0, max_pull_requests=1, max_file_mib=10)
    assert runner.run(item.run_id) is None

    snapshot = runner.ledger(item).restore()
    assert len(runner.agent.calls) == 1 and snapshot.iteration_count == 1
    assert snapshot.file_check["files"] == [] and "approval_pending" in snapshot.checkpoints
    assert all(b.status == "resolved" for b in snapshot.blockers if b.kind == "file_limits")
    raised_limit = next(d for d in snapshot.decisions if d.action == "raise_file_limit")
    assert raised_limit.outcome == "completed" and "1 to 10 MiB" in raised_limit.reason


@pytest.mark.parametrize("method", ["record_decision_outcome", "resolve_blocker"])
def test_given_successful_file_recheck_when_interrupted_then_resume_reconciles_once(
    runner, monkeypatch, method
):
    runner.agent = agent_writing({"src/app.py": "VALUE = 2\n", "src/model.glb": "x" * (1024 * 1024 + 1)})
    item = queue(runner)
    with pytest.raises(spec_run.FileSizeError):
        runner.run(item.run_id)
    runner.budget = BudgetConfig(max_issues=0, max_pull_requests=1, max_file_mib=10)

    def interrupt(*args, **kwargs):
        raise SystemExit("Controller interrupted")

    with monkeypatch.context() as patch:
        patch.setattr(spec_run.RunLedger, method, interrupt)
        with pytest.raises(SystemExit, match="Controller interrupted"):
            runner.run(item.run_id)
    assert runner.ledger(item).restore().file_check["files"] == []
    assert runner.run(item.run_id) is None
    state = runner.ledger(item).restore()
    decisions = [d for d in state.decisions if d.action == "raise_file_limit"]
    assert len(decisions) == 1 and decisions[0].outcome == "completed"
    assert all(b.status == "resolved" for b in state.blockers if b.kind == "file_limits")
    assert len(runner.agent.calls) == 1 and state.iteration_count == 1


def test_given_pending_file_limit_when_owner_changes_it_then_records_a_new_authorization(
    runner, monkeypatch
):
    runner.agent = agent_writing({"src/app.py": "VALUE = 2\n", "src/model.glb": "x" * (1024 * 1024 + 1)})
    item = queue(runner)
    with pytest.raises(spec_run.FileSizeError):
        runner.run(item.run_id)
    runner.budget = BudgetConfig(max_issues=0, max_pull_requests=1, max_file_mib=2)

    def interrupt(*args, **kwargs):
        raise SystemExit("Controller interrupted before recheck")

    with monkeypatch.context() as patch:
        patch.setattr(runner, "_candidate", interrupt)
        with pytest.raises(SystemExit, match="before recheck"):
            runner.run(item.run_id)
    runner.budget = BudgetConfig(max_issues=0, max_pull_requests=1, max_file_mib=4)
    assert runner.run(item.run_id) is None
    state = runner.ledger(item).restore()
    decisions = [d for d in state.decisions if d.action == "raise_file_limit"]
    assert len(decisions) == 2 and decisions[0].outcome == "failed"
    assert decisions[1].outcome == "completed" and "1 to 4 MiB" in decisions[1].reason
    assert state.checkpoints[f"file_limit_input:{decisions[0].identifier}"] == str(2 * 1024 * 1024)
    assert state.checkpoints[f"file_limit_input:{decisions[1].identifier}"] == str(4 * 1024 * 1024)
    assert len(runner.agent.calls) == 1


def test_run_blocked_before_file_checks_were_recorded_reuses_its_saved_work(runner):
    runner.agent = agent_writing({"src/app.py": "VALUE = 2\n", "src/model.glb": "x" * 9656532})
    item = queue(runner)
    with pytest.raises(spec_run.FileSizeError):
        runner.run(item.run_id)
    ledger_path = runner.ledger(item).path
    lines = ledger_path.read_text(encoding="utf-8").splitlines()
    records = [json.loads(line) for line in lines if '"file_check"' not in line]
    records = [record for record in records if record["event_type"] != "blocker"]
    for sequence, record in enumerate(records, 1):
        record["sequence"] = sequence
    ledger_path.write_text(
        "".join(json.dumps(record) + "\n" for record in records), encoding="utf-8"
    )
    attempt = runner.backlog.start_dashboard_attempt(item.run_id, quota=1, minutes=1, premium=1)
    runner.backlog.finish_dashboard_attempt(
        item.run_id, attempt, code="stopped", message="Changes must be regular files of at most 1 MiB"
    )

    from release_flow.dashboard import Dashboard

    # Resume through the dashboard, whose new attempt replaces the legacy failure message.
    board = Dashboard(runner.source, runner.backlog, "owner/repo", "main")
    results = []

    def run_spec(run_id, budget):
        runner.budget = budget
        results.append(runner.run(run_id))
        return "ok"

    board.run_spec = run_spec
    fields = {"quota": "1", "minutes": "1", "premium": "1"}
    try:
        with pytest.raises(PilotError, match="Raise the limit above 1 MiB"):
            board.schedule(item.run_id, spec_run.LANE, fields)
        board.schedule(item.run_id, spec_run.LANE, {**fields, "file_mib": "10"})
        board.worker.submit(lambda: None).result(timeout=30)
    finally:
        board.worker.shutdown()
    assert results == [None] and len(runner.agent.calls) == 1
    assert "approval_pending" in runner.ledger(item).restore().checkpoints


def test_out_of_scope_or_protected_change_blocks_publication(runner):
    runner.agent = agent_writing({"src/app.py": "VALUE = 2\n", "README.md": "x\n"})
    with pytest.raises(PilotError, match="README.md is outside"):
        runner.run(queue(runner, mode="autonomous").run_id)
    runner.agent = agent_writing({".github/workflows/ci.yml": "on: push\n"})
    with pytest.raises(PilotError, match="protected path"):
        runner.run(queue(runner, mode="autonomous", allowed="**").run_id)
    runner.repo.create_git_blob.assert_not_called()
    runner.repo.create_pull.assert_not_called()


def test_failing_test_command_blocks_approval_and_publication(runner):
    item = queue(runner, mode="autonomous", command=f"{sys.executable} -c 'raise SystemExit(3)'")
    with pytest.raises(PilotError, match="exit 3"):
        runner.run(item.run_id)
    snapshot = runner.ledger(item).restore()
    assert "candidate" not in snapshot.checkpoints and not snapshot.approvals
    runner.repo.create_pull.assert_not_called()


def test_spec_validation_timeout_applies_reloaded_option(runner, monkeypatch):
    validation = Mock(wraps=spec_run._run)
    monkeypatch.setattr(spec_run, "_run", validation)
    item = runner.enqueue(
        "specs/feature/prd.md",
        allowed_paths="src/**",
        test_command=PASS,
        mode="human",
        test_timeout_seconds=30,
    )
    saved = runner.backlog.get(item.run_id)
    assert json.loads(saved.text)["test_timeout_seconds"] == 30
    assert runner.run(saved.run_id) is None
    assert [
        kwargs["timeout"]
        for args, kwargs in validation.call_args_list
        if args[1] == tuple(PASS.split())
    ] == [30]
    assert "approval_pending" in runner.ledger(item).restore().checkpoints


@pytest.mark.parametrize(("timeout", "expected"), [(86400, 40), (None, 40), (10, 10)])
def test_spec_validation_timeout_respects_remaining_runtime(runner, monkeypatch, timeout, expected):
    clock = [0.0]
    monkeypatch.setattr(
        spec_run,
        "BudgetManager",
        lambda config, ledger: BudgetManager(config, ledger, clock=lambda: clock[0]),
    )
    runner.budget = BudgetConfig(max_runtime_minutes=1)
    agent = runner.agent

    async def implement(workspace, prompt, budget):
        result = await agent(workspace, prompt, budget)
        clock[0] = 20
        return result

    runner.agent = implement
    validation = Mock(wraps=spec_run._run)
    monkeypatch.setattr(spec_run, "_run", validation)
    item = runner.enqueue(
        "specs/feature/prd.md",
        allowed_paths="src/**",
        test_command=PASS,
        mode="human",
        test_timeout_seconds=timeout,
    )
    assert runner.run(item.run_id) is None
    assert [
        kwargs["timeout"]
        for args, kwargs in validation.call_args_list
        if args[1] == tuple(PASS.split())
    ] == [expected]
    assert "approval_pending" in runner.ledger(item).restore().checkpoints


@pytest.mark.parametrize("mode", ["human", "autonomous"])
@pytest.mark.parametrize("exhausted_before_validation", [True, False])
def test_spec_validation_exhausted_runtime_blocks_candidate(
    runner, monkeypatch, mode, exhausted_before_validation
):
    clock = [0.0]
    monkeypatch.setattr(
        spec_run,
        "BudgetManager",
        lambda config, ledger: BudgetManager(config, ledger, clock=lambda: clock[0]),
    )
    runner.budget = BudgetConfig(max_runtime_minutes=1)
    agent = runner.agent

    async def implement(workspace, prompt, budget):
        result = await agent(workspace, prompt, budget)
        clock[0] = 60 if exhausted_before_validation else 20
        return result

    runner.agent = implement
    run = spec_run._run
    validation_calls = []

    def validate(*args, **kwargs):
        if args[1][-3:] == tuple(PASS.split()) and (
            mode == "human" or (args[0] / "src/app.py").read_text() == "VALUE = 2\n"
        ):
            validation_calls.append(kwargs["timeout"])
            clock[0] = 60
            return ""
        return run(*args, **kwargs)

    monkeypatch.setattr(spec_run, "_run", validate)
    item = runner.enqueue(
        "specs/feature/prd.md",
        allowed_paths="src/**",
        test_command=PASS,
        mode=mode,
        test_timeout_seconds=86400,
    )
    with pytest.raises(BudgetLimitError, match="max_runtime_minutes"):
        runner.run(item.run_id)
    assert validation_calls == ([] if exhausted_before_validation else [40])
    checkpoints = runner.ledger(item).restore().checkpoints
    assert "candidate" not in checkpoints and "approval_pending" not in checkpoints
    assert runner.patch_path(item.run_id).exists()
    assert "repair_source" not in checkpoints
    assert not (runner.workspace(item.run_id) / "validation.txt").exists()
    runner.repo.create_pull.assert_not_called()


def test_autonomous_failing_base_suite_stops_before_agent_spend(runner):
    item = queue(runner, mode="autonomous", command=f"{sys.executable} -c 'raise SystemExit(1)'")
    with pytest.raises(PilotError, match="failed.*exit 1"):
        runner.run(item.run_id)
    runner._locked_install.assert_called_once()
    runner.repo.create_pull.assert_not_called()
    assert runner.agent.calls == []
    state = runner.ledger(item).restore()
    assert state.iteration_count == 0
    assert state.checkpoints["base_preflight"] == f"{item.base_sha}:failed"


def test_autonomous_protected_change_requires_recorded_human_decision(runner):
    git(runner.source, "add", "specs")
    git(runner.source, "commit", "-qm", "base spec")
    runner.repo.get_branch.return_value.commit.sha = git(runner.source, "rev-parse", "HEAD")
    runner.agent = agent_writing({"src/app.py": "VALUE = 2\n"})
    runner.protected_paths = (*runner.protected_paths, "src/**")
    item = queue(runner, mode="autonomous")
    with pytest.raises(PilotError, match="No matching candidate"):
        runner.approve(item.run_id, "0" * 40, approved=True)
    assert runner.run(item.run_id) is None
    state = runner.ledger(item).restore()
    assert state.checkpoints["base_preflight"] == f"{item.base_sha}:success"
    assert state.approvals == ()
    runner.repo.create_pull.assert_not_called()
    runner.approve(item.run_id, state.checkpoints["approval_pending"], approved=True)
    runner.repo.requester.requestJsonAndCheck.return_value = ({}, [APPROVAL_RULE])
    publishing(runner)
    assert runner.run(item.run_id) == 9


def test_invalid_sdk_plugin_stops_before_client_open_and_records_reason(tmp_path, monkeypatch):
    create_client = Mock()
    monkeypatch.setattr(spec_run, "_copilot_client", create_client)
    ledger = RunLedger("invalid-plugin", directory=tmp_path)
    budget = BudgetManager(BudgetConfig(), ledger)
    missing = tmp_path / "missing"
    agent = CopilotAgent(missing, agent="dah-prd-builder", role="spec")
    with pytest.raises(PilotError, match="Harness load failed"):
        asyncio.run(agent(tmp_path, "write PRD", budget))
    (failure,) = ledger.restore().harness_loads
    assert failure.plugin_path == str(missing)
    assert failure.failure_reason
    create_client.assert_not_called()


def test_sdk_session_rejection_never_records_plugin_as_loaded(tmp_path, monkeypatch):
    plugin = create_hve_extension(tmp_path / "extension")
    client = Mock(start=AsyncMock(), stop=AsyncMock(),
                  create_session=AsyncMock(side_effect=RuntimeError("session refused")))
    monkeypatch.setattr(spec_run, "_copilot_client", lambda: client)
    ledger = RunLedger("refused-session", directory=tmp_path)
    agent = CopilotAgent(plugin, agent="rpi-agent")
    with pytest.raises(RuntimeError, match="session refused"):
        asyncio.run(agent(tmp_path, "work", BudgetManager(BudgetConfig(), ledger)))
    (record,) = ledger.restore().harness_loads
    assert record.failure_reason == "SDK session rejected: RuntimeError"
    assert not record.agents


@pytest.mark.parametrize("old_review", [None, '{"verdict":"Complete"}'])
def test_usage_recovery_applies_to_legacy_unbound_review(runner, old_review):
    current = queue(runner)
    item = runner.backlog.enqueue(
        current.repo, json.dumps(json.loads(current.text) | {"auto_review": False}),
        lane=current.lane, path=current.path, mode=current.mode, base=current.base,
        base_sha=current.base_sha,
    )
    ledger = runner.ledger(item)
    ledger.record_checkpoint("candidate", json.dumps({"tree": "a" * 40}))
    if old_review:
        ledger.record_checkpoint("review", old_review)
    block_usage(runner, item)
    runner.verify_usage(item.run_id, "call", 1, "verified billing")
    assert not ledger.restore().usage_unknown


def test_locked_validation_executes_a_real_uv_environment(tmp_path):
    if not shutil.which("uv"):
        pytest.skip("uv is not installed")
    workspace = tmp_path / "work"
    workspace.mkdir()
    (tmp_path / "home").mkdir()
    (workspace / "pyproject.toml").write_text(
        '[project]\nname = "fixture-project"\nversion = "1.0"\nrequires-python = ">=3.11"\n',
        encoding="utf-8",
    )
    subprocess.run(["uv", "lock", "--offline"], cwd=workspace, check=True, capture_output=True)
    controller = SpecRun(workspace, Backlog(tmp_path / "state"), Mock(), "main", BudgetConfig())
    ledger = RunLedger("locked-fixture", directory=tmp_path)
    budget = BudgetManager(BudgetConfig(), ledger)
    controller._locked_install(workspace, budget)
    command = ("python", "-c", "import sys; assert sys.prefix != sys.base_prefix; print('ok')")
    request = spec_run.SpecRequest("fixture", ("src/**",), command)
    assert controller._validate(Mock(mode="autonomous"), request, workspace, budget, timeout=15) == "ok"


def test_spec_validation_timeout_blocks_candidate(runner, tmp_path):
    command = tmp_path / "slow-validation"
    command.write_text("#!/bin/sh\nexec sleep 10\n", encoding="utf-8")
    command.chmod(0o700)
    item = runner.enqueue(
        "specs/feature/prd.md",
        allowed_paths="src/**",
        test_command=[str(command)],
        mode="autonomous",
        test_timeout_seconds=1,
    )
    with pytest.raises(PilotError, match="timed out after 1 seconds"):
        runner.run(item.run_id)
    checkpoints = runner.ledger(item).restore().checkpoints
    assert "candidate" not in checkpoints and "approval_pending" not in checkpoints
    assert not runner.patch_path(item.run_id).exists()
    runner.repo.create_pull.assert_not_called()


@pytest.mark.parametrize("invalid", [0, -1, 86401, 1.5, True, "30"])
def test_spec_validation_timeout_rejects_invalid_values(runner, invalid):
    with pytest.raises(PilotError, match="test.timeout.seconds"):
        runner.enqueue(
            "specs/feature/prd.md",
            allowed_paths="src/**",
            test_command=PASS,
            mode="human",
            test_timeout_seconds=invalid,
        )
    runner.repo.get_branch.assert_not_called()
    assert not runner.agent.calls


def test_spec_validation_timeout_rejects_invalid_saved_value_before_agent(runner):
    item = queue(runner)
    invalid = runner.backlog.enqueue(
        item.repo,
        json.dumps({**json.loads(item.text), "test_timeout_seconds": 0}),
        lane=item.lane,
        path=item.path,
        base=item.base,
        base_sha=item.base_sha,
        mode=item.mode,
    )
    with pytest.raises(PilotError, match="test.timeout.seconds"):
        runner.run(invalid.run_id)
    assert not runner.agent.calls


def test_spec_validation_timeout_preserves_scope_gate(runner, monkeypatch):
    validation = Mock(wraps=spec_run._run)
    monkeypatch.setattr(spec_run, "_run", validation)
    runner.agent = agent_writing({"src/app.py": "VALUE = 2\n", "README.md": "unallowed\n"})
    item = runner.enqueue(
        "specs/feature/prd.md",
        allowed_paths="src/**",
        test_command=PASS,
        mode="autonomous",
        test_timeout_seconds=86400,
    )
    with pytest.raises(PilotError, match="README.md is outside"):
        runner.run(item.run_id)
    assert not any(args[1] == tuple(PASS.split()) for args, _ in validation.call_args_list)
    runner.repo.create_pull.assert_not_called()


@pytest.mark.parametrize("controller_timeout", [1800, 43])
def test_spec_validation_timeout_legacy_request_keeps_default(
    runner, monkeypatch, controller_timeout
):
    runner.test_timeout = controller_timeout
    default = queue(runner)
    original = {
        "spec": "# Feature\n\nSet VALUE to 2.\n",
        "allowed_paths": ["src/**"],
        "test_command": PASS.split(),
        "plugin": "",
        "agent": "dah-rpi",
        "model": "",
        "require_code": True,
        "auto_review": False,
        "reviewer": "dah-reviewer",
        "auto_merge": False,
        "prompt": "",
        "spec_agent": "dah-prd-builder",
        "approve_spec": False,
        "harness": "dah",
    }
    legacy = json.dumps(original, sort_keys=True)
    expected = json.loads(legacy) | {"auto_review": True}
    assert json.loads(default.text) == expected
    validation = Mock(wraps=spec_run._run)
    monkeypatch.setattr(spec_run, "_run", validation)
    assert runner.run(default.run_id) is None
    assert [
        kwargs["timeout"]
        for args, kwargs in validation.call_args_list
        if args[1] == tuple(PASS.split())
    ] == [controller_timeout]
    assert "approval_pending" in runner.ledger(default).restore().checkpoints


def test_pause_and_quota_stop_before_agent_or_github_writes(runner):
    item = queue(runner)
    runner.backlog.set_enabled(False, repo=runner.switch)
    with pytest.raises(PilotError, match="paused"):
        runner.run(item.run_id)
    assert runner.agent.calls == []

    runner.backlog.set_enabled(True, repo=runner.switch)
    runner.budget = BudgetConfig(max_issues=0, max_pull_requests=0)
    runner.repo.requester.requestJsonAndCheck.return_value = (
        {},
        [{"type": "pull_request", "parameters": {"required_approving_review_count": 1}}],
    )
    assert runner.run(item.run_id) is None
    state = runner.ledger(item).restore()
    runner.approve(item.run_id, state.checkpoints["approval_pending"], approved=True)
    with pytest.raises(BudgetLimitError, match="max_pull_requests"):
        runner.run(item.run_id)
    runner.repo.create_git_blob.assert_not_called()
    runner.repo.create_pull.assert_not_called()


def test_autonomous_run_requires_review_rule_and_reconciles_uncertain_draft(runner):
    runner.agent = agent_writing({"src/app.py": "VALUE = 2\n"})
    git(runner.source, "add", "specs")
    git(runner.source, "commit", "-qm", "base spec")
    runner.repo.get_branch.return_value.commit.sha = git(runner.source, "rev-parse", "HEAD")
    item = queue(runner, mode="autonomous")
    runner.repo.requester.requestJsonAndCheck.return_value = ({}, [])
    with pytest.raises(PilotError, match="approving review"):
        runner.run(item.run_id)
    runner.repo.create_pull.assert_not_called()

    runner.repo.requester.requestJsonAndCheck.return_value = (
        {},
        [{"type": "pull_request", "parameters": {"required_approving_review_count": 1}}],
    )
    sha = publishing(runner)
    runner.repo.create_pull.side_effect = TimeoutError
    with pytest.raises(PilotError, match="uncertain"):
        runner.run(item.run_id)
    with pytest.raises(PilotError, match="Reconcile"):
        cancel_spec_run(runner.backlog, runner.repo.full_name, runner.base, item.run_id)
    body = runner.repo.create_pull.call_args.kwargs["body"]
    runner.repo.get_pulls.return_value = [
        SimpleNamespace(
            number=12,
            draft=True,
            body=body,
            head=SimpleNamespace(sha=sha, ref=f"release-flow/spec-{item.run_id}"),
            base=SimpleNamespace(ref="main"),
        )
    ]
    assert runner.run(item.run_id) == 12
    with pytest.raises(PilotError, match="already published"):
        cancel_spec_run(runner.backlog, runner.repo.full_name, runner.base, item.run_id)
    runner.repo.create_pull.assert_called_once()
    assert len(runner.agent.calls) == 1


def test_spec_only_candidate_is_rejected_when_code_is_required(runner):
    runner.agent = agent_writing({"specs/feature/state.json": "{}\n"})
    with pytest.raises(PilotError, match="only specification files"):
        runner.run(queue(runner).run_id)
    relaxed = runner.enqueue(
        "specs/feature/prd.md",
        allowed_paths="src/**",
        test_command=PASS,
        mode="human",
        require_code=False,
    )
    assert runner.run(relaxed.run_id) is None


def test_flow_options_are_validated_and_old_requests_still_load(runner):
    with pytest.raises(PilotError, match="Autonomous runs never merge"):
        runner.enqueue(
            "specs/feature/prd.md",
            allowed_paths="src/**",
            test_command=PASS,
            mode="autonomous",
            auto_merge=True,
        )
    with pytest.raises(PilotError, match="Invalid model"):
        runner.enqueue(
            "specs/feature/prd.md",
            allowed_paths="src/**",
            test_command=PASS,
            mode="human",
            model="bad model; rm",
        )
    old = spec_run.SpecRequest.load(
        json.dumps({"spec": "x", "allowed_paths": ["src/**"], "test_command": ["true"]})
    )
    assert (old.agent, old.require_code, old.auto_merge) == ("dah-rpi", True, False)


def test_each_session_starts_with_its_own_model_and_old_requests_use_one_model(runner):
    item = runner.enqueue(
        "set-value",
        prompt="Set VALUE to 2.",
        allowed_paths="src/**",
        test_command=PASS,
        mode="human",
        auto_review=True,
        model="gpt-6-luna",
        spec_model="claude-opus-5.5",
        review_model="fusion:max",
    )
    request = spec_run.SpecRequest.load(runner.backlog.get(item.run_id).text)
    build = spec_run.copilot_factory(None, "default-model")
    models = {role: build(request, role).model for role in ("spec", "implement", "review")}
    assert models == {
        "spec": "claude-opus-5.5",
        "implement": "gpt-6-luna",
        "review": "fusion:max",
    }
    with pytest.raises(PilotError, match="Choose Copilot Fusion as one of"):
        runner.enqueue(
            "specs/feature/prd.md",
            allowed_paths="src/**",
            test_command=PASS,
            mode="human",
            model="Fusion:high",
        )
    with pytest.raises(PilotError, match="Invalid review model"):
        runner.enqueue(
            "specs/feature/prd.md",
            allowed_paths="src/**",
            test_command=PASS,
            mode="human",
            auto_review=True,
            review_model="a b",
        )

    legacy = json.dumps(
        {"spec": "x", "allowed_paths": ["src/**"], "test_command": ["true"], "model": "gpt-5"}
    )
    old = spec_run.SpecRequest.load(legacy)
    assert {build(old, role).model for role in ("spec", "implement", "review")} == {"gpt-5"}
    assert "spec_model" not in old.dumps() and "review_model" not in old.dumps()


def github_rules(runner, rules=(), rulesets=None, classic=None, enforce_admins=True):
    """Answer the GitHub rules and protection endpoints the merge policy check reads."""
    rulesets = rulesets or {}

    def request(method, url):
        path = url.removeprefix(runner.repo.url + "/")
        if path.startswith("rules/branches/"):
            return {}, list(rules)
        if path.startswith("rulesets/") and int(path.split("/")[1]) in rulesets:
            return {}, rulesets[int(path.split("/")[1])]
        if path.endswith("required_pull_request_reviews") and classic is not None:
            return {}, {"required_approving_review_count": classic}
        if path.endswith("enforce_admins") and classic is not None:
            return {}, {"enabled": enforce_admins}
        raise GithubException(404, {"message": "Not Found"})

    runner.repo.requester.requestJsonAndCheck.side_effect = request


APPROVAL_RULE = {
    "type": "pull_request",
    "ruleset_id": 7,
    "parameters": {"required_approving_review_count": 1},
}


def merging(runner, verdict="Complete", checks=None, statuses=()):
    """Configure a supervised merge flow with an independent reviewer and exact-head CI."""
    implement = runner.agent
    roles = []
    github_rules(runner)

    async def reviewer(workspace, prompt, budget):
        return f"Looks fine.\nVERDICT: {verdict}"

    def factory(request, role):
        roles.append((role, request.reviewer if role == "review" else request.agent))
        return reviewer if role == "review" else implement

    runner.agent_factory = factory
    runner.check_grace = 0
    runner.sleep = lambda seconds: None
    sha = publishing(runner)
    pull = Mock(
        merged=False, draft=True, head=SimpleNamespace(sha=sha), base=SimpleNamespace(ref="main")
    )
    pull.merge.return_value = SimpleNamespace(merged=True, sha="c" * 40, message="")
    runner.repo.get_pull.return_value = pull
    commit = Mock()
    commit.get_check_runs.return_value = (
        [SimpleNamespace(status="completed", conclusion="success")] if checks is None else list(checks)
    )
    commit.get_combined_status.return_value = SimpleNamespace(
        statuses=list(statuses), state="success"
    )
    runner.repo.get_commit.return_value = commit
    item = runner.enqueue(
        "specs/feature/prd.md",
        allowed_paths="src/**",
        test_command=PASS,
        mode="human",
        model="gpt-5",
        auto_review=True,
        auto_merge=True,
    )
    return item, pull, roles


def approve_candidate(runner, item):
    assert runner.run(item.run_id) is None
    state = runner.ledger(item).restore()
    runner.approve(item.run_id, state.checkpoints["approval_pending"], approved=True)


def approve_merge(runner, item):
    approve_candidate(runner, item)
    assert runner.run(item.run_id) == 9
    state = runner.ledger(item).restore()
    runner.approve_merge(item.run_id, state.checkpoints["candidate_sha"], approved=True)


def test_complete_review_passing_ci_and_separate_human_approval_merge_once(runner):
    item, pull, roles = merging(runner)
    approve_candidate(runner, item)
    runner.repo.get_commit.side_effect = lambda _: (
        runner.repo.get_commit.return_value if pull.mark_ready_for_review.called
        else pytest.fail("CI queried before marking the supervised draft ready")
    )
    assert runner.run(item.run_id) == 9
    pull.merge.assert_not_called()
    with pytest.raises(PilotError, match="No matching commit"):
        runner.approve_merge(item.run_id, "0" * 40, approved=True)
    runner.approve_merge(item.run_id, "a" * 40, approved=True)
    assert runner.run(item.run_id) == 9
    assert roles == [("implement", "dah-rpi"), ("review", "dah-reviewer")]
    pull.mark_ready_for_review.assert_called_once()
    assert pull.merge.call_args.kwargs["merge_method"] == "squash"
    checkpoints = runner.ledger(item).restore().checkpoints
    assert json.loads(checkpoints["review"])["verdict"] == "Complete"
    assert checkpoints["merged"] == "c" * 40
    body = runner.repo.create_pull.call_args.kwargs["body"]
    assert "Auto-review by `dah-reviewer`: Complete" in body and "gpt-5" in body
    assert runner.run(item.run_id) == 9
    assert pull.merge.call_count == 1


def test_given_pending_merge_denial_when_already_recorded_then_resume_does_not_repeat_it(runner):
    item, pull, _ = merging(runner)
    approve_candidate(runner, item)
    assert runner.run(item.run_id) == 9
    ledger = runner.ledger(item)
    state = ledger.restore()
    block = state.blockers[-1]
    ledger.record_decision(
        identifier="D-deny", blocker=block.identifier, action="deny_merge",
        actor="local-operator", reason="Further review is needed.", policy="human-v1",
        tree=block.tree, evidence=block.evidence, budget=runner._decision_budget(item),
    )
    ledger.record_approval(action=spec_run.MERGE_APPROVAL, approved=False, actor="local-operator")
    assert runner.resume_decision(item.run_id, "D-deny") is None
    assert ledger.restore().blockers[-1].status == "rejected"
    assert ledger.restore().decisions[-1].outcome == "completed"
    pull.merge.assert_not_called()


def test_iterate_review_blocks_publication_and_deduplicates_follow_up(runner):
    item, pull, _ = merging(runner, verdict="Iterate")
    for _ in range(2):
        with pytest.raises(PilotError, match="review did not pass"):
            runner.run(item.run_id)
    runner.repo.create_pull.assert_not_called()
    pull.merge.assert_not_called()
    assert "Iterate" in runner.ledger(item).restore().spec_activity["step"]
    assert len(runner.backlog.list(item.repo, "prompt")) == 1


def test_failing_check_blocks_merge(runner):
    failed = SimpleNamespace(status="completed", conclusion="failure")
    item, pull, _ = merging(runner, checks=[failed])
    approve_candidate(runner, item)
    with pytest.raises(PilotError, match="check failed"):
        runner.run(item.run_id)
    pull.merge.assert_not_called()


def test_missing_checks_fail_iteration_and_prevent_merge_approval(runner):
    item, pull, _ = merging(runner, checks=[])
    approve_candidate(runner, item)
    with pytest.raises(PilotError, match="CI checks are missing"):
        runner.run(item.run_id)
    state = runner.ledger(item).restore()
    assert state.checkpoints["ci"] == f"{state.checkpoints['candidate_sha']}:none"
    assert "merge_approval_pending" not in state.checkpoints
    pull.merge.assert_not_called()


def test_merge_refuses_a_new_head_even_if_the_reviewed_commit_passed(runner):
    item, pull, _ = merging(runner)
    approve_merge(runner, item)
    pull.head.sha = "b" * 40
    with pytest.raises(PilotError, match="no longer points"):
        runner.run(item.run_id)
    pull.merge.assert_not_called()


def test_human_merge_rejection_is_persistent(runner):
    item, pull, _ = merging(runner)
    approve_candidate(runner, item)
    assert runner.run(item.run_id) == 9
    runner.approve_merge(item.run_id, "a" * 40, approved=False)
    assert runner.run(item.run_id) == 9
    assert not runner.ledger(item).restore().approvals[-1].approved
    pull.merge.assert_not_called()


def test_daily_merge_cap_blocks_merge(runner):
    runner.daily_merge_cap = 0
    item, pull, _ = merging(runner)
    approve_merge(runner, item)
    with pytest.raises(PilotError, match="Daily auto-merge cap"):
        runner.run(item.run_id)
    pull.merge.assert_not_called()


def test_required_approval_without_bypass_blocks_auto_merge_before_agent_spend(runner):
    item, pull, _ = merging(runner)
    github_rules(runner, [APPROVAL_RULE], {7: {"name": "main", "current_user_can_bypass": "never"}})
    with pytest.raises(PilotError, match="requires an approving review"):
        runner.run(item.run_id)
    assert runner.agent.calls == []
    assert "Auto-merge blocked" in runner.ledger(item).restore().spec_activity["step"]
    with pytest.raises(PilotError, match="requires an approving review"):
        runner.enqueue(
            "specs/feature/prd.md",
            allowed_paths="src/**",
            test_command=PASS,
            mode="human",
            auto_review=True,
            auto_merge=True,
        )
    runner.repo.create_pull.assert_not_called()
    pull.merge.assert_not_called()


def test_rule_added_after_queueing_leaves_pr_open_without_merging(runner):
    item, pull, _ = merging(runner)
    approve_merge(runner, item)
    real = runner._require_merge_permitted
    calls = []

    def later(ledger=None):
        calls.append(ledger)
        if len(calls) == 1:
            github_rules(runner, [APPROVAL_RULE], {7: {"current_user_can_bypass": "never"}})
        real(ledger)

    runner._require_merge_permitted = later
    with pytest.raises(PilotError, match="Auto-merge blocked"):
        runner.run(item.run_id)
    pull.mark_ready_for_review.assert_called_once()
    pull.merge.assert_not_called()
    assert "merged" not in runner.ledger(item).restore().checkpoints


def test_ruleset_bypass_or_admin_exemption_allows_auto_merge(runner):
    item, pull, _ = merging(runner)
    github_rules(
        runner,
        [APPROVAL_RULE],
        {7: {"current_user_can_bypass": "pull_requests_only"}},
        classic=1,
        enforce_admins=False,
    )
    runner.repo.permissions = SimpleNamespace(admin=True)
    approve_merge(runner, item)
    assert runner.run(item.run_id) == 9
    pull.merge.assert_called_once()

    runner.repo.permissions = SimpleNamespace(admin=False)
    with pytest.raises(PilotError, match="Classic branch protection"):
        runner._require_merge_permitted()


def test_github_review_refusal_at_merge_is_reported_as_policy_blocker(runner):
    item, pull, _ = merging(runner)
    approve_merge(runner, item)
    pull.merge.side_effect = GithubException(
        405, {"message": "At least 1 approving review is required by reviewers with write access."}
    )
    with pytest.raises(PilotError, match="human approving review"):
        runner.run(item.run_id)
    assert "merged" not in runner.ledger(item).restore().checkpoints


def test_reviewer_that_edits_the_workspace_is_rejected(runner):
    item, pull, _ = merging(runner)
    implement = runner.agent

    async def editing(workspace, prompt, budget):
        (workspace / "src/app.py").write_text("VALUE = 3\n", encoding="utf-8")
        return "VERDICT: Complete"

    runner.agent_factory = lambda request, role: editing if role == "review" else implement
    with pytest.raises(PilotError, match="read-only"):
        runner.run(item.run_id)
    runner.repo.create_pull.assert_not_called()


def test_enqueue_records_selected_harness_and_rejects_unknown_ones(runner):
    with pytest.raises(PilotError, match="unknown harness"):
        runner.enqueue(
            "specs/feature/prd.md",
            allowed_paths="src/**",
            test_command=PASS,
            mode="human",
            harness="other",
        )
    item = runner.enqueue(
        "specs/feature/prd.md",
        allowed_paths="src/**",
        test_command=PASS,
        mode="human",
        harness="generic",
    )
    assert spec_run.SpecRequest.load(item.text).harness == "generic"
    default = runner.enqueue(
        "specs/feature/prd.md", allowed_paths="docs/**", test_command=PASS, mode="human"
    )
    assert spec_run.SpecRequest.load(default.text).harness == "dah"


def test_onboarding_delivery_infers_hve_from_runner_plugin(runner, tmp_path, monkeypatch):
    from release_flow import onboarding

    runner.plugin_path = create_hve_extension(tmp_path / "extension")
    monkeypatch.setattr(runner, "run", Mock(return_value=7))
    deliver = onboarding.spec_delivery(
        runner, allowed_paths="src/**", test_command=PASS, mode="human"
    )
    finding = onboarding.Finding("security_policy", "medium", "Add a policy.", ("EV-1",))
    run_id = deliver(finding, Mock())
    request = spec_run.SpecRequest.load(runner.backlog.get(run_id).text)
    assert (request.harness, request.agent, request.spec_agent) == (
        "hve-rpi", "rpi-agent", "release-flow-spec-author",
    )
    runner.run.assert_called_once_with(run_id)


def test_hve_intake_uses_rpi_roles_and_rejects_artifact_only_delivery(runner, tmp_path):
    hve_extension = create_hve_extension(tmp_path / "extension")
    limits = {"allowed_paths": "src/**,.copilot-tracking/**", "test_command": PASS, "mode": "human"}
    with pytest.raises(PilotError, match="requires an unpacked HVE Core"):
        runner.enqueue("feature", prompt="Add a result", harness="hve-rpi", **limits)
    generated = runner.enqueue("hve-spec", prompt="Add a result", plugin=hve_extension, **limits)
    request = spec_run.SpecRequest.load(generated.text)
    assert (request.harness, request.agent, request.spec_agent) == (
        "hve-rpi", "rpi-agent", "release-flow-spec-author",
    )
    item = runner.enqueue("specs/feature/prd.md", plugin=hve_extension, **limits)
    path = ".copilot-tracking/rpi-sessions/session/state.json"
    runner.agent = agent_writing({path: "{}\n"})
    with pytest.raises(PilotError, match="only specification files"):
        runner.run(item.run_id)
    item = runner.enqueue("specs/feature/prd.md", plugin=hve_extension, **limits)
    runner.agent = agent_writing({path: "{}\n", "src/app.py": "VALUE = 2\n"})
    assert runner.run(item.run_id) is None
