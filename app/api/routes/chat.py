"""The chat, the project's job (R7, R8, R12), and live updates (Server-Sent Events)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

from anyio import to_thread
from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.api.deps import ApiError, answer, job_dict, project, runner
from app.core.jobs import JobBusyError
from app.core.workspace import Workspace
from app.services import Notice
from app.services import code as code_service
from app.services import design as design_service
from app.services import project as service
from app.services import testing as tests_service

router = APIRouter(tags=["chat"])

# The UI's views (frontend/src/lib/phases.ts, `View`); a test keeps both lists equal. Found
# in the 2026-12-09 run: the Refinement tab was missing, so its chat got a 400 (step 47).
VIEWS = (
    "requirements",
    "design",
    "refinement",
    "code",
    "tests",
    "deployment",
    "maintenance",
    "trace",
)
POLL_SECONDS = 1.0
HEARTBEAT_SECONDS = 15.0


class Message(BaseModel):
    text: str = Field(min_length=1)
    view: str = Field(default="requirements", description="the phase view the developer is in")
    element: str | None = Field(
        default=None,
        description="what the message is about: a design element, a file, class, or method "
        "of the code (file:…, class:…, method:…), or a test (test:…)",
    )


def element_exists(ws: Workspace, element: str) -> bool:
    """Whether the element the message is about still exists in this project (found in the
    step 9 check: an element stayed selected after it was removed, and went along)."""
    if element.startswith("test:"):
        return tests_service.test_exists(ws, element)
    if element.startswith("file:") or element in code_service.code_elements(ws):
        return code_service.element_exists(ws, element)
    return element in design_service.design_element_ids(ws)


@router.get("/projects/{name}/chat")
def messages(name: str, limit: int = 200) -> list[dict[str, Any]]:
    return service.messages(project(name), limit=min(max(limit, 1), 1000))


@router.post("/projects/{name}/chat", status_code=202)
def send(name: str, body: Message) -> dict[str, Any]:
    """The Orchestrator answers in a background job. Refused while a job runs (R12): the
    message isn't saved then, so the developer can send it again."""
    ws = project(name)
    if body.view not in VIEWS:
        raise ApiError(400, f"Unknown view {body.view!r}.")
    context: dict[str, Any] = {"tab": body.view}  # the Orchestrator reads it as OPEN TAB
    notices = []
    if body.element:
        if element_exists(ws, body.element):
            context["element"] = body.element
        else:
            notices.append(
                Notice("info", f"{body.element} doesn't exist anymore; the message is general.")
            )
    try:
        spec = service.send_message(ws, body.text.strip(), context)
    except JobBusyError as error:
        raise ApiError(409, f"Not sent: {error}", retryable=True) from error
    try:
        job = runner(ws).submit(spec.label, spec.function)
    except JobBusyError as error:  # another job started at the same moment
        service.message_not_answered(ws)
        raise ApiError(409, f"Not answered: {error}", retryable=True) from error
    return answer(notices, job_dict(job))


@router.get("/projects/{name}/job")
def current_job(name: str) -> dict[str, Any] | None:
    """The running job, or the last one that finished (until dismissed)."""
    return job_dict(runner(project(name)).current())


@router.post("/projects/{name}/job/retry", status_code=202)
def retry(name: str) -> dict[str, Any]:
    jobs = runner(project(name))
    job = jobs.current()
    if job is None or job.status != "failed":
        raise ApiError(409, "There is no failed job to retry.")
    try:
        return answer(job=job_dict(jobs.retry()))
    except JobBusyError as error:
        raise ApiError(409, str(error), retryable=True) from error


@router.post("/projects/{name}/job/dismiss")
def dismiss(name: str) -> dict[str, Any]:
    runner(project(name)).dismiss()
    return answer()


# ---------------------------------------------------------------- live updates


def _event(kind: str, data: Any) -> str:
    return f"event: {kind}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


async def updates(
    ws: Workspace, request: Request | None = None, limit: int | None = None
) -> AsyncIterator[str]:
    """`job` whenever the job's state changes (progress, finished, failed), `changed` when
    anything the UI shows may have changed (a commit, a proposal, the chat, results, an
    edit in another editor), `activity` when the activity feed grew (a tool call, a check).
    The UI then reloads only what it shows."""
    sent = 0
    last_job: Any = object()
    last_print: str | None = None
    last_activity: str | None = None
    quiet = 0.0
    while limit is None or sent < limit:
        if request is not None and await request.is_disconnected():
            return
        job = job_dict(runner(ws).current())
        printed = await to_thread.run_sync(service.fingerprint, ws)
        if job != last_job:
            last_job = job
            sent += 1
            yield _event("job", job)
        if printed != last_print and (limit is None or sent < limit):
            first = last_print is None
            last_print = printed
            sent += 1
            yield _event("changed", {"fingerprint": printed, "first": first})
        stamp = await to_thread.run_sync(service.activity_stamp, ws)
        if stamp != last_activity and (limit is None or sent < limit):
            if last_activity is not None:  # the feed is loaded with the page
                sent += 1
                yield _event("activity", {})
            last_activity = stamp
        if limit is not None and sent >= limit:
            return
        await asyncio.sleep(POLL_SECONDS)
        quiet += POLL_SECONDS
        if quiet >= HEARTBEAT_SECONDS:  # keeps proxies from closing a quiet connection
            quiet = 0.0
            yield ": still here\n\n"


@router.get("/projects/{name}/events")
async def events(name: str, request: Request, limit: int | None = None) -> StreamingResponse:
    """Server-Sent Events for one project (`limit`: stop after that many, for tests)."""
    ws = project(name)
    return StreamingResponse(
        updates(ws, request, limit),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
