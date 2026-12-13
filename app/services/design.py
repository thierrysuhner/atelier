"""P2 and P3: the diagrams, the Architect's questions, discussing elements, the Design
Reviewer's findings, and design proposals (steps 7 to 10)."""

from __future__ import annotations

from typing import Any

from app.agents import api_contract, architect, consistency, reviewer
from app.core import change as plans
from app.core.design_diff import changed_diagrams, decisions_diff, design_diff, diagram_of
from app.core.diagram_check import check
from app.core.diagrams import Diagram, all_diagrams
from app.core.phases import PHASES
from app.core.requirements_check import Problem
from app.core.workspace import (
    DECISIONS_FILE,
    DESIGN_FILE,
    Proposal,
    ProposalConflictError,
    Workspace,
    WorkspaceError,
    render_decisions,
)
from app.languages import limitation
from app.services import JobSpec, Notice
from app.tools import plantuml

DIAGRAM_KINDS = [
    ("use_case", "Use case"),
    ("class", "Class"),
    ("sequence", "Sequence"),
    ("activity", "Activity"),
    ("component", "Component"),
    ("deployment", "Deployment"),
]
EMPTY = {
    "sequence": "The design has no scenarios yet, so there are no sequence diagrams.",
    "activity": "The design has no activities yet, so there are no activity diagrams.",
}
LABEL = "Designing"


# ---------------------------------------------------------------- elements (step 9)


def elements_of(model, diagrams: list[Diagram]) -> list[tuple[str, str]]:
    """(ID as used in the trace graph, label) of the elements shown in these diagrams."""
    found: list[tuple[str, str]] = []
    for diagram in diagrams:
        if diagram.kind == "use_case":
            found += [(a.id, f"Actor {a.name}") for a in model.actors]
            found += [(u.id, f"{u.id} {u.name}") for u in model.use_cases]
        elif diagram.kind == "class":
            for cls in model.classes:
                found.append((f"class:{cls.name}", f"Class {cls.name}"))
                found += [
                    (f"method:{cls.name}.{m.name}", f"   {cls.name}.{m.name}()")
                    for m in cls.methods
                ]
        elif diagram.kind == "sequence":
            scenario = next(s for s in model.scenarios if diagram.key == f"sequence_{s.id}")
            found.append((scenario.id, f"{scenario.id} {scenario.name}"))
            found += [
                (f"method:{m.to}.{m.call}", f"   {m.to}.{m.call}()") for m in scenario.messages
            ]
        elif diagram.kind == "activity":
            activity = next(a for a in model.activities if diagram.key == f"activity_{a.id}")
            found.append((activity.id, f"{activity.id} {activity.name or ''}".strip()))
        elif diagram.kind in ("component", "deployment"):
            if diagram.kind == "deployment":
                found += [(f"deploy:{n.name}", f"Node {n.name}") for n in model.deployment_nodes]
            found += [(f"component:{c.name}", f"Component {c.name}") for c in model.components]
    return list(dict.fromkeys(found))


def design_element_ids(ws: Workspace) -> set[str]:
    """Every element of the design (and decision) the chat can be about."""
    try:
        model, log = ws.read_design(), ws.read_decisions()
    except WorkspaceError:
        return set()
    if model is None:
        return set()
    found = {e for e, _ in elements_of(model, all_diagrams(model, system=ws.name))}
    return found | {d.id for d in (log.decisions if log else [])}


# ---------------------------------------------------------------- the diagrams (step 7)


def problems_of(problems: list[Problem], diagram: Diagram) -> list[Problem]:
    if diagram.kind in ("sequence", "activity"):  # one diagram per scenario/activity
        element = diagram.key.split("_", 1)[1]
        return [p for p in problems if p.diagram == diagram.kind and p.element == element]
    return [p for p in problems if p.diagram == diagram.kind]


def _problem(p: Problem) -> dict[str, Any]:
    return {"element": p.element, "message": p.message, "blocking": p.blocking}


