"""What every route needs: the project, submitting a job (R12), and the action's answer."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from app.core.jobs import Job, JobBusyError, JobRunner
from app.core.workspace import Proposal, Workspace, WorkspaceError
from app.services import JobSpec, Notice
from app.tools.files_mcp import blocked


class ApiError(HTTPException):
    """An error the developer can read and act on (R8): `{"message", "retryable"}`."""

    def __init__(self, status: int, message: str, retryable: bool = False, **extra: Any):
        super().__init__(status, {"message": message, "retryable": retryable, **extra})


def project(name: str) -> Workspace:
    """The project of the route (`/api/projects/{name}/...`)."""
    try:
        return Workspace.open(name)
    except WorkspaceError as error:
        raise ApiError(404, str(error)) from error


def runner(ws: Workspace) -> JobRunner:
    return JobRunner.for_workspace(ws.root)


def busy(ws: Workspace) -> bool:
    return runner(ws).busy


def job_dict(job: Job | None) -> dict[str, Any] | None:
    if job is None:
        return None
    return {
        "id": job.id,
        "label": job.label,
        "status": job.status,
        "progress": job.progress,
        "error": job.error,
        "started": job.started,
        "finished": job.finished,
    }


def submit(ws: Workspace, spec: JobSpec) -> dict[str, Any]:
    """Starts the job, or answers 409 while another one runs (one job at a time, R12)."""
    try:
        return job_dict(runner(ws).submit(spec.label, spec.function)) or {}
    except JobBusyError as error:
        raise ApiError(409, str(error), retryable=True) from error


def refuse_while_busy(ws: Workspace) -> None:
    """For actions that would conflict with the running job (R12)."""
    job = runner(ws).current()
    if runner(ws).busy and job is not None:
        raise ApiError(
            409,
            f"Please wait: {job.label!r} is still running (one job at a time).",
            retryable=True,
        )


def answer(
    notices: list[Notice] | None = None, job: dict[str, Any] | None = None, **data: Any
) -> dict[str, Any]:
    """The answer to an action: what to tell the developer, and the job it started."""
    return {"notices": [n.to_dict() for n in notices or []], "job": job, **data}


def answer_with(ws: Workspace, notices: list[Notice], spec: JobSpec | None) -> dict[str, Any]:
    """Notices, and the follow-up job (e.g. the tests again after an Accept), if any."""
    if spec is None:
        return answer(notices)
    try:
        return answer(notices, job_dict(runner(ws).submit(spec.label, spec.function)))
    except JobBusyError as error:
        return answer([*notices, Notice("warning", str(error))])


def proposal(ws: Workspace, proposal_id: str) -> Proposal:
    found = next((p for p in ws.list_proposals() if p.id == proposal_id), None)
    if found is None:
        raise ApiError(404, "This proposal doesn't exist anymore (accepted or discarded).")
    return found


def readable_path(ws: Workspace, path: str) -> str:
    """A project file the UI may show: inside the project, never `.env`, `.git`, the
    proposals, or the environment's own files."""
    if blocked(path, ws.root):
        raise ApiError(403, f"{path!r} can't be opened here.")
    try:
        ws.path(path)
    except WorkspaceError as error:
        raise ApiError(403, str(error)) from error
    return path
