"""P4: the Developer, the structure check, and the code with its trace tags (step 13)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel

from app.api.deps import ApiError, answer, project, readable_path, refuse_while_busy, submit
from app.core.workspace import WorkspaceError
from app.services import Notice
from app.services import code as service

router = APIRouter(tags=["P4 code"])


class Acceptance(BaseModel):
    note: str = ""


@router.get("/projects/{name}/code")
def state(name: str) -> dict[str, Any] | None:
    """Whether the Developer can start, stale code, and the structure check."""
    return service.state(project(name))


@router.get("/projects/{name}/code/elements")
def elements(name: str, path: str) -> list[dict[str, Any]]:
    """The classes and methods in a code file, with their lines and trace tags."""
    ws = project(name)
    readable_path(ws, path)
    return [
        {"id": element, "name": label, "line": line, "tags": tags}
        for element, label, line, tags in service.elements_in_file(ws, path)
    ]


@router.post("/projects/{name}/code/write", status_code=202)
def write(name: str) -> dict[str, Any]:
    ws = project(name)
    current = service.state(ws)
    if not current or not current["can_write"]:
        raise ApiError(409, (current or {}).get("blocked") or "The code can't be written now.")
    return answer(job=submit(ws, service.write_job(ws)))


@router.post("/projects/{name}/code/update", status_code=202)
def update(name: str) -> dict[str, Any]:
    """The design changed: the Developer updates the code."""
    ws = project(name)
    stale = (service.state(ws) or {}).get("stale")
    if not stale or not stale["can_update"]:
        raise ApiError(409, stale["text"] if stale else "The code isn't stale.")
    return answer(job=submit(ws, service.update_job(ws)))


@router.post("/projects/{name}/code/fix", status_code=202)
def fix(name: str) -> dict[str, Any]:
    """ "Fix them": the Developer fixes the open differences from the design."""
    ws = project(name)
    structure = (service.state(ws) or {}).get("structure") or {}
    if not structure.get("open"):
        raise ApiError(409, "There are no open differences from the design.")
    if structure.get("fix_refusal"):
        raise ApiError(409, structure["fix_refusal"])
    return answer(job=submit(ws, service.fix_job(ws)))


@router.post("/projects/{name}/code/accept")
def accept(name: str, body: Acceptance) -> dict[str, Any]:
    """Accept the differences from the design (with a note); a syntax error can't be."""
    ws = project(name)
    refuse_while_busy(ws)
    structure = (service.state(ws) or {}).get("structure") or {}
    if not structure.get("open"):
        raise ApiError(409, "There are no open differences to accept.")
    if structure.get("only_syntax"):
        raise ApiError(409, "A file with a syntax error can't be accepted: it wouldn't run.")
    service.accept(ws, body.note)
    return answer([Notice("success", "Accepted the differences from the design.")])


# ---------------------------------------------------------------- lint and type check (38)


@router.post("/projects/{name}/code/quality", status_code=202)
def quality(name: str) -> dict[str, Any]:
    """ "Check now": the linter and the type checker on the code as it is."""
    ws = project(name)
    current = (service.state(ws) or {}).get("quality") or {}
    if not current.get("supported"):
        raise ApiError(409, current.get("note") or "There is no code to check.")
    return answer(job=submit(ws, service.quality_job(ws)))


@router.post("/projects/{name}/code/quality/fix", status_code=202)
def quality_fix(name: str) -> dict[str, Any]:
    """ "Fix them": the Developer fixes the errors the linter and type checker found."""
    ws = project(name)
    current = (service.state(ws) or {}).get("quality") or {}
    if not current.get("current") or not current.get("open"):
        raise ApiError(409, "The current check finds no errors to fix.")
    if current.get("fix_refusal"):
        raise ApiError(409, current["fix_refusal"])
    return answer(job=submit(ws, service.quality_fix_job(ws)))


@router.post("/projects/{name}/code/quality/accept")
def quality_accept(name: str, body: Acceptance) -> dict[str, Any]:
    """Accept the errors the linter and type checker found, with a reason."""
    ws = project(name)
    refuse_while_busy(ws)
    try:
        count = service.accept_quality(ws, body.note)
    except WorkspaceError as error:
        raise ApiError(409, str(error)) from error
    return answer([Notice("success", f"Accepted {count} error(s) of the linter and type checker.")])
