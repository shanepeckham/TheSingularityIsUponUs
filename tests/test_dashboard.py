"""Verify the dashboard's local boundary and pilot wiring."""

from contextlib import contextmanager
from http.client import HTTPConnection
from threading import Event, Thread
from unittest.mock import Mock
from urllib.parse import urlencode

import pytest

from release_flow.backlog import Backlog
from release_flow.dashboard import Dashboard, create_server
from release_flow.ledger import RunLedger
from release_flow.pilot import LANE, PilotError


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
