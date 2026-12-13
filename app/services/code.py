"""P4: the Developer, the structure check, and the code with its trace tags (step 13)."""

from __future__ import annotations

from typing import Any

from app.agents import developer
from app.core import change as plans
from app.core import code_quality
from app.core.chat import ChatLog, Reply
from app.core.jobs import Progress
from app.core.llm import log_event
from app.core.phases import PHASES
from app.core.structure_check import (
    accept_differences,
    accepted_differences,
    accepted_keys,
    check_folder,
    difference_key,
    is_accepted,
    read_structure,
)
from app.core.workspace import Proposal, Workspace, WorkspaceError
from app.languages import adapter_for, limitation
from app.services import JobSpec


def state(ws: Workspace) -> dict[str, Any] | None:
    """What the code view shows above the files: whether the Developer can start, stale
    code, and the structure check."""
    design = ws.read_design()
    if design is None:
        return None
    current = ws.refresh_status()
    approved = current.artefacts["design"] == "approved"
    result: dict[str, Any] = {
        "language_note": limitation(design.tech_stack.language),
        "has_code": bool(ws.files_of("code")),
        "can_write": False,
        "blocked": None,
        "stale": None,
        "structure": None,
    }
    if not result["has_code"]:
        # From P3 on (W4 of the 2026-12-11 night check: a restored older version in P7).
        if PHASES.index(current.phase) >= PHASES.index("code"):
            # A running change writes it in its own step (review of PR #15).
            if refusal := plans.tab_refusal(ws, "code"):
                result["blocked"] = refusal
            elif approved:
                result["can_write"] = True
            else:
                result["blocked"] = (
                    "The Developer writes code from the approved design. Approve it first."
                )
        return result
    in_change = plans.tab_refusal(ws, "code")
    if current.artefacts["code"] == "stale":
        result["stale"] = {
            "can_update": approved and in_change is None,
            "text": in_change
            or (
                "The design changed after this code was written."
                if approved
                else "The design changed. Approve it, then update the code."
            ),
        }
    result["structure"] = structure(ws, design)
    if result["structure"].get("supported"):
        result["structure"]["fix_refusal"] = in_change
    result["quality"] = quality(ws, design)
    if result["quality"]["supported"]:
        result["quality"]["fix_refusal"] = in_change
    return result


def quality(ws: Workspace, design) -> dict[str, Any]:
    """Step 38: the last lint and type check, whether it is still current, and which
    errors are accepted."""
    if adapter_for(design.tech_stack.language).quality_command(ws.root) is None:
        return {"supported": False, "note": "This language has no linter or type checker here."}
    result = code_quality.current(ws)
    last = code_quality.last_checked(ws)
    saved = code_quality.accepted(ws)
    keys = set(saved.get("keys", []))
    findings = [
        {**f.to_dict(), "accepted": f.severity == "error" and f.key in keys}
        for f in code_quality.current_findings(ws) or []
    ]
    errors = [f for f in findings if f["severity"] == "error"]
    return {
        "supported": True,
        "current": result is not None,
        "checked": (result or last or {}).get("time"),
        "note": (result or {}).get("note"),
        "errors": errors,
        "warnings": [f for f in findings if f["severity"] == "warning"],
        "open": len([f for f in errors if not f["accepted"]]),
        "accepted_note": saved.get("note") or "",
    }


def structure(ws: Workspace, design) -> dict[str, Any]:
    """The structure check: the differences from the design, which are accepted, which
    are still open."""
    code = read_structure(ws.root, design)
    if not code.supported:
        return {"supported": False, "note": code.note or "This language has no structure check."}
    differences = check_folder(ws.root, design)
    saved = accepted_differences(ws)
    accepted = {difference_key(m) for m in saved["differences"]}
    return {
        "supported": True,
        "note": saved.get("note") or "",
        "differences": [
            {
                "kind": d.kind,
                "element": d.element,
                "message": d.message,
                "accepted": is_accepted(d, accepted),
            }
            for d in differences
        ],
        "open": [d.message for d in open_differences(differences, accepted)],
        "only_syntax": all(d.kind == "syntax" for d in open_differences(differences, accepted)),
    }


def open_differences(differences, accepted: set[str]) -> list:
    """`accepted`: the keys of the accepted differences (`accepted_keys`)."""
    return [d for d in differences if not is_accepted(d, accepted)]


def write_job(ws: Workspace) -> JobSpec:
    return JobSpec(
        "Writing the code",
        developer.developer_job(ws, "The Developer reads the approved design and writes the code."),
    )


