"""Seeing, editing, accepting, and approving artefacts (R3, R5, R1), for every phase."""

from __future__ import annotations

import json
from dataclasses import dataclass

import yaml
from pydantic import ValidationError

from app import config
from app.agents import architect, bug_fixer, developer, devops, reviewer, test_engineer
from app.core import code_quality, system_tests, test_weakening
from app.core.chat import sentence
from app.core.diagram_check import check as check_design
from app.core.phases import LABELS, PHASES, PhaseController, PhaseError
from app.core.schemas import DecisionLog, DesignModel, RequirementsDoc
from app.core.workspace import (
    DECISIONS_DOC,
    DECISIONS_FILE,
    DESIGN_FILE,
    REQUIREMENTS_DOC,
    REQUIREMENTS_FILE,
    Proposal,
    Workspace,
    WorkspaceError,
    artefact_of,
)
from app.services import JobSpec, Notice

STRUCTURED = {
    REQUIREMENTS_FILE: RequirementsDoc,
    DESIGN_FILE: DesignModel,
    DECISIONS_FILE: DecisionLog,
}
GENERATED = {REQUIREMENTS_DOC, DECISIONS_DOC}  # regenerated on every save

# Shown while an artefact doesn't exist yet.
CREATED_BY = {
    "requirements": "The Requirements Analyst creates them from your description.",
    "design": "The Architect creates it from the approved requirements.",
    "code": "The Developer agent generates it from the approved design.",
    "tests": "The Test Engineer generates them from requirements and design.",
    "deployment": "The DevOps agent generates it from the approved design.",
}

EXAMPLE_PATHS = {
    "requirements": REQUIREMENTS_FILE,
    "design": DESIGN_FILE,
    "code": "src/example.py",
    "tests": "tests/test_example.py",
    "deployment": "deploy/Dockerfile",
}


# ---------------------------------------------------------------- reading


def read_text(ws: Workspace, path: str) -> str | None:
    """A file's text, or None if it isn't a text file (e.g. an image) or can't be read."""
    try:
        return ws.read_file(path)
    except (OSError, UnicodeDecodeError, WorkspaceError):
        return None


def editable_files(ws: Workspace, artefact: str) -> tuple[list[str], int]:
    """The artefact's text files the developer can edit, and how many others it has."""
    texts = {f: read_text(ws, f) for f in ws.files_of(artefact) if f not in GENERATED}
    editable = [f for f, text in texts.items() if text is not None]
    return editable, len(texts) - len(editable)


def deletable_files(ws: Workspace, artefact: str) -> list[str]:
    """The files the developer can delete (step 51, N3): not the ones the environment reads
    the artefact from, nor the generated ones (see `delete_edit`)."""
    return [f for f in ws.files_of(artefact) if f not in STRUCTURED and f not in GENERATED]


# ---------------------------------------------------------------- editing (R3)


def save_edit(ws: Workspace, artefact: str, path: str, text: str) -> list[Notice]:
    """The developer's edit of one file (a hand edit). Requirements, design, and decisions
    are validated and go through the ID rules (R11)."""
    if artefact_of(path) != artefact:
        return [Notice("error", f"{path} doesn't belong to {LABELS[artefact]}.")]
    try:
        if path in STRUCTURED:
            return save_structured(ws, path, text)
        ws.write_file(path, text, author="developer", message=f"Edit {path}")
        return [Notice("success", f"Saved {path}.")]
    except WorkspaceError as error:
        return [Notice("error", str(error))]


def delete_edit(ws: Workspace, artefact: str, path: str) -> list[Notice]:
    """The developer deletes one file of an artefact (a hand edit, R5). Not the files the
    environment reads the artefact from, nor the generated ones."""
    if artefact_of(path) != artefact:
        return [Notice("error", f"{path} doesn't belong to {LABELS[artefact]}.")]
    if path in STRUCTURED or path in GENERATED:
        return [Notice("error", f"{path} can't be deleted: the environment needs it.")]
    try:
        ws.delete_file(path, author="developer")
    except WorkspaceError as error:
        return [Notice("error", str(error))]
    return [Notice("success", f"Deleted {path}.")]


