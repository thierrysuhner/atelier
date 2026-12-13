"""A project as a whole: its phases, cost, activity, chat, and what changed (step 22)."""

from __future__ import annotations

import hashlib
from typing import Any

from app.agents import orchestrator
from app.core import change as plans
from app.core.chat import ChatLog, activity_feed
from app.core.jobs import JobBusyError, JobRunner
from app.core.llm import spending_status
from app.core.phases import PHASES, PhaseController
from app.core.workspace import PROPOSALS_DIR, RUNTIME_FILES, Workspace
from app.services import JobSpec, sessions
from app.tools import usage


def phases(ws: Workspace) -> dict[str, Any]:
    """Each phase's state, the current phase, and why the next one can't start yet."""
    controller = PhaseController(ws)
    state = controller.state
    current = PHASES.index(state.phase)
    upcoming = PHASES[current + 1] if current + 1 < len(PHASES) else None
    reason = None
    if upcoming is not None:
        ok, why = controller.can_start(upcoming)
        reason = None if ok else why
    return {
        "current": state.phase,
        "artefacts": dict(state.artefacts),
        "next": upcoming,
        "next_blocked": reason,
    }


def cost(ws: Workspace) -> dict[str, Any]:
    status = spending_status(ws.root)
    return {
        "spent_usd": status.spent_usd,
        "message": status.message,
    }


def activity(ws: Workspace, limit: int = 10) -> list[dict[str, Any]]:
    return activity_feed(ws.root, limit=limit)


def summary(ws: Workspace) -> dict[str, Any]:
    change = plans.load(ws)
    return {
        "name": ws.name,
        "description": ws.description(),
        "phases": phases(ws),
        "cost": cost(ws),
        "phase_usage": usage.by_phase(ws)["phases"],
        "change": plans.progress_text(change, ws) if change else None,
    }


# ---------------------------------------------------------------- chat


def messages(ws: Workspace, limit: int = 200) -> list[dict[str, Any]]:
    return [
        {"role": m.role, "text": m.text, "agent": m.agent, "context": m.context, "time": m.time}
        for m in ChatLog(ws.root).messages(limit=limit)
    ]


def send_message(ws: Workspace, text: str, context: dict[str, Any]) -> JobSpec:
    """Saves the developer's message, then the job that answers it. Refused while a job runs
    (R12): the message isn't saved then, so nothing waits unanswered."""
    runner = JobRunner.for_workspace(ws.root)
    job = runner.current()
    if runner.busy and job is not None:
        raise JobBusyError(f"{job.label!r} is still running (one job at a time).")
    # "@S3#10-14": the agents get what the developer did then (step 27); the chat keeps
    # the short reference.
    for_agents, references = sessions.expand(ws, text)
    if references:
        context = {**context, "sessions": references}
    # Saved before the job starts, so a fast answer can't come first.
    ChatLog(ws.root).append("developer", text, context=context)
    return JobSpec("Answering your message", orchestrator.chat_job(ws, for_agents, context))


def message_not_answered(ws: Workspace) -> None:
    """Another job started at the same moment: the saved message gets a note."""
    ChatLog(ws.root).append(
        "system",
        "This message wasn't answered: another job started at the same moment. "
        "Please send it again.",
    )


# ---------------------------------------------------------------- what changed


def fingerprint(ws: Workspace) -> str:
    """Changes whenever anything the UI shows may have changed: a commit, the runtime files
    (state, trace, chat, activity), a proposal, a change plan, test or smoke results, or a
    file edited in another editor (step 16: drift). Cheap enough to check every second."""
    parts = [ws.head()]
    # state.json and trace.json are rewritten by every status refresh (reading a view does
    # that), so their content counts, not their time: otherwise each reload would announce
    # a change and cause the next reload. The growing logs count by size and time.
    for relative in RUNTIME_FILES:
        if relative == ACTIVITY:
            continue  # it grows with every tool call: `activity_stamp`, read on its own
        path = ws.root / relative
        parts.append(_content(path) if relative.endswith(".json") else _stat(path))
    # The change plan, test and smoke results, and the proposals all live here.
    proposals = ws.root / PROPOSALS_DIR
    if proposals.is_dir():
        parts += [f"{p.name}:{_stat(p)}" for p in sorted(proposals.iterdir())]
    # Uncommitted edits (another editor): `git status` only, not the whole history.
    status = ws._git("status", "--porcelain", "-z", "--untracked-files=all", check=False)
    parts.append(status.stdout)
    for entry in status.stdout.split("\0"):
        if len(entry) > 3:
            parts.append(_stat(ws.root / entry[3:]))
    return hashlib.sha1("|".join(parts).encode()).hexdigest()[:16]


ACTIVITY = "events.jsonl"


def activity_stamp(ws: Workspace) -> str:
    """Changes when the activity feed grows (step 40: every tool call). Apart from the
    fingerprint, so that a running agent reloads only the feed, not every view."""
    return _stat(ws.root / ACTIVITY)


def _content(path) -> str:
    try:
        return hashlib.sha1(path.read_bytes()).hexdigest()
    except OSError:
        return "-"


def _stat(path) -> str:
    try:
        stat = path.stat()
    except OSError:
        return "-"
    return f"{stat.st_mtime_ns}:{stat.st_size}"
