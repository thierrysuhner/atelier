"""Tickets (step 63, P7): change requests, bug reports and new requirements, collected on a
Kanban board before one of them becomes a change.

Four columns: Backlog, To do, In progress, Done. A ticket waits in Backlog or To do. *Start*
hands it to the Consistency Keeper as a change request (one change at a time, step 17), and
from then on its column follows that change, worked out from the project as it is (like the
change plan's next action): In progress while the change is planned or runs, Done once it is
finished, To do again with a note when it was stopped or no change came of it. Moving a
ticket to Done by hand closes it without a change. No assignees: the board is shared.

The tickets are runtime data next to the change plan (`.proposals/tickets.json`), not an
artefact: History doesn't version them, and Restore leaves them as they are.
"""

from __future__ import annotations

import json
import re
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from app.core import change as plans
from app.core.workspace import CHANGELOG, PROPOSALS_DIR, write_atomically

if TYPE_CHECKING:
    from app.core.workspace import Workspace

FILE = "tickets.json"
KINDS = {
    "change_request": "Change request",
    "bug_report": "Bug report",
    "new_requirement": "New requirement",
}
PRIORITIES = ("high", "medium", "low")
COLUMNS = ("backlog", "todo", "in_progress", "done")
MANUAL = ("backlog", "todo", "done")  # In progress only through Start
TITLE_LIMIT = 120
TEXT_LIMIT = 4000

_lock = threading.Lock()


class TicketError(Exception):
    """A ticket can't be added, changed, started or removed like this; the text says why."""

    def __init__(self, message: str, status: int = 409) -> None:
        super().__init__(message)
        self.status = status


# ---------------------------------------------------------------- the file


def _path(ws: Workspace) -> Path:
    return ws.root / PROPOSALS_DIR / FILE


UNREADABLE = (
    f"The tickets file ({PROPOSALS_DIR}/{FILE}) can't be read, so nothing was changed: "
    "writing would lose every ticket in it. Repair the file, or move it away to start over."
)


