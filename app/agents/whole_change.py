"""Step 41: *Prepare the whole change*. The change plan runs to the end in a preview (see
app/core/whole_change.py): our code does what the developer's clicks do step by step (run
the step, accept its proposal, run the tests or the smoke test, approve), but only in the
preview, so the next agent gets the previous step's proposed result as its input. The first
thing the developer would have to decide (a check that fails, a fix to choose) stops the run,
with the step named and why. A step whose agent changed nothing goes on without it, as "Go on
without it" would; its answer is on the review page, where the step can be rejected.
"""

from __future__ import annotations

import inspect
from typing import Any

from app.agents import devops, test_engineer
from app.agents.consistency import AGENT_NAME, _job, run_step, skip_step
from app.core import change as plans
from app.core import requirements_check, test_weakening
from app.core import whole_change as whole
from app.core.chat import Reply, states_no_change
from app.core.deploy_check import last_smoke
from app.core.diagram_check import check
from app.core.jobs import Progress
from app.core.llm import log_event
from app.core.phases import LABELS, PhaseController, PhaseError
from app.core.structure_check import open_differences
from app.core.test_results import base_name, failing, last_run, read_tests, run_is_current
from app.core.workspace import Workspace, WorkspaceError
from app.languages import is_supported

MAX_ACTIONS = 40  # a plan of five steps needs about 15; more means it goes round in circles
CHECKS = {  # what the developer would run themselves, step by step
    "run_tests": lambda ws, text: test_engineer.test_run_job(ws, text),
    "run_smoke": lambda ws, text: devops.smoke_job(ws, text),
    "run_system_tests": lambda ws, text: test_engineer.system_run_job(ws, text),
}


def _step_of(change: dict[str, Any], artefact: str | None) -> int | None:
    return next((i for i, s in enumerate(change["steps"]) if s["artefact"] == artefact), None)


def check_line(ws: Workspace, artefact: str) -> tuple[str, bool, str] | None:
    """The check of an artefact as the review page shows it: name, passed, what it found."""
    if artefact == "requirements":
        problems = requirements_check.check(ws.read_requirements())
        blocking = [p for p in problems if p.blocking]
        found = f"{len(blocking)} problem(s), {len(problems) - len(blocking)} warning(s)"
        return "Requirements check", not blocking, found if problems else "no problems"
    if artefact == "design":
        design = ws.read_design()
        if design is None:
            return None
        problems = check(design, ws.read_requirements())
        blocking = [p for p in problems if p.blocking]
        found = f"{len(blocking)} problem(s), {len(problems) - len(blocking)} warning(s)"
        return "Design check", not blocking, found if problems else "no problems"
    if artefact == "code":
        design = ws.read_design()
        if design is not None and not is_supported(design.tech_stack.language):
            # Found in the 2026-12-11 night check: a Go change said "matches the design".
            return "Structure check", True, f"not available for {design.tech_stack.language}"
        found = open_differences(ws)
        text = f"{len(found)} difference(s) from the design" if found else "matches the design"
        return "Structure check", not found, text
    if artefact == "tests":
        run = last_run(ws)
        if run is None:
            return None
        return "Tests", bool(run.get("ok")), test_engineer.run_summary(run)
    if artefact == "deployment":
        smoke = last_smoke(ws)
        if smoke is None:
            return None
        return "Smoke test", bool(smoke.get("ok")), str(smoke.get("message") or "")
    return None


def _shows_the_bug(ws: Workspace, view: Workspace) -> tuple[bool, str]:
    """Whether a test this change adds or changes fails, in a run of the tests as they are
    now. Review of PR #15: any failing test counted, an old one too, and an older run. A
    language whose tests can't be read: any failing test (nothing else can be told)."""
    run, design = last_run(view), view.read_design()
    if not run_is_current(view, run):
        return False, "The run is older than the tests, so it shows nothing yet."
    found = failing(run)
    if design is not None and is_supported(design.tech_stack.language):
        before = {(t.file, base_name(t.name)): t.source for t in read_tests(ws.root, design)}
        touched = {
            (t.file, base_name(t.name))
            for t in read_tests(view.root, design)
            if before.get((t.file, base_name(t.name))) != t.source
        }
        found = [t for t in found if (t.get("file"), base_name(t["name"])) in touched]
    return bool(found), "No new test fails, so none shows the bug."


