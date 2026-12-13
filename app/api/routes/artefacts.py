"""Every artefact: its files (view, R3), the developer's edits (R3, R11), the agents'
proposals (R5), approving it, and starting the next phase (R1)."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel

from app.api.deps import (
    ApiError,
    answer,
    answer_with,
    busy,
    project,
    proposal,
    readable_path,
    refuse_while_busy,
)
from app.core import test_weakening
from app.core.phases import ARTEFACTS, LABELS, PHASES, PhaseController
from app.core.workspace import (
    DESIGN_FILE,
    REQUIREMENTS_FILE,
    Proposal,
    Workspace,
    WorkspaceError,
    artefact_of,
    render_requirements,
)
from app.services import artefacts as service
from app.services import code as code_service
from app.services import design as design_service

router = APIRouter(tags=["artefacts"])

Artefact = Literal["requirements", "design", "code", "tests", "deployment"]


class Edit(BaseModel):
    path: str
    text: str


def _artefact(name: str) -> str:
    if name not in ARTEFACTS:
        raise ApiError(404, f"Unknown artefact {name!r}.")
    return name


def _listed(ws: Workspace, artefact: str, found: Proposal, files: list[str]) -> dict[str, Any]:
    entry: dict[str, Any] = {"id": found.id, "label": found.label, "files": files}
    if artefact == "tests":  # step 50 (K3): "Waiting for you" offers no Accept without it
        entry["weakened"] = len(service.weakened_tests(ws, found, files))
    return entry


def overview(ws: Workspace, artefact: str) -> dict[str, Any]:
    is_busy = busy(ws)
    editable, not_text = service.editable_files(ws, artefact)
    return {
        "artefact": artefact,
        "label": LABELS[artefact],
        "status": PhaseController(ws).status(artefact),
        "files": ws.files_of(artefact),
        "editable": editable,
        "deletable": service.deletable_files(ws, artefact),
        "not_text": not_text,
        "example_path": service.EXAMPLE_PATHS[artefact],
        "created_by": service.CREATED_BY[artefact],
        "proposals": []
        if is_busy
        else [_listed(ws, artefact, p, files) for p, files in service.proposals_for(ws, artefact)],
        "approval": service.approval(ws, artefact, is_busy).to_dict(),
        "busy": is_busy,
    }


@router.get("/projects/{name}/artefacts")
def all_artefacts(name: str) -> list[dict[str, Any]]:
    ws = project(name)
    return [overview(ws, a) for a in ARTEFACTS]


@router.get("/projects/{name}/artefacts/{artefact}")
def one_artefact(name: str, artefact: Artefact) -> dict[str, Any]:
    return overview(project(name), _artefact(artefact))


@router.get("/projects/{name}/files")
def read_file(name: str, path: str, optional: bool = False) -> dict[str, Any]:
    """A project file's text (None for a file that isn't text). `optional`: a file that
    may not exist yet (CHANGELOG.md before the first change: its 404 showed in the
    browser's console on every visit of the Maintenance tab) answers with text None."""
    ws = project(name)
    readable_path(ws, path)
    if path not in ws.all_files():
        if optional:
            return {"path": path, "artefact": artefact_of(path), "text": None}
        raise ApiError(404, f"{path} doesn't exist.")
    return {"path": path, "artefact": artefact_of(path), "text": service.read_text(ws, path)}


@router.get("/projects/{name}/requirements/document")
def requirements_document(name: str) -> dict[str, Any]:
    """The requirements as Markdown, rendered from requirements.yaml (the .md is only
    regenerated when the environment saves, so it misses edits made outside)."""
    ws = project(name)
    doc = ws.read_requirements()
    return {"markdown": render_requirements(doc) if doc else None, "path": REQUIREMENTS_FILE}


@router.put("/projects/{name}/artefacts/{artefact}/files")
def save(name: str, artefact: Artefact, body: Edit) -> dict[str, Any]:
    """The developer's edit (a hand edit). Requirements, design, and decisions are
    validated and keep their IDs (R11)."""
    ws = project(name)
    refuse_while_busy(ws)
    readable_path(ws, body.path)
    if body.path in service.GENERATED:
        raise ApiError(400, f"{body.path} is generated; edit its source instead.")
    return answer(service.save_edit(ws, _artefact(artefact), body.path, body.text))


@router.delete("/projects/{name}/artefacts/{artefact}/files")
def delete(name: str, artefact: Artefact, path: str) -> dict[str, Any]:
    """The developer deletes a file (a hand edit, step 51)."""
    ws = project(name)
    refuse_while_busy(ws)
    readable_path(ws, path)
    return answer(service.delete_edit(ws, _artefact(artefact), path))


# ---------------------------------------------------------------- proposals (R5)


@router.get("/projects/{name}/proposals/{proposal_id}")
def get_proposal(name: str, proposal_id: str) -> dict[str, Any]:
    """A proposal's diff, and what its artefact adds: a design proposal's changes per
    diagram (step 9), a code proposal's new differences from the design (step 13)."""
    ws = project(name)
    found = proposal(ws, proposal_id)
    files = ws.proposal_files(found.id)
    artefacts = sorted({a for f in files if (a := artefact_of(f))})
    result: dict[str, Any] = {
        "id": found.id,
        "label": found.label,
        "files": files,
        "artefacts": artefacts,
        "diff": ws.proposal_diff(found.id),
    }
    if DESIGN_FILE in files:
        result["design"] = design_service.proposal_view(ws, found)
    if "code" in artefacts:
        result["code_differences"] = code_service.proposal_differences(ws, found)
    if "tests" in artefacts:  # step 50 (K3): loosened tests are named above the diff
        weak = service.weakened_tests(ws, found, files)
        result["weakened"] = {"heading": test_weakening.HEADING, "tests": weak} if weak else None
    return result


@router.get("/projects/{name}/proposals/{proposal_id}/file")
def proposal_file(name: str, proposal_id: str, path: str) -> dict[str, Any]:
    """One file of a proposal, current and proposed, for a side-by-side diff (R5)."""
    ws = project(name)
    found = proposal(ws, proposal_id)
    if path not in ws.proposal_files(found.id):
        raise ApiError(404, f"The proposal doesn't change {path}.")
    readable_path(ws, path)
    target = (found.path / path).resolve()
    if not target.is_relative_to(found.path.resolve()):
        raise ApiError(403, f"{path!r} can't be opened here.")
    exists_now = path in ws.all_files()
    try:
        proposed = target.read_text(encoding="utf-8") if target.is_file() else None
    except UnicodeDecodeError:
        proposed = None
    return {
        "path": path,
        "current": service.read_text(ws, path) if exists_now else "",
        "proposed": proposed if proposed is not None else "",
        "added": not exists_now,
        "removed": not target.exists(),
    }


@router.post("/projects/{name}/proposals/{proposal_id}/accept")
def accept(name: str, proposal_id: str) -> dict[str, Any]:
    """Applies it. Accepted code or tests run the tests again, a deployment the smoke test."""
    ws = project(name)
    refuse_while_busy(ws)
    found = proposal(ws, proposal_id)
    artefacts = [a for f in ws.proposal_files(found.id) if (a := artefact_of(f))]
    notices, follow_up = service.accept(ws, artefacts[0] if artefacts else "", found)
    return answer_with(ws, notices, follow_up)


@router.post("/projects/{name}/proposals/{proposal_id}/discard")
def discard(name: str, proposal_id: str) -> dict[str, Any]:
    ws = project(name)
    refuse_while_busy(ws)
    return answer(service.discard(ws, proposal(ws, proposal_id)))


# ---------------------------------------------------------------- approve, start (R1)


@router.post("/projects/{name}/artefacts/{artefact}/approve")
def approve(name: str, artefact: Artefact) -> dict[str, Any]:
    ws = project(name)
    refuse_while_busy(ws)
    return answer(service.approve(ws, _artefact(artefact)))


@router.post("/projects/{name}/phases/{phase}/start")
def start(name: str, phase: str) -> dict[str, Any]:
    """The developer starts the next phase (R1); its agent starts right away."""
    ws = project(name)
    if phase not in PHASES:
        raise ApiError(404, f"Unknown phase {phase!r}.")
    refuse_while_busy(ws)
    try:
        notices, job = service.start_phase(ws, phase)
    except WorkspaceError as error:
        raise ApiError(400, str(error)) from error
    return answer_with(ws, notices, job)
