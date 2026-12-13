"""Recorded sessions (step 27): what the developer did while trying the running software."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from app.api.deps import ApiError, answer, project
from app.services import Notice
from app.services import sessions as service

router = APIRouter(tags=["P6 sessions"])


@router.get("/projects/{name}/sessions")
def listing(name: str) -> list[dict[str, Any]]:
    """Newest first, with the number of steps and problems."""
    return service.listing(project(name))


@router.get("/projects/{name}/sessions/{session_id}")
def events(name: str, session_id: str, problems_only: bool = False) -> dict[str, Any]:
    try:
        items = service.events(project(name), session_id)
    except KeyError as error:
        raise ApiError(404, f"There is no session {session_id}.") from error
    if problems_only:
        items = [e for e in items if e.get("problem")]
    return {
        "id": session_id,
        "events": [{**e, "text": service.describe(e) if "n" in e else None} for e in items],
    }


@router.get("/projects/{name}/sessions/{session_id}/transcript")
def transcript(
    name: str, session_id: str, first: int | None = None, last: int | None = None
) -> dict[str, Any]:
    """What an agent gets for "@S3#10-14"."""
    try:
        return {"text": service.transcript(project(name), session_id, first, last)}
    except KeyError as error:
        raise ApiError(404, f"There is no session {session_id}.") from error


@router.delete("/projects/{name}/sessions/{session_id}")
def delete(name: str, session_id: str) -> dict[str, Any]:
    try:
        service.delete(project(name), session_id)
    except KeyError as error:
        raise ApiError(404, f"There is no session {session_id}.") from error
    return answer([Notice("info", f"Deleted session {session_id}.")])