def render(sources: list[str]) -> tuple[list[plantuml.RenderResult | None], str | None]:
    """The diagrams as SVG; without a renderer, None for each and the reason."""
    try:
        return list(plantuml.render_many(sources)), None
    except plantuml.RendererUnavailable as error:
        return [None] * len(sources), f"{error} The PlantUML source is shown instead."


def _rendered(diagram: Diagram, result) -> dict[str, Any]:
    return {
        "kind": diagram.kind,
        "key": diagram.key,
        "title": diagram.title,
        "puml": diagram.puml,
        "svg": result.svg if result is not None and result.ok else None,
        "error": result.error if result is not None and not result.ok else None,
        "error_line": result.line if result is not None and not result.ok else None,
    }


def view(ws: Workspace, highlight: str | None = None) -> dict[str, Any] | None:
    """Everything the design view shows: the check, the diagrams (with an element
    highlighted from the trace view, if it still exists), the elements to discuss, and the
    decisions."""
    model, requirements = ws.read_design(), ws.read_requirements()
    if model is None:
        return None
    problems = check(model, requirements)
    known = {e for e, _ in elements_of(model, all_diagrams(model, system=ws.name))}
    if highlight not in known:
        highlight = None
    diagrams = all_diagrams(model, system=ws.name, highlight=highlight)
    results, renderer_note = render([d.puml for d in diagrams])
    log = ws.read_decisions()
    return {
        "language_note": limitation(model.tech_stack.language),
        "problems": [_problem(p) for p in problems],
        "highlight": highlight,
        "renderer_note": renderer_note,
        "kinds": [
            {
                "kind": kind,
                "label": label,
                "empty": EMPTY.get(kind, "Nothing to show."),
                "elements": [
                    {"id": e, "label": text}
                    for e, text in elements_of(model, [d for d in diagrams if d.kind == kind])
                ],
                "diagrams": [
                    {**_rendered(d, r), "problems": [_problem(p) for p in problems_of(problems, d)]}
                    for d, r in zip(diagrams, results, strict=True)
                    if d.kind == kind
                ],
            }
            for kind, label in DIAGRAM_KINDS
        ],
        "decisions": [
            {"id": d.id, "label": f"{d.id} — {d.topic}"} for d in (log.decisions if log else [])
        ],
        "decisions_markdown": (
            render_decisions(log).removeprefix("# Design decisions\n")
            if log and log.decisions
            else None
        ),
        "model": model.model_dump(by_alias=True, mode="json", exclude_none=True),
        "api": api_state(ws, model),
    }


def api_state(ws: Workspace, model) -> dict[str, Any]:
    """Step 37: the API contract, and whether the Architect can write it."""
    offers = api_contract.offers_http(model)
    return {
        "offers_http": offers,
        "endpoints": [e.model_dump(mode="json") for e in model.endpoints],
        "openapi": "design/openapi.yaml" if model.endpoints else None,
        "note": (
            "This design offers HTTP but has no API contract yet: the endpoints aren't "
            "checked against the code, and the smoke test calls only the start page."
            if offers and not model.endpoints
            else None
        ),
    }


def api_contract_job(ws: Workspace) -> JobSpec:
    return JobSpec(
        "Writing the API contract",
        api_contract.contract_job(
            ws,
            "The Architect writes the API contract: the endpoints of every component that "
            "offers HTTP.",
        ),
    )


# ---------------------------------------------------------------- the Architect (step 8)


def architect_state(ws: Workspace) -> dict[str, Any]:
    """Where P2 stands before a design exists: why the Architect can't start yet, or its
    questions."""
    design = ws.read_design()
    to_answer = architect.open_questions_to_answer(ws)
    asked = architect.rounds_done(architect.read_questions(ws))
    state = ws.load_state()
    blocked = None
    if design is None and state.artefacts["requirements"] != "approved":
        blocked = "The Architect designs from approved requirements. Approve them first."
    elif design is None and state.phase != "design":  # R1: the developer starts the phase
        blocked = 'The requirements are approved. Click "Start design" to begin.'
    return {
        "has_design": design is not None,
        "blocked": blocked,
        "rounds_done": asked,
        "max_rounds": architect.MAX_ROUNDS,
        "questions": [q.model_dump(mode="json") for q in to_answer],
        "round": max((q.round for q in to_answer), default=0),
    }