def _note(ws: Workspace, record: dict[str, Any], change: dict[str, Any], artefact: str) -> None:
    view = whole.preview(ws) or ws
    step, line = _step_of(change, artefact), check_line(view, artefact)
    if step is None or line is None:
        return
    if artefact == "tests":
        # Found in the 2026-12-11 night check: in a bug report (tests, then code) the run
        # after the fix replaced the one that showed the bug, on the tests step, and the
        # code step showed no run. A run belongs to the last step changed before it.
        later = [o["step"] for o in record["order"] if "commit" in o and o["step"] > step]
        if later:
            step = later[-1]
        elif change.get("kind") == "bug_report":
            shown, why = _shows_the_bug(ws, view)
            line = ("The new tests fail first", shown, line[2] if shown else f"{line[2]} {why}")
    whole.note_check(ws, record, step, *line)


async def prepare(ws: Workspace, progress: Progress) -> Reply:
    ws = Workspace(ws.root)
    change = plans.load(ws)
    if change is None or change["status"] != "running":
        return Reply(AGENT_NAME, "There is no approved change plan to prepare.")
    try:
        record, view = whole.start(ws, change)
    except WorkspaceError as error:
        return Reply(AGENT_NAME, str(error))
    log_event(ws.root, AGENT_NAME, f"{change['id']}: preparing the whole change")
    done: list[tuple[str, Any, Any]] = []
    action: plans.Action | None = None
    try:
        for _ in range(MAX_ACTIONS):
            change = plans.load(view) or change
            action = plans.next_action(view, change)
            key = (action.kind, action.step, action.artefact)
            if action.kind == "finish":
                whole.ready(ws, record)
                return _reply(ws, record, change)
            if done[-1:] == [key] and action.kind != "run":
                # The same thing again right after it ran: it didn't help (e.g. the tests
                # still out of date after their run). The developer decides.
                return _stopped(ws, record, change, action.step, action.text)
            done.append(key)
            if action.kind == "run":
                step = change["steps"][action.step]
                progress(f"Step {action.step + 1}: the {plans.agent_of(change, step['artefact'])} "
                         f"updates {LABELS[step['artefact']]} …")  # fmt: skip
                await run_step(view, progress, action.step)
            elif action.kind == "wait" and action.step is not None and _proposed(change, action):
                step = change["steps"][action.step]
                weak = _weakened(view, step["proposals"])
                if weak:
                    # Review of PR #13: K3's warning stands above the diff and asks for
                    # "Accept anyway"; the whole change accepted it without either.
                    whole.note_check(ws, record, action.step, "Tests kept", False,
                                     f"{len(weak)} existing test(s) weakened")  # fmt: skip
                    return _stopped(
                        ws, record, change, action.step,
                        f"{test_weakening.warning(weak)}\nOnly you can accept that: go on "
                        "step by step, or reject the step with a note.",
                    )  # fmt: skip
                for proposal in step["proposals"]:
                    commit = view.accept_proposal(
                        proposal,
                        f"Change {change['id']}, step {action.step + 1}: "
                        f"{LABELS[step['artefact']]} ({plans.agent_of(change, step['artefact'])})",
                    )
                    whole.note_commit(ws, record, action.step, commit)
            elif action.kind == "approve" and action.artefact:
                PhaseController(view).approve(action.artefact)  # in the preview only (R1)
                whole.note_approval(ws, record, action.artefact)
                _note(ws, record, change, action.artefact)
            elif (
                action.kind == "decide"
                and action.step is not None
                and states_no_change(change["steps"][action.step].get("reply") or "")
            ):
                # Its agent found nothing to change and said why: as "Go on without it" step
                # by step. Its answer is on the review page, and rejecting the step there
                # runs it again with the developer's note (R2). Anything else that changed
                # nothing (a question, "Working on it.") stops below: found in the
                # 2026-12-09 run, it went on with a green check (step 48).
                skip_step(view, action.step)
                whole.note_check(ws, record, action.step, "No change", True,
                                 f"The {plans.agent_of(change, action.artefact or '')} changed "
                                 "nothing; its answer is below.")  # fmt: skip
            elif action.kind in CHECKS:
                run = CHECKS[action.kind](view, f"Change {change['id']}: {action.text}")
                result = run(progress)
                if inspect.isawaitable(result):
                    await result
                _note(ws, record, change, action.artefact or "")
            else:
                # adjust, blocked, decide, bug_fix, design_first, rerun_test, stopped, ...:
                # the developer's call.
                step = action.step if action.step is not None else _step_of(change, action.artefact)
                if action.kind == "decide" and step is not None:
                    whole.note_check(ws, record, step, "No change", False,
                                     f"The {plans.agent_of(change, action.artefact or '')} "
                                     "changed nothing and didn't say why; its answer is "
                                     "below.")  # fmt: skip
                elif action.artefact:
                    _note(ws, record, change, action.artefact)  # the check that stopped it
                return _stopped(ws, record, change, step, action.text)
        return _stopped(ws, record, change, action.step if action else None,
                        "The run took too many actions; go on step by step.")  # fmt: skip
    except (WorkspaceError, PhaseError) as error:
        return _stopped(ws, record, change, action.step if action else None, str(error))
    except BaseException:
        whole.stop(ws, record, action.step if action else None, "The run was interrupted.")
        raise


