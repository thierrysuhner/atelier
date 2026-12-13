"""P1: the Requirements Analyst's questions, the draft, and the requirements table (step 6)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.agents import requirements_reviewer
from app.api.deps import ApiError, answer, project, refuse_while_busy, submit
from app.core.workspace import Workspace
from app.services import requirements as service

router = APIRouter(tags=["P1 requirements"])


class Answers(BaseModel):
    answers: dict[str, str | None] = Field(
        description="question ID → answer; null (or left out) means skipped (R2)"
    )


class TableRow(BaseModel):
    id: str
    title: str
    type: str
    priority: str
    description: str


class Table(BaseModel):
    rows: list[TableRow]


@router.get("/projects/{name}/requirements")
def state(name: str) -> dict[str, Any]:
    return service.state(project(name))


@router.post("/projects/{name}/requirements/start", status_code=202)
def start(name: str) -> dict[str, Any]:
    """ "Let the analyst read the description" / "Continue"."""
    ws = project(name)
    return answer(job=submit(ws, service.start_job(ws)))


@router.post("/projects/{name}/requirements/answers", status_code=202)
def send_answers(name: str, body: Answers) -> dict[str, Any]:
    ws = project(name)
    refuse_while_busy(ws)  # answers are never sent into a busy job
    open_ids = {q["id"] for q in service.state(ws)["questions"]}
    answers = {qid: body.answers.get(qid) for qid in open_ids}  # untouched: skipped (R2)
    answers = {qid: (a.strip() or None) if a else None for qid, a in answers.items()}
    return answer(job=submit(ws, service.answer_job(ws, answers)))


@router.post("/projects/{name}/requirements/draft", status_code=202)
def draft(name: str) -> dict[str, Any]:
    """ "Enough questions, write the draft"."""
    ws = project(name)
    return answer(job=submit(ws, service.draft_job(ws)))


@router.post("/projects/{name}/requirements/review", status_code=202)
def review(name: str) -> dict[str, Any]:
    """ "Look for conflicts": the analyst reviews the requirements (step 36; a warning)."""
    ws = project(name)
    if not service.state(ws)["can_review"]:
        raise ApiError(409, "There are no requirements yet to review.")
    return answer(job=submit(ws, service.review_job(ws)))


class Resolve(BaseModel):
    keys: list[str] | None = Field(None, description="the conflicts to resolve; all if missing")


@router.post("/projects/{name}/requirements/conflicts/resolve", status_code=202)
def resolve(name: str, body: Resolve) -> dict[str, Any]:
    """ "Resolve" / "Resolve all": the analyst (or a change plan) resolves exactly these."""
    ws = project(name)
    found = {f["key"] for f in service.state(ws)["conflicts"]}
    if not found:
        raise ApiError(409, "No conflicts or overlaps are known for these requirements.")
    if body.keys is not None and not body.keys:  # review of PR #16: [] crashed the job
        raise ApiError(400, "Name the conflicts to resolve, or leave keys out for all of them.")
    unknown = [k for k in body.keys or [] if k not in found]
    if unknown:
        raise ApiError(404, f"No such conflict now: {', '.join(unknown)}. Look again.")
    return answer(job=submit(ws, service.resolve_job(ws, body.keys)))


# ---------------------------------------------------------------- the Requirements Reviewer (62)


@router.post("/projects/{name}/requirements/findings/review", status_code=202)
def review_findings(name: str) -> dict[str, Any]:
    """ "Review requirements": the Requirements Reviewer's findings, like a PR review."""
    ws = project(name)
    if not service.state(ws)["can_review"]:
        raise ApiError(409, "There are no requirements yet to review.")
    return answer(job=submit(ws, service.findings_review_job(ws)))


class FixFindings(BaseModel):
    finding_ids: list[str] = Field(min_length=1)


class IgnoreFinding(BaseModel):
    finding_id: str
    reason: str = ""


def _finding_ids(ws: Workspace) -> set[str]:
    review = requirements_reviewer.last_review(ws) or {}
    return {f["id"] for f in review.get("findings", [])}


@router.post("/projects/{name}/requirements/findings/fix", status_code=202)
def fix_findings(name: str, body: FixFindings) -> dict[str, Any]:
    """The Requirements Analyst (or, after the design phase, a change plan) fixes them."""
    ws = project(name)
    unknown = [f for f in body.finding_ids if f not in _finding_ids(ws)]
    if unknown:
        raise ApiError(404, f"No such finding: {', '.join(unknown)}.")
    return answer(job=submit(ws, service.fix_findings_job(ws, body.finding_ids)))


@router.post("/projects/{name}/requirements/findings/ignore")
def ignore_finding(name: str, body: IgnoreFinding) -> dict[str, Any]:
    """Later reviews won't report it again (with the developer's reason)."""
    ws = project(name)
    refuse_while_busy(ws)
    if body.finding_id not in _finding_ids(ws):
        raise ApiError(404, f"No such finding: {body.finding_id}.")
    return answer([service.ignore_finding(ws, body.finding_id, body.reason)])


@router.put("/projects/{name}/requirements/table")
def save_table(name: str, body: Table) -> dict[str, Any]:
    """Titles, types, priorities, and descriptions (criteria: the YAML file)."""
    ws = project(name)
    refuse_while_busy(ws)
    return answer([service.save_table_notice(ws, [r.model_dump() for r in body.rows])])
