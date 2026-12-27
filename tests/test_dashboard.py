"""Verify the dashboard's local boundary and pilot wiring."""

import json
import re
import shutil
import subprocess
from contextlib import contextmanager
from dataclasses import replace
from http.client import HTTPConnection
from threading import Event, Thread
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import urlencode

import pytest
from github import GithubException

from release_flow.backlog import Backlog, WorkItem
from release_flow.budget import BudgetManager
from release_flow.config import BudgetConfig
from release_flow.dashboard import _STATUS_SCRIPT, Dashboard, _generated, _stage_view, create_server
from release_flow.dashboard_api import MissionControl
from release_flow.ledger import RunLedger
from release_flow.pilot import LANE, PilotError
from release_flow.spec_run import LANE as SPEC_LANE
from release_flow.spec_run import SpecRun


@pytest.fixture
def operator(tmp_path):
    dashboard = Dashboard(tmp_path, Backlog(tmp_path / "state"), "owner/repo", "main")
    with create_server(dashboard, 0) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()

        def request(path="/classic", fields=None, *, auth=True, **headers):
            connection = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            if auth:
                headers["Authorization"] = dashboard.authorization.decode()
            try:
                if fields is None:
                    connection.request("GET", path, headers=headers)
                else:
                    headers["Content-Type"] = "application/x-www-form-urlencoded"
                    connection.request("POST", path, urlencode(fields), headers)
                response = connection.getresponse()
                return response.status, response.read().decode(), dict(response.getheaders())
            finally:
                connection.close()

        request.port = server.server_port
        try:
            yield dashboard, request
        finally:
            server.shutdown()
            thread.join()
            dashboard.worker.shutdown()


@pytest.mark.parametrize("choice", ["revise", "reject", "approve"])
def test_given_spec_blocker_when_operator_decides_then_audits_and_preserves_inputs(
    operator, monkeypatch, choice
):
    dashboard, request = operator
    original = "# Feature\n\n- AC-001: Specify VALUE.\n"
    item = dashboard.backlog.enqueue(
        dashboard.repo, json.dumps({
            "spec": original, "allowed_paths": ["src/**"], "test_command": ["pytest"],
            "auto_review": True,
        }), lane=SPEC_LANE, path="specs/feature/prd.md",
        base=dashboard.base, base_sha="a" * 40,
    )
    ledger = RunLedger(item.run_id, directory=dashboard.backlog.directory)
    ledger.record_blocker(
        identifier="B-spec", kind="decision_required", stage="Spec",
        reason="AC-001 leaves VALUE unspecified.", requirements=("AC-001",),
        options=("revise", "reject"), recommended="revise", evidence=("agent_summary",),
    )
    dashboard.backlog.save_dashboard_limits(
        item.run_id, quota=1, minutes=7, premium=12, file_mib=1,
    )
    repo = Mock(full_name=dashboard.repo)
    repo.get_branch.return_value.commit.sha = item.base_sha

    @contextmanager
    def spec_runner(budget=None):
        yield SpecRun(dashboard.source, dashboard.backlog, repo, dashboard.base, budget or BudgetConfig())

    monkeypatch.setattr(dashboard, "spec_runner", spec_runner)
    monkeypatch.setattr(dashboard, "schedule", Mock())
    run = json.loads(request(f"/api/runs/{item.run_id}")[1])
    assert run["decision_card"]["options"] == ["revise", "reject"]
    assert run["decision_card"]["reason"] == "AC-001 leaves VALUE unspecified."
    exported = json.loads(request(f"/api/runs/{item.run_id}/artifacts/decisions")[1])
    assert original in exported["text"] and "B-spec" in exported["text"]
    assert exported["immutable_source"] and "<h2>Controller decision audit</h2>" in exported["rendered"]
    fields = {
        "csrf": dashboard.token, "run_id": item.run_id, "blocker": "B-spec",
        "choice": choice, "reason": "Specify the required value.", "spec": "# Feature\n\nVALUE is 3.\n",
    }
    assert request("/api/spec/blocker", {**fields, "csrf": "wrong"})[0] == 403
    status, body, _ = request("/api/spec/blocker", fields)
    assert dashboard.backlog.get(item.run_id).text == item.text
    assert json.loads(request(f"/api/runs/{item.run_id}/artifacts/input")[1])["text"] == original
    if choice == "approve":
        assert status == 400 and "option" in body
        assert not ledger.restore().decisions
        dashboard.schedule.assert_not_called()
        return
    assert status == 200
    state = ledger.restore()
    assert state.decisions[-1].reason == fields["reason"]
    assert state.decisions[-1].outcome == "completed"
    if choice == "reject":
        assert dashboard.backlog.get(item.run_id).state == "cancelled"
        assert state.blockers[-1].status == "rejected"
        dashboard.schedule.assert_not_called()
    else:
        child = dashboard.backlog.replacement(item.run_id)
        assert json.loads(body)["id"] == child.run_id
        assert json.loads(child.text)["spec"] == fields["spec"]
        assert not RunLedger(child.run_id, directory=dashboard.backlog.directory).restore().approvals
        dashboard.schedule.assert_called_once_with(child.run_id, SPEC_LANE, {
            "quota": "1", "minutes": "7", "premium": "12", "file_mib": "1",
        })
        overview = json.loads(request("/api/overview")[1])
        assert len(overview["logical_runs"]) == 1 and len(overview["runs"]) == 2
        assert overview["logical_runs"][0]["logical_id"] == item.run_id


def test_onboarding_route_reports_latest_loop_and_target_rollups(tmp_path, operator):
    from release_flow.onboarding import loop_ledger_id, main

    dashboard, request = operator
    dashboard.source = tmp_path / "target"
    dashboard.source.mkdir()
    subprocess.run(["git", "init", "-q", str(dashboard.source)], check=True)
    status, shell, _ = request("/")
    assert status == 200 and 'href="#onboarding"' in shell
    status, body, _ = request("/api/onboarding")
    assert status == 200
    assert json.loads(body)["metrics"]["resolution_rate"] is None

    main([str(dashboard.source), "--state-dir", str(dashboard.backlog.directory)])
    ledger = RunLedger(loop_ledger_id(dashboard.source), directory=dashboard.backlog.directory)
    for stage, cycle, items, invocation in (
        ("onboarding", 0, ["license"], ""),
        ("reassessment", 1, ["license", "resolved"], ""),
        ("stop", 1, ["max_cycles: stopped after 1 cycles"], ""),
        ("loop_start", 0, [], "next"),
        ("cycle_start", 1, ["license"], "next"),
        ("loop_start", 0, [], "latest"),
        ("reassessment", 1, ["license", "unresolved"], "next"),
        ("stop", 1, ["budget max_pull_requests: stopped", "budget"], "next"),
    ):
        event = {"stage": stage, "cycle": cycle, "items": items}
        if invocation:
            event["invocation"] = invocation
        ledger.record_onboarding(event)
    other = RunLedger(loop_ledger_id(tmp_path / "other"), directory=dashboard.backlog.directory)
    other.record_onboarding({"stage": "stop", "cycle": 3, "items": ["other target"]})

    status, body, _ = request("/api/onboarding")
    assert status == 200
    data = json.loads(body)
    assert data["cycles"] == 0 and not data["stop_reason"]
    assert [event["stage"] for event in data["latest_events"]] == ["loop_start"]
    assert any(event["stage"] == "stop" for event in data["events"])
    assert data["metrics"] == {
        "loops": 3, "cycles": 2, "stop_reasons": {"max_cycles": 1, "budget": 1},
        "reassessed": 2, "resolved": 1, "resolution_rate": 0.5,
        "read_only_assessments": 1, "latest_read_only_contract": "unknown",
        "current_findings": len(data["findings"]), "current_cited_findings": len(data["findings"]),
    }


def test_local_dashboard_requires_auth_and_rejects_cross_origin_stop(operator):
    dashboard, request = operator
    dashboard.backlog.set_enabled(True, repo=dashboard.repo)

    assert request(auth=False)[0] == 401
    assert request("/status", auth=False)[0] == 401
    assert request("/status", Host="other.example")[0] == 403
    assert request(Host="other.example")[0] == 403
    assert request("/pause", {"csrf": dashboard.token}, Origin="http://other.example")[0] == 403
    assert request("/pause", {"csrf": "incorrect"})[0] == 403
    assert dashboard.backlog.is_enabled(dashboard.repo)
    assert request("/pause", {"csrf": dashboard.token})[0] == 303
    assert not dashboard.backlog.is_enabled(dashboard.repo)