def _weakened(view: Workspace, proposals: list[str]) -> list[str]:
    """The tests these proposals of the preview loosen (step 50, K3)."""
    design = view.read_design()
    if design is None:
        return []
    found: list[str] = []
    for proposal in view.list_proposals():
        if proposal.id in proposals:
            files = view.proposal_files(proposal.id)
            found += test_weakening.weakened(view.root, proposal.path, files, design)
    return found


def _proposed(change: dict[str, Any], action: plans.Action) -> bool:
    step = change["steps"][action.step]  # type: ignore[index]
    return step["status"] == "proposed" and bool(step.get("proposals"))


def _stopped(ws: Workspace, record: dict[str, Any], change: dict[str, Any], step: int | None,
             reason: str) -> Reply:  # fmt: skip
    whole.stop(ws, record, step, reason)
    where = (
        f"at step {step + 1} ({LABELS[change['steps'][step]['artefact']]})"
        if step is not None
        else "before the end"
    )
    log_event(ws.root, AGENT_NAME, f"{change['id']}: the whole change stopped {where}", reason)
    return Reply(
        AGENT_NAME,
        f"Preparing change {change['id']} stopped {where}: {reason}\n\nWhat was prepared until "
        "then is on the review page (Maintenance tab): accept it and go on step by step, or "
        "reject a step.",
    )


def _reply(ws: Workspace, record: dict[str, Any], change: dict[str, Any]) -> Reply:
    steps = whole.order_by_step(record)
    changed = [LABELS[change["steps"][i]["artefact"]] for i in sorted(steps)]
    log_event(ws.root, AGENT_NAME, f"{change['id']}: the whole change is prepared")
    return Reply(
        AGENT_NAME,
        f"Change {change['id']} is prepared: {', '.join(changed) or 'nothing'} changed, and "
        f"every check passed. Review it on one page (Maintenance tab) and accept and approve "
        "it all at once, or reject a step.",
    )


def prepare_job(ws: Workspace):
    change = plans.load(ws) or {"id": "?"}
    return _job(
        ws,
        f"Change {change['id']}: preparing the whole change; each step works on the one before.",
        lambda progress: prepare(ws, progress),
        tab="maintenance",
    )
