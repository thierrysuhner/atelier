"""P7: the change plan (step 17) and the project's history with "Restore"."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.api.deps import (
    ApiError,
    answer,
    answer_with,
    busy,
    project,
    refuse_while_busy,
    submit,
)
from app.core import change as plans
from app.core.workspace import Workspace
from app.services import change as service
from app.services import whole_change

router = APIRouter(tags=["P7 change"])


class PlanStep(BaseModel):
    action: Literal["update", "keep"]
    instruction: str


class PlanApproval(BaseModel):
    steps: list[PlanStep]


class Retry(BaseModel):
    note: str = ""


class Prepare(BaseModel):
    steps: list[PlanStep] | None = None  # a plan waiting for approval: as edited


class Reject(BaseModel):
    step: int | None = None  # None: keep what the stopped run prepared
    note: str = ""


class Restore(BaseModel):
    commit: str = Field(min_length=7)


def _next(ws: Workspace) -> plans.Action:
    change = plans.load(ws)
    if change is None:
        raise ApiError(404, "There is no change in progress.")
    return plans.next_action(ws, change)


def _expect(ws: Workspace, *kinds: str) -> plans.Action:
    """The plan's next action must be one of these (the panel only offers its button then)."""
    action = _next(ws)
    if action.kind not in kinds:
        raise ApiError(409, f"Not possible now. Next: {action.text}")
    return action


@router.get("/projects/{name}/change")
def state(name: str) -> dict[str, Any] | None:
    """The plan, its steps, and the one thing that's next."""
    ws = project(name)
    return service.state(ws, busy(ws))


@router.post("/projects/{name}/change/approve-plan")
def approve_plan(name: str, body: PlanApproval) -> dict[str, Any]:
    ws = project(name)
    refuse_while_busy(ws)
    return answer(service.approve_plan(ws, [s.model_dump() for s in body.steps]))


@router.post("/projects/{name}/change/run-step", status_code=202)
def run_step(name: str) -> dict[str, Any]:
    ws = project(name)
    action = _expect(ws, "run")
    return answer(job=submit(ws, service.run_step_job(ws, action.step)))


@router.post("/projects/{name}/change/approve")
def approve(name: str) -> dict[str, Any]:
    """Approve the artefact the plan waits for (the developer's click, R1)."""
    ws = project(name)
    refuse_while_busy(ws)
    action = _expect(ws, "approve")
    return answer(service.approve_artefact(ws, action.artefact))


@router.post("/projects/{name}/change/run-tests", status_code=202)
def run_tests(name: str) -> dict[str, Any]:
    ws = project(name)
    _expect(ws, "run_tests")
    return answer(job=submit(ws, service.tests_job(ws)))


@router.post("/projects/{name}/change/run-smoke", status_code=202)
def run_smoke(name: str) -> dict[str, Any]:
    ws = project(name)
    _expect(ws, "run_smoke")
    return answer(job=submit(ws, service.smoke_job(ws)))


@router.post("/projects/{name}/change/run-system-tests", status_code=202)
def run_system_tests(name: str) -> dict[str, Any]:
    ws = project(name)
    _expect(ws, "run_system_tests")
    return answer(job=submit(ws, service.system_tests_job(ws)))


@router.post("/projects/{name}/change/fix-system-tests", status_code=202)
def fix_system_tests(name: str) -> dict[str, Any]:
    ws = project(name)
    _expect(ws, "fix_system_tests")
    if (service.state(ws, busy(ws)) or {}).get("next", {}).get("waiting_fix"):
        raise ApiError(409, "A proposed change to the system tests is waiting: accept or discard.")
    return answer(job=submit(ws, service.fix_system_tests_job(ws)))


@router.post("/projects/{name}/change/write-system-tests", status_code=202)
def write_system_tests(name: str) -> dict[str, Any]:
    ws = project(name)
    _expect(ws, "write_system_tests")
    return answer(job=submit(ws, service.write_system_tests_job(ws)))


@router.post("/projects/{name}/change/adjust")
def adjust(name: str) -> dict[str, Any]:
    """ "Let the <agent> fix it": its step runs again with the problem."""
    ws = project(name)
    refuse_while_busy(ws)
    _expect(ws, "adjust")
    return answer(service.adjust(ws))


