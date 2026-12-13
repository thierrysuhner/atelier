"""Projects, the localhost guard, readable errors (R8), and the chat with its job (R12)."""

import json

import pytest

from app.api.routes import chat as chat_routes
from app.core.chat import ChatLog, Reply
from app.core.jobs import JobRunner
from app.core.workspace import Workspace
from tests.api.conftest import wait


def create(client, name="demo", description="A small to-do app."):
    response = client.post("/api/projects", json={"name": name, "description": description})
    assert response.status_code == 201, response.text
    return response.json()


# ---------------------------------------------------------------- projects


def test_a_project_is_created_listed_and_opened(client):
    created = create(client)
    assert created["notices"] == [{"kind": "success", "text": "Created demo."}]
    assert client.get("/api/projects").json() == ["demo"]
    summary = client.get("/api/projects/demo").json()
    assert summary["description"] == "A small to-do app."
    assert summary["phases"]["current"] == "requirements"
    assert summary["phases"]["artefacts"]["requirements"] == "none"
    assert summary["cost"]["spent_usd"] == 0 and summary["change"] is None


def test_a_project_needs_a_description_and_a_valid_name(client):
    empty = client.post("/api/projects", json={"name": "demo", "description": "  "})
    assert empty.status_code == 400
    assert empty.json()["detail"] == {"message": "Please describe the software you want.",
                                      "retryable": False}  # fmt: skip
    bad = client.post("/api/projects", json={"name": "Not Valid!", "description": "x"})
    assert bad.status_code == 400 and bad.json()["detail"]["message"]


def test_an_unknown_project_is_a_readable_404(client):
    response = client.get("/api/projects/nothing-here")
    assert response.status_code == 404
    assert set(response.json()["detail"]) == {"message", "retryable"}


def test_there_is_no_spending_cap(client):
    """Removed at the developer's request (2026-12-11): only what was spent is shown."""
    create(client)
    assert set(client.get("/api/projects/demo").json()["cost"]) == {"spent_usd", "message"}
    assert client.post("/api/projects/demo/cost/cap", json={"cap_usd": 12}).status_code in (
        404,
        405,
    )


# ---------------------------------------------------------------- the guard


@pytest.mark.parametrize(
    ("headers", "allowed"),
    [
        ({}, True),
        ({"origin": "http://localhost:5173"}, True),  # Vite's dev server
        ({"origin": "http://127.0.0.1:8000"}, True),  # the environment's own page
        ({"origin": "http://127.0.0.1:55123"}, False),  # the generated app, run (step 26)
        ({"origin": "https://evil.example"}, False),  # another site in the same browser
        ({"host": "evil.example"}, False),  # DNS rebinding
        ({"host": "127.0.0.1.evil.example:8000"}, False),
    ],
)
def test_only_this_computer_can_use_the_api(client, headers, allowed):
    response = client.get("/api/projects", headers=headers)
    assert (response.status_code == 200) is allowed, response.text
    if not allowed:
        assert response.status_code == 403


@pytest.mark.parametrize("path", [".env", ".git/config", "../outside.txt", "state.json",
                                  ".proposals/change.json", "/etc/passwd"])  # fmt: skip
def test_files_outside_the_artefacts_cannot_be_read(client, path):
    create(client)
    (Workspace.open("demo").root / ".env").write_text("SECRET=1\n")
    response = client.get("/api/projects/demo/files", params={"path": path})
    assert response.status_code == 403, response.text
    assert "SECRET" not in response.text


# ---------------------------------------------------------------- chat and job


@pytest.fixture
def answering(monkeypatch):
    """The Orchestrator's job, faked: it answers with the message it got."""
    from app.agents import orchestrator

    seen = []

    def chat_job(ws, message, context):
        seen.append((message, context))

        def run(progress):
            reply = Reply("Orchestrator", f"You said: {message}")
            ChatLog(ws.root).append("assistant", reply.text, agent=reply.agent, context=context)
            return reply

        return run

    monkeypatch.setattr(orchestrator, "chat_job", chat_job)
    return seen


def test_a_message_is_saved_answered_and_shown(client, answering):
    create(client)
    sent = client.post("/api/projects/demo/chat", json={"text": "Hello", "view": "design"})
    assert sent.status_code == 202 and sent.json()["job"]["label"] == "Answering your message"
    assert wait(client, "demo")["status"] == "done"
    messages = client.get("/api/projects/demo/chat").json()
    assert [(m["role"], m["text"]) for m in messages] == [
        ("developer", "Hello"),
        ("assistant", "You said: Hello"),
    ]
    assert answering == [("Hello", {"tab": "design"})]


def test_every_view_of_the_ui_may_send_a_message(client, answering):
    """Found in the 2026-12-09 run: the Refinement tab's chat got a 400 (step 47)."""
    import re
    from pathlib import Path

    phases = Path(__file__).parents[2] / "frontend" / "src" / "lib" / "phases.ts"
    declared = re.search(r"export type View =([^\n]*\n[^\n]*)", phases.read_text()).group(1)
    assert set(re.findall(r"'(\w+)'", declared)) == set(chat_routes.VIEWS)
    create(client)
    sent = client.post("/api/projects/demo/chat", json={"text": "Why?", "view": "refinement"})
    assert sent.status_code == 202, sent.text
    wait(client, "demo")
    assert answering == [("Why?", {"tab": "refinement"})]


