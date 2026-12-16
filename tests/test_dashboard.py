"""Verify the dashboard's local boundary and pilot wiring."""

import json
import subprocess
from contextlib import contextmanager
from http.client import HTTPConnection
from threading import Event, Thread
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import urlencode

import pytest

from release_flow.backlog import Backlog, WorkItem
from release_flow.config import BudgetConfig
from release_flow.dashboard import Dashboard, _stage_view, create_server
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

        def request(path="/", fields=None, *, auth=True, **headers):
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
        fields = {"csrf": dashboard.token, "run_id": item.run_id, "minutes": "5", "quota": "0"}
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


def _queue_spec(dashboard: Dashboard) -> WorkItem:
    request_text = json.dumps(
        {"spec": "<b>spec</b>", "allowed_paths": ["src/**"], "test_command": ["pytest", "-q"]}
    )
    return dashboard.backlog.enqueue(
        dashboard.repo, request_text, lane=SPEC_LANE, path="specs/feat/prd.md", base="main"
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
        assert status == 303 and headers["Location"] == "/#spec-runs"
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


def test_given_blocked_run_when_resubmitted_then_dashboard_requires_new_budget(
    operator, monkeypatch
):
    dashboard, request = operator
    item = _queue_spec(dashboard)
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
    csrf = {"csrf": dashboard.token}
    assert request("/spec/resubmit", {**csrf, "run_id": item.run_id})[0] == 303
    replacement = dashboard.backlog.replacement(item.run_id)
    assert replacement is not None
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


def test_stage_view_follows_controller_steps_phase_and_publication(tmp_path):
    def stages(record):
        ledger = RunLedger("run", directory=tmp_path / str(len(list(tmp_path.iterdir()))))
        record(ledger)
        return _stage_view(ledger.restore())

    assert stages(lambda ledger: None) == (["pending"] * 6, "Not started.")
    plan, note = stages(lambda ledger: ledger.record_spec_activity("phase", "plan"))
    assert plan == ["done", "current"] + ["pending"] * 4 and note == "DAH reports phase: plan."
    testing, _ = stages(
        lambda ledger: ledger.record_spec_activity("step", "Running validation command")
    )
    assert testing.index("current") == 3

    def candidate(ledger, decision=None):
        ledger.record_checkpoint("candidate", "b" * 40)
        if decision is not None:
            ledger.record_approval(action="publish_spec_draft", approved=decision, actor="owner")

    assert stages(candidate)[0].index("current") == 4
    denied, note = stages(lambda ledger: candidate(ledger, False))
    assert denied[4] == "blocked" and "denied" in note
    assert stages(lambda ledger: candidate(ledger, True))[0].index("current") == 5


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
    assert status == 303 and headers["Location"] == "/#spec-runs"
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