def test_dashboard_supports_same_origin_browser_forms(operator, monkeypatch):
    dashboard, request = operator
    pilot = Mock()

    @contextmanager
    def use_pilot():
        yield pilot

    monkeypatch.setattr(dashboard, "pilot", use_pilot)
    status, page, headers = request()
    assert status == 200
    assert headers["Referrer-Policy"] == "same-origin"
    assert str(dashboard.source) in page
    origin = f"http://127.0.0.1:{request.port}"
    assert request("/enable", {"csrf": dashboard.token}, Origin=origin)[0] == 303
    pilot.verify_rules.assert_called_once()
    assert request("/pause", {"csrf": dashboard.token}, Origin=origin)[0] == 303
    assert not dashboard.backlog.is_enabled(dashboard.repo)
    assert request("/pause", {"csrf": dashboard.token}, Origin="null")[0] == 403


def test_candidate_review_escapes_content_and_submits_exact_tree(operator, monkeypatch):
    dashboard, request = operator
    item = dashboard.backlog.enqueue(
        dashboard.repo,
        "<script>alert(1)</script>",
        lane=LANE,
        task_ref="docs/T-001",
        path="docs/internal/welcome.md",
        base="main",
    )
    ledger = RunLedger(item.run_id, directory=dashboard.backlog.directory)
    tree = "a" * 40
    ledger.record_checkpoint("approval_pending", tree)
    pilot = Mock()

    @contextmanager
    def use_pilot():
        yield pilot

    monkeypatch.setattr(dashboard, "pilot", use_pilot)
    status, page, _ = request()
    assert status == 200 and "Approve candidate" in page
    assert "&lt;script&gt;" in page and "<script>alert" not in page
    assert (
        request(
            "/decide",
            {"csrf": dashboard.token, "run_id": item.run_id, "tree": tree, "decision": "approve"},
        )[0]
        == 303
    )
    pilot.approve.assert_called_once_with(item.run_id, tree, approved=True)


def test_stop_remains_available_during_a_run(operator, monkeypatch):
    dashboard, request = operator
    item = dashboard.backlog.enqueue(dashboard.repo, "Text", lane=LANE, base="main")
    ready = Event()
    release = Event()

    def run(run_id, budget):
        assert run_id == item.run_id and budget.max_pull_requests == 0
        ready.set()
        assert release.wait(5)
        return "Completed"

    monkeypatch.setattr(dashboard, "run", run)
    dashboard.backlog.set_enabled(True, repo=dashboard.repo)
    try:
        # An unticked "Publish a draft PR" checkbox omits quota; the run publishes nothing.
        fields = {"csrf": dashboard.token, "run_id": item.run_id, "minutes": "5"}
        assert request("/run", fields)[0] == 303
        assert ready.wait(2)
        assert "in progress" in request()[1]
        assert request("/run", fields)[0] == 400
        assert request("/pause", {"csrf": dashboard.token})[0] == 303
        assert not dashboard.backlog.is_enabled(dashboard.repo)
    finally:
        release.set()


def test_enable_uses_existing_rules_gate_and_baseline_labels_unknowns(operator, monkeypatch):
    dashboard, request = operator
    pilot = Mock()
    pilot.verify_rules.side_effect = PilotError("Required rules are missing.")

    @contextmanager
    def use_pilot():
        yield pilot

    monkeypatch.setattr(dashboard, "pilot", use_pilot)
    monkeypatch.setattr(
        "release_flow.dashboard.collect_baseline",
        Mock(return_value={"first_pass_ci_rate": 0.75, "premium_requests_per_accepted_pr": None}),
    )
    fields = {"csrf": dashboard.token}
    assert request("/enable", fields)[0] == 400
    assert not dashboard.backlog.is_enabled(dashboard.repo)
    pilot.verify_rules.side_effect = None
    assert request("/enable", fields)[0] == 303
    assert dashboard.backlog.is_enabled(dashboard.repo)
    status, page, _ = request("/baseline")
    assert status == 200 and "<dt>First-pass CI</dt><dd>75%</dd>" in page
    assert "<dt>Premium requests per accepted PR</dt><dd>Not measured</dd>" in page


def _queue_spec(dashboard: Dashboard, spec: str = "specs/feat/prd.md") -> WorkItem:
    request_text = json.dumps(
        {"spec": "<b>spec</b>", "allowed_paths": ["src/**"], "test_command": ["pytest", "-q"]}
    )
    return dashboard.backlog.enqueue(
        dashboard.repo, request_text, lane=SPEC_LANE, path=spec, base="main"
    )


def test_given_runs_for_same_spec_when_listed_then_names_are_unique_and_stable(operator):
    dashboard, request = operator
    first = _queue_spec(dashboard)
    second = dashboard.backlog.enqueue(
        first.repo, first.text, lane=first.lane, path=first.path, base=first.base,
        retry_of=first.run_id,
    )

    runs = {run["id"]: run for run in json.loads(request("/api/overview")[1])["runs"]}
    assert runs[first.run_id]["title"] == f"Feat - {first.run_id}"
    assert runs[second.run_id]["title"] == f"Feat - {second.run_id}"
    assert json.loads(request(f"/api/runs/{first.run_id}")[1])["title"] == runs[first.run_id]["title"]
    assert MissionControl.title(replace(first, run_id="a" * 8 + "b" * 24)) != (
        MissionControl.title(replace(first, run_id="a" * 8 + "c" * 24))
    )


def test_spec_lane_queues_target_spec_reviews_patch_and_pauses_separately(operator, monkeypatch):
    dashboard, request = operator
    runner = Mock()

    @contextmanager
    def use_runner(budget=None):
        yield runner

    monkeypatch.setattr(dashboard, "spec_runner", use_runner)
    dashboard.backlog.set_enabled(True, repo=dashboard.repo)
    csrf = {"csrf": dashboard.token}
    fields = {**csrf, "spec": "specs/feat/prd.md", "mode": "human"}
    fields |= {"allowed": "src/**\ntests/**", "command": "pytest -q"}
    assert request("/spec/enqueue", fields)[0] == 303
    assert runner.enqueue.call_args.args == (dashboard.source / "specs/feat/prd.md",)
    assert runner.enqueue.call_args.kwargs["allowed_paths"] == "src/**\ntests/**"

    item = _queue_spec(dashboard)
    RunLedger(item.run_id, directory=dashboard.backlog.directory).record_checkpoint(
        "approval_pending", "b" * 40
    )
    patch = dashboard.backlog.directory / "spec-runs" / item.run_id / "candidate.patch"
    patch.parent.mkdir(parents=True)
    patch.write_text("+<i>VALUE = 2</i>\n", encoding="utf-8")
    page = request()[1]
    assert "Review candidate patch" in page and "+&lt;i&gt;VALUE" in page
    assert "&lt;b&gt;spec" in page and "pytest -q" in page
    decision = {**csrf, "run_id": item.run_id, "tree": "b" * 40, "decision": "deny"}
    assert request("/spec/decide", decision)[0] == 303
    runner.approve.assert_called_once_with(item.run_id, "b" * 40, approved=False)

    assert request("/spec/enable", csrf)[0] == 303
    assert dashboard.backlog.is_enabled(dashboard.spec_switch)
    assert request("/spec/pause", csrf)[0] == 303
    assert not dashboard.backlog.is_enabled(dashboard.spec_switch)
    assert dashboard.backlog.is_enabled(dashboard.repo)


def test_given_paused_spec_lane_when_started_then_requires_enable_and_shows_lane_activity(
    operator, monkeypatch
):
    dashboard, request = operator
    item = _queue_spec(dashboard)
    started = Event()
    finish = Event()

    def run_spec(run_id, budget):
        assert run_id == item.run_id
        started.set()
        assert finish.wait(5)
        return "Spec run awaiting a human decision on the candidate."

    monkeypatch.setattr(dashboard, "run_spec", run_spec)
    csrf = {"csrf": dashboard.token}
    fields = {**csrf, "run_id": item.run_id, "quota": "1", "minutes": "5", "premium": "2"}

    status, page, _ = request()
    assert status == 200 and 'action="/spec/run"' not in page
    status, error, _ = request("/spec/run", fields)
    assert status == 400 and "Allow spec runs" in error
    assert 'action="/spec/pause"' not in page
    assert not started.is_set()

    try:
        assert request("/spec/enable", csrf)[0] == 303
        status, _, headers = request("/spec/run", fields)
        assert status == 303 and headers["Location"] == "/classic#spec-runs"
        assert started.wait(2)
        spec_section, docs_section = request()[1].split('<section id="docs-pilot">', 1)
        assert "Spec runs · Enabled" in spec_section
        assert 'action="/spec/pause"' in spec_section
        assert 'action="/spec/enable"' not in spec_section
        assert f"Run {item.run_id} is in progress." in spec_section
        assert "Docs pilot controls · Paused" in docs_section
        assert "is in progress" not in docs_section
    finally:
        finish.set()

    dashboard.worker.submit(lambda: None).result(timeout=2)
    assert "Spec run awaiting a human decision on the candidate." in request()[1]