def start_job(ws: Workspace) -> JobSpec:
    return JobSpec(
        LABEL,
        architect.architect_job(
            ws, "The Architect reads the approved requirements and the answers so far."
        ),
    )


def answer_job(ws: Workspace, answers: dict[str, str | None]) -> JobSpec:
    to_answer = architect.open_questions_to_answer(ws)
    round_number = max((q.round for q in to_answer), default=0)
    architect.record_answers(ws, answers)
    return JobSpec(
        LABEL,
        architect.architect_job(
            ws, f"Sending your answers (round {round_number}) to the Architect."
        ),
    )


def draft_job(ws: Workspace) -> JobSpec:
    """ "Enough questions, write the design": unanswered questions count as skipped, the
    Architect chooses and records defaults."""
    to_answer = architect.open_questions_to_answer(ws)
    architect.record_answers(ws, {q.id: None for q in to_answer})
    return JobSpec(
        LABEL,
        architect.architect_job(
            ws, "The Architect writes the design now (no more questions).", force_draft=True
        ),
    )


# ---------------------------------------------------------------- review (step 10)


def can_fix_findings(ws: Workspace, proposal_id: str | None) -> tuple[bool, str]:
    """In the design phase, a fix is the Architect's proposal; also for an update of the
    design from the code (step 16) or a change plan (step 17). From the code phase on, a fix
    of the design's own review becomes a change plan, so the code, tests, and deployment
    follow (2026-12-11, the developer's request: "auch wenn ich schon in der code phase bin,
    es sollte dann einfach alles danach nachgezogen werden"). Not while another change runs."""
    phase = ws.load_state().phase
    data = (reviewer.proposal_review(ws, proposal_id) or {}) if proposal_id else {}
    later = bool(data.get("from_code") or data.get("for_change"))
    if phase == "design" or later:
        return True, ""
    if proposal_id is None and _after_design(phase):
        running = plans.load(ws)
        if running is not None and running["status"] != "done":
            return False, (
                f"Change {running['id']} isn't finished yet: finish or end it in the "
                "Maintenance tab first, then fix the findings."
            )
        return True, AFTER_DESIGN_NOTE
    return False, f"Fixes are made in the design phase (the project is in the {phase} phase)."


AFTER_DESIGN_NOTE = (
    "The project is past the design phase: a fix becomes a change plan (Maintenance tab), "
    "which changes the design and then carries it through the code, tests, and deployment."
)


def _after_design(phase: str) -> bool:
    return PHASES.index(phase) >= PHASES.index("code")


def findings_request(findings: list[dict[str, Any]]) -> str:
    """The change request for findings fixed after the design phase: what the Design
    Reviewer found and what it suggests, for the Consistency Keeper's plan."""
    lines = [
        f"- {f['id']} ({f['severity']}, {f['type'].replace('_', ' ')}; "
        f"{', '.join(f['elements'])}): {f['explanation']} Suggested fix: {f['suggested_fix']}"
        for f in findings
    ]
    return (
        "Fix these findings of the Design Reviewer in the design, and carry the change "
        "through everything built from it (code, tests, deployment):\n" + "\n".join(lines)
    )


def review_state(ws: Workspace) -> dict[str, Any] | None:
    reviewer.settle_fixes(ws)
    design = ws.read_design()
    review = reviewer.current_review(ws)
    if design is None or review is None:
        return None
    can_fix, reason = can_fix_findings(ws, None)
    return {
        "summary": review["summary"],
        "findings": review["findings"],
        "outdated": review["fingerprint"] != reviewer.design_fingerprint(design),
        "can_fix": can_fix,
        "fix_reason": reason,
    }