def save_structured(ws: Workspace, path: str, text: str) -> list[Notice]:
    """Requirements/design/decisions: validated, and through the ID rules (R11)."""
    try:
        data = json.loads(text) if path.endswith(".json") else yaml.safe_load(text)
        model = STRUCTURED[path].model_validate(data)
    except (yaml.YAMLError, json.JSONDecodeError) as error:
        return [Notice("error", f"Not saved: syntax error in {path}: {error}")]
    except ValidationError as error:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in error.errors()[:5]
        )
        return [Notice("error", f"Not saved: {path} has invalid content: {problems}")]
    typed = set(_ids(model))
    writer = {
        REQUIREMENTS_FILE: ws.write_requirements,
        DESIGN_FILE: ws.write_design,
        DECISIONS_FILE: ws.write_decisions,
    }[path]
    writer(model, author="developer", message=f"Edit {path}")
    saved = (
        ws.read_requirements()
        if path == REQUIREMENTS_FILE
        else (ws.read_design() if path == DESIGN_FILE else ws.read_decisions())
    )
    renumbered = sorted(typed - set(_ids(saved)))
    notices = [Notice("success", f"Saved {path}.")]
    if path == DESIGN_FILE:
        blocking = [p for p in check_design(saved, ws.read_requirements()) if p.blocking]
        if blocking:
            notices.append(
                Notice(
                    "warning",
                    f"The design check found {len(blocking)} problem(s), listed above the "
                    "diagrams. The design can't be approved until they're fixed.",
                )
            )
    if renumbered:
        new_ids = sorted(set(_ids(saved)) - typed)
        notices.append(
            Notice(
                "info",
                "Some IDs were given new numbers, because IDs are never reused or typed by "
                f"hand: {', '.join(renumbered)} → {', '.join(new_ids)}.",
            )
        )
    return notices


def _ids(model) -> list[str]:
    if isinstance(model, DecisionLog):
        return [d.id for d in model.decisions]
    return model.all_ids()


# ---------------------------------------------------------------- proposals (R5)


def proposals_for(ws: Workspace, artefact: str) -> list[tuple[Proposal, list[str]]]:
    """The proposals that change this artefact. A Bug Fixer's fix or injected bug is shown
    with the tests instead (step 14). Read only: every refresh of the page asks, and an agent
    may be writing in a proposal's folder (found in the re-review of PR #3)."""
    result = []
    for proposal in ws.list_proposals():
        if bug_fixer.proposal_task(ws, proposal.id):
            continue
        files = ws.proposal_changes(proposal.id)
        if any(artefact_of(f) == artefact for f in files):
            result.append((proposal, files))
    return result


def weakened_tests(ws: Workspace, proposal: Proposal, files: list[str]) -> list[str]:
    """Step 50 (K3): the tests the proposal loosens, for a warning above its diff. Its
    folder is read as it is (a job may still be writing there): the files come saved."""
    design = ws.read_design()
    if design is None or not any(f.startswith("tests/") for f in files):
        return []
    return test_weakening.weakened(ws.root, proposal.path, files, design)


def accept(ws: Workspace, artefact: str, proposal: Proposal) -> tuple[list[Notice], JobSpec | None]:
    """Accept a proposal. Accepted code or tests make the test results old, and an accepted
    deployment the smoke test: they run again (steps 14 and 15)."""
    try:
        review = reviewer.proposal_review(ws, proposal.id) if artefact == "design" else None
        reviewed_current = review is not None and ws.proposal_is_current(proposal.id)
        # Proposed system tests ran in the proposal: the run counts if nothing else changed.
        system_run = system_tests.proposal_run(ws, proposal.id) if artefact == "tests" else None
        system_current = system_run is not None and ws.proposal_is_current(proposal.id)
        ws.accept_proposal(proposal.id)
    except WorkspaceError as error:
        return [Notice("error", str(error))], None
    notices = [Notice("success", sentence(f"Accepted: {proposal.label}"))]
    if review is not None:
        reviewer.carry_over_proposal_review(ws, review, reviewed_current)
    if system_current:
        system_tests.save_run(Workspace(ws.root), system_run)
    if artefact in ("code", "tests") and ws.files_of("tests"):
        return notices, rerun_tests_job(ws)
    if artefact == "deployment":
        return notices, smoke_job(ws)
    if artefact == "requirements" and config.requirements_auto_review():
        from app.agents import requirements_review

        return notices, JobSpec(  # 2026-12-11: the conflicts are looked for by themselves
            "Looking for conflicts",
            requirements_review.auto_review_job(
                ws, "The Requirements Analyst looks for conflicts in the changed requirements."
            ),
        )
    return notices, None


def discard(ws: Workspace, proposal: Proposal) -> list[Notice]:
    try:
        ws.discard_proposal(proposal.id)
    except WorkspaceError as error:
        return [Notice("error", str(error))]
    return [Notice("info", sentence(f"Discarded: {proposal.label}"))]


def find_proposal(ws: Workspace, proposal_id: str) -> Proposal | None:
    return next((p for p in ws.list_proposals() if p.id == proposal_id), None)


# ---------------------------------------------------------------- approving (R1)