def test_given_paused_spec_lane_when_publication_uncertain_then_reconciliation_is_available(
    operator, monkeypatch
):
    dashboard, request = operator
    item = _queue_spec(dashboard)
    ledger = RunLedger(item.run_id, directory=dashboard.backlog.directory)
    _record_unsettled_call(ledger, settled_unknown=True)
    ledger.record_checkpoint("pr_attempted", "pending")
    reconcile = Mock(return_value="Draft reconciled")
    monkeypatch.setattr(dashboard, "run_spec", reconcile)

    page = request()[1]
    assert "Spec runs · Paused" in page and ">Reconcile</button>" in page
    assert 'action="/spec/cancel"' not in page
    fields = {"csrf": dashboard.token, "run_id": item.run_id, "quota": "1", "minutes": "5"}
    assert request("/spec/run", fields)[0] == 303
    dashboard.worker.submit(lambda: None).result(timeout=2)
    assert "Draft reconciled" in request()[1]
    assert not dashboard.backlog.is_enabled(dashboard.spec_switch)


def _record_unsettled_call(ledger: RunLedger, *, settled_unknown: bool) -> None:
    ledger.record_reservation(
        reservation_id="call-1", premium_requests=1, agent_calls=1, runtime_seconds=60
    )
    if settled_unknown:
        ledger.record_unknown_usage(
            reservation_id="call-1", agent_calls=1, runtime_seconds=30, reason="Missing SDK usage"
        )


@pytest.mark.parametrize(
    ("settled_unknown", "reason"),
    [(True, "unknown usage for premium requests"), (False, "incomplete call reservation")],
)
def test_given_unresolved_usage_when_dashboard_reopens_then_spec_retry_is_blocked(
    operator, monkeypatch, settled_unknown, reason
):
    dashboard, request = operator
    item = _queue_spec(dashboard)
    ledger = RunLedger(item.run_id, directory=dashboard.backlog.directory)
    _record_unsettled_call(ledger, settled_unknown=settled_unknown)
    runner = Mock()
    monkeypatch.setattr(dashboard, "run_spec", runner)
    csrf = {"csrf": dashboard.token}
    assert request("/spec/enable", csrf)[0] == 303

    _, page, _ = request()
    assert reason in page
    assert "Increasing the budget" in page
    assert "Re-submit blocked run" in page
    assert ("Record verified usage" in page) is settled_unknown
    if settled_unknown:
        assert "Missing SDK usage" in page
    assert f'id="spec-start-{item.run_id}" hidden' in page
    fields = {**csrf, "run_id": item.run_id, "quota": "1", "minutes": "120", "premium": "1000"}
    status, page, _ = request("/spec/run", fields)
    assert status == 400
    assert reason in page
    assert SPEC_LANE not in dashboard.jobs
    runner.assert_not_called()


def test_given_call_in_flight_when_polling_then_run_shows_progress_not_a_blocker(operator):
    dashboard, request = operator
    older = _queue_spec(dashboard)
    item = _queue_spec(dashboard, spec="specs/other/prd.md")
    ledger = RunLedger(item.run_id, directory=dashboard.backlog.directory)
    ledger.record_iteration_start()
    ledger.record_spec_activity("step", "Running DAH RPI in Copilot")
    _record_unsettled_call(ledger, settled_unknown=False)
    assert request("/spec/enable", {"csrf": dashboard.token})[0] == 303
    release = Event()
    dashboard.jobs[SPEC_LANE] = (item.run_id, dashboard.worker.submit(release.wait, 5))
    try:
        page = request()[1]
        assert page.index(f'id="run-{item.run_id}"') < page.index(f'id="run-{older.run_id}"')
        assert "incomplete call reservation" not in page and "Re-submit blocked run" not in page
        assert f'id="spec-start-{item.run_id}" hidden' in page
        assert f'<span id="spec-evidence-{item.run_id}">Iterations started: 1.' in page
        status = json.loads(request("/status")[1])
        assert status["spec_running"] is True and status["spec_details"]["blocker"] == ""
        assert status["spec_stages"][0] == "current"
        assert status["spec_details"]["evidence"].startswith("Iterations started: 1.")
    finally:
        release.set()
    dashboard.jobs[SPEC_LANE][1].result(timeout=2)
    assert (
        "incomplete call reservation"
        in json.loads(request("/status")[1])["spec_details"]["blocker"]
    )


def test_given_past_blocked_spec_when_cancelled_then_dashboard_disables_run_actions(
    operator, monkeypatch
):
    dashboard, request = operator
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    item = _queue_spec(dashboard)
    ledger = RunLedger(item.run_id, directory=dashboard.backlog.directory)
    ledger.record_spec_activity("phase", "plan")
    _record_unsettled_call(ledger, settled_unknown=True)
    fields = {"csrf": dashboard.token, "run_id": item.run_id}

    page = request()[1]
    assert 'action="/spec/cancel"' in page and "Re-submit blocked run" in page
    assert request("/spec/cancel", {**fields, "csrf": "wrong"})[0] == 403
    assert request("/spec/cancel", fields)[0] == 303
    assert request("/spec/enable", {"csrf": dashboard.token})[0] == 303

    page = request()[1]
    assert f'id="spec-stage-1-{item.run_id}" data-state="cancelled"' in page
    assert "Cancelled. This run cannot be resumed." in page
    assert "Previous blocker:" in page and "Missing SDK usage" in page
    assert "Requeue saved request" in page
    for action in ("cancel", "run", "verify-usage"):
        assert f'action="/spec/{action}"' not in page
    summary = json.loads(request(f"/api/runs/{item.run_id}")[1])
    assert summary["resubmit"] and not summary["resume"] and not summary["reservations"]
    status, body, _ = request("/spec/run", {**fields, "quota": "1", "minutes": "5"})
    assert status == 400 and "was cancelled" in body
    assert SPEC_LANE not in dashboard.jobs


@pytest.mark.parametrize("max_repairs", [3, 0])
def test_given_failed_review_when_opened_then_findings_and_linked_repair_are_available(
    operator, monkeypatch, max_repairs
):
    dashboard, request = operator
    item = dashboard.backlog.enqueue(
        dashboard.repo,
        json.dumps({
            "spec": "# Feature",
            "allowed_paths": ["src/**"],
            "test_command": ["pytest"],
            "auto_review": True,
            "max_repair_attempts": max_repairs,
        }),
        lane=SPEC_LANE,
        path="specs/feat/prd.md",
        base=dashboard.base,
        base_sha="a" * 40,
    )
    ledger = RunLedger(item.run_id, directory=dashboard.backlog.directory)
    workspace = dashboard.backlog.directory / "spec-runs" / item.run_id / "work"
    workspace.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(workspace)], check=True)
    tree = subprocess.run(
        ["git", "-C", str(workspace), "mktree"], input="", text=True,
        capture_output=True, check=True,
    ).stdout.strip()
    ledger.record_checkpoint("candidate", json.dumps({
        "base": item.base_sha, "tree": tree, "files": ["src/app.py"],
    }))
    ledger.record_checkpoint("review", json.dumps({
        "tree": tree, "verdict": "Iterate", "findings": "RV-001: Fix VALUE.",
    }))
    repo = Mock(full_name=dashboard.repo)
    repo.get_branch.return_value = SimpleNamespace(commit=SimpleNamespace(sha=item.base_sha))

    @contextmanager
    def spec_runner():
        yield SpecRun(dashboard.source, dashboard.backlog, repo, dashboard.base, BudgetConfig())

    monkeypatch.setattr(dashboard, "spec_runner", spec_runner)
    run = json.loads(request(f"/api/runs/{item.run_id}")[1])
    assert run["status"] == "blocked" and run["stage"] == "Review"
    assert run["review_findings"] == "RV-001: Fix VALUE."
    assert run["repair_review"] == bool(max_repairs)
    assert not run["resume"] and not run["approval"]
    assert run["repair"]["max_attempts"] == max_repairs
    if max_repairs:
        assert "not a request for your approval" in run["next_action"]
        assert "reject and cancel" in run["next_action"]
    else:
        assert "repair limit" in run["reason"]
        assert "will not reset" in run["next_action"]
    fields = {"csrf": dashboard.token, "run_id": item.run_id}
    assert request("/api/spec/repair-review", {**fields, "csrf": "wrong"})[0] == 403
    status, body, _ = request("/api/spec/repair-review", fields)
    if not max_repairs:
        assert status == 400 and "repair limit" in body
        assert dashboard.backlog.replacement(item.run_id) is None
        return
    replacement = dashboard.backlog.replacement(item.run_id)
    assert status == 200 and json.loads(body)["id"] == replacement.run_id
    assert json.loads(replacement.text)["repair_of"] == item.run_id
    assert replacement.retry_of == item.run_id
    assert json.loads(request(f"/api/runs/{item.run_id}")[1])["replacement"] == replacement.run_id


