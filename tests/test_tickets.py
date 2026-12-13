"""Step 63: tickets on a Kanban board, and how a started ticket follows its change."""

import pytest

from app.core import change as plans
from app.core import tickets
from app.core.workspace import Workspace


@pytest.fixture
def ws() -> Workspace:
    return Workspace.create("board", description="A small library.")


def _column(ws, ticket_id, planning=None):
    return tickets.shown_as(ws, ticket_id, planning)["column"]


def _change(ws, ticket, status="planned"):
    """The change the Consistency Keeper planned for a started ticket."""
    return plans.save(
        ws,
        {
            "id": ticket["change"],
            "request": tickets.request_of(ticket),
            "kind": "bug_report",
            "summary": "Late fees",
            "status": status,
            "steps": [],
        },
    )


def _logged(ws, change_id, request, stopped=False):
    """A change in CHANGELOG.md, written as a finished or stopped change writes it."""
    change = {"id": change_id, "request": request, "kind": "bug_report", "summary": "Late fees",
              "status": "stopped" if stopped else "done", "steps": []}  # fmt: skip
    plans.write_changelog(ws, plans.summary_entry(ws, change, None, None))


def test_tickets_get_their_own_numbers_and_are_sorted_by_priority(ws):
    first = tickets.create(ws, "Late fees  are wrong ", kind="bug_report", priority="low")
    second = tickets.create(ws, "Export loans as CSV", "For the yearly report.", priority="high")
    assert (first["id"], second["id"]) == ("T-001", "T-002")
    assert first["title"] == "Late fees are wrong" and first["column"] == "backlog"
    assert [t["id"] for t in tickets.board(ws)] == ["T-002", "T-001"]
    tickets.delete(ws, "T-002")
    assert tickets.create(ws, "Another")["id"] == "T-003"  # never reused


def test_what_a_ticket_may_say(ws):
    with pytest.raises(tickets.TicketError, match="needs a title"):
        tickets.create(ws, "   ")
    with pytest.raises(tickets.TicketError, match="at most 120"):
        tickets.create(ws, "x" * 121)
    with pytest.raises(tickets.TicketError, match="The kind"):
        tickets.create(ws, "A", kind="idea")
    with pytest.raises(tickets.TicketError, match="column"):
        tickets.create(ws, "A", column="in_progress")
    tickets.create(ws, "A")
    with pytest.raises(tickets.TicketError, match="Start T-001"):
        tickets.update(ws, "T-001", column="in_progress")
    with pytest.raises(tickets.TicketError, match="no ticket T-009") as missing:
        tickets.update(ws, "T-009", title="B")
    assert missing.value.status == 404


def test_the_keeper_gets_the_kind_the_id_the_title_and_the_text(ws):
    ticket = tickets.create(ws, "Late fees are wrong", "Day 15 costs 0.", kind="bug_report")
    assert (
        tickets.request_of(ticket) == "Bug report (T-001): Late fees are wrong\n\nDay 15 costs 0."
    )
    assert tickets.request_of(tickets.create(ws, "CSV")) == "Change request (T-002): CSV"


def test_a_started_ticket_follows_its_change_until_it_is_finished(ws):
    tickets.create(ws, "Late fees are wrong", "Day 15 costs 0.", kind="bug_report")
    ticket = tickets.mark_started(ws, "T-001", plans.next_number(ws))
    assert ticket["change"] == "C-001"
    # its Start job runs: the Keeper is still planning
    assert _column(ws, "T-001", planning="T-001") == "in_progress"
    assert tickets.shown_as(ws, "T-001", "T-001")["change_status"] == "planning"
    _change(ws, ticket)
    shown = tickets.shown_as(ws, "T-001")
    assert shown["column"] == "in_progress" and shown["change_status"] == "planned"
    with pytest.raises(tickets.TicketError, match="in progress as change C-001"):
        tickets.update(ws, "T-001", column="done")
    with pytest.raises(tickets.TicketError, match="finish or end the change first"):
        tickets.delete(ws, "T-001")
    plans.clear(ws)
    _logged(ws, "C-001", tickets.request_of(ticket))
    shown = tickets.shown_as(ws, "T-001")
    assert shown["column"] == "done" and shown["note"] == "Done with change C-001."


def test_a_stopped_change_puts_its_ticket_back_to_do(ws):
    tickets.create(ws, "Late fees are wrong")
    ticket = tickets.mark_started(ws, "T-001", "C-001")
    _logged(ws, "C-001", tickets.request_of(ticket), stopped=True)
    shown = tickets.shown_as(ws, "T-001")
    assert shown["column"] == "todo" and "C-001 was stopped" in shown["note"]


def test_no_change_of_a_started_ticket_puts_it_back_to_do(ws):
    """The Keeper answered that nothing needs to change, or the plan was discarded."""
    tickets.create(ws, "Late fees are wrong")
    tickets.mark_started(ws, "T-001", "C-001")
    shown = tickets.shown_as(ws, "T-001")
    assert shown["column"] == "todo" and "No change came of it" in shown["note"]