@dataclass(frozen=True)
class Approval:
    """What the approve and "Start <next phase>" buttons of an artefact can do now."""

    can_approve: bool
    approve_reason: str
    next_phase: str | None  # None: past it (going back is a change plan)
    can_start: bool
    start_reason: str
    # Step 51 (KS2, N8): what runs before it can be approved ("tests", "smoke"), so the
    # approve card offers that run itself instead of only saying it in its tooltip.
    run_first: str | None = None

    def to_dict(self) -> dict[str, object]:
        return dict(self.__dict__)


BUSY = "Please wait until the running job is finished."


def run_first(ws: Workspace, artefact: str) -> str | None:
    """The run an unapproved artefact needs first: its tests or its smoke test haven't run
    on what it is now. None when nothing has to run (or there is nothing to run)."""
    from app.core.deploy_check import last_smoke, smoke_is_current
    from app.core.test_results import last_run, run_is_current

    if artefact == "tests" and ws.files_of("tests"):
        run = last_run(ws)
        return "tests" if run is None or not run_is_current(ws, run) else None
    if artefact == "deployment" and ws.files_of("deployment"):
        smoke = last_smoke(ws)
        return "smoke" if smoke is None or not smoke_is_current(ws, smoke) else None
    if artefact == "design":  # P3 is part of the standard flow (2026-12-11)
        from app.core.diagram_check import NOT_REVIEWED, review_problem

        try:
            problem = review_problem(ws)
        except WorkspaceError:  # a broken design file: approval says why (review of PR #16)
            return None
        return "review" if (problem or "").startswith(NOT_REVIEWED) else None
    return None


def approval(ws: Workspace, artefact: str, busy: bool) -> Approval:
    controller = PhaseController(ws)
    # Not asked while a job runs: the answer is BUSY anyway.
    ok, reason = (False, BUSY) if busy else controller.can_approve(artefact)
    first = None
    if not ok and not busy and controller.status(artefact) not in ("approved", "none"):
        first = run_first(ws, artefact)
    next_phase = PHASES[PHASES.index(artefact) + 1]
    if PHASES.index(next_phase) < PHASES.index(controller.current_phase()):
        return Approval(ok, reason, None, False, "", first)
    can_start, start_reason = controller.can_start(next_phase)
    if controller.current_phase() == next_phase:
        can_start, start_reason = False, f"The {next_phase} phase is already the current phase."
    if busy:
        can_start, start_reason = False, BUSY
    return Approval(ok, reason, next_phase, can_start, start_reason, first)


def approve(ws: Workspace, artefact: str) -> list[Notice]:
    if artefact == "code":  # step 38: an old lint and type check is run again first
        code_quality.ensure_current(ws)
    try:
        PhaseController(ws).approve(artefact)  # the developer's click (R1)
    except (PhaseError, WorkspaceError) as error:
        return [Notice("error", str(error))]
    return [Notice("success", f"Approved {LABELS[artefact]}.")]


def start_phase(ws: Workspace, phase: str) -> tuple[list[Notice], JobSpec | None]:
    """The developer starts the next phase (R1); its agent starts working right away."""
    try:
        PhaseController(ws).start(phase)
    except PhaseError as error:
        return [Notice("error", str(error))], None
    starter = ON_START.get(phase)
    return [Notice("success", f"Started the {phase} phase.")], starter(ws) if starter else None


# ---------------------------------------------------------------- the phases' agents


def architect_start_job(ws: Workspace) -> JobSpec:
    return JobSpec(
        "Designing",
        architect.architect_job(
            ws, "The Architect reads the approved requirements and starts the design."
        ),
    )


def developer_start_job(ws: Workspace) -> JobSpec:
    return JobSpec(
        "Writing the code",
        developer.developer_job(ws, "The Developer reads the approved design and writes the code."),
    )


def test_engineer_start_job(ws: Workspace) -> JobSpec:
    return JobSpec(
        "Writing the tests",
        test_engineer.test_engineer_job(
            ws, "The Test Engineer reads the requirements and the design and writes the tests."
        ),
    )


def devops_start_job(ws: Workspace) -> JobSpec:
    return JobSpec(
        "Writing the deployment",
        devops.devops_job(ws, "The DevOps agent reads the design and writes the deployment."),
    )


def rerun_tests_job(ws: Workspace, announcement: str = "The tests run again in Docker.") -> JobSpec:
    return JobSpec("Running the tests", test_engineer.test_run_job(ws, announcement))


def smoke_job(ws: Workspace) -> JobSpec:
    return JobSpec(
        "Running the smoke test",
        devops.smoke_job(ws, "The smoke test builds, starts, and checks it in Docker."),
    )


# What starting a phase also starts (the phase's agent).
ON_START = {
    "design": architect_start_job,
    "code": developer_start_job,
    "tests": test_engineer_start_job,
    "deployment": devops_start_job,
}