def test_given_saved_artifacts_when_opening_run_then_each_has_its_timeline_stage(operator):
    dashboard, request = operator
    item = dashboard.backlog.enqueue(
        dashboard.repo,
        json.dumps({
            "spec": "",
            "prompt": "Make a feature",
            "allowed_paths": ["src/**"],
            "test_command": ["pytest"],
        }),
        lane=SPEC_LANE,
        path="specs/feat/prd.md",
        base=dashboard.base,
    )
    ledger = RunLedger(item.run_id, directory=dashboard.backlog.directory)
    ledger.record_checkpoint("spec_summary", "Spec summary")
    ledger.record_checkpoint("agent_summary", "Implementation summary")
    ledger.record_checkpoint("review", json.dumps({"verdict": "Iterate"}))
    directory = dashboard.transcript(item.run_id).parent
    directory.mkdir(parents=True)
    for name in (
        "generated-spec.md", "research.md", "plan.md", "candidate.patch", "log.md",
        "validation.txt", "review.md",
    ):
        (directory / name).write_text(f"Saved {name}", encoding="utf-8")

    route = f"/api/runs/{item.run_id}"
    run = json.loads(request(route)[1])
    stages = {artifact["id"]: artifact.get("stage") for artifact in run["artifacts"]}
    assert stages == {
        "decisions": "Spec",
        "prompt": None,
        "spec": "Spec",
        "research": "Research",
        "plan": "Plan",
        "diff": "Implement",
        "implementation": "Implement",
        "validation": "Test",
        "agent-review": "Review",
        "spec_summary": "Spec",
        "agent_summary": "Implement",
        "review": "Review",
    }
    assert json.loads(request(f"{route}/artifacts/research")[1])["text"] == "Saved research.md"


def test_given_working_artifact_when_not_archived_then_it_is_available_as_a_draft(operator):
    dashboard, request = operator
    item = _queue_spec(dashboard)
    directory = dashboard.transcript(item.run_id).parent
    workspace = directory / "work" / "specs" / "feat"
    workspace.mkdir(parents=True)
    (workspace / "research.md").write_text("Draft research", encoding="utf-8")
    (workspace / "plan.md").symlink_to(workspace / "research.md")
    route = f"/api/runs/{item.run_id}"

    run = json.loads(request(route)[1])
    artifacts = {artifact["id"]: artifact for artifact in run["artifacts"]}
    assert artifacts["research"] == {
        "id": "research", "label": "Research (working copy)", "stage": "Research",
    }
    assert "plan" not in artifacts
    assert json.loads(request(f"{route}/artifacts/research")[1])["text"] == "Draft research"
    assert request(f"{route}/artifacts/plan")[0] == 404

    (directory / "research.md").write_text("Saved research", encoding="utf-8")
    run = json.loads(request(route)[1])
    artifact = next(entry for entry in run["artifacts"] if entry["id"] == "research")
    assert artifact["label"] == "Research"
    assert json.loads(request(f"{route}/artifacts/research")[1])["text"] == "Saved research"


def test_given_markdown_artifact_when_opened_then_formats_it_without_active_content(operator):
    dashboard, request = operator
    item = _queue_spec(dashboard)
    directory = dashboard.transcript(item.run_id).parent
    directory.mkdir(parents=True)
    source = (
        "---\nspec: <example>\n---\n# Heading\n\n- **Important**\n\n"
        "| A | B |\n|---|---|\n| one | two |\n\n"
        "```python\nprint('ok')\n```\n\n"
        "<script>alert(1)</script>\n\n![image](https://example.com/image.png)\n\n"
        "[unsafe](javascript:alert(1)) [safe](https://example.com/)"
    )
    (directory / "research.md").write_text(source, encoding="utf-8")
    (directory / "candidate.patch").write_text("+**not markdown**\n", encoding="utf-8")
    RunLedger(item.run_id, directory=dashboard.backlog.directory).record_checkpoint(
        "review",
        json.dumps({
            "verdict": "Iterate", "reviewer": "<reviewer>", "tree": "a" * 40,
            "findings": "- **Must fix**: deadline\n\n<script>alert(1)</script>",
        }),
    )
    route = f"/api/runs/{item.run_id}/artifacts"

    artifact = json.loads(request(f"{route}/research")[1])
    assert artifact["text"] == source
    rendered = artifact["rendered"]
    assert "<h1>Heading</h1>" in rendered
    assert "<strong>Important</strong>" in rendered and "<table>" in rendered
    assert '<code class="language-python">' in rendered
    assert "<summary>Document metadata</summary>" in rendered and "&lt;example&gt;" in rendered
    assert "&lt;script&gt;" in rendered and "<script>" not in rendered
    assert "<img" not in rendered and 'href="javascript:' not in rendered
    assert 'href="https://example.com/"' in rendered
    diff = json.loads(request(f"{route}/diff")[1])
    assert diff["text"] == "+**not markdown**\n" and "rendered" not in diff
    review = json.loads(request(f"{route}/review")[1])
    assert json.loads(review["text"])["verdict"] == "Iterate"
    assert "<strong>Must fix</strong>" in review["rendered"]
    assert "&lt;reviewer&gt;" in review["rendered"] and "<script>" not in review["rendered"]


@pytest.mark.parametrize("linked_parent", [False, True])
def test_given_artifact_replaced_by_symlink_when_opening_then_access_is_refused(
    operator, tmp_path, monkeypatch, linked_parent
):
    dashboard, request = operator
    item = _queue_spec(dashboard)
    directory = dashboard.transcript(item.run_id).parent
    directory.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "research.md").write_text("Private", encoding="utf-8")
    if linked_parent:
        (directory / "linked").symlink_to(outside, target_is_directory=True)
        path = directory / "linked" / "research.md"
    else:
        path = directory / "research.md"
        path.symlink_to(outside / "research.md")
    monkeypatch.setattr(MissionControl, "artifact_file", lambda self, item, key: (path, "Research"))

    assert request(f"/api/runs/{item.run_id}/artifacts/research")[0] == 404


