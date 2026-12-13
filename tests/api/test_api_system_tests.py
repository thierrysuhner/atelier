"""System tests (step 28) through the API."""

from app.agents import test_engineer
from app.core.workspace import Workspace
from tests.api.conftest import wait
from tests.api.test_api_projects import create
from tests.test_drift import maintenance_project
from tests.test_system_tests import system_run, with_system_tests


def test_a_project_without_a_design_has_none(client):
    create(client)
    assert client.get("/api/projects/demo/system-tests").json() is None


def test_they_are_written_run_and_accepted_through_the_api(client, monkeypatch):
    maintenance_project("library")
    state = client.get("/api/projects/library/system-tests").json()
    assert state["count"] == 0 and state["can_write"] and not state["can_run"]
    assert state["interface"] == [
        {"service": "app-server", "port": 8000, "variable": "SYSTEM_URL_APP_SERVER"}
    ]
    assert client.post("/api/projects/library/system-tests/run").status_code == 409
    assert client.post("/api/projects/library/system-tests/accept",
                       json={"reason": "x"}).status_code == 409  # fmt: skip

    asked = []

    def job(ws, announcement, developer_message=None):
        asked.append(developer_message)
        return lambda progress: with_system_tests(Workspace(ws.root), approve=False) and None

    monkeypatch.setattr(test_engineer, "system_test_job", job)
    started = client.post("/api/projects/library/system-tests/write",
                          json={"message": "also the error cases"})  # fmt: skip
    assert started.status_code == 202
    assert started.json()["job"]["label"] == "Writing the system tests"
    wait(client, "library")
    assert asked == ["also the error cases"]

    ran = []

    def run(ws):
        ran.append(1)
        from app.core import system_tests

        return system_tests.save_run(ws, system_run({"test_system_uc02_register_member": "failed"}))

    monkeypatch.setattr(test_engineer, "run_system_and_save", run)
    assert client.post("/api/projects/library/system-tests/run").status_code == 202
    wait(client, "library")
    state = client.get("/api/projects/library/system-tests").json()
    assert ran and state["count"] == 3 and state["run"]["current"]
    assert state["open"]["failures"] == [
        "tests/system/test_system_library.py::test_system_uc02_register_member"
    ]
    assert {r["use_case"] for r in state["run"]["tests"]} == {"UC-01", "UC-02", "UC-03"}
    refused = client.post("/api/projects/library/system-tests/accept", json={"reason": " "})
    assert refused.json()["notices"][0]["kind"] == "error"
    client.post("/api/projects/library/system-tests/accept", json={"reason": "Mail server."})
    state = client.get("/api/projects/library/system-tests").json()
    assert state["open"]["failures"] == [] and state["accepted"]["reason"] == "Mail server."


def test_failing_system_tests_have_a_fix_button(client, monkeypatch):
    """Found in the end-to-end check: nothing on the page said how to fix failing system
    tests ("Add system tests" did it, under another name)."""
    from app.core import system_tests

    ws = with_system_tests(Workspace(maintenance_project("library").root), approve=False)
    refused = client.post("/api/projects/library/system-tests/write", json={"fix": True})
    assert refused.status_code == 409  # nothing fails yet
    system_tests.save_run(ws, system_run({"test_system_uc02_register_member": "failed"}))
    state = client.get("/api/projects/library/system-tests").json()
    assert state["fixable"] and state["waiting"] is None
    asked = []

    def job(ws, announcement, developer_message=None):
        asked.append((announcement, developer_message))
        return lambda progress: None

    monkeypatch.setattr(test_engineer, "system_test_job", job)
    started = client.post("/api/projects/library/system-tests/write", json={"fix": True})
    assert started.json()["job"]["label"] == "Fixing the system tests"
    wait(client, "library")
    announcement, message = asked[0]
    assert "fixes the failing system tests" in announcement
    assert "test_system_uc02_register_member: assert 0 == 1" in message


def test_the_change_plan_s_system_test_buttons(client, monkeypatch):
    """Run and fix the system tests from the change plan: only when the plan says so."""
    from app.api.routes import change as routes
    from app.core import change as plans
    from app.services import change as change_service

    maintenance_project("library")
    monkeypatch.setattr(routes, "_next", lambda ws: plans.Action("approve", "Approve."))
    assert client.post("/api/projects/library/change/run-system-tests").status_code == 409
    assert client.post("/api/projects/library/change/fix-system-tests").status_code == 409
    assert client.post("/api/projects/library/change/write-system-tests").status_code == 409

    started = []

    def job(label):
        return lambda ws: change_service.JobSpec(label, lambda progress: started.append(label))

    monkeypatch.setattr(change_service, "system_tests_job", job("run"))
    monkeypatch.setattr(change_service, "fix_system_tests_job", job("fix"))
    monkeypatch.setattr(change_service, "state", lambda ws, busy: {"next": {}})
    run = plans.Action("run_system_tests", "Run the system tests.", artefact="deployment")
    monkeypatch.setattr(routes, "_next", lambda ws: run)
    assert client.post("/api/projects/library/change/run-system-tests").status_code == 202
    wait(client, "library")
    fix = plans.Action("fix_system_tests", "1 system test(s) fail.", artefact="deployment")
    monkeypatch.setattr(routes, "_next", lambda ws: fix)
    assert client.post("/api/projects/library/change/fix-system-tests").status_code == 202
    wait(client, "library")
    monkeypatch.setattr(change_service, "write_system_tests_job", job("write"))
    write = plans.Action("write_system_tests", "UC-02 has none.", artefact="deployment")
    monkeypatch.setattr(routes, "_next", lambda ws: write)
    assert client.post("/api/projects/library/change/write-system-tests").status_code == 202
    wait(client, "library")
    monkeypatch.setattr(routes, "_next", lambda ws: fix)
    assert started == ["run", "fix", "write"]
    monkeypatch.setattr(change_service, "state", lambda ws, busy: {"next": {"waiting_fix": True}})
    assert client.post("/api/projects/library/change/fix-system-tests").status_code == 409


def test_the_tests_buttons_are_refused_during_a_change(client):
    """Found in the review of PR #3: only the Code and Deployment tabs were blocked."""
    from app.core import change as plans
    from app.core import system_tests

    ws = with_system_tests(Workspace(maintenance_project("library").root), approve=False)
    system_tests.save_run(ws, system_run({"test_system_uc02_register_member": "failed"}))
    plans.save(ws, {"id": "C-009", "status": "stopped", "steps": []})
    for path, body in (
        ("system-tests/write", {}),
        ("system-tests/write", {"fix": True}),
        ("tests/explain", {"test": "tests/test_library.py::test_x"}),
        ("tests/inject-bug", {}),
    ):
        refused = client.post(f"/api/projects/library/{path}", json=body)
        assert refused.status_code == 409, path
        assert "C-009 is in progress" in refused.json()["detail"]["message"], path


def test_the_plan_asks_for_exactly_the_missing_tests(client, monkeypatch):
    from app.core import system_tests
    from app.services import change as change_service

    ws = with_system_tests(Workspace(maintenance_project("library").root), approve=False)
    system_tests.save_run(ws, system_run({"test_system_uc02_register_member": "skipped"}))
    asked = []
    monkeypatch.setattr(
        test_engineer, "system_test_job", lambda ws, text, developer_message: asked.append(
            developer_message))  # fmt: skip
    change_service.write_system_tests_job(ws)
    assert "UC-02 has no system test" in asked[0] and "UC-01" not in asked[0]
