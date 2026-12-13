"""P7: drift between design, code, and deployment, and the two ways to fix it (step 16)."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.api.deps import ApiError, answer, project, submit
from app.core.workspace import WorkspaceError
from app.services import Notice
from app.services import drift as service

router = APIRouter(tags=["P7 drift"])


class Fix(BaseModel):
    direction: Literal["design", "code", "deployment"] = Field(
        description="which side is changed to match the other"
    )
    keys: list[str] | None = Field(default=None, description="the differences; all if left out")


@router.get("/projects/{name}/drift")
def state(name: str) -> dict[str, Any]:
    """Computed on every call, so an edit made in another editor shows up (step 16)."""
    return service.state(project(name))


@router.post("/projects/{name}/drift/fix", status_code=202)
def fix(name: str, body: Fix) -> dict[str, Any]:
    ws = project(name)
    try:
        spec = service.fix(ws, body.direction, body.keys)
    except WorkspaceError as error:
        raise ApiError(409, str(error)) from error
    job = submit(ws, spec)
    where = service.WHERE[body.direction]
    return answer(
        [Notice("info", f"{service.LABELS[body.direction]}: the proposal appears in the {where}.")],
        job,
    )