def update_job(ws: Workspace) -> JobSpec:
    """The design changed: the Developer updates the code."""
    return JobSpec(
        "Updating the code",
        developer.developer_job(
            ws,
            "The Developer updates the code to match the changed design.",
            developer_message="Update the code so it matches the approved design.",
            fix_differences=True,
        ),
    )


def fix_job(ws: Workspace) -> JobSpec:
    """ "Fix them": the Developer fixes the open differences from the design."""
    design = ws.read_design()
    differences = check_folder(ws.root, design) if design else []
    still_open = open_differences(differences, accepted_keys(ws))
    return JobSpec(
        "Fixing the code",
        developer.developer_job(
            ws,
            "The Developer fixes the differences from the design.",
            developer_message="Fix these differences from the design:\n"
            + "\n".join(f"- {d.message}" for d in still_open),
            fix_differences=True,
        ),
    )


def quality_job(ws: Workspace) -> JobSpec:
    """ "Check now": the linter and the type checker on the code as it is (no AI)."""
    chat = ChatLog(ws.root)

    async def run(progress: Progress) -> Reply:
        progress("Running the linter and type checker in Docker …")
        report = code_quality.check(ws)
        if not report.ran:
            text = report.note or "The linter and type checker couldn't run."
        else:
            text = (
                f"Lint and type check: {len(report.errors)} error(s), "
                f"{len(report.warnings)} warning(s)." + (f" {report.note}" if report.note else "")
            )
        log_event(ws.root, developer.AGENT_NAME, text)
        reply = Reply(developer.AGENT_NAME, text)
        chat.append("assistant", reply.text, agent=reply.agent, context={"tab": "code"})
        return reply

    return JobSpec("Running the linter and type checker", run)


def quality_fix_job(ws: Workspace) -> JobSpec:
    """ "Fix them": the Developer fixes the errors the linter and type checker found."""
    keys = set(code_quality.accepted(ws).get("keys", []))
    errors = [
        f for f in code_quality.current_findings(ws) or []
        if f.severity == "error" and f.key not in keys
    ]  # fmt: skip
    return JobSpec(
        "Fixing the code",
        developer.developer_job(
            ws,
            "The Developer fixes the errors the linter and type checker found.",
            developer_message="Fix these errors found by the linter and type checker:\n"
            + "\n".join(f"- {f.text()}" for f in errors),
            fix_quality=True,
        ),
    )


def accept_quality(ws: Workspace, note: str) -> int:
    return code_quality.accept(ws, note)


def accept(ws: Workspace, note: str) -> None:
    design = ws.read_design()
    if design is None:
        raise WorkspaceError("There is no design to compare the code with.")
    accept_differences(ws, check_folder(ws.root, design), note)


# ---------------------------------------------------------------- the code view


def elements_in_file(ws: Workspace, path: str) -> list[tuple[str, str, int, list[str]]]:
    """(element ID, name, line, trace tags) of what's in this file."""
    try:
        design = ws.read_design()
    except WorkspaceError:
        return []
    if design is None or not path.startswith("src/"):
        return []
    found = []
    for item in read_structure(ws.root, design).classes:
        if f"src/{item.file}" != path:
            continue
        found.append((f"class:{item.name}", item.name, item.line, item.tags))
        for method in item.methods:
            if method.name.startswith("__") or method.name == "constructor":
                continue
            element = f"method:{item.name}.{method.name}"
            found.append((element, f"{item.name}.{method.name}", method.line, method.tags))
    return found


def code_elements(ws: Workspace) -> set[str]:
    """The classes and methods in the code (what the chat can be about)."""
    try:
        design = ws.read_design()
    except WorkspaceError:
        return set()
    if design is None:
        return set()
    found: set[str] = set()
    for item in read_structure(ws.root, design).classes:
        found.add(f"class:{item.name}")
        found |= {f"method:{item.name}.{m.name}" for m in item.methods}
    return found


def element_exists(ws: Workspace, element: str) -> bool:
    if element.startswith("file:"):
        return element.removeprefix("file:") in ws.files_of("code")
    return element in code_elements(ws)


def proposal_differences(ws: Workspace, proposal: Proposal) -> list[str] | None:
    """Before Accept: the differences from the design this change would add (None: the
    language has no structure check)."""
    try:
        design = ws.read_design()
    except WorkspaceError:
        return None
    if design is None or not read_structure(proposal.path, design).supported:
        return None
    current = {d.message for d in check_folder(ws.root, design)}
    return [d.message for d in check_folder(proposal.path, design) if d.message not in current]
