"""Step 63 through the API: the ticket board, and Start, which hands a ticket to the
Consistency Keeper. Agents are fake jobs; the rules around them are real."""

import pytest

from app.core import change as plans
from tests.api.conftest import wait
from tests.api.test_api_projects import create
from tests.test_drift import maintenance_project

BOARD = "/api/projects/library/tickets"


@pytest.fixture
def ws(monkeypatch):
    """The example with everything approved, in the maintenance phase."""
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    return maintenance_project()


def _add(client, **fields):
    answer = client.post(BOARD, json={"title": "Late fees are wrong", **fields})
    assert answer.status_code == 200, answer.text
    return answer.json()["ticket"]


def _message(answer) -> str:
    return answer.json()["detail"]["message"]


def test_tickets_are_added_changed_moved_and_removed(client, ws):
    assert client.get(BOARD).json()["tickets"] == []
    ticket = _add(client, description="Day 15 costs 0.", kind="bug_report", priority="high")
    assert ticket["id"] == "T-001" and ticket["column"] == "backlog"
    assert client.post(BOARD, json={"title": "x", "kind": "idea"}).status_code == 422
    assert client.post(BOARD, json={"title": "   "}).status_code == 400
    changed = client.put(f"{BOARD}/T-001", json={"column": "todo", "priority": "low"}).json()
    assert changed["ticket"]["column"] == "todo" and changed["ticket"]["priority"] == "low"
    assert client.put(f"{BOARD}/T-001", json={"column": "in_progress"}).status_code == 422
    assert client.put(f"{BOARD}/T-009", json={"title": "B"}).status_code == 404
    board = client.get(BOARD).json()
    assert [t["id"] for t in board["tickets"]] == ["T-001"]
    assert board["kinds"]["bug_report"] == "Bug report" and board["why_not_start"] is None
    assert client.delete(f"{BOARD}/T-001").status_code == 200
    assert client.get(BOARD).json()["tickets"] == []


def test_start_hands_the_ticket_to_the_consistency_keeper(client, ws, jobs):
    _add(client, description="Day 15 costs 0.", kind="bug_report")
    started = client.post(f"{BOARD}/T-001/start")
    assert (
        started.status_code == 202
        and started.json()["job"]["label"] == "Planning the change for T-001"
    )
    wait(client, "library")
    agent, announcement, kwargs = jobs.started[-1]
    assert agent == "Consistency Keeper" and "ticket T-001" in announcement
    assert kwargs["message"] == "Bug report (T-001): Late fees are wrong\n\nDay 15 costs 0."
    # The fake Keeper planned nothing: the ticket is back in To do and says why.
    (ticket,) = client.get(BOARD).json()["tickets"]
    assert ticket["column"] == "todo" and "No change came of it" in ticket["note"]


def test_while_a_change_runs_no_ticket_starts(client, ws, jobs):
    """One change at a time (step 17): a change from the chat, not from a ticket, runs."""
    _add(client)
    plans.save(ws, {"id": "C-001", "request": "Rename members to readers.",
                    "kind": "change_request", "summary": "Readers", "status": "running",
                    "steps": []})  # fmt: skip
    board = client.get(BOARD).json()
    assert board["tickets"][0]["column"] == "backlog"  # not the ticket's change
    assert "Change C-001 is in progress" in board["why_not_start"]
    refused = client.post(f"{BOARD}/T-001/start")
    assert refused.status_code == 409 and "one change at a time" in _message(refused)
    assert jobs.started == []


def test_a_ticket_in_progress_stays_with_its_change(client, ws, jobs):
    _add(client)
    assert client.post(f"{BOARD}/T-001/start").status_code == 202
    wait(client, "library")
    plans.save(ws, {"id": "C-001", "request": "Change request (T-001): Late fees are wrong",
                    "kind": "change_request", "summary": "Late fees", "status": "running",
                    "steps": []})  # fmt: skip
    (ticket,) = client.get(BOARD).json()["tickets"]
    assert ticket["column"] == "in_progress" and ticket["change_status"] == "running"
    assert client.put(f"{BOARD}/T-001", json={"column": "done"}).status_code == 409
    assert client.delete(f"{BOARD}/T-001").status_code == 409
    assert client.post(f"{BOARD}/T-001/start").status_code == 409


def test_before_the_code_phase_tickets_are_only_collected(client, jobs):
    create(client)
    answer = client.post("/api/projects/demo/tickets", json={"title": "Dark mode"})
    assert answer.status_code == 200
    assert (
        "from the code phase on" in client.get("/api/projects/demo/tickets").json()["why_not_start"]
    )
    refused = client.post("/api/projects/demo/tickets/T-001/start")
    assert refused.status_code == 409 and "from the code phase on" in _message(refused)
    assert jobs.started == []


def test_a_damaged_tickets_file_is_said_and_refused(client, ws):
    """Review of PR #26: the board says why it is empty, and no write loses the tickets."""
    _add(client)
    path = ws.root / ".proposals" / "tickets.json"
    path.write_text("not json")
    board = client.get(BOARD).json()
    assert board["tickets"] == [] and "can't be read" in board["problem"]
    refused = client.post(BOARD, json={"title": "Another"})
    assert refused.status_code == 409 and "nothing was changed" in _message(refused)
    assert path.read_text() == "not json"