def _read(ws: Workspace, strict: bool = True) -> dict[str, Any]:
    """The tickets. No file is an empty board; a file that can't be read is refused when
    something would be written (`strict`), so it isn't written over (review of PR #26)."""
    path = _path(ws)
    if not path.exists():
        return {"next": 1, "tickets": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = None
    if not isinstance(data, dict) or not isinstance(data.get("tickets"), list):
        if strict:
            raise TicketError(UNREADABLE)
        return {"next": 1, "tickets": []}
    return data


def problem(ws: Workspace) -> str | None:
    """Why the board shows no tickets though there is a file, or None."""
    try:
        _read(ws)
    except TicketError as error:
        return str(error)
    return None


def _write(ws: Workspace, data: dict[str, Any]) -> None:
    path = _path(ws)
    path.parent.mkdir(exist_ok=True)
    write_atomically(path, json.dumps(data, indent=1, ensure_ascii=False))


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _find(data: dict[str, Any], ticket_id: str) -> dict[str, Any]:
    for ticket in data["tickets"]:
        if ticket["id"] == ticket_id:
            return ticket
    raise TicketError(f"There is no ticket {ticket_id}.", status=404)


# ---------------------------------------------------------------- what a ticket says


def _title(value: str) -> str:
    title = " ".join(str(value).split())
    if not title:
        raise TicketError("A ticket needs a title.", status=400)
    if len(title) > TITLE_LIMIT:
        raise TicketError(f"A title has at most {TITLE_LIMIT} characters.", status=400)
    return title


def _text(value: str) -> str:
    text = str(value).strip()
    if len(text) > TEXT_LIMIT:
        raise TicketError(f"A description has at most {TEXT_LIMIT} characters.", status=400)
    return text


def _choice(value: str, allowed, what: str) -> str:
    if value not in allowed:
        raise TicketError(f"{what} is one of: {', '.join(allowed)}.", status=400)
    return value


def request_of(ticket: dict[str, Any]) -> str:
    """What the Consistency Keeper gets: the kind, the ticket's ID and title, its text."""
    head = f"{KINDS[ticket['kind']]} ({ticket['id']}): {ticket['title']}"
    return f"{head}\n\n{ticket['description']}" if ticket["description"] else head


def _same(a: str | None, b: str | None) -> bool:
    return a is not None and b is not None and " ".join(a.split()) == " ".join(b.split())


# ---------------------------------------------------------------- changes it started


def finished_changes(ws: Workspace) -> dict[str, dict[str, Any]]:
    """C-00n -> {"stopped": bool, "request": str} for every change in CHANGELOG.md."""
    path = ws.root / CHANGELOG
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    found: dict[str, dict[str, Any]] = {}
    for part in re.split(r"^(?=## C-\d+)", text, flags=re.MULTILINE):
        head = re.match(r"## (C-\d+)", part)
        if not head:
            continue
        kind_line = re.search(r"^\*[^*\n]*\*\s*$", part, re.MULTILINE)
        request = re.search(r"^\*\*Request:\*\* (.*)$", part, re.MULTILINE)
        found[head.group(1)] = {
            "stopped": bool(kind_line and kind_line.group(0).rstrip().endswith(", stopped*")),
            "request": request.group(1).strip() if request else "",
        }
    return found


def _derived(
    ws: Workspace,
    ticket: dict[str, Any],
    current: dict[str, Any] | None,
    finished: dict[str, dict[str, Any]],
    planning: str | None,
) -> dict[str, Any]:
    """The ticket as the board shows it: its column follows the change it started.
    `planning`: the ticket whose Start job runs now, if any (not any job: review of PR #26)."""
    shown = {**ticket, "change_status": None}
    change_id, request = ticket.get("change"), ticket.get("request")
    if planning == ticket["id"] and not (current and current.get("id") == change_id):
        return {**shown, "column": "in_progress", "change_status": "planning"}
    if not change_id:
        return shown
    if current and current.get("id") == change_id and _same(current.get("request"), request):
        return {**shown, "column": "in_progress", "change_status": current.get("status")}
    done = finished.get(change_id)
    if done and _same(done["request"], request):
        if done["stopped"]:
            return {
                **shown,
                "column": "todo",
                "note": f"Change {change_id} was stopped before it was finished. Start the "
                "ticket again, or close it.",
            }
        return {**shown, "column": "done", "note": f"Done with change {change_id}."}
    return {
        **shown,
        "column": "todo",
        "change": None,
        "note": "No change came of it: the Consistency Keeper answered without a plan, the "
        "planning failed, or the plan was discarded (see the chat). Change the ticket and start "
        "it again, or close it.",
    }


def board(ws: Workspace, planning: str | None = None) -> list[dict[str, Any]]:
    """Every ticket with the column it shows in: by priority, then oldest first."""
    data = _read(ws, strict=False)
    current, finished = plans.load(ws), finished_changes(ws)
    shown = [_derived(ws, t, current, finished, planning) for t in data["tickets"]]
    return sorted(shown, key=lambda t: (PRIORITIES.index(t["priority"]), t["number"]))


def shown_as(ws: Workspace, ticket_id: str, planning: str | None = None) -> dict[str, Any]:
    found = next((t for t in board(ws, planning) if t["id"] == ticket_id), None)
    if found is None:
        raise TicketError(f"There is no ticket {ticket_id}.", status=404)
    return found


# ---------------------------------------------------------------- changing tickets


def create(
    ws: Workspace,
    title: str,
    description: str = "",
    kind: str = "change_request",
    priority: str = "medium",
    column: str = "backlog",
) -> dict[str, Any]:
    with _lock:
        data = _read(ws)
        number = int(data.get("next", 1))
        ticket = {
            "id": f"T-{number:03d}",
            "number": number,
            "title": _title(title),
            "description": _text(description),
            "kind": _choice(kind, KINDS, "The kind"),
            "priority": _choice(priority, PRIORITIES, "The priority"),
            "column": _choice(column, MANUAL, "A new ticket's column"),
            "change": None,
            "request": None,
            "note": "",
            "created": _now(),
            "updated": _now(),
        }
        data["tickets"].append(ticket)
        data["next"] = number + 1
        _write(ws, data)
    return ticket


def update(
    ws: Workspace, ticket_id: str, planning: str | None = None, **fields: Any
) -> dict[str, Any]:
    """Title, description, kind, priority, or the column (Backlog, To do, Done)."""
    _read(ws)  # a file that can't be read is refused before anything else
    shown = shown_as(ws, ticket_id, planning)
    if shown["column"] == "in_progress":
        raise TicketError(
            f"{ticket_id} is in progress{_as_change(shown)}: it follows the change until that "
            "is finished or ended (Maintenance tab)."
        )
    with _lock:
        data = _read(ws)
        ticket = _find(data, ticket_id)
        if "title" in fields:
            ticket["title"] = _title(fields["title"])
        if "description" in fields:
            ticket["description"] = _text(fields["description"])
        if "kind" in fields:
            ticket["kind"] = _choice(fields["kind"], KINDS, "The kind")
        if "priority" in fields:
            ticket["priority"] = _choice(fields["priority"], PRIORITIES, "The priority")
        if "column" in fields:
            column = fields["column"]
            if column == "in_progress":
                raise TicketError(f"Start {ticket_id} to hand it to the Consistency Keeper.")
            ticket["column"] = _choice(column, MANUAL, "The column")
            # Moved by hand: it no longer follows the change it started (a closed ticket
            # says so; one taken back from Done is open again).
            ticket["change"], ticket["request"] = None, None
            ticket["note"] = _closed_note(ws, shown) if column == "done" else ""
        ticket["updated"] = _now()
        _write(ws, data)
    return shown_as(ws, ticket_id, planning)


def _as_change(shown: dict[str, Any]) -> str:
    return f" as change {shown['change']}" if shown.get("change") else ""


def _closed_note(ws: Workspace, shown: dict[str, Any]) -> str:
    """What a ticket moved to Done by hand says (review of PR #26: one whose change was
    stopped kept "Start the ticket again, or close it")."""
    if shown["column"] == "done":
        return shown["note"]  # already done: it keeps what it said
    change = shown.get("change")
    if change and finished_changes(ws).get(change, {}).get("stopped"):
        return f"Closed after change {change} was stopped."
    return "Closed without a change."


def delete(ws: Workspace, ticket_id: str, planning: str | None = None) -> None:
    _read(ws)
    shown = shown_as(ws, ticket_id, planning)
    if shown["column"] == "in_progress":
        raise TicketError(
            f"{ticket_id} is in progress{_as_change(shown)}: finish or end the change first."
        )
    with _lock:
        data = _read(ws)
        data["tickets"] = [t for t in data["tickets"] if t["id"] != ticket_id]
        _write(ws, data)


def mark_started(ws: Workspace, ticket_id: str, change_id: str) -> dict[str, Any]:
    """The ticket now follows the change the Consistency Keeper plans for it."""
    with _lock:
        data = _read(ws)
        ticket = _find(data, ticket_id)
        ticket["change"], ticket["request"] = change_id, request_of(ticket)
        ticket["column"], ticket["note"], ticket["updated"] = "todo", "", _now()
        _write(ws, data)
    return ticket
