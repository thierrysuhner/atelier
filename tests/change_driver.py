"""Drives a change plan the way the developer does in the app (step 17): approve the plan,
run each step, accept each proposal, approve, run tests and the smoke test, finish.
Used by the recorded tests and by live checks; not a test file itself."""

from __future__ import annotations

import asyncio

from app.agents import bug_fixer, consistency, devops, test_engineer
from app.core import change as plans
from app.core.phases import PhaseController
from app.core.workspace import Workspace


def accept_step(ws: Workspace, step: dict) -> None:
    """Accept a step's proposals as the tabs do (fixes through the Bug Fixer), and run what
    the tabs run after Accept: the tests after code or tests, the smoke test after the
    deployment."""
    for proposal in step.get("proposals", []):
        if proposal not in {p.id for p in ws.list_proposals()}:
            continue
        if bug_fixer.proposal_task(ws, proposal):
            bug_fixer.accept_fix(ws, proposal)
        else:
            ws.accept_proposal(proposal)
    fresh = Workspace(ws.root)
    if step["artefact"] in ("code", "tests") and fresh.files_of("tests"):
        test_engineer.run_and_save(fresh)
    if step["artefact"] == "deployment":
        devops.run_and_save(fresh)


def drive(
    ws: Workspace, log=print, max_actions: int = 40, stop_at: tuple[str, ...] = ()
) -> plans.Action | str:
    """Until the change is finished ("done"), or stops (the Action that stopped it, or one
    of the kinds in `stop_at`)."""
    for _ in range(max_actions):
        fresh = Workspace(ws.root)
        change = plans.load(fresh)
        if change is None:
            return "done"
        action = plans.next_action(fresh, change)
        log(f"next: {action.kind} {action.text}")
        if action.kind in stop_at:
            return action
        if action.kind == "approve_plan":
            change["status"] = "running"
            plans.save(fresh, change)
        elif action.kind == "run":
            reply = asyncio.run(consistency.run_step(fresh, lambda t: None, action.step))
            log(f"   {reply.agent}: {' '.join(reply.text.split())[:300]}")
        elif action.kind == "wait":
            accept_step(fresh, plans.load(fresh)["steps"][action.step])
        elif action.kind == "approve":
            PhaseController(fresh).approve(action.artefact)
        elif action.kind == "run_tests":
            log(f"   tests: {test_engineer.run_summary(test_engineer.run_and_save(fresh))}")
        elif action.kind == "run_smoke":
            log(f"   smoke: {devops.run_and_save(fresh)['message']}")
        elif action.kind == "run_system_tests":
            result = test_engineer.run_system_and_save(fresh)
            log(f"   system tests: {test_engineer.run_summary(result)}")
        elif action.kind == "bug_fix":
            reply = asyncio.run(bug_fixer.propose_fix(fresh, lambda t: None))
            log(f"   {reply.agent}: {' '.join(reply.text.split())[:300]}")
            fixes = [p.id for p in fresh.list_proposals() if bug_fixer.proposal_task(fresh, p.id)]
            if not fixes:
                return action
            accept_step(fresh, {"artefact": "tests", "proposals": fixes})
        elif action.kind == "adjust":
            plans.adjust_step(fresh, change, action.step, action.problem)
        elif action.kind == "finish":
            log(f"   {consistency.finish(fresh).text}")
            return "done"
        else:
            return action
    return plans.next_action(Workspace(ws.root), plans.load(Workspace(ws.root)))