def review_job(ws: Workspace) -> JobSpec:
    return JobSpec(
        "Reviewing the design", reviewer.review_job(ws, "The Design Reviewer reviews the design.")
    )


def fix_job(ws: Workspace, finding_ids: list[str], proposal_id: str | None) -> JobSpec:
    label = "Fixing a finding" if len(finding_ids) == 1 else "Fixing findings"
    if proposal_id is None and _after_design(ws.load_state().phase):
        found = [
            f for f in (reviewer.current_review(ws) or {}).get("findings", [])
            if f["id"] in finding_ids
        ]  # fmt: skip
        return JobSpec(
            "Planning the fix",
            consistency.plan_job(
                ws,
                f"The Consistency Keeper plans the fix of {', '.join(finding_ids)}: the design "
                "first, then everything built from it.",
                findings_request(found),
            ),
        )
    return JobSpec(label, architect.fix_job(ws, finding_ids, proposal_id))


def ignore_finding(
    ws: Workspace, finding_id: str, reason: str, proposal_id: str | None, explanation: str = ""
) -> Notice:
    reviewer.ignore_finding(ws, finding_id, reason, proposal_id)
    note = f"Ignored {finding_id}; later reviews won't report it again."
    if explanation.endswith("(design check)"):
        # Found in the step 10 check: hidden here, it still blocks approval.
        note += " It comes from the design check, so approval stays blocked until it's fixed."
    return Notice("info", note)


# ---------------------------------------------------------------- proposals (step 9)


def proposal_view(ws: Workspace, proposal: Proposal) -> dict[str, Any]:
    """A design proposal: what changes, element by element and per diagram (current vs
    proposed), the decisions, problems of the proposed design, and its review."""
    try:
        current, proposed = ws.read_design(), ws.proposal_result(proposal.id, DESIGN_FILE)
        old_log, new_log = ws.read_decisions(), ws.proposal_result(proposal.id, DECISIONS_FILE)
        requirements = ws.read_requirements()
    except ProposalConflictError as error:
        return {
            "conflict": "This proposal can't be applied anymore: changes accepted since then "
            f"touch the same parts ({', '.join(error.files)}). Discard it and ask again."
        }
    if proposed is None:
        return {"diagrams": [], "other_changes": [], "decisions": []}
    changes = design_diff(current, proposed, ws.proposal_renames(proposal.id))
    pairs = changed_diagrams(current, proposed, system=ws.name, changes=changes)
    sources = [d.puml for pair in pairs for d in pair if d is not None]
    results, renderer_note = render(sources)
    rendered = dict(zip(sources, results, strict=True))
    shown: set[str] = set()
    diagrams = []
    for before, after in pairs:
        diagram = after or before
        own = [c.text() for c in changes if diagram_of(c) == diagram.key]
        shown |= set(own)
        diagrams.append(
            {
                "title": diagram.title,
                "changes": own,
                "current": _rendered(before, rendered.get(before.puml)) if before else None,
                "proposed": _rendered(after, rendered.get(after.puml)) if after else None,
            }
        )
    review = reviewer.proposal_review(ws, proposal.id)
    can_fix, fix_reason = can_fix_findings(ws, proposal.id)
    return {
        "renderer_note": renderer_note,
        "diagrams": diagrams,
        "other_changes": [c.text() for c in changes if c.text() not in shown],
        "no_changes": not changes,
        "decisions": [c.text() for c in decisions_diff(old_log, new_log)],
        "problems": [p.message for p in check(proposed, requirements) if p.blocking],
        "review": (
            {
                "summary": review["summary"],
                "rounds": review.get("rounds"),
                "findings": review["findings"],
                "reviewed_earlier_version": not ws.proposal_is_current(proposal.id),
                "can_fix": can_fix,
                "fix_reason": fix_reason,
            }
            if review is not None
            else None
        ),
    }
