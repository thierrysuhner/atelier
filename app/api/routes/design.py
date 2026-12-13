"""P2 and P3: the diagrams, the Architect's questions, and the Design Reviewer's findings
(steps 7 to 10). Proposals are in `artefacts` (GET /proposals/{id} adds the design view)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.agents import reviewer
from app.api.deps import ApiError, answer, project, refuse_while_busy, submit
from app.core.workspace import Workspace
from app.services import design as service

router = APIRouter(tags=["P2-P3 design"])


class Answers(BaseModel):
    answers: dict[str, str | None] = Field(description="question ID → answer; null: skipped")


class Fix(BaseModel):
    finding_ids: list[str] = Field(min_length=1)
    proposal_id: str | None = Field(default=None, description="findings of a proposal's review")


class Ignore(BaseModel):
    finding_id: str
    reason: str = ""
    proposal_id: str | None = None


@router.get("/projects/{name}/design")
def view(name: str, highlight: str | None = None) -> dict[str, Any]:
    """The design check, the diagrams by kind (SVG, or the PlantUML source when they can't
    be drawn), the elements to discuss, the decisions, and the model. `highlight`: an
    element drawn in yellow (from the trace view)."""
    ws = project(name)
    return {
        "architect": service.architect_state(ws),
        "view": service.view(ws, highlight),
        "review": service.review_state(ws),
    }


@router.post("/projects/{name}/design/start", status_code=202)
def start(name: str) -> dict[str, Any]:
    """ "Let the Architect create the design" / "Continue"."""
    ws = project(name)
    blocked = service.architect_state(ws)["blocked"]
    if blocked:
        raise ApiError(409, blocked)
    return answer(job=submit(ws, service.start_job(ws)))


@router.post("/projects/{name}/design/answers", status_code=202)
def send_answers(name: str, body: Answers) -> dict[str, Any]:
    ws = project(name)
    refuse_while_busy(ws)
    open_ids = {q["id"] for q in service.architect_state(ws)["questions"]}
    answers = {qid: (body.answers.get(qid) or "").strip() or None for qid in open_ids}
    return answer(job=submit(ws, service.answer_job(ws, answers)))


@router.post("/projects/{name}/design/draft", status_code=202)
def draft(name: str) -> dict[str, Any]:
    """ "Enough questions, write the design"."""
    ws = project(name)
    refuse_while_busy(ws)
    return answer(job=submit(ws, service.draft_job(ws)))


@router.post("/projects/{name}/design/api-contract", status_code=202)
def api_contract(name: str) -> dict[str, Any]:
    """ "Write the API contract": the Architect proposes the endpoints (step 37)."""
    ws = project(name)
    design = ws.read_design()
    if design is None or not service.api_state(ws, design)["offers_http"]:
        raise ApiError(409, "There is no design with an HTTP interface yet.")
    return answer(job=submit(ws, service.api_contract_job(ws)))


# ---------------------------------------------------------------- review (step 10)


@router.post("/projects/{name}/design/review", status_code=202)
def review(name: str) -> dict[str, Any]:
    ws = project(name)
    if ws.read_design() is None:
        raise ApiError(409, "There is no design to review yet.")
    return answer(job=submit(ws, service.review_job(ws)))


def _findings(ws: Workspace, proposal_id: str | None) -> list[dict[str, Any]]:
    data = reviewer.proposal_review(ws, proposal_id) if proposal_id else reviewer.current_review(ws)
    return (data or {}).get("findings", [])


@router.post("/projects/{name}/design/findings/fix", status_code=202)
def fix(name: str, body: Fix) -> dict[str, Any]:
    """The Architect proposes the fix of these findings."""
    ws = project(name)
    can_fix, reason = service.can_fix_findings(ws, body.proposal_id)
    if not can_fix:
        raise ApiError(409, reason)
    known = {f["id"] for f in _findings(ws, body.proposal_id)}
    unknown = [f for f in body.finding_ids if f not in known]
    if unknown:
        raise ApiError(404, f"No such finding: {', '.join(unknown)}.")
    return answer(job=submit(ws, service.fix_job(ws, body.finding_ids, body.proposal_id)))


@router.post("/projects/{name}/design/findings/ignore")
def ignore(name: str, body: Ignore) -> dict[str, Any]:
    """Later reviews won't report it again (with the developer's reason)."""
    ws = project(name)
    refuse_while_busy(ws)
    finding = next((f for f in _findings(ws, body.proposal_id) if f["id"] == body.finding_id), None)
    if finding is None:
        raise ApiError(404, f"No such finding: {body.finding_id}.")
    notice = service.ignore_finding(
        ws, body.finding_id, body.reason, body.proposal_id, finding.get("explanation", "")
    )
    return answer([notice])
