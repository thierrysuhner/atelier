"""P7 tickets (step 63): a Kanban board of change requests, bug reports and new requirements."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.api.deps import ApiError, answer, project, refuse_while_busy, submit
from app.core import tickets
from app.services import Notice
from app.services import tickets as service

router = APIRouter(tags=["P7 tickets"])

Kind = Literal["change_request", "bug_report", "new_requirement"]
Priority = Literal["high", "medium", "low"]


class NewTicket(BaseModel):
    title: str = Field(min_length=1, max_length=tickets.TITLE_LIMIT * 2)
    description: str = Field("", max_length=tickets.TEXT_LIMIT * 2)
    kind: Kind = "change_request"
    priority: Priority = "medium"
    column: Literal["backlog", "todo"] = "backlog"


class TicketChange(BaseModel):
    title: str | None = Field(None, max_length=tickets.TITLE_LIMIT * 2)
    description: str | None = Field(None, max_length=tickets.TEXT_LIMIT * 2)
    kind: Kind | None = None
    priority: Priority | None = None
    column: Literal["backlog", "todo", "done"] | None = None


def _refused(error: tickets.TicketError) -> ApiError:
    return ApiError(error.status, str(error))


@router.get("/projects/{name}/tickets")
def board(name: str) -> dict[str, Any]:
    ws = project(name)
    return service.state(ws)


@router.post("/projects/{name}/tickets")
def create(name: str, body: NewTicket) -> dict[str, Any]:
    ws = project(name)
    try:
        ticket = tickets.create(ws, **body.model_dump())
    except tickets.TicketError as error:
        raise _refused(error) from error
    return answer([Notice("success", f"Added ticket {ticket['id']}.")], ticket=ticket)


@router.put("/projects/{name}/tickets/{ticket_id}")
def change(name: str, ticket_id: str, body: TicketChange) -> dict[str, Any]:
    ws = project(name)
    fields = body.model_dump(exclude_none=True)
    try:
        ticket = tickets.update(ws, ticket_id, service.planning_ticket(ws), **fields)
    except tickets.TicketError as error:
        raise _refused(error) from error
    return answer(ticket=ticket)


@router.delete("/projects/{name}/tickets/{ticket_id}")
def delete(name: str, ticket_id: str) -> dict[str, Any]:
    ws = project(name)
    try:
        tickets.delete(ws, ticket_id, service.planning_ticket(ws))
    except tickets.TicketError as error:
        raise _refused(error) from error
    return answer([Notice("info", f"Removed ticket {ticket_id}.")])


@router.post("/projects/{name}/tickets/{ticket_id}/start", status_code=202)
def start(name: str, ticket_id: str) -> dict[str, Any]:
    """The Consistency Keeper plans a change for the ticket (as if it came from the chat)."""
    ws = project(name)
    refuse_while_busy(ws)
    try:
        spec = service.start_job(ws, ticket_id)
    except tickets.TicketError as error:
        raise _refused(error) from error
    return answer(job=submit(ws, spec))