@pytest.mark.parametrize("cancelled", [False, True])
def test_given_blocked_or_cancelled_run_when_resubmitted_then_requires_new_budget(
    operator, monkeypatch, cancelled
):
    dashboard, request = operator
    item = _queue_spec(dashboard)
    csrf = {"csrf": dashboard.token}
    original = {**csrf, "run_id": item.run_id}
    if cancelled:
        assert request("/spec/cancel", original)[0] == 303
    else:
        _record_unsettled_call(
            RunLedger(item.run_id, directory=dashboard.backlog.directory), settled_unknown=True
        )
    repo = Mock(full_name=dashboard.repo)
    repo.get_branch.return_value = SimpleNamespace(commit=SimpleNamespace(sha="a" * 40))

    @contextmanager
    def spec_runner():
        yield SpecRun(dashboard.source, dashboard.backlog, repo, dashboard.base, BudgetConfig())

    monkeypatch.setattr(dashboard, "spec_runner", spec_runner)
    worker = Mock(return_value="started")
    monkeypatch.setattr(dashboard, "run_spec", worker)
    route = f"/api/runs/{item.run_id}"
    assert json.loads(request(route)[1])["resubmit"] is True
    assert request("/spec/resubmit", original)[0] == 303
    replacement = dashboard.backlog.replacement(item.run_id)
    assert replacement is not None
    assert replacement.run_id != item.run_id and replacement.retry_of == item.run_id
    assert (replacement.text, replacement.path, replacement.mode) == (
        item.text,
        item.path,
        item.mode,
    )
    assert replacement.base_sha == "a" * 40
    summary = json.loads(request(route)[1])
    assert summary["replacement"] == replacement.run_id and not summary["resubmit"]
    assert summary["status"] == ("cancelled" if cancelled else "superseded")
    assert request("/spec/resubmit", original)[0] == 303
    repo.get_branch.assert_called_once_with(dashboard.base)
    assert "Superseded by" in request()[1]
    assert request("/spec/enable", csrf)[0] == 303
    fields = {**csrf, "run_id": replacement.run_id, "quota": "1", "minutes": "120"}
    status, page, _ = request("/spec/run", fields)
    assert status == 400 and "Enter a new premium request budget" in page
    worker.assert_not_called()
    assert request("/spec/run", {**fields, "premium": "3"})[0] == 303
    dashboard.worker.submit(lambda: None).result(timeout=2)
    assert worker.call_args.args[1].max_premium_requests == 3


def test_given_worker_failure_when_polling_then_status_reports_the_run_error(operator, monkeypatch):
    dashboard, request = operator
    item = _queue_spec(dashboard)
    started = Event()
    finish = Event()

    def run_spec(run_id, budget):
        ledger = RunLedger(run_id, directory=dashboard.backlog.directory)
        ledger.record_spec_activity("step", "Running DAH RPI in Copilot")
        ledger.record_spec_activity("model", "reported-model")
        ledger.record_spec_activity("agent", "Started: <reviewer>")
        started.set()
        assert finish.wait(5)
        _record_unsettled_call(ledger, settled_unknown=True)
        raise PilotError("The SDK did not report premium-request usage.")

    monkeypatch.setattr(dashboard, "run_spec", run_spec)
    csrf = {"csrf": dashboard.token}
    fields = {**csrf, "run_id": item.run_id, "quota": "1", "minutes": "5"}

    try:
        assert request("/spec/enable", csrf)[0] == 303
        assert request("/spec/run", fields)[0] == 303
        assert started.wait(2)
        status, body, _ = request("/spec/cancel", {**csrf, "run_id": item.run_id})
        assert status == 400 and "active spec run" in body
        status, body, headers = request("/status")
        assert status == 200 and headers["Cache-Control"] == "no-store"
        assert headers["Content-Type"] == "application/json; charset=utf-8"
        assert json.loads(body)["spec"] == f"Run {item.run_id} is in progress."
        assert json.loads(body)["spec_run_id"] == item.run_id
        details = json.loads(body)["spec_details"]
        assert details["model"] == "reported-model"
        assert details["agent"] == "Started: <reviewer>"
        assert details["step"] == "Running DAH RPI in Copilot"
        assert details["blocker"] == ""
        assert "Started: &lt;reviewer&gt;" in request()[1]
    finally:
        finish.set()

    dashboard.worker.submit(lambda: None).result(timeout=2)
    _, body, _ = request("/status")
    status = json.loads(body)
    assert (
        status["spec"]
        == f"Run {item.run_id} stopped: The SDK did not report premium-request usage."
    )
    assert "unknown usage for premium requests" in status["spec_details"]["blocker"]
    assert "stopped" not in status["docs"]
    assert status["spec_stages"][0] == "blocked"

    assert request("/spec/cancel", {**csrf, "run_id": item.run_id})[0] == 303
    status = json.loads(request("/status")[1])
    assert status["spec"] == f"Spec run {item.run_id} cancelled."
    assert status["spec_stages"][0] == "cancelled"


def test_stage_view_follows_controller_steps_phase_and_publication(tmp_path):
    def stages(record):
        ledger = RunLedger("run", directory=tmp_path / str(len(list(tmp_path.iterdir()))))
        record(ledger)
        return _stage_view(ledger.restore())

    assert stages(lambda ledger: None) == (["pending"] * 8, "Not started.")
    plan, note = stages(lambda ledger: ledger.record_spec_activity("phase", "plan"))
    assert plan == ["done", "current"] + ["pending"] * 6 and note == "Agent reports phase: plan."
    testing, _ = stages(
        lambda ledger: ledger.record_spec_activity("step", "Running validation command")
    )
    assert testing.index("current") == 3

    def candidate(ledger, decision=None):
        ledger.record_checkpoint("candidate", json.dumps({"tree": "b" * 40}))
        ledger.record_checkpoint("review", json.dumps({"tree": "b" * 40}))
        if decision is not None:
            ledger.record_approval(action="publish_spec_draft", approved=decision, actor="owner")

    def reviewing(ledger):
        candidate(ledger)
        ledger.record_spec_activity("step", "Reviewing with dah-reviewer in Copilot")

    assert stages(reviewing)[0].index("current") == 4
    assert stages(candidate)[0].index("current") == 5
    denied, note = stages(lambda ledger: candidate(ledger, False))
    assert denied[5] == "blocked" and "denied" in note
    assert stages(lambda ledger: candidate(ledger, True))[0].index("current") == 6

    def published(ledger, step=None):
        candidate(ledger, True)
        ledger.record_pull_request("7")
        if step:
            ledger.record_spec_activity("step", step)

    human, note = stages(published)
    assert human[-1] == "pending" and human[-2] == "done" and "human-owned" in note
    merging = stages(lambda ledger: published(ledger, "Waiting for GitHub checks"))[0]
    assert merging.index("current") == 7

    def merged(ledger):
        published(ledger)
        ledger.record_checkpoint("merged", "c" * 40)

    assert stages(merged) == (["done"] * 8, "PR #7 merged.")


def test_spec_card_shows_stage_graph_and_escaped_conversation_by_phase(operator):
    dashboard, request = operator
    item = _queue_spec(dashboard)
    RunLedger(item.run_id, directory=dashboard.backlog.directory).record_spec_activity(
        "phase", "implement"
    )
    dashboard.jobs[SPEC_LANE] = (item.run_id, dashboard.worker.submit(lambda: "Running."))
    transcript = dashboard.transcript(item.run_id)
    transcript.parent.mkdir(parents=True)
    lines = [
        {"phase": "", "type": "user.message", "title": "Controller prompt", "text": "go"},
        {
            "phase": "implement",
            "type": "tool.execution_start",
            "title": "Tool call: <bash>",
            "text": "<script>x</script>",
        },
    ]
    transcript.write_text(
        "".join(json.dumps(line) + "\n" for line in lines) + "{partial", encoding="utf-8"
    )

    page = request()[1]
    assert f'id="spec-stage-2-{item.run_id}" data-state="current" aria-current="step"' in page
    assert "Session start (phase not reported) · 1 events" in page
    assert "Implement · 1 events" in page and "Tool call: &lt;bash&gt;" in page
    assert "<script>x</script>" not in page and "2 conversation events" in page
    status = json.loads(request("/status")[1])
    assert status["spec_stages"][:3] == ["done", "done", "current"]


def test_spec_picker_previews_target_markdown_and_rejects_outside_paths(operator):
    dashboard, request = operator
    subprocess.run(("git", "init", "-q", str(dashboard.source)), check=True)
    spec = dashboard.source / "specs/feat/prd.md"
    spec.parent.mkdir(parents=True)
    spec.write_text("# <Feature>\n", encoding="utf-8")
    (dashboard.source / "app.py").write_text("", encoding="utf-8")

    page = request("/?" + urlencode({"preview": "specs/feat/prd.md"}))[1]
    assert '<option value="specs/feat/prd.md" selected>' in page
    assert "<pre># &lt;Feature&gt;\n</pre>" in page
    assert 'name="spec" list="spec-files" value="specs/feat/prd.md"' in page
    assert '<textarea name="allowed"' in page and "</textarea>" in page
    (dashboard.source / "src").mkdir()
    (dashboard.source / "src/main.js").write_text("", encoding="utf-8")
    (dashboard.source / "package.json").write_text(
        '{"scripts": {"test": "node --test"}}', encoding="utf-8"
    )
    page = request("/classic")[1]
    assert 'placeholder="src/**&#10;tests/**">src/**</textarea>' in page
    assert 'name="command" value="npm test"' in page
    assert "package.json scripts.test: node --test" in page
    for bad in ("../outside.md", "app.py"):
        page = request("/?" + urlencode({"preview": bad}))[1]
        assert f"Cannot preview {bad}" in page and "Preview ·" not in page