def test_a_message_about_an_element_that_is_gone_goes_without_it(client, answering):
    create(client)
    sent = client.post(
        "/api/projects/demo/chat",
        json={"text": "Why?", "view": "design", "element": "class:Nothing"},
    )
    assert "doesn't exist anymore" in sent.json()["notices"][0]["text"]
    wait(client, "demo")
    assert answering == [("Why?", {"tab": "design"})]


def test_a_message_is_refused_while_a_job_runs_and_not_saved(client, answering):
    import threading

    create(client)
    root = Workspace.open("demo").root
    release = threading.Event()
    JobRunner.for_workspace(root).submit("Designing", lambda progress: release.wait(10))
    try:
        refused = client.post("/api/projects/demo/chat", json={"text": "Hello"})
        assert refused.status_code == 409
        detail = refused.json()["detail"]
        assert detail["retryable"] and "'Designing' is still running" in detail["message"]
        assert ChatLog(root).messages() == []  # nothing waits unanswered
        busy = client.post("/api/projects/demo/requirements/start")
        assert busy.status_code == 409
    finally:
        release.set()
    wait(client, "demo")


def test_a_failed_job_says_why_and_can_be_retried_or_dismissed(client):
    create(client)
    root = Workspace.open("demo").root
    attempts = []

    def flaky(progress):
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("network down")
        return "ok"

    JobRunner.for_workspace(root).submit("Designing", flaky)
    job = wait(client, "demo")
    assert job["status"] == "failed" and "network down" in job["error"]
    retried = client.post("/api/projects/demo/job/retry")
    assert retried.status_code == 202
    assert wait(client, "demo")["status"] == "done" and len(attempts) == 2
    assert client.post("/api/projects/demo/job/retry").status_code == 409  # nothing failed
    client.post("/api/projects/demo/job/dismiss")
    assert client.get("/api/projects/demo/job").json() is None


def test_events_report_the_job_and_every_change(client, monkeypatch):
    monkeypatch.setattr(chat_routes, "POLL_SECONDS", 0.05)
    create(client)
    root = Workspace.open("demo").root
    JobRunner.for_workspace(root).submit("Designing", lambda progress: "ok")
    JobRunner.for_workspace(root).wait(10)
    with client.stream("GET", "/api/projects/demo/events", params={"limit": 2}) as response:
        assert response.headers["content-type"].startswith("text/event-stream")
        text = "".join(response.iter_text())
    events = [
        (block.split("\n")[0].removeprefix("event: "),
         json.loads(block.split("\n")[1].removeprefix("data: ")))
        for block in text.strip().split("\n\n")
    ]  # fmt: skip
    assert events[0][0] == "job" and events[0][1]["status"] == "done"
    assert events[1][0] == "changed" and events[1][1]["first"] is True


def test_the_fingerprint_changes_with_an_edit_in_another_editor(client):
    from app.services.project import fingerprint

    create(client)
    ws = Workspace.open("demo")
    before = fingerprint(ws)
    assert fingerprint(ws) == before  # nothing changed
    (ws.root / "notes.txt").write_text("edited outside\n")
    assert fingerprint(ws) != before


def test_reading_a_view_is_not_a_change(client):
    """Found in the step 24 browser check: reading a view refreshes the status, which
    rewrote state.json, so every reload announced a change and caused the next one."""
    from app.services.project import fingerprint

    create(client)
    ws = Workspace.open("demo")
    before = fingerprint(ws)
    for path in ("", "/artefacts", "/requirements", "/code", "/tests", "/deployment", "/drift"):
        client.get(f"/api/projects/demo{path}")
    assert fingerprint(ws) == before


def test_the_page_is_asked_again_and_the_scripts_are_kept(tmp_path):
    """Found in the end-to-end check: after a rebuild the browser kept the old page, and with
    it the old UI. The page is revalidated; the scripts carry a hash in their names."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.main import SinglePageApp

    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<script src='/assets/index-abc.js'></script>")
    (tmp_path / "assets" / "index-abc.js").write_text("// ui")
    app = FastAPI()
    app.mount("/", SinglePageApp(directory=tmp_path, html=True), name="ui")
    client = TestClient(app)
    for page in ("/", "/projects/demo/tests"):
        assert client.get(page).headers["cache-control"] == "no-cache"
    assert "cache-control" not in client.get("/assets/index-abc.js").headers


def test_an_unexpected_error_answers_in_our_format():
    """Review of 2026-12-13 (M3): any other error answered a plain-text "Internal Server
    Error", which the UI showed as "Unexpected token 'I' … is not valid JSON"."""
    from fastapi.testclient import TestClient

    from app.api.main import create_app

    app = create_app()

    def boom():
        raise KeyError("S7")

    app.add_api_route("/api/boom", boom)
    with TestClient(app, base_url="http://127.0.0.1:8000", raise_server_exceptions=False) as c:
        answer = c.get("/api/boom")
    assert answer.status_code == 500
    detail = answer.json()["detail"]
    assert detail["message"] == "Something unexpected went wrong (KeyError: 'S7')."
    assert detail["retryable"] is True
