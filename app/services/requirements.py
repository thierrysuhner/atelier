"""P1: the Requirements Analyst's questions and the requirements table (step 6)."""

from __future__ import annotations

from pydantic import ValidationError

from app.agents import requirements as analyst
from app.agents import requirements_review
from app.agents import requirements_reviewer as reviewer
from app.core.requirements_check import check
from app.core.schemas import Requirement, RequirementsDoc
from app.core.workspace import Workspace, WorkspaceError
from app.services import JobSpec, Notice

COLUMNS = ["id", "title", "type", "priority", "description"]
LABEL = "Clarifying requirements"


def state(ws: Workspace) -> dict[str, object]:
    """Where P1 stands: questions to answer, or the draft and its quality check."""
    doc = ws.read_requirements()
    to_answer = analyst.open_questions_to_answer(doc)
    has_requirements = doc is not None and bool(doc.requirements)
    problems = check(doc) if has_requirements else []
    review = requirements_review.last_review(ws) if has_requirements else None
    return {
        "has_requirements": has_requirements,
        "rounds_done": analyst.rounds_done(doc),
        "max_rounds": analyst.MAX_ROUNDS,
        "questions": [q.model_dump(mode="json") for q in to_answer],
        "round": max((q.round for q in to_answer), default=0),
        "open_questions": [p.element for p in problems if p.kind == "open_question"],
        "problems": [
            {"element": p.element, "message": p.message, "blocking": p.blocking}
            for p in problems
            if p.kind != "open_question"
        ],
        "rows": [{c: getattr(r, c) for c in COLUMNS} for r in doc.requirements] if doc else [],
        # Step 36: the analyst's review for conflicts and overlaps (on request, a warning).
        "can_review": has_requirements,
        "review": {**review, "current": requirements_review.is_current(review, doc)}
        if review
        else None,
        # 2026-12-11: what is found now, each with a Resolve button (and Resolve all).
        "conflicts": requirements_review.known_conflicts(ws, doc),
        # Step 62: the Requirements Reviewer's findings, each with Fix and Ignore.
        "findings_review": findings_state(ws, doc) if has_requirements else None,
    }


AFTER_DESIGN_NOTE = (
    "The project is past the design phase: a fix becomes a change plan (Maintenance tab), "
    "which changes the requirements and then carries it through everything built from them."
)


def _after_design(ws: Workspace) -> bool:
    from app.core.phases import PHASES

    return PHASES.index(ws.load_state().phase) >= PHASES.index("code")


def findings_state(ws: Workspace, doc: RequirementsDoc | None) -> dict[str, object] | None:
    """The last review of the Requirements Reviewer (step 62), or None."""
    reviewer.settle_fixes(ws)
    review = reviewer.last_review(ws)
    if review is None or doc is None:
        return None
    return {
        "summary": review["summary"],
        "findings": review["findings"],
        "outdated": review["fingerprint"] != requirements_review.fingerprint(doc),
        "can_fix": True,
        "fix_reason": AFTER_DESIGN_NOTE if _after_design(ws) else "",
    }


def findings_review_job(ws: Workspace) -> JobSpec:
    """ "Review requirements": the Requirements Reviewer reviews them (step 62)."""
    return JobSpec(
        "Reviewing the requirements",
        reviewer.review_job(ws, "The Requirements Reviewer reviews the requirements."),
    )


def fix_findings_job(ws: Workspace, finding_ids: list[str]) -> JobSpec:
    label = "Fixing a finding" if len(finding_ids) == 1 else "Fixing findings"
    after = _after_design(ws)
    return JobSpec("Planning the fix" if after else label, reviewer.fix_job(ws, finding_ids, after))


def ignore_finding(ws: Workspace, finding_id: str, reason: str) -> Notice:
    reviewer.ignore_finding(ws, finding_id, reason)
    return Notice("info", f"Ignored {finding_id}; later reviews won't report it again.")


def start_job(ws: Workspace) -> JobSpec:
    """ "Let the analyst read the description" / "Continue" (same text as in step 6)."""
    return JobSpec(
        LABEL,
        analyst.analyst_job(
            ws, "The Requirements Analyst reads your description and the answers so far."
        ),
    )


