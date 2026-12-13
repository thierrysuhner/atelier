"""P7: the change plan, its steps and next action, and the project's history (step 17)."""

from __future__ import annotations

from typing import Any

from app.agents import bug_fixer, consistency, devops, test_engineer
from app.core import change as plans
from app.core import system_tests
from app.core import whole_change as whole
from app.core.chat import ChatLog, Reply
from app.core.phases import LABELS, PhaseController, PhaseError
from app.core.workspace import Workspace, WorkspaceError
from app.services import JobSpec, Notice


def said(ws: Workspace, reply: Reply) -> Notice:
    """The Keeper's result also goes into the chat (R7), not only into the plan's view."""
    ChatLog(ws.root).append("assistant", reply.text, agent=reply.agent)
    return Notice("success", reply.text)


def interrupted(ws: Workspace, change: dict[str, Any]) -> bool:
    """A step still "running" while no job runs was cut off: a finished or failed job always
    updates its step first. Found in the check after step 21: after a restart the panel only
    said "… is working on it", and the only way out was to end the whole change."""
    found = False
    for step in change["steps"]:
        if step["status"] == "running":
            step["status"] = "pending"
            found = True
    if found:
        plans.save(ws, change)
    return found


def state(ws: Workspace, busy: bool) -> dict[str, Any] | None:
    """The change plan as the developer sees it: its steps and the one thing that's next."""
    change = plans.load(ws)
    if change is None:
        return None
    result: dict[str, Any] = {
        "id": change["id"],
        "summary": change["summary"],
        "kind": plans.KINDS.get(change["kind"], change["kind"]),
        "request": change["request"],
        "status": change["status"],
        "progress": plans.progress_text(change, ws),
        "interrupted": False,
    }
    record = whole.load(ws)  # step 41: a whole change prepared at once
    if record and record["status"] == "preparing" and not busy:
        whole.stop(ws, record, None, "The preparation was interrupted (the environment "
                   "stopped while it ran). Keep what was prepared, or reject a step.")  # fmt: skip
    result["whole"] = (
        {"status": record["status"], "stopped": record.get("stopped")} if record else None
    )
    if change["status"] == "planned":
        result["plan_text"] = plans.plan_text(change)
        result["steps"] = [_step(change, step) for step in change["steps"]]
        result["next"] = {"kind": "approve_plan", "text": "Check the plan, change it if needed, "
                          "and approve it."}  # fmt: skip
        result["can_prepare"] = record is None
        return result
    if not busy:
        result["interrupted"] = interrupted(ws, change)
    action = plans.next_action(ws, change)
    change = plans.load(ws) or change  # next_action may have updated it
    result["steps"] = [_step(change, step) for step in change["steps"]]
    result["next"] = {
        "kind": action.kind,
        "text": action.text,
        "step": action.step,
        "artefact": action.artefact,
        "agent": plans.agent_of(change, action.artefact) if action.artefact else None,
        "waiting_fix": (
            action.kind == "bug_fix"
            and any(bug_fixer.proposal_task(ws, p.id) for p in ws.list_proposals())
        )
        or (action.kind == "fix_system_tests" and bool(system_tests.waiting_proposal(ws))),
        # design_first offers "Run again" / "Go on without it" only after no change (step 17)
        "step_status": change["steps"][action.step]["status"] if action.step is not None else None,
    }
    result["can_prepare"] = record is None and action.kind == "run"
    if record is not None:  # what's next is the review page (also in "Waiting for you")
        result["next"] = {"kind": "review", "text": REVIEW_TEXT[record["status"]], "step": None,
                          "artefact": None, "agent": None}  # fmt: skip
    return result


REVIEW_TEXT = {
    "preparing": "The whole change is being prepared; its review page fills in as it goes.",
    "ready": "Review the whole change: accept and approve all, or reject a step.",
    "stopped": "Preparing the whole change stopped: keep what was prepared and go on step by "
    "step, or reject a step.",
}


def _step(change: dict[str, Any], step: dict[str, Any]) -> dict[str, Any]:
    return {
        "artefact": step["artefact"],
        "label": LABELS[step["artefact"]],
        "agent": plans.agent_of(change, step["artefact"]),
        "action": step["action"],
        "instruction": step["instruction"],
        "affects": step.get("affects", []),
        "status": step["status"],
        "reply": step.get("reply") or "",
    }


def approve_plan(ws: Workspace, steps: list[dict[str, str]]) -> list[Notice]:
    """The developer approves the plan, with their changes to each step (update or keep,
    and its instruction)."""
    change = plans.load(ws)
    if change is None or change["status"] != "planned":
        return [Notice("error", "There is no plan waiting for approval.")]
    if len(steps) != len(change["steps"]):
        return [Notice("error", "The plan changed meanwhile. Please check it again.")]
    for step, edit in zip(change["steps"], steps, strict=True):
        if edit.get("action") not in ("update", "keep"):
            return [Notice("error", "Each step is either updated or kept.")]
        step["action"] = edit["action"]
        step["instruction"] = str(edit.get("instruction", step["instruction"])).strip()
    if not any(s["action"] == "update" for s in change["steps"]):
        return [Notice("error", "The plan must update at least one artefact.")]
    change["status"] = "running"
    plans.save(ws, change)
    return [Notice("success", f"Approved the plan of change {change['id']}.")]


