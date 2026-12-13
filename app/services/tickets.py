"""P7 tickets (step 63): the board, and Start, which hands a ticket to the Consistency Keeper."""

from __future__ import annotations

import inspect
from typing import Any

from app.agents import consistency
from app.core import change as plans
from app.core import tickets
from app.core.jobs import JobRunner, Progress
from app.core.phases import PHASES
from app.core.workspace import Workspace
from app.services import JobSpec

PLANNING = "Planning the change for "  # + the ticket's ID: the label of its Start job


def planning_ticket(ws: Workspace) -> str | None:
    """The ticket whose Start job runs now, or None. Only that job shows its ticket in
    progress before there is a plan (review of PR #26: any job, the tests too, did)."""
    runner = JobRunner.for_workspace(ws.root)
    job = runner.current()
    if runner.busy and job is not None and job.label.startswith(PLANNING):
        return job.label[len(PLANNING) :]
    return None


def why_not_start(ws: Workspace) -> str | None:
    """Why no ticket can be started now, or None (one change at a time, from the code
    phase on: before that, the agent of the phase changes its artefact directly)."""
    if PHASES.index(ws.load_state().phase) < PHASES.index("code"):
        return (
            "Tickets become changes from the code phase on. Before that, tell the agent of "
            "the current phase in the chat."
        )
    current = plans.load(ws)
    if current is not None:
        return (
            f"Change {current['id']} is in progress: finish or end it first (one change at a time)."
        )
    return None


def state(ws: Workspace) -> dict[str, Any]:
    return {
        "tickets": tickets.board(ws, planning_ticket(ws)),
        "kinds": tickets.KINDS,
        "why_not_start": why_not_start(ws),
        "problem": tickets.problem(ws),
    }


def start_job(ws: Workspace, ticket_id: str) -> JobSpec:
    """The Consistency Keeper plans a change for the ticket; the ticket follows that change.
    It is marked as started inside the job, so a Start the job runner refuses changes
    nothing (review of PR #26)."""
    shown = tickets.shown_as(ws, ticket_id, planning_ticket(ws))
    if shown["column"] in ("in_progress", "done"):
        raise tickets.TicketError(
            f"{ticket_id} is {'in progress' if shown['column'] == 'in_progress' else 'done'}: "
            "only a ticket in Backlog or To do can be started."
        )
    why = why_not_start(ws)
    if why:
        raise tickets.TicketError(why)
    if tickets.problem(ws):
        raise tickets.TicketError(tickets.UNREADABLE)
    planned: list[Any] = []

    async def run(progress: Progress):
        if not planned:  # once, also on Retry
            ticket = tickets.mark_started(ws, ticket_id, plans.next_number(ws))
            planned.append(
                consistency.plan_job(
                    ws,
                    f"The Consistency Keeper plans a change for ticket {ticket_id}: "
                    f"{ticket['title']}.",
                    tickets.request_of(ticket),
                )
            )
        reply = planned[0](progress)
        return await reply if inspect.isawaitable(reply) else reply

    return JobSpec(PLANNING + ticket_id, run)