def test_queue_and_start_schedules_spec_run_only_when_spec_runs_are_allowed(operator, monkeypatch):
    dashboard, request = operator
    item = _queue_spec(dashboard)
    runner = Mock()
    runner.enqueue.return_value = item

    @contextmanager
    def use_runner(budget=None):
        yield runner

    budgets = []
    monkeypatch.setattr(dashboard, "spec_runner", use_runner)
    monkeypatch.setattr(dashboard, "run_spec", lambda run_id, budget: budgets.append(run_id))
    fields = {"csrf": dashboard.token, "spec": "specs/feat/prd.md", "mode": "human"}
    fields |= {"allowed": "src/**", "command": "pytest -q", "start": "1"}
    fields |= {"minutes": "30", "premium": "5"}

    status, error, _ = request("/spec/enqueue", fields)
    assert status == 400 and "Spec runs are paused" in error
    runner.enqueue.assert_not_called()

    dashboard.backlog.set_enabled(True, repo=dashboard.spec_switch)
    status, _, headers = request("/spec/enqueue", fields)
    assert status == 303 and headers["Location"] == "/classic#spec-runs"
    dashboard.worker.submit(lambda: None).result(timeout=2)
    assert budgets == [item.run_id]


def test_given_ledger_when_opening_fresh_dashboard_then_page_shows_recorded_attempts(operator):
    dashboard, request = operator
    item = _queue_spec(dashboard)

    assert "No execution recorded." in request()[1]
    ledger = RunLedger(item.run_id, directory=dashboard.backlog.directory)
    ledger.record_iteration_start()

    page = request()[1]
    assert "No run started in this dashboard session." in page
    assert "Iterations started: 1. Agent calls recorded: 0." in page


def test_given_checkout_moved_when_polling_then_status_explains_how_to_reconnect(operator):
    dashboard, request = operator
    dashboard.source = dashboard.source / "missing-checkout"

    status, body, _ = request("/status")
    assert status == 409
    assert "Restart with --path" in json.loads(body)["error"]


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js to run the page script")
def test_status_poll_updates_the_spec_evidence_line():
    harness = """
var window = {location: {origin: "http://127.0.0.1:1"}};
var elements = Object.fromEntries(["live-status", "spec-activity", "docs-activity"]
    .map((id) => [id, {textContent: ""}]));
elements["spec-evidence-r1"] = {textContent: "No execution recorded."};
var document = {getElementById: (id) => elements[id] ?? null};
var statuses = [1, 2].map((calls) => ({spec: "", docs: "", spec_run_id: "r1",
    spec_details: {evidence: `Iterations started: 1. Agent calls recorded: ${calls}.`}}));
var seen = [];
globalThis.fetch = async () => ({ok: true, status: 200, json: async () => statuses[seen.length]});
globalThis.setTimeout = (next) => {
    seen.push(elements["spec-evidence-r1"].textContent);
    if (seen.length < statuses.length) next(); else console.log(JSON.stringify(seen));
};
"""
    result = subprocess.run(
        ["node", "-e", harness + _STATUS_SCRIPT],
        capture_output=True,
        text=True,
        timeout=10,
        check=True,
    )
    assert json.loads(result.stdout) == [
        "Iterations started: 1. Agent calls recorded: 1.",
        "Iterations started: 1. Agent calls recorded: 2.",
    ]


def test_github_permission_failure_names_the_missing_token_grants(operator):
    dashboard, _ = operator
    item = _queue_spec(dashboard)

    def refuse():
        raise GithubException(403, {"message": "Resource not accessible by personal access token"})

    dashboard.jobs[SPEC_LANE] = (item.run_id, dashboard.worker.submit(refuse))
    dashboard.worker.submit(lambda: None).result(timeout=2)
    assert dashboard.activity(SPEC_LANE) == (
        f"Run {item.run_id} stopped: GitHub returned HTTP 403 (Resource not accessible by"
        " personal access token). The GitHub token cannot write to this repository: grant it"
        " Contents and Pull requests read and write, then select Start / resume."
    )

    def throttle():
        raise GithubException(403, {"message": "API rate limit exceeded for user."})

    dashboard.jobs[SPEC_LANE] = (item.run_id, dashboard.worker.submit(throttle))
    dashboard.worker.submit(lambda: None).result(timeout=2)
    assert dashboard.activity(SPEC_LANE) == (
        f"Run {item.run_id} stopped: GitHub returned HTTP 403 (API rate limit exceeded for user.)."
    )


def test_spec_form_offers_installed_plugin_agents_and_posts_flow_options(operator, monkeypatch):
    dashboard, request = operator
    plugin = SimpleNamespace(
        name="disciplined-ai-harness",
        root=Path("/plugins/dah"),
        agent_names=("dah-reviewer", "dah-rpi"),
    )
    monkeypatch.setattr(dashboard, "plugins", lambda: [plugin])
    dashboard.models = ["gpt-5"]
    page = request()[1]
    assert '<option value="/plugins/dah::dah-rpi" selected>dah-rpi</option>' in page
    assert "<option selected>dah-reviewer</option>" in page
    assert '<option value="gpt-5">' in page and 'name="auto_merge"' in page

    runner = Mock()

    @contextmanager
    def use_runner(budget=None):
        yield runner

    monkeypatch.setattr(dashboard, "spec_runner", use_runner)
    fields = {"csrf": dashboard.token, "spec": "specs/feat/prd.md", "mode": "autonomous"}
    fields |= {"allowed": "src/**", "command": "pytest -q", "agent": "/plugins/dah::dah-rpi"}
    fields |= {"model": "gpt-5", "auto_review": "1", "reviewer": "dah-reviewer", "auto_merge": "1"}
    assert request("/spec/enqueue", fields)[0] == 303
    options = runner.enqueue.call_args.kwargs
    assert (options["plugin"], options["agent"], options["model"]) == (
        "/plugins/dah",
        "dah-rpi",
        "gpt-5",
    )
    assert options["auto_review"] and options["auto_merge"] and not options["require_code"]


def test_prompt_form_posts_prompt_spec_agent_and_spec_gate(operator, monkeypatch):
    dashboard, request = operator
    plugin = SimpleNamespace(
        name="dah", root=Path("/plugins/dah"), agent_names=("dah-prd-builder", "dah-rpi")
    )
    monkeypatch.setattr(dashboard, "plugins", lambda: [plugin])
    page = request()[1]
    assert 'name="prompt"' in page and "<option selected>dah-prd-builder</option>" in page
    assert page.count('id="spec-models"') == 1

    runner = Mock()

    @contextmanager
    def use_runner(budget=None):
        yield runner

    monkeypatch.setattr(dashboard, "spec_runner", use_runner)
    fields = {"csrf": dashboard.token, "prompt": "Add dark mode", "slug": "dark-mode"}
    fields |= {"spec_agent": "dah-prd-builder", "approve_spec": "1", "mode": "human"}
    fields |= {"allowed": "src/**", "command": "pytest -q", "agent": "/plugins/dah::dah-rpi"}
    form = page[page.index('name="prompt"') :]
    form = form[: form.index("</form>")]
    names = set(re.findall(r'name="([a-z_]+)"', form)) | {"csrf"}
    fields |= {name: fields.get(name, "1") for name in names - {"start"}}
    assert len(names) > 12  # the browser posts every field, including unticked defaults
    assert request("/spec/enqueue", fields)[0] == 303
    args, options = runner.enqueue.call_args
    assert args == ("dark-mode",) and options["prompt"] == "Add dark mode"
    assert options["spec_agent"] == "dah-prd-builder" and options["approve_spec"]