def end(ws: Workspace) -> list[Notice]:
    """Discard a plan, or end a change (what wasn't updated stays stale, R9)."""
    return [said(ws, consistency.end_change(ws))]


def finish(ws: Workspace) -> list[Notice]:
    return [said(ws, consistency.finish(ws))]


def run_step_job(ws: Workspace, index: int) -> JobSpec:
    change = plans.load(ws)
    label = f"Change {change['id']}, step {index + 1}" if change else "Change step"
    return JobSpec(label, consistency.step_job(ws, index))


def adjust(ws: Workspace) -> list[Notice]:
    """ "Let the <agent> fix it": the step's agent fixes what blocks the approval."""
    change = plans.load(ws)
    if change is None:
        return [Notice("error", "There is no change.")]
    action = plans.next_action(ws, change)
    if action.kind != "adjust" or action.step is None:
        return [Notice("error", f"Not possible now: {action.text}")]
    plans.adjust_step(ws, plans.load(ws) or change, action.step, action.problem)
    return []


def bug_fix_job(ws: Workspace) -> JobSpec:
    change = plans.load(ws) or {"id": "?"}
    return JobSpec(
        "Explaining the failing test",
        bug_fixer.fix_job(ws, f"Change {change['id']}: the Bug Fixer looks at the failing tests."),
    )


def design_first(ws: Workspace, index: int) -> list[Notice]:
    consistency.change_design_first(ws, index)
    return []


def retry(
    ws: Workspace, index: int, note: str, bug_not_shown: bool = False, system_only: bool = False
) -> list[Notice]:
    consistency.retry_step(ws, index, note, bug_not_shown=bug_not_shown, system_only=system_only)
    return []


def skip(ws: Workspace, index: int) -> list[Notice]:
    consistency.skip_step(ws, index)
    return []


def approve_artefact(ws: Workspace, artefact: str) -> list[Notice]:
    try:
        PhaseController(ws).approve(artefact)  # the developer's click (R1)
    except (PhaseError, WorkspaceError) as error:
        return [Notice("error", str(error))]
    return [Notice("success", f"Approved {LABELS[artefact]}.")]


def tests_job(ws: Workspace) -> JobSpec:
    change = plans.load(ws) or {"id": "?"}
    return JobSpec(
        "Running the tests",
        test_engineer.test_run_job(ws, f"Change {change['id']}: the tests run again in Docker."),
    )


def system_tests_job(ws: Workspace) -> JobSpec:
    change = plans.load(ws) or {"id": "?"}
    return JobSpec(
        "Running the system tests",
        test_engineer.system_run_job(
            ws, f"Change {change['id']}: the system tests run against the deployment in Docker."
        ),
    )


def fix_system_tests_job(ws: Workspace) -> JobSpec:
    change = plans.load(ws) or {"id": "?"}
    return JobSpec(
        "Fixing the system tests",
        test_engineer.system_test_job(
            ws,
            f"Change {change['id']}: the Test Engineer fixes the failing system tests against "
            "the deployment.",
            developer_message=system_tests.fix_request(system_tests.open_failures(ws), ws.root),
        ),
    )


def write_system_tests_job(ws: Workspace) -> JobSpec:
    change = plans.load(ws) or {"id": "?"}
    design = ws.read_design()
    gaps = system_tests.open_gaps(ws, design) if design else []
    return JobSpec(
        "Writing the system tests",
        test_engineer.system_test_job(
            ws,
            f"Change {change['id']}: the Test Engineer writes the missing system tests.",
            developer_message=system_tests.gap_request(gaps),
        ),
    )


def smoke_job(ws: Workspace) -> JobSpec:
    change = plans.load(ws) or {"id": "?"}
    return JobSpec(
        "Running the smoke test",
        devops.smoke_job(ws, f"Change {change['id']}: the smoke test runs again."),
    )


# ---------------------------------------------------------------- history


def history(ws: Workspace) -> list[dict[str, Any]]:
    tags = ws.tags_by_commit()
    return [{**entry, "tags": tags.get(entry["commit"], [])} for entry in ws.history(limit=30)]


def restore(ws: Workspace, commit: str) -> list[Notice]:
    try:
        done = ws.restore(commit)
    except WorkspaceError as error:
        return [Notice("error", str(error))]
    if done:
        return [Notice("success", f"Restored {commit[:7]}.")]
    return [Notice("info", "That version is the current one.")]