@router.post("/projects/{name}/change/bug-fix", status_code=202)
def bug_fix(name: str) -> dict[str, Any]:
    ws = project(name)
    _expect(ws, "bug_fix")
    if (service.state(ws, busy(ws)) or {}).get("next", {}).get("waiting_fix"):
        raise ApiError(409, "A proposed fix is waiting in the tests: accept or discard it there.")
    return answer(job=submit(ws, service.bug_fix_job(ws)))


@router.post("/projects/{name}/change/design-first")
def design_first(name: str) -> dict[str, Any]:
    ws = project(name)
    refuse_while_busy(ws)
    action = _expect(ws, "design_first")
    return answer(service.design_first(ws, action.step))


@router.post("/projects/{name}/change/retry")
def retry(name: str, body: Retry) -> dict[str, Any]:
    """Run the step again, with a note (after it changed nothing, failed, stopped, or its
    test didn't show the bug)."""
    ws = project(name)
    refuse_while_busy(ws)
    action = _expect(ws, "decide", "design_first", "stopped", "rerun_test")
    if action.step is None:
        raise ApiError(409, "There is no step to run again.")
    notices = service.retry(
        ws,
        action.step,
        body.note,
        bug_not_shown=action.kind == "rerun_test",
        system_only=action.reason == plans.SYSTEM_ONLY,
    )
    # Found in the 2026-12-10 run: the button only reset the step, and "Run this step" had
    # to be clicked as well (its note field was gone by then). It runs the step now.
    change = plans.load(ws)
    then = plans.next_action(ws, change) if change else None
    run = then is not None and then.kind == "run" and then.step == action.step
    return answer_with(ws, notices, service.run_step_job(ws, action.step) if run else None)


@router.post("/projects/{name}/change/skip")
def skip(name: str) -> dict[str, Any]:
    """ "Go on without it"."""
    ws = project(name)
    refuse_while_busy(ws)
    action = _expect(ws, "decide", "design_first")
    return answer(service.skip(ws, action.step))


@router.post("/projects/{name}/change/finish")
def finish(name: str) -> dict[str, Any]:
    ws = project(name)
    refuse_while_busy(ws)
    _expect(ws, "finish")
    return answer(service.finish(ws))


@router.post("/projects/{name}/change/end")
def end(name: str) -> dict[str, Any]:
    """Discard the plan, or end the change (what wasn't updated stays stale, R9)."""
    ws = project(name)
    refuse_while_busy(ws)
    if plans.load(ws) is None:
        raise ApiError(404, "There is no change in progress.")
    return answer(service.end(ws))


# ---------------------------------------------------------------- the whole change (step 41)


@router.post("/projects/{name}/change/prepare", status_code=202)
def prepare(name: str, body: Prepare | None = None) -> dict[str, Any]:
    """*Prepare the whole change*: every step in a preview, each on the one before."""
    ws = project(name)
    refuse_while_busy(ws)
    steps = [s.model_dump() for s in body.steps] if body and body.steps else None
    notices, spec = whole_change.prepare(ws, steps)
    if spec is None:
        return answer(notices)
    return answer(notices, job=submit(ws, spec))


@router.get("/projects/{name}/change/review")
def review(name: str) -> dict[str, Any] | None:
    """The review page: every step's changes, checks and trace links."""
    return whole_change.review(project(name))


@router.post("/projects/{name}/change/accept-all")
def accept_all(name: str) -> dict[str, Any]:
    """*Accept and approve all*: the developer's one click (R1)."""
    ws = project(name)
    refuse_while_busy(ws)
    return answer(whole_change.accept_all(ws))


@router.post("/projects/{name}/change/reject")
def reject(name: str, body: Reject) -> dict[str, Any]:
    """Reject a step: what came before it is accepted, then step by step from there."""
    ws = project(name)
    refuse_while_busy(ws)
    notices, spec = whole_change.reject(ws, body.step, body.note)
    if spec is None:
        return answer(notices)
    return answer(notices, job=submit(ws, spec))


# ---------------------------------------------------------------- history


@router.get("/projects/{name}/history")
def history(name: str) -> list[dict[str, Any]]:
    return service.history(project(name))


@router.post("/projects/{name}/history/restore")
def restore(name: str, body: Restore) -> dict[str, Any]:
    """A new version with the old content; what changed must be approved again."""
    ws = project(name)
    refuse_while_busy(ws)
    if body.commit not in {e["commit"] for e in service.history(ws)}:
        raise ApiError(404, "No such version in the project's history.")
    return answer(service.restore(ws, body.commit))