def test_prompt_run_shows_spec_stage_and_spec_decision(operator, monkeypatch):
    dashboard, request = operator
    text = json.dumps(
        {
            "spec": "",
            "allowed_paths": ["src/**"],
            "test_command": ["pytest"],
            "prompt": "Add <b>dark</b> mode",
        }
    )
    item = dashboard.backlog.enqueue(
        dashboard.repo,
        text,
        lane=SPEC_LANE,
        path="specs/dark-mode/prd.md",
        mode="human",
        base=dashboard.base,
        base_sha="a" * 40,
    )
    ledger = RunLedger(item.run_id, directory=dashboard.backlog.directory)
    ledger.record_spec_activity("step", "Writing spec with dah-prd-builder in Copilot")
    assert _stage_view(ledger.restore(), generated=True)[0][:2] == ["current", "pending"]
    ledger.record_checkpoint("generated_spec", "t" * 40)
    ledger.record_checkpoint("spec_approval_pending", "t" * 40)
    states, note = _stage_view(ledger.restore(), generated=True)
    assert states == ["current"] + ["pending"] * 8 and "spec approval" in note

    page = request()[1]
    assert f'id="spec-stage-0-{item.run_id}" data-state="current"' in page
    assert "Approve spec" in page and "Add &lt;b&gt;dark&lt;/b&gt; mode" in page
    runner = Mock()

    @contextmanager
    def use_runner(budget=None):
        yield runner

    monkeypatch.setattr(dashboard, "spec_runner", use_runner)
    fields = {"csrf": dashboard.token, "run_id": item.run_id, "tree": "t" * 40}
    fields |= {"decision": "approve", "stage": "spec"}
    assert request("/spec/decide", fields)[0] == 303
    runner.approve_spec.assert_called_once_with(item.run_id, "t" * 40, approved=True)
    runner.approve.assert_not_called()

    ledger.record_approval(action="implement_generated_spec", approved=True, actor="me")
    assert _stage_view(ledger.restore(), generated=True)[0][:2] == ["done", "current"]


@pytest.mark.parametrize("timeout", [0, 86401, "60", True])
def test_invalid_saved_timeout_is_isolated_from_dashboard_overviews(operator, timeout):
    dashboard, request = operator
    valid = _queue_spec(dashboard)
    invalid = dashboard.backlog.enqueue(
        dashboard.repo,
        json.dumps(
            {
                "spec": "",
                "prompt": "Make a feature",
                "allowed_paths": ["src/**"],
                "test_command": ["pytest"],
                "test_timeout_seconds": timeout,
            }
        ),
        lane=SPEC_LANE,
        path="specs/invalid/prd.md",
        base=dashboard.base,
    )

    assert not _generated(invalid)
    status, page, _ = request()
    assert status == 200
    assert f"Cannot read run {invalid.run_id}" in page
    assert "test_timeout_seconds" in page
    assert valid.run_id in page

    status, body, _ = request("/api/overview")
    assert status == 200
    runs = {run["id"]: run for run in json.loads(body)["runs"]}
    assert set(runs) == {valid.run_id, invalid.run_id}
    assert runs[invalid.run_id]["status"] == "failed"
    assert runs[invalid.run_id]["attention"]
    assert "test_timeout_seconds" in runs[invalid.run_id]["reason"]
    assert runs[valid.run_id]["status"] == "queued"


def test_given_saved_spec_gate_when_opening_mission_control_then_exposes_review_evidence(
    operator, monkeypatch
):
    dashboard, request = operator
    item = dashboard.backlog.enqueue(
        dashboard.repo,
        json.dumps(
            {
                "spec": "",
                "prompt": "Make <em>dark</em> mode",
                "allowed_paths": ["src/**"],
                "test_command": ["pytest"],
            }
        ),
        lane=SPEC_LANE,
        path="specs/dark-mode/prd.md",
        base=dashboard.base,
    )
    other = dashboard.backlog.enqueue(
        dashboard.repo,
        item.text,
        lane=SPEC_LANE,
        path=item.path,
        base="other-branch",
    )
    ledger = RunLedger(item.run_id, directory=dashboard.backlog.directory)
    for checkpoint in ("generated_spec", "spec_approval_pending"):
        ledger.record_checkpoint(checkpoint, "a" * 40)
    directory = dashboard.transcript(item.run_id).parent
    directory.mkdir(parents=True)
    (directory / "generated-spec.md").write_text("# Dark mode", encoding="utf-8")
    dashboard.transcript(item.run_id).write_text(
        '{"type":"subagent.started","title":"Started: researcher","phase":"research"}\n',
        encoding="utf-8",
    )

    assert "mission-control.js" in request("/")[1]
    assert request("/api/overview", auth=False)[0] == 401
    assert request("/api/overview", Host="other.example")[0] == 403
    runs = json.loads(request("/api/overview")[1])["runs"]
    assert [run["id"] for run in runs] == [item.run_id]
    assert runs[0]["status"] == "awaiting_spec" and runs[0]["attention"] and not runs[0]["resume"]
    route = f"/api/runs/{item.run_id}"
    data = json.loads(request(route)[1])
    assert data["approval"] == {"stage": "spec", "tree": "a" * 40}
    assert data["events"][0]["type"] == "subagent.started"
    assert json.loads(request(f"{route}/artifacts/spec")[1])["text"] == "# Dark mode"
    assert request(f"/api/runs/{other.run_id}/artifacts/spec")[0] == 404
    assert request(f"{route}/artifacts/.env")[0] == 404
    (directory / "candidate.patch").symlink_to(directory / "generated-spec.md")
    assert request(f"{route}/artifacts/diff")[0] == 404

    runner = Mock()

    @contextmanager
    def use_runner():
        yield runner

    monkeypatch.setattr(dashboard, "spec_runner", use_runner)
    decision = {"run_id": item.run_id, "tree": "a" * 40, "decision": "approve", "stage": "spec"}
    assert request("/api/spec/decide", {**decision, "csrf": "wrong"})[0] == 403
    authorized = {**decision, "csrf": dashboard.token}
    assert request("/api/spec/decide", authorized, Origin="http://other.example")[0] == 403
    assert request("/api/spec/decide", authorized)[0] == 200
    runner.approve_spec.assert_called_once_with(item.run_id, "a" * 40, approved=True)


def test_given_failed_attempt_when_dashboard_reopens_then_keeps_reason_and_recovery(
    operator, monkeypatch
):
    dashboard, request = operator
    item = _queue_spec(dashboard)
    later = _queue_spec(dashboard, "specs/later/prd.md")
    started, release = Event(), Event()

    def stop_run(run_id, budget):
        started.set()
        assert release.wait(5)
        raise PilotError("Base branch advanced; enqueue the spec again")

    monkeypatch.setattr(dashboard, "run_spec", stop_run)
    fields = {
        "csrf": dashboard.token,
        "run_id": item.run_id,
        "quota": "1",
        "minutes": "13",
        "premium": "9",
    }
    try:
        assert request("/api/spec/enable", fields)[0] == 200
        assert request("/api/spec/run", fields)[0] == 200
        assert started.wait(2)
        runs = json.loads(request("/api/overview")[1])["runs"]
        assert [(run["id"], run["status"]) for run in runs] == [
            (later.run_id, "queued"),
            (item.run_id, "running"),
        ]
    finally:
        release.set()
    dashboard.worker.submit(lambda: None).result(timeout=2)

    reopened = Dashboard(
        dashboard.source, Backlog(dashboard.backlog.directory), dashboard.repo, dashboard.base
    )
    try:
        run = MissionControl(reopened).run(item.run_id)
        assert run["status"] == "blocked" and run["attention"]
        assert "Base branch advanced" in run["reason"] and run["new_run"] and not run["resume"]
        assert run["budget"]["limit"] == {"quota": 1, "minutes": 13, "premium": 9, "file_mib": 1}
    finally:
        reopened.worker.shutdown()


def test_given_prompt_and_limits_when_queued_via_api_then_preserves_operator_choices(
    operator, monkeypatch
):
    dashboard, request = operator
    item = dashboard.backlog.enqueue(
        dashboard.repo,
        '{"spec":"","prompt":"Build a widget","allowed_paths":["src/**"],'
        '"test_command":["pytest"]}',
        lane=SPEC_LANE,
        path="specs/widget/prd.md",
        base=dashboard.base,
    )
    runner = Mock()
    runner.enqueue.return_value = item

    @contextmanager
    def use_runner(budget=None):
        yield runner

    monkeypatch.setattr(dashboard, "spec_runner", use_runner)
    fields = {
        "csrf": dashboard.token,
        "prompt": "Build a widget",
        "slug": "widget",
        "allowed": "src/**",
        "command": "pytest",
        "mode": "human",
        "approve_spec": "1",
        "quota": "0",
        "minutes": "12",
        "premium": "8",
        "file_mib": "11",
        "agent": "/plugins/dah::dah-rpi",
        "model": "chosen-model",
    }
    status, body, _ = request("/api/spec/enqueue", fields)
    assert status == 400 and "1 to 10 MiB" in json.loads(body)["error"]
    runner.enqueue.assert_not_called()
    fields["file_mib"] = "5"
    status, body, _ = request("/api/spec/enqueue", fields)
    assert status == 200 and json.loads(body)["id"] == item.run_id
    options = runner.enqueue.call_args.kwargs
    assert options["approve_spec"] and options["model"] == "chosen-model"
    run = json.loads(request(f"/api/runs/{item.run_id}")[1])
    assert run["status"] == "queued" and run["budget"]["limit"] == {
        "quota": 0,
        "minutes": 12,
        "premium": 8,
        "file_mib": 5,
    }


