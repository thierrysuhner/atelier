"""Step 39 through the API: *Explore* needs the running app; its findings are shown with
their recorded steps; with Docker, the Explorer's session is its own and its finding points
into it (a scripted model)."""

import asyncio

import pytest

from app.agents import explorer
from app.agents.explorer import Finding
from app.core.workspace import Workspace
from app.services import sessions
from app.tools.example import example_requirements
from tests.api.test_api_run import _wait_until_started, deployed  # noqa: F401 (fixture)
from tests.test_developer import calls
from tests.test_llm import managed
from tests.test_llm_openrouter import ScriptedProvider, answer
from tests.test_requirements_agent import MODEL
from tests.test_sandbox import needs_docker


def test_explore_needs_the_running_app(client, deployed):  # noqa: F811
    state = client.get("/api/projects/library/run").json()
    assert state["exploration"] is None
    assert (
        state["explore_refusal"] == "Start the app first: the Explorer uses the running software."
    )
    refused = client.post("/api/projects/library/run/explore")
    assert (
        refused.status_code == 409 and "Start the app first" in refused.json()["detail"]["message"]
    )


def test_the_last_exploration_is_shown_with_its_bug_reports(client, deployed):  # noqa: F811
    finding = Finding("F1", "server-error", "POST /loans answered 500", "UC-02", started=1.0,
                      ended=2.0, steps=["opened /books", "sent POST /loans"], session="S3",
                      first=4, last=9)  # fmt: skip
    explorer.save(Workspace.open("library"), "S3", [finding], ["UC-01", "UC-02"], 14)
    shown = client.get("/api/projects/library/run").json()["exploration"]
    assert shown["session"] == "S3" and shown["use_cases"] == ["UC-01", "UC-02"]
    (item,) = shown["findings"]
    assert item["reference"] == "@S3#4-9"
    assert item["bug_report"] == "Bug: @S3#4-9 — POST /loans answered 500"


@pytest.mark.docker
@needs_docker
def test_the_explorer_works_in_a_session_of_its_own(client, deployed, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(explorer, "MAX_USE_CASES", 1)
    use_case = deployed.read_design().use_cases[0]
    criterion = next(
        c.id
        for r in example_requirements().requirements
        if r.id in use_case.requirement_ids
        for c in r.acceptance_criteria
    )
    started = client.post("/api/projects/library/run/start", json={"settings": {"PORT": "8000"}})
    assert started.status_code == 202, started.text
    try:
        state = _wait_until_started(client)
        assert state["status"] == "running", state
        assert client.get("/api/projects/library/run").json()["explore_refusal"] is None
        developer_session = state["recording"]["session"]
        fake = ScriptedProvider({MODEL: [
            calls(("open", {"path": "/books"})),
            calls(("http", {"method": "GET", "path": "/no-such-page"})),
            calls(("report", {"criterion_id": criterion, "title": "A scripted finding",
                              "expected": "x", "actual": "y"})),
            calls(("done", {"summary": "Tried it."})),
            answer("done"),
        ]})  # fmt: skip
        ws = Workspace.open("library")
        reply = asyncio.run(explorer.explore(ws, lambda text: None, managed(fake, tmp_path)))
        assert "found 1 problem(s)" in reply.text, reply.text
        result = explorer.last_exploration(ws)
        session = result["session"]
        assert session != developer_session and result["steps"] >= 2
        (finding,) = result["findings"]
        assert finding["reference"].startswith(f"@{session}#"), finding
        listed = {s["id"]: s for s in sessions.listing(ws)}
        assert listed[session]["by"] == "Explorer"
        recorded = sessions.transcript(ws, session, finding["first"], finding["last"])
        assert "what Explorer did" in recorded and "GET /no-such-page → 404" in recorded
        # Afterwards the developer has a session again (a new one).
        now = client.get("/api/projects/library/run").json()["recording"]["session"]
        assert now not in (developer_session, session)
    finally:
        client.post("/api/projects/library/run/stop")