def answer_job(ws: Workspace, answers: dict[str, str | None]) -> JobSpec:
    """Saves the answers (an untouched question counts as skipped, R2), then the analyst
    continues."""
    to_answer = analyst.open_questions_to_answer(ws.read_requirements())
    round_number = max((q.round for q in to_answer), default=0)
    analyst.record_answers(ws, answers)
    return JobSpec(
        LABEL,
        analyst.analyst_job(
            ws, f"Sending your answers (round {round_number}) to the Requirements Analyst."
        ),
    )


def draft_job(ws: Workspace) -> JobSpec:
    """ "Enough questions, write the draft"."""
    return JobSpec(
        "Writing the requirements draft",
        analyst.analyst_job(
            ws,
            "The Requirements Analyst writes the draft now (no more questions).",
            force_draft=True,
        ),
    )


def review_job(ws: Workspace) -> JobSpec:
    """ "Look for conflicts": the analyst reviews the requirements (step 36)."""
    return JobSpec(
        "Looking for conflicts",
        requirements_review.review_job(
            ws,
            "The Requirements Analyst looks for conflicts and overlaps between the requirements.",
        ),
    )


def resolve_job(ws: Workspace, keys: list[str] | None) -> JobSpec:
    """Resolve these conflicts (all if none are named): until the design is approved, the
    analyst changes the requirements; later a change plan carries it through everything
    built from them (as for the chat)."""
    from app.agents import consistency
    from app.core.phases import PHASES

    found = requirements_review.known_conflicts(ws, ws.read_requirements())
    chosen = [f for f in found if keys is None or f["key"] in keys]
    request = requirements_review.resolve_request(chosen)
    one = chosen[0]
    what = (
        f"{len(chosen)} conflict(s) and overlap(s)"
        if len(chosen) > 1
        else f"the {one['kind']} of {', '.join(one['ids'])}"
    )
    if PHASES.index(ws.load_state().phase) >= PHASES.index("code"):
        return JobSpec(
            "Planning the change",
            consistency.plan_job(
                ws, f"The Consistency Keeper plans how to resolve {what}.", request
            ),
        )
    return JobSpec(
        "Resolving conflicts",
        analyst.analyst_job(
            ws, f"The Requirements Analyst resolves {what}.", developer_message=request
        ),
    )


def save_table(ws: Workspace, doc: RequirementsDoc, rows: list[dict]) -> tuple[str, str]:
    """Save the table's rows as the developer's edit. Returns (kind, message) for the tab.
    An emptied cell is refused with a message (it used to crash or save an empty title)."""
    empty = [
        f"{row['id']} {column}"
        for row in rows
        for column in COLUMNS[1:]
        if not str(row.get(column) or "").strip()
    ]
    if empty:
        return "error", f"Not saved: empty cell(s): {', '.join(empty)}."
    known = {r.id for r in doc.requirements}
    added = [str(row.get("id") or "(no ID)") for row in rows if row.get("id") not in known]
    if added:  # found in the 2026-12-11 night check: "Saved the table." and the row was gone
        return "error", (
            f"Not saved: the table changes existing requirements only ({', '.join(added)}). "
            "Ask the Requirements Analyst in the chat for a new one."
        )
    by_id = {row["id"]: row for row in rows}
    try:
        updated = [
            Requirement.model_validate(
                {**r.model_dump(by_alias=True), **{c: by_id[r.id][c] for c in COLUMNS[1:]}}
            )
            for r in doc.requirements
        ]
        ws.write_requirements(
            doc.model_copy(update={"requirements": updated}),
            author="developer",
            message="Edit requirements (table)",
        )
    except KeyError:
        return "error", "Not saved: the requirements changed meanwhile. Please try again."
    except (ValidationError, WorkspaceError) as error:
        return "error", f"Not saved: {error}"
    return "success", "Saved the table."


def save_table_notice(ws: Workspace, rows: list[dict]) -> Notice:
    doc = ws.read_requirements()
    if doc is None:
        return Notice("error", "There are no requirements yet.")
    kind, text = save_table(ws, doc, rows)
    return Notice(kind, text)  # type: ignore[arg-type]