def test_another_change_with_the_same_number_isnt_the_tickets(ws):
    """A discarded plan's number is given again: the request tells the changes apart."""
    tickets.create(ws, "Late fees are wrong")
    tickets.mark_started(ws, "T-001", "C-001")
    _logged(ws, "C-001", "Add an author field to books.")
    assert _column(ws, "T-001") == "todo"
    plans.save(ws, {"id": "C-001", "request": "Something else", "status": "planned", "steps": []})
    assert _column(ws, "T-001") == "todo"


def test_moved_by_hand_a_ticket_no_longer_follows_a_change(ws):
    tickets.create(ws, "Late fees are wrong")
    ticket = tickets.mark_started(ws, "T-001", "C-001")
    _logged(ws, "C-001", tickets.request_of(ticket))
    reopened = tickets.update(ws, "T-001", column="backlog")
    assert reopened["column"] == "backlog" and reopened["change"] is None
    closed = tickets.update(ws, "T-001", column="done")
    assert closed["column"] == "done" and closed["note"] == "Closed without a change."
    edited = tickets.update(ws, "T-001", title="Late fees", priority="high")
    assert (edited["title"], edited["priority"], edited["column"]) == ("Late fees", "high", "done")


def test_the_tickets_are_no_artefact(ws):
    """Runtime data next to the change plan: not committed, so History and Restore leave
    them alone."""
    head = ws.head()
    tickets.create(ws, "Late fees are wrong")
    ws._commit_all("Anything", author="developer")
    assert ws.head() == head


# ---------------------------------------------------------------- review of PR #26


def test_a_ticket_closed_after_its_change_was_stopped_says_so(ws):
    tickets.create(ws, "Late fees are wrong")
    ticket = tickets.mark_started(ws, "T-001", "C-001")
    _logged(ws, "C-001", tickets.request_of(ticket), stopped=True)
    assert "Start the ticket again" in tickets.shown_as(ws, "T-001")["note"]
    closed = tickets.update(ws, "T-001", column="done")
    assert closed["note"] == "Closed after change C-001 was stopped."


def test_only_its_own_start_job_shows_a_planless_ticket_in_progress(ws, monkeypatch):
    """Another job (the tests, say) doesn't make it look in progress, nor block editing."""
    from types import SimpleNamespace

    from app.core.jobs import JobRunner
    from app.services import tickets as service

    tickets.create(ws, "Late fees are wrong")
    tickets.mark_started(ws, "T-001", plans.next_number(ws))  # the Keeper asked back: no plan
    running = SimpleNamespace(busy=True, current=lambda: SimpleNamespace(label="Running the tests"))
    monkeypatch.setattr(JobRunner, "for_workspace", lambda root: running)
    assert service.planning_ticket(ws) is None
    assert _column(ws, "T-001", service.planning_ticket(ws)) == "todo"
    assert tickets.update(ws, "T-001", service.planning_ticket(ws), priority="high")
    running.current = lambda: SimpleNamespace(label=service.PLANNING + "T-001")
    assert service.planning_ticket(ws) == "T-001"
    assert _column(ws, "T-001", "T-001") == "in_progress"
    assert _column(ws, "T-001", "T-002") == "todo"


def test_a_ticket_counts_as_started_only_once_its_job_runs(ws, monkeypatch):
    """A Start the job runner refuses (another job came first) changes nothing."""
    import asyncio

    from app.agents import consistency
    from app.core.chat import Reply
    from app.services import tickets as service

    monkeypatch.setattr(service, "why_not_start", lambda ws: None)  # as in the code phase
    asked: list[str] = []

    def plan_job(ws, announcement, message):
        asked.append(message)
        return lambda progress: Reply("Consistency Keeper", "Planned.")

    monkeypatch.setattr(consistency, "plan_job", plan_job)
    tickets.create(ws, "Late fees are wrong")
    spec = service.start_job(ws, "T-001")
    assert spec.label == "Planning the change for T-001"
    assert tickets.shown_as(ws, "T-001")["change"] is None  # not submitted: nothing changed
    reply = asyncio.run(spec.function(lambda text: None))
    assert reply.text == "Planned." and asked == ["Change request (T-001): Late fees are wrong"]
    assert tickets.shown_as(ws, "T-001", "T-001")["change"] == "C-001"


def test_a_damaged_tickets_file_is_never_written_over(ws):
    tickets.create(ws, "Late fees are wrong")
    path = ws.root / ".proposals" / tickets.FILE
    path.write_text('{"next": 2, "tickets": [{"id": "T-001", ')  # cut off
    assert tickets.board(ws) == [] and "can't be read" in tickets.problem(ws)
    for change in (
        lambda: tickets.create(ws, "Another"),
        lambda: tickets.update(ws, "T-001", title="x"),
        lambda: tickets.delete(ws, "T-001"),
        lambda: tickets.mark_started(ws, "T-001", "C-001"),
    ):
        with pytest.raises(tickets.TicketError, match="nothing was changed"):
            change()
    assert path.read_text() == '{"next": 2, "tickets": [{"id": "T-001", '