def test_given_auto_merge_preflight_when_policy_blocks_then_reports_without_writes(
    operator, monkeypatch
):
    dashboard, request = operator
    subprocess.run(("git", "init", "-q"), cwd=dashboard.source, check=True)
    subprocess.run(
        (
            "git",
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.com",
            "commit",
            "-qm",
            "base",
            "--allow-empty",
        ),
        cwd=dashboard.source,
        check=True,
    )
    head = subprocess.check_output(("git", "rev-parse", "HEAD"), cwd=dashboard.source, text=True)
    plugin = SimpleNamespace(
        name="DAH",
        root=Path("/plugins/dah"),
        agent_names=("dah-rpi", "dah-prd-builder", "dah-reviewer"),
    )
    monkeypatch.setattr(dashboard, "plugins", lambda: [plugin])
    runner = Mock()
    runner.repo.get_branch.return_value.commit.sha = head.strip()
    runner.merge_policy_blocker.return_value = "An approving GitHub review is required."

    @contextmanager
    def use_runner():
        yield runner

    monkeypatch.setattr(dashboard, "spec_runner", use_runner)
    status, body, _ = request(
        "/api/preflight",
        {
            "csrf": dashboard.token,
            "prompt": "Make a widget",
            "allowed": "src/**",
            "command": "does-not-exist",
            "agent": "/plugins/dah::dah-rpi",
            "mode": "autonomous",
            "auto_review": "1",
            "auto_merge": "1",
            "quota": "1",
            "minutes": "60",
            "premium": "9",
        },
    )
    checks = {check["name"]: check for check in json.loads(body)["checks"]}
    assert status == 200 and checks["Base"]["state"] == "passed"
    assert checks["Test command"]["state"] == "detected"
    assert checks["Merge policy"]["detail"] == "Autonomous runs never merge pull requests."
    assert checks["Merge policy"]["state"] == "failed"
    assert checks["GitHub write access"]["state"] == "unverified"
    runner.enqueue.assert_not_called()
    runner.run.assert_not_called()


def _file_blocked(dashboard: Dashboard, files: list[dict[str, object]]) -> WorkItem:
    item = _queue_spec(dashboard)
    attempt = dashboard.backlog.start_dashboard_attempt(
        item.run_id, quota=1, minutes=10, premium=5, file_mib=1
    )
    ledger = RunLedger(item.run_id, directory=dashboard.backlog.directory)
    ledger.record_file_check("a" * 40, 1024 * 1024, files)
    dashboard.backlog.finish_dashboard_attempt(
        item.run_id, attempt, code="file_size", message="1 changed file cannot be published"
    )
    return item


def test_given_resumed_budget_when_displayed_then_shows_effective_caps(operator):
    dashboard, request = operator
    item = _queue_spec(dashboard)
    ledger = RunLedger(item.run_id, directory=dashboard.backlog.directory)
    BudgetManager(
        BudgetConfig(max_premium_requests=2, max_runtime_minutes=1, max_pull_requests=1),
        ledger,
    )
    attempt = dashboard.backlog.start_dashboard_attempt(
        item.run_id, quota=3, minutes=120, premium=100, file_mib=2,
    )
    dashboard.backlog.finish_dashboard_attempt(
        item.run_id, attempt, code="max_premium_requests", message="Budget exhausted",
    )
    run = json.loads(request(f"/api/runs/{item.run_id}")[1])
    assert run["budget"]["limit"] == {
        "quota": 1, "minutes": 1, "premium": 2, "file_mib": 2,
    }


def test_given_size_blocked_run_then_lists_files_and_resumes_only_with_a_raised_limit(
    operator, monkeypatch
):
    dashboard, request = operator
    asset = "src/assets/model.glb"
    item = _file_blocked(dashboard, [{"path": asset, "bytes": 9656532, "type": "file"}])
    limits = []
    monkeypatch.setattr(
        dashboard, "run_spec", lambda run_id, budget: limits.append(budget.max_file_mib) or "ok"
    )
    assert request("/api/spec/enable", {"csrf": dashboard.token})[0] == 200

    run = json.loads(request(f"/api/runs/{item.run_id}")[1])
    assert run["status"] == "blocked"
    assert run["file_block"] == {
        "limit": 1024 * 1024,
        "files": [{"path": asset, "bytes": 9656532, "type": "file"}],
    }
    assert f"{asset} is 9.2 MiB" in run["reason"] and "1 MiB" in run["reason"]
    assert "Remove or shrink" in run["next_action"] and "to 10 MiB" in run["next_action"]
    assert not run["resume"] and run["raise_limit"] == {"file_mib": 10, "max": 10}

    fields = {"csrf": dashboard.token, "run_id": item.run_id, "quota": "1", "minutes": "10",
              "premium": "5"}
    status, body, _ = request("/api/spec/run", fields)
    assert status == 400 and "Raise the limit above 1 MiB" in body
    assert request("/api/spec/run", {**fields, "file_mib": "10"})[0] == 200
    dashboard.worker.submit(lambda: None).result(timeout=2)
    assert limits == [10]


def test_given_file_over_the_ceiling_or_irregular_then_no_raise_limit_is_offered(operator):
    dashboard, request = operator
    item = _file_blocked(
        dashboard,
        [
            {"path": "big.bin", "bytes": 10 * 1024 * 1024 + 1, "type": "file"},
            {"path": "link", "bytes": None, "type": "symlink"},
        ],
    )
    assert request("/api/spec/enable", {"csrf": dashboard.token})[0] == 200
    run = json.loads(request(f"/api/runs/{item.run_id}")[1])
    assert run["raise_limit"] is None and not run["resume"]
    assert "link is a symlink" in run["reason"]
    assert "regular files of at most 10 MiB" in run["next_action"]


def test_given_fusion_session_fails_then_run_names_fusion_and_shows_session_models(operator):
    from release_flow.dashboard_api import explain_failure
    from release_flow.spec_run import FusionUnavailableError

    dashboard, request = operator
    item = _queue_spec(dashboard)
    attempt = dashboard.backlog.start_dashboard_attempt(
        item.run_id, quota=1, minutes=10, premium=5
    )
    ledger = RunLedger(item.run_id, directory=dashboard.backlog.directory)
    ledger.record_spec_activity("requested_model:implement", "fusion:high")
    ledger.record_spec_activity("model:implement", "gpt-6-luna")
    code, message = explain_failure(
        FusionUnavailableError("Copilot Fusion (high) could not start this session")
    )
    dashboard.backlog.finish_dashboard_attempt(item.run_id, attempt, code=code, message=message)
    assert request("/api/spec/enable", {"csrf": dashboard.token})[0] == 200

    run = json.loads(request(f"/api/runs/{item.run_id}")[1])
    assert run["status"] == "blocked" and "Copilot Fusion" in run["reason"]
    assert "named model" in run["next_action"] and run["new_run"] and not run["resume"]
    assert run["sessions"] == [
        {"role": "implement", "chosen": "", "requested": "fusion:high", "confirmed": "gpt-6-luna"}
    ]


def test_new_run_setup_offers_fusion_tiers_and_account_models_defaulting_to_fusion_high(operator):
    dashboard, request = operator
    dashboard.models = [f"model-{index}" for index in range(25)]
    setup = json.loads(request("/api/setup")[1])
    assert [choice["value"] for choice in setup["fusion"]] == [
        "fusion:standard",
        "fusion:high",
        "fusion:max",
    ]
    assert setup["models"] == dashboard.models and setup["default_model"] == "fusion:high"

    dashboard.model = "gpt-6-luna"
    assert json.loads(request("/api/setup")[1])["default_model"] == "gpt-6-luna"
