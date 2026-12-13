"""P7: drift between design, code, and deployment, and the two ways to fix it (step 16)."""

from __future__ import annotations

from typing import Any

from app.agents import api_contract, architect, developer, devops
from app.core import change as plans
from app.core import drift
from app.core.drift import DriftItem, DriftReport, detect
from app.core.workspace import Workspace, WorkspaceError, artefact_of
from app.services import JobSpec

LABELS = {
    "design": "Update design from code",
    "code": "Change code to match design",
    "deployment": "Change deployment to match design",
}
SHORT = {"design": "Update design", "code": "Change code", "deployment": "Change deployment"}
WHERE = {"design": "Design tab", "code": "Code tab", "deployment": "Deployment tab"}
TABS = {
    "requirements": "Requirements tab",
    "design": "Design tab",
    "code": "Code tab",
    "tests": "Tests tab",
    "deployment": "Deployment tab",
}


def drift_report(ws: Workspace) -> DriftReport:
    """The report, or an inactive one with the reason if a file can't be read (R8)."""
    try:
        return detect(ws)
    except WorkspaceError as error:
        return DriftReport(note=f"Consistency can't be checked: {error}")


def refusals(ws: Workspace) -> dict[str, str | None]:
    """Why a direction can't be chosen now (the agent would refuse), or None."""
    state = ws.refresh_status()
    design = None
    if state.artefacts["requirements"] != "approved":
        design = "Approve the requirements first: the Architect designs only from them."
    return {
        "design": design,
        "code": developer._refusal(ws),
        "deployment": devops._refusal(ws),
    }


def waiting_proposals(ws: Workspace) -> list[tuple[str, str | None]]:
    """(label, artefact) of the proposals waiting for Accept or Discard. While one waits, a
    second fix would only conflict with it (found in the step 16 browser check)."""
    found = []
    for proposal in ws.list_proposals():
        changes = ws.proposal_changes(proposal.id)
        if not changes:  # an empty one a stopped job left: no tab shows it, CleanUp removes it
            continue  # (found in the 2026-12-11 night check: it blocked every drift fix)
        artefacts = [a for f in changes if (a := artefact_of(f))]
        found.append((proposal.label, artefacts[0] if artefacts else None))
    return found


def blocked_reasons(ws: Workspace) -> tuple[dict[str, str | None], list[str]]:
    """Why each direction can't be chosen now, and the notes that explain it: a waiting
    proposal, or a change in progress (found in the check after the larger showcase: halfway
    through a change the design is ahead of the code, and "Update design" would have undone
    the approved step)."""
    reasons = refusals(ws)
    notes = []
    waiting = waiting_proposals(ws)
    if waiting:
        notes.append(
            "Waiting for you: "
            + "; ".join(f"{label} ({TABS.get(a or '', 'its tab')})" for label, a in waiting)
            + ". Accept or discard it there; the differences stay listed until then."
        )
        reasons = dict.fromkeys(
            reasons, "A proposed change is waiting: accept or discard it first."
        )
    change = plans.load(ws)
    if change is not None and change["status"] in ("planned", "running"):
        notes.append(
            f"Change {change['id']} is in progress: its next steps bring the other "
            "artefacts in line, so the differences are listed only for information."
        )
        reasons = dict.fromkeys(
            reasons, f"Change {change['id']} is in progress: end it first to fix these here."
        )
    return reasons, notes


def state(ws: Workspace) -> dict[str, Any]:
    report = drift_report(ws)
    reasons, notes = blocked_reasons(ws) if report.drift else ({}, [])
    return {
        "active": report.active,
        "drift": report.drift,
        "note": report.note,
        "hand_edits": report.hand_edits,
        "accepted": len(report.accepted),
        "items": [
            {
                "key": item.key,
                "message": item.message,
                "diagrams": list(item.diagrams),
                "trace": list(item.trace),
                "tests": len(item.tests),
                "directions": [
                    {
                        "direction": d,
                        "label": SHORT[d],
                        "help": LABELS[d],
                        "blocked": reasons.get(d),
                    }  # fmt: skip
                    for d in item.directions
                ],
            }
            for item in report.items
        ],
        "notes": notes,
    }


def _lines(items: list[DriftItem]) -> str:
    return "\n".join(f"- {item.message}" for item in items)


def fix_job(ws: Workspace, direction: str, items: list[DriftItem]) -> JobSpec:
    count = f"{len(items)} difference(s)"
    routes = [i for i in items if i.kind in drift.ENDPOINT_KINDS]
    if direction == "design" and routes and len(routes) == len(items):
        # Step 37: the API contract is written in its own mode of the Architect.
        return JobSpec(
            "Updating the API contract from the code",
            api_contract.contract_job(
                ws,
                f"You chose Update design from code for {count} in the API contract. The "
                "Architect updates the endpoints to the routes in the code.",
                from_code=[item.to_dict() for item in items],
            ),
        )
    if direction == "design" and routes:
        items = [i for i in items if i.kind not in drift.ENDPOINT_KINDS]
        count = f"{len(items)} difference(s) (the API contract's ones after that, on their own)"
    if direction == "design":
        return JobSpec(
            "Updating the design from the code",
            architect.architect_job(
                ws,
                f"You chose Update design from code for {count}. The Architect reads the code "
                "concerned and proposes the design change; the Design Reviewer checks it.",
                from_code=[item.to_dict() for item in items],
            ),
        )
    if direction == "code":
        return JobSpec(
            "Changing the code to match the design",
            developer.developer_job(
                ws,
                f"You chose Change code to match design for {count}. The Developer changes the "
                "code; the other differences stay as they are.",
                developer_message="Change the code so it matches the approved design for these "
                f"differences (leave the others alone):\n{_lines(items)}",
                fix_only=[item.message for item in items],
            ),
        )
    return JobSpec(
        "Changing the deployment to match the design",
        devops.devops_job(
            ws,
            f"You chose Change deployment to match design for {count}. The DevOps agent "
            "changes the deployment and runs the smoke test.",
            developer_message=f"Change the deployment so it matches the design:\n{_lines(items)}",
        ),
    )


def fix(ws: Workspace, direction: str, keys: list[str] | None) -> JobSpec:
    """The fix for these differences (all that can go this way if no keys are given).
    Refused with a WorkspaceError when the direction can't be chosen now."""
    if direction not in LABELS:
        raise WorkspaceError(f"Unknown direction {direction!r}.")
    report = drift_report(ws)
    items = [
        i for i in report.items if direction in i.directions and (keys is None or i.key in keys)
    ]
    if not items:
        raise WorkspaceError("None of these differences can be fixed that way (any more).")
    reason = blocked_reasons(ws)[0].get(direction)
    if reason:
        raise WorkspaceError(reason)
    return fix_job(ws, direction, items)
