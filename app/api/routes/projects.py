"""Projects: list, create, open (their phases, cost, activity), raise the spending cap, clean
up what is no longer needed (step 46)."""

from __future__ import annotations

import os
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.api.deps import ApiError, answer, project, refuse_while_busy, submit
from app.core.workspace import Workspace, WorkspaceError
from app.services import Notice, gardener
from app.services import project as service

router = APIRouter(tags=["projects"])


class NewProject(BaseModel):
    name: str = Field(description="lowercase letters, digits, and dashes, e.g. library-app")
    description: str = Field(description="What the software should do, in the developer's words")


class CleanUp(BaseModel):
    confirm: bool = Field(False, description="The developer saw the list and confirmed it")
    items: list[str] = Field(description="IDs from GET .../cleanup; only those still listed go")


@router.get("/projects")
def list_projects() -> list[str]:
    return Workspace.list()


@router.post("/projects", status_code=201)
def create_project(body: NewProject) -> dict[str, Any]:
    if not body.description.strip():
        raise ApiError(400, "Please describe the software you want.")
    try:
        ws = Workspace.create(body.name.strip(), description=body.description.strip())
    except WorkspaceError as error:
        raise ApiError(400, str(error)) from error
    return answer([Notice("success", f"Created {ws.name}.")], project=service.summary(ws))


@router.get("/projects/{name}")
def get_project(name: str) -> dict[str, Any]:
    ws = project(name)
    if os.environ.get("SE_ENV_RUN_CLEANUP", "1") != "0":  # step 46: stopped containers
        gardener.tidy_on_open(ws)
    return service.summary(ws)


@router.get("/projects/{name}/cleanup")
def cleanup_plan(name: str) -> dict[str, Any]:
    """What *Clean up* would remove and how much space (step 46); nothing changes."""
    return gardener.plan(project(name))


@router.post("/projects/{name}/cleanup", status_code=202)
def cleanup(name: str, body: CleanUp) -> dict[str, Any]:
    ws = project(name)
    refuse_while_busy(ws)
    if not body.confirm:
        raise ApiError(409, "Look at the list first and confirm what goes.")
    if not body.items:
        raise ApiError(400, "Choose at least one item to remove.")
    return answer(job=submit(ws, gardener.job(ws, body.items)))


@router.get("/projects/{name}/activity")
def activity(name: str, limit: int = 10) -> list[dict[str, Any]]:
    return service.activity(project(name), limit=min(max(limit, 1), 100))
