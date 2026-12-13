"""Change propagation (step 17, P7): one change, carried through every artefact.

The PDF asks that "a change request, a bug report, or a new requirement" is propagated
"through all the artefacts". The Consistency Keeper (app/agents/consistency.py) writes a
change plan; this module keeps it and decides, without any AI, what happens next.

A plan is a list of steps, one per artefact, in order (requirements -> design -> code
-> tests -> deployment; for a bug report the failing test comes before the fix). Each
step either updates its artefact (its agent proposes a change, the developer accepts
it) or keeps it (nothing to change, it is only approved again). The phase rules stay
in charge (R1, R9): an agent only works from approved inputs, so between the steps the
developer approves what the previous step changed.

The next action is always worked out from the project as it is (statuses, proposals,
test and smoke results), so a reload, a Retry, or an edit in another editor can't make
the plan lie. The plan itself is runtime data (`.proposals/change.json`); the summary
of a finished change goes into CHANGELOG.md, which is versioned.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import yaml

from app.core.design_diff import decisions_diff, design_diff
from app.core.phases import ARTEFACTS, INPUTS, LABELS, PHASES, PhaseController
from app.core.schemas import DecisionLog, DesignModel, RequirementsDoc
from app.core.workspace import (
    ACCEPTED_LOG,
    CHANGELOG,
    DECISIONS_FILE,
    DESIGN_FILE,
    PROPOSALS_DIR,
    REQUIREMENTS_FILE,
    write_atomically,
)

if TYPE_CHECKING:
    from app.core.workspace import Workspace

PLAN_FILE = "change.json"
DESIGN_GAP = "design-gap.md"  # the Bug Fixer's last "the design can't meet it"
KINDS = {
    "new_requirement": "new requirement",
    "changed_requirement": "changed requirement",
    "design_change": "design change",
    "bug_report": "bug report",
    "code_change": "code changed by hand",
    "deployment_change": "deployment change",
}
AGENTS = {
    "requirements": "Requirements Analyst",
    "design": "Architect",
    "code": "Developer",
    "tests": "Test Engineer",
    "deployment": "DevOps",
}
TABS = {a: f"{a.capitalize()} tab" for a in ARTEFACTS}


def agent_of(change: dict[str, Any], artefact: str) -> str:
    """Who works on a step: the code of a bug report is fixed by the Bug Fixer (found in the
    check after step 21: the panel said "the Developer updates code" while it worked)."""
    if artefact == "code" and change.get("kind") == "bug_report":
        return "Bug Fixer"
    return AGENTS[artefact]


StepStatus = Literal["pending", "running", "proposed", "no_change", "skipped", "failed", "done"]


# ---------------------------------------------------------------- storage


def _path(ws: Workspace) -> Path:
    return ws.root / PROPOSALS_DIR / PLAN_FILE


def load(ws: Workspace) -> dict[str, Any] | None:
    """The current change (planned, running, or stopped), or None."""
    try:
        return json.loads(_path(ws).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def tab_refusal(ws: Workspace, artefact: str) -> str | None:
    """Why an agent can't be started on this artefact from its tab now (None: it can): a
    change that isn't ended updates the artefacts in its own steps. Found while using the new
    UI: "Update the code from the design" ran the Developer next to the change's code step,
    and the step's proposal then couldn't be applied (both changed the same file)."""
    change = load(ws)
    if change is None or change.get("status") not in ("planned", "running", "stopped"):
        return None
    # Found in the 2026-12-11 run: "its steps update the tests" for a change of the design
    # and the code, when the Bug Fixer was asked. It names the steps the change has.
    steps = [LABELS[a] for a in dict.fromkeys(s["artefact"] for s in change.get("steps", []))]
    what = (
        LABELS[artefact]
        if not steps
        else steps[0]
        if len(steps) == 1
        else f"{', '.join(steps[:-1])} and {steps[-1]}"
    )
    return (
        f"Change {change['id']} is in progress: its steps in P7 Maintenance update {what} "
        "(two agents changing the same files would conflict). Run a step again there, or end "
        "the change to do this here."
    )


def save(ws: Workspace, change: dict[str, Any]) -> dict[str, Any]:
    path = _path(ws)
    path.parent.mkdir(exist_ok=True)
    write_atomically(path, json.dumps(change, indent=1, ensure_ascii=False))
    return change


def clear(ws: Workspace) -> None:
    _path(ws).unlink(missing_ok=True)


def accepted_proposals(ws: Workspace) -> dict[str, str]:
    """proposal id -> the commit that applied it (written by Workspace.accept_proposal)."""
    found: dict[str, str] = {}
    try:
        lines = (ws.root / PROPOSALS_DIR / ACCEPTED_LOG).read_text(encoding="utf-8").splitlines()
    except OSError:
        return found
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        found[entry.get("proposal", "")] = entry.get("commit") or ""
    return found


def next_number(ws: Workspace) -> str:
    """C-001, C-002, ... (from the change log, so numbers are never reused)."""
    path = ws.root / CHANGELOG
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    numbers = [int(n) for n in re.findall(r"^## C-(\d+)", text, re.MULTILINE)]
    return f"C-{max(numbers, default=0) + 1:03d}"


# ---------------------------------------------------------------- plans


def order_of(kind: str) -> list[str]:
    """The order the artefacts are updated in. A bug report first gets a test that shows
    the bug, then the fix (plan, step 17)."""
    if kind == "bug_report":
        return ["requirements", "design", "tests", "code", "deployment"]
    return list(ARTEFACTS)


def complete_steps(ws: Workspace, kind: str, steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The plan in the right order, from the highest artefact it updates down to the last
    one that exists. An artefact the agent left out is kept (approved again): after a
    change everything built from it is stale (R9), so nothing may be skipped silently."""
    order = order_of(kind)
    given = {s["artefact"]: s for s in steps if s.get("artefact") in order}
    updated = [a for a in order if given.get(a, {}).get("action") == "update"]
    if not updated:
        return []
    start = order.index(updated[0])
    state = ws.load_state()
    result = []
    for artefact in order[start:]:
        step = given.get(artefact)
        if state.artefacts[artefact] == "none":
            continue
        if (step is None or step.get("action") != "update") and not ends_approved(
            state.phase, artefact
        ):
            # Before deployment (allowed since the check after step 21), the current phase's
            # own artefact is still a draft: it is updated or left out, never kept.
            continue
        if step is None:
            step = {
                "artefact": artefact,
                "action": "keep",
                "instruction": "Not affected by this change: check it and approve it again.",
                "affects": [],
            }
        result.append(
            {
                "artefact": artefact,
                "action": step["action"],
                "instruction": step.get("instruction", "").strip(),
                "affects": list(step.get("affects", [])),
                "status": "pending",
                "proposals": [],
                "reply": "",
            }
        )
    return result


def new_change(
    ws: Workspace,
    request: str,
    kind: str,
    summary: str,
    steps: list[dict[str, Any]],
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    state = ws.load_state()
    return save(
        ws,
        {
            "id": next_number(ws),
            "request": request,
            "kind": kind,
            "summary": summary,
            "status": "planned",  # planned -> running -> done | stopped
            "created": datetime.now(UTC).isoformat(timespec="seconds"),
            "start_commit": ws.head(),
            "phase": state.phase,
            "steps": steps,
            **(extra or {}),
        },
    )


def short(items: list[str], limit: int = 6) -> str:
    """ "a, b, c and 4 more" (affects lists can be long)."""
    shown = ", ".join(items[:limit])
    return f"{shown} and {len(items) - limit} more" if len(items) > limit else shown


def plan_text(change: dict[str, Any]) -> str:
    """ "Will update: requirements (REQ-004) → design (UC-02, class:Loan) → ...; no change:
    deployment" (plan, step 17)."""
    updates = [
        f"{s['artefact']}" + (f" ({short(s['affects'])})" if s["affects"] else "")
        for s in change["steps"]
        if s["action"] == "update"
    ]
    kept = [s["artefact"] for s in change["steps"] if s["action"] == "keep"]
    text = "Will update: " + " → ".join(updates)
    if kept:
        text += f"; no change, only approved again: {', '.join(kept)}"
    return text + "."


# ---------------------------------------------------------------- what happens next


@dataclass(frozen=True)
class Action:
    kind: Literal[
        "approve_plan", "run", "wait", "approve", "run_tests", "run_smoke", "run_system_tests",
        "fix_system_tests", "write_system_tests", "adjust", "bug_fix", "design_first",
        "rerun_test", "decide", "blocked", "finish", "stopped", "done",
    ]  # fmt: skip
    text: str  # for the developer
    step: int | None = None  # index into the steps
    artefact: str | None = None
    problem: str = ""  # adjust: what the agent must fix
    reason: str = ""  # rerun_test: SYSTEM_ONLY if only a system test shows the bug


def refresh(ws: Workspace, change: dict[str, Any]) -> dict[str, Any]:
    """Bring the steps up to date with what the developer did in the tabs: a proposal
    accepted (the step is done) or discarded (the change stops, R5: nothing else is
    applied, and what wasn't updated stays stale)."""
    # In this order (Workspace.accept_proposal logs first, then removes): a proposal that
    # isn't open anymore is then always in the log if it was accepted (step 31: an accepted
    # proposal looked discarded while the change panel asked during Accept).
    open_ids = {p.id for p in ws.list_proposals()}
    accepted = accepted_proposals(ws)
    changed = False
    for step in change["steps"]:
        if step["status"] != "proposed":
            continue
        ids = step.get("proposals", [])
        if any(i in open_ids for i in ids):
            continue
        commits = [accepted[i] for i in ids if i in accepted]
        if commits:
            # A step run again (e.g. "Let the Test Engineer fix it") keeps its earlier
            # commits: found in the check after the larger showcase, the change log listed
            # only the second tests commit, not the one with the new tests.
            earlier = step.get("commits") or []
            step.update(status="done", commits=list(dict.fromkeys([*earlier, *commits])))
        else:
            step.update(status="failed", reply="You discarded the proposal.")
            change["status"] = "stopped"
            change["stopped_at"] = change["steps"].index(step)
        changed = True
    if changed:
        save(ws, change)
    return change


def _prepare_and_approve(ws: Workspace, artefact: str) -> Action | None:
    """What an artefact needs before it is approved (None: it is approved already)."""
    from app.core.deploy_check import last_smoke, smoke_is_current
    from app.core.test_results import last_run, run_is_current

    controller = PhaseController(ws)
    status = controller.status(artefact)
    if status in ("approved", "none"):
        return None
    if artefact == "tests":
        run = last_run(ws)
        if not run or not run_is_current(ws, run):
            return Action("run_tests", "Run the tests, so they can be approved.", artefact="tests")
    if artefact == "deployment":
        smoke = last_smoke(ws)
        if not smoke or not smoke_is_current(ws, smoke):
            return Action(
                "run_smoke", "Run the smoke test, so it can be approved.", artefact="deployment"
            )
        if smoke.get("ok"):
            system = _system_tests_action(ws)
            if system is not None:
                return system
    ok, reason = controller.can_approve(artefact)
    if not ok:
        return Action(
            "blocked",
            f"{LABELS[artefact].capitalize()} can't be approved yet: {reason}",
            artefact=artefact,
        )
    # The button is in the change plan, not in the artefact's tab (found in the end-to-end
    # check: "Approve the tests (Tests tab)", and the Tests tab had no such button).
    return Action(
        "approve",
        f"Approve {LABELS[artefact]}: the button is in the change plan (Maintenance tab).",
        artefact=artefact,
    )


def _system_tests_action(ws: Workspace) -> Action | None:
    """The system tests before the deployment's approval, as the tests and the smoke test:
    run them if their run is missing or out of date, fix them if they fail. Found in use:
    the plan only said "changed since the system tests ran", without a button."""
    from app.core import system_tests
    from app.core.jobs import JobRunner

    design = ws.read_design()
    if design is None or not system_tests.tests_of(ws, design):
        return None
    if system_tests.waiting_proposal(ws):
        if JobRunner.for_workspace(ws.root).busy:  # it is still being written, perhaps
            return Action(
                "wait", "A job is running: it may be changing the system tests.",
                artefact="deployment",
            )  # fmt: skip
        return Action(
            "fix_system_tests",
            "A proposed change to the system tests is waiting in P5 Tests: accept or discard "
            "it there, then run them again.",
            artefact="deployment",
        )
    run = system_tests.last_run(ws)
    if run is None or not system_tests.run_is_current(ws, run):
        return Action(
            "run_system_tests",
            "Run the system tests against the deployment, so it can be approved.",
            artefact="deployment",
        )
    left = system_tests.open_failures(ws, run)
    if left:
        return Action(
            "fix_system_tests",
            f"{len(left)} system test(s) fail against the deployment. Let the Test Engineer "
            "fix them, or, if the failures are intended, accept them with a reason in P6 "
            "Deployment.",
            artefact="deployment",
        )
    if not run.get("ok") and not system_tests.failing(run):
        why = run.get("message") or "it ended without a result."
        return Action(
            "run_system_tests",
            f"The last system test run didn't succeed: {why} Run them again.",
            artefact="deployment",
        )
    gaps = system_tests.open_gaps(ws, design, run)
    if gaps:
        return Action(
            "write_system_tests",
            f"{len(gaps)} use case(s) have no system test that ran: {' '.join(gaps)} Let the "
            "Test Engineer write them, or accept the gaps with a reason in P6 Deployment.",
            artefact="deployment",
        )
    return None


def problem_of(ws: Workspace, artefact: str) -> str | None:
    """Why an artefact can't be approved, if its own agent can fix it: code that differs
    from the design, failing or missing tests, a deployment that fails its check or smoke
    test. Found in the step 17 live runs: a plan "kept" the tests although a method got
    a new parameter (9 tests failed), and "kept" the code although a method added to the
    design needed its trace tag."""
    from app.core.deploy_check import check, last_smoke
    from app.core.structure_check import open_differences
    from app.core.test_results import open_failures, open_gaps

    if artefact == "code":
        found = [d.message for d in open_differences(ws)]
    elif artefact == "tests":
        found = [
            f"{t['name']} fails: {' '.join((t.get('message') or '').split())[:200]}"
            for t in open_failures(ws)
        ]
        found += open_gaps(ws)  # "SC-10 has no test."
    elif artefact == "deployment":
        design = ws.read_design()
        found = [p.message for p in check(design, ws.root)] if design else []
        smoke = last_smoke(ws)
        if smoke and not smoke.get("ok"):
            found.append(f"the smoke test fails: {smoke.get('message')}")
    else:
        return None
    return "\n".join(f"- {line}" for line in found[:15]) or None


def adjust_step(ws: Workspace, change: dict[str, Any], index: int, problem: str) -> None:
    """Let a step's agent fix what blocks its artefact (a kept step becomes an update)."""
    step = change["steps"][index]
    kept = step["action"] == "keep"
    step.update(
        action="update",
        status="pending",
        proposals=[],
        reply="",
        instruction=(
            f"After this change, {LABELS[step['artefact']]} can't be approved:\n{problem}\n"
            "Fix exactly this, in line with the change; keep what still holds (don't weaken or "
            "delete tests to make them pass)."
        ),
        adjusted=True,
        bug_not_shown=False,  # its test showed the bug already: this is a different problem
        note=None if kept else step.get("note"),
    )
    if change["status"] == "stopped":
        change["status"] = "running"
    save(ws, change)


def _blocked(ws: Workspace, change: dict[str, Any], action: Action) -> Action:
    """A blocked approval becomes an offer to let the artefact's agent fix it, if it can."""
    if action.kind != "blocked" or action.artefact is None:
        return action
    index = next(
        (i for i, s in enumerate(change["steps"]) if s["artefact"] == action.artefact), None
    )
    problem = problem_of(ws, action.artefact)
    if index is None or problem is None:
        return action
    step = change["steps"][index]
    if (step.get("adjusted") or step["action"] == "update") and step["status"] == "done":
        # Its agent already tried. Offering the same again would go round in circles (seen
        # in the step 17 check). Failing tests it kept may be right: the Bug Fixer decides
        # whether the code or the test is wrong, and proves its fix in Docker.
        if action.artefact == "tests" and step.get("adjusted"):
            return Action(
                "bug_fix",
                f"{action.text} The Test Engineer already tried; let the Bug Fixer find out "
                "whether the code or the test is wrong and propose a fix.",
                step=index,
                artefact="tests",
                problem=problem,
            )
        if step.get("adjusted"):
            return Action(
                "blocked", f"{action.text} Fix it in its tab, or end the change.",
                artefact=action.artefact,
            )  # fmt: skip
    return Action(
        "adjust",
        f"{action.text} Let the {agent_of(change, action.artefact)} fix it:\n{problem}",
        step=index,
        artefact=action.artefact,
        problem=problem,
    )


def next_action(ws: Workspace, change: dict[str, Any]) -> Action:
    return _design_gap(ws, change, _blocked(ws, change, _next_action(ws, change)))


def _design_gap(ws: Workspace, change: dict[str, Any], action: Action) -> Action:
    """Failing tests the Bug Fixer explained as a design gap (through "Let the Bug Fixer fix
    it" or the Tests tab) offer to change the design first. Found in the review of the
    larger showcase: it said "ask for it in the chat", where no second change can start."""
    if action.artefact != "tests" or action.kind not in ("bug_fix", "adjust", "blocked"):
        return action
    if not (ws.root / PROPOSALS_DIR / DESIGN_GAP).exists():
        return action
    index = next((i for i, s in enumerate(change["steps"]) if s["artefact"] == "code"), None)
    if index is None:
        return action
    return Action(
        "design_first",
        "The Bug Fixer found that the design can't meet the requirement (its answer is in the "
        "chat). Change the design first: the Architect gets its explanation, then the "
        "Developer updates the code, and the failing tests must pass.",
        step=index,
        artefact="code",
    )


def _next_action(ws: Workspace, change: dict[str, Any]) -> Action:
    """The one thing that happens next. Approvals stay the developer's (R1): this only
    says which one is due; the panel's button is the developer's click."""
    change = refresh(ws, change)
    if change["status"] == "planned":
        return Action("approve_plan", "Check the plan, change it if needed, and approve it.")
    if change["status"] == "done":
        return Action("done", "The change is complete.")
    if change["status"] == "stopped":
        at = change.get("stopped_at")
        return Action("stopped", "The change stopped.", step=at)
    for index, step in enumerate(change["steps"]):
        if step["status"] in ("done", "skipped"):
            continue
        if step["action"] == "keep":
            continue  # approved at the end, in order
        agent = agent_of(change, step["artefact"])
        if step["status"] == "no_change" and step.get("design_gap"):
            return Action(
                "design_first",
                "The Bug Fixer found that the design can't meet the requirement (its answer is "
                "above). Change the design first: the Architect gets its explanation, then the "
                "Developer updates the code, and the failing tests must pass.",
                step=index,
                artefact=step["artefact"],
            )
        if step["status"] == "no_change":
            # Its agent proposed nothing: maybe it asked back (R2). The developer decides;
            # going on silently would lose the question (step 17 check).
            return Action(
                "decide",
                f"The {agent} proposed no change (its answer is above). Run "
                "the step again with a note (e.g. your answer), or go on without it.",
                step=index,
                artefact=step["artefact"],
            )
        if step["status"] == "running":
            return Action("wait", f"{agent} is working on it.", step=index)
        if step["status"] == "proposed":
            # A fix of the Bug Fixer is shown next to its failing test, in the Tests tab
            # (step 14), whichever files it changes (found in the step 17 browser check).
            fix = any(
                (ws.root / PROPOSALS_DIR / f"{p}.task.json").exists() for p in step["proposals"]
            )
            tab = "Tests tab, under the failing test" if fix else TABS[step["artefact"]]
            return Action(
                "wait", f"Accept or discard the proposed change in the {tab}.", step=index
            )
        if step["status"] == "failed":
            return Action("stopped", step.get("reply") or "This step failed.", step=index)
        # pending: its agent works only from approved inputs (R4, R9).
        for needed in _inputs_of(change, index):
            action = _prepare_and_approve(ws, needed)
            if action is not None:
                return action
        if change["kind"] == "bug_report" and step["artefact"] == "code":
            action = _bug_shown(ws, change)
            if action is not None:
                return action
        return Action(
            "run",
            f"{agent_of(change, step['artefact'])}: update {LABELS[step['artefact']]}.",
            step=index,
            artefact=step["artefact"],
        )
    planned = set(approve_at_end(change))
    for artefact in ARTEFACTS:  # what was approved before, approved again in phase order
        if artefact not in planned:
            continue
        action = _prepare_and_approve(ws, artefact)
        if action is not None:
            return action
    return Action("finish", "Everything is updated and approved: finish the change.")


def _bug_shown(ws: Workspace, change: dict[str, Any] | None = None) -> Action | None:
    """Before the fix of a bug report: a test must fail, or the fix would be a guess
    (plan, step 17: first a failing test that reproduces the bug, then the fix)."""
    from app.core import system_tests
    from app.core.test_results import last_run, open_failures, run_is_current

    files = _test_files_of(ws, change)
    written = {f for f in files or () if system_tests.is_system(f)}
    if written and ws.files_of("deployment"):  # they run against the deployment
        # Step 50 (K9): the test that shows the bug is a system test, so the system tests
        # run too. Found on the larger showcase: only the unit tests ran, and the change
        # said nothing shows the bug.
        system_run = system_tests.last_run(ws)
        if not system_run or not system_tests.run_is_current(ws, system_run):
            return Action(
                "run_system_tests",
                "Run the system tests: the new system test should fail against the deployment.",
                artefact="tests",
            )
        shown_outside = any(t.get("file") in written for t in system_tests.failing(system_run))
        if not shown_outside and not any(not system_tests.is_system(f) for f in files or ()):
            return _nothing_shows(
                change, "The new system test passes against the current deployment"
            )
    else:
        shown_outside = False
    run = last_run(ws)
    if not run or not run_is_current(ws, run):
        return Action("run_tests", "Run the tests: the new test should fail.", artefact="tests")
    # Only a failure of a test this change wrote shows the bug, and not one the developer
    # accepted. Found in the reviews of PR #17: with an accepted failure, or an older one
    # in another file, the code step started, and the Bug Fixer worked on that test.
    own = [t for t in open_failures(ws, run) if files is None or t.get("file") in files]
    if shown_outside and not own:
        # Found in the comparison on Claude (2026-12-11): the system test showed the bug, so
        # the code step started, and the Bug Fixer, which runs only the unit and web tests,
        # found none failing and ended the step. It needs a test it can run.
        return _rerun_tests_step(
            change,
            "The new system test fails against the deployment, but no unit or web test does, "
            "and the Bug Fixer can run only those. Run the tests step again: the Test Engineer "
            "adds a unit or web test that shows the bug through the test client. Or end the "
            "change.",
            reason=SYSTEM_ONLY,
        )
    if not own:
        # Found in the check after step 21: the new tests needed a PostgreSQL server and
        # were skipped, and the message said they "pass".
        skipped = [t for t in run.get("tests", []) if t["status"] == "skipped"]
        if files is not None:
            # Only the tests this change wrote: found in the review of the larger showcase,
            # tests that are always skipped (no PostgreSQL server) were named instead.
            skipped = [t for t in skipped if t.get("file") in files]
        why = (
            f"No test fails, and {len(skipped)} test(s) were skipped (e.g. {skipped[0]['name']}: "
            f"{' '.join((skipped[0].get('message') or '').split())[:120]})"
            if skipped
            else "The new test passes on the current code"
        )
        return _nothing_shows(change, why)
    return None


def _nothing_shows(change: dict[str, Any] | None, why: str) -> Action:
    return _rerun_tests_step(
        change,
        f"{why}, so nothing shows the bug. Run the tests step again with a note on how to "
        "reproduce it (the Test Engineer changes its earlier test instead of adding one), "
        "or end the change.",
    )


SYSTEM_ONLY = "system_only"


def _rerun_tests_step(change: dict[str, Any] | None, text: str, reason: str = "") -> Action:
    steps = (change or {}).get("steps", [])
    index = next((i for i, s in enumerate(steps) if s["artefact"] == "tests"), None)
    if index is None:
        return Action("blocked", text, artefact="tests")
    # Found in the review of the larger showcase: the panel said "run the tests step
    # again" without a button to do it.
    return Action("rerun_test", text, step=index, artefact="tests", reason=reason)


def ends_approved(phase: str, artefact: str) -> bool:
    """Whether a change in this phase must leave the artefact approved: every artefact
    before the current phase (its agent needs it approved, R4), and all of them in
    maintenance. The current phase's own artefact stays a draft: the developer goes on with
    that phase. By phase, not by what was approved when the plan was made: found in the
    review of the larger showcase, a code draft (edited by hand) was left a draft, and the
    Test Engineer couldn't work."""
    if phase not in PHASES:  # plans made before the phase was recorded (step 17)
        return True
    return PHASES.index(artefact) < PHASES.index(phase)


def _test_files_of(ws: Workspace, change: dict[str, Any] | None) -> set[str] | None:
    """The files the change's tests step wrote (None: not known)."""
    step = next((s for s in (change or {}).get("steps", []) if s["artefact"] == "tests"), None)
    if not step or not step.get("commits"):
        return None
    _, _, changed = ws.commit_changes(step["commits"])
    return {line.rsplit(" ", 1)[0] for line in changed}


def approve_at_end(change: dict[str, Any]) -> list[str]:
    """The artefacts in the plan that are approved again at its end."""
    phase = change.get("phase", "maintenance")
    return [s["artefact"] for s in change["steps"] if ends_approved(phase, s["artefact"])]


def left_as_draft(change: dict[str, Any]) -> list[str]:
    """Artefacts the change updated that stay drafts: the current phase goes on."""
    at_end = set(approve_at_end(change))
    return [s["artefact"] for s in change["steps"] if s["artefact"] not in at_end]


def design_first(change: dict[str, Any], index: int) -> dict[str, Any]:
    """A bug report whose fix needs the design (the Bug Fixer said so) becomes a design
    change: the Architect updates the design from the Bug Fixer's explanation, then the
    Developer the code; the test that shows the bug stays and must pass. Found in the check
    after step 21: the plan couldn't grow, and the change had to be ended and asked again."""
    step = change["steps"][index]
    explanation = step.get("design_gap") or step.get("reply") or ""
    steps = [s for s in change["steps"] if s["artefact"] not in ("design", "code")]
    design = {
        "artefact": "design",
        "action": "update",
        "instruction": "The Bug Fixer found that the design can't meet the requirement:\n"
        + explanation,
        "affects": [],
        "status": "pending",
        "proposals": [],
        "reply": "",
    }
    old_design = next((s for s in change["steps"] if s["artefact"] == "design"), None)
    if old_design is not None and old_design.get("commits"):
        design["commits"] = list(old_design["commits"])  # earlier work stays in the summary
    code = {
        **step,
        "action": "update",
        "instruction": "Implement the changed design, so that the failing tests pass.",
        "status": "pending",
        "proposals": [],
        "reply": "",
        "design_gap": None,
    }
    order = list(ARTEFACTS)
    steps = sorted([*steps, design, code], key=lambda s: order.index(s["artefact"]))
    return {**change, "kind": "design_change", "escalated_from": change["kind"], "steps": steps}


def _inputs_of(change: dict[str, Any], index: int) -> list[str]:
    """What must be approved before a step's agent can work. In a bug report the fix
    comes after the failing test, which can't be approved before the fix."""
    step = change["steps"][index]
    needed = list(INPUTS[step["artefact"]])
    if change["kind"] == "bug_report" and step["artefact"] == "code":
        needed = [a for a in needed if a != "tests"]
    return needed


def progress_text(change: dict[str, Any], ws: Workspace | None = None) -> str:
    """For the sidebar: "Change in progress: step 3 of 5". A kept step counts once its
    artefact is approved again."""
    steps = change["steps"]
    approved = ws.load_state().artefacts if ws is not None else {}

    def finished(step: dict[str, Any]) -> bool:
        if step["status"] in ("done", "skipped"):
            return True
        return step["action"] == "keep" and approved.get(step["artefact"]) == "approved"

    current = next((i for i, s in enumerate(steps) if not finished(s)), len(steps) - 1) + 1
    if change["status"] == "planned":
        return f"Change {change['id']} planned: {len(steps)} step(s), waiting for your approval"
    if change["status"] == "stopped":
        return f"Change {change['id']} stopped at step {current} of {len(steps)}"
    return f"Change in progress: step {current} of {len(steps)}"


# ---------------------------------------------------------------- the end


def _what_changed(ws: Workspace, step: dict[str, Any]) -> list[str]:
    """What a step's commits really changed, not what the plan predicted (found in the check
    after step 21: the summary listed the planned scenarios, while the change added a class
    and a decision, and the code step created a file the plan didn't name)."""
    commits = step.get("commits") or []
    if not commits:
        return []
    before, last, files = ws.commit_changes(commits)
    if step["artefact"] in ("design", "requirements") and last:

        def load(model, relative, commit):
            text = ws.file_at(commit, relative) if commit else None
            try:
                return model.model_validate(yaml.safe_load(text)) if text else None
            except (ValueError, yaml.YAMLError):
                return None

        if step["artefact"] == "requirements":
            old = load(RequirementsDoc, REQUIREMENTS_FILE, before)
            new = load(RequirementsDoc, REQUIREMENTS_FILE, last)
            return _requirement_changes(old, new) if new else files
        old_d, new_d = load(DesignModel, DESIGN_FILE, before), load(DesignModel, DESIGN_FILE, last)
        found = [c.text() for c in design_diff(old_d, new_d)] if old_d and new_d else []
        old_l = load(DecisionLog, DECISIONS_FILE, before)
        new_l = load(DecisionLog, DECISIONS_FILE, last)
        if old_l and new_l:
            found += [c.text() for c in decisions_diff(old_l, new_l)]
        return found or files
    return files


def _requirement_changes(old, new) -> list[str]:
    def flat(doc) -> dict[str, str]:
        items: dict[str, str] = {}
        for r in doc.requirements if doc else []:
            items[r.id] = r.model_dump_json(exclude={"acceptance_criteria"})
            items |= {c.id: c.text for c in r.acceptance_criteria}
        return items

    before, after = flat(old), flat(new)
    found = [f"{i} added" for i in after if i not in before]
    found += [f"{i} changed" for i in after if i in before and before[i] != after[i]]
    return found + [f"{i} removed" for i in before if i not in after]


def summary_entry(
    ws: Workspace,
    change: dict[str, Any],
    tests: dict[str, Any] | None,
    smoke: dict[str, Any] | None,
) -> str:
    """The change summary for CHANGELOG.md: which artefacts changed, with which commits,
    and the test and smoke results (plan, step 17)."""
    state = ws.load_state()
    stopped = change["status"] == "stopped"
    lines = [
        f"## {change['id']} — {change['summary']}",
        "",
        f"*{datetime.now(UTC).date().isoformat()}, {KINDS.get(change['kind'], change['kind'])}"
        f"{', stopped' if stopped else ''}*",
        "",
        f"**Request:** {' '.join(change['request'].split())}",
        "",
        *(
            [
                f"*Started as a {KINDS.get(change['escalated_from'], 'bug report')}; the Bug Fixer "
                "found that the design had to change first.*",
                "",
            ]
            if change.get("escalated_from")
            else []
        ),  # fmt: skip
        "| Artefact | What happened | Commits |",
        "|---|---|---|",
    ]
    for step in change["steps"]:
        if step["status"] == "done":
            done = _what_changed(ws, step) or step["affects"]
            what = "updated" + (f": {short(done)}" if done else "")
        elif step["action"] == "keep" and state.artefacts[step["artefact"]] == "approved":
            what = "not affected, approved again"
        elif step["action"] == "keep":  # a stopped change (found in the check after step 21)
            what = f"not affected, not approved again ({state.artefacts[step['artefact']]})"
        elif step["status"] in ("no_change", "skipped"):
            what = "nothing changed"
        else:
            what = f"not updated ({state.artefacts[step['artefact']]})"
        commits = ", ".join(c[:7] for c in step.get("commits", []))
        lines.append(f"| {step['artefact']} | {what} | {commits} |")
    lines.append("")
    drafts = left_as_draft(change)
    if drafts and not stopped:
        lines.append(
            f"**Still a draft:** {', '.join(drafts)} (made before the deployment; the "
            f"{change.get('phase', 'current')} phase goes on)."
        )
    if tests is not None:
        lines.append(f"**Tests:** {tests.get('message') or tests.get('status')}")
    if smoke is not None:
        lines.append(f"**Smoke test:** {smoke.get('message')}")
    if stopped:
        stale = [a for a in ARTEFACTS if state.artefacts[a] in ("stale", "draft")]
        lines.append(
            "**Not finished:** "
            + (f"{', '.join(stale)} still need updating and approval." if stale else "—")
        )
    return "\n".join(lines) + "\n"


def write_changelog(ws: Workspace, entry: str) -> str | None:
    """Add the entry at the top of CHANGELOG.md and commit it (by the environment)."""
    path = ws.root / CHANGELOG
    old = path.read_text(encoding="utf-8") if path.exists() else ""
    body = old.split("\n", 2)[2] if old.startswith("# Changelog") else old
    text = f"# Changelog\n\n{entry}\n{body.lstrip()}".rstrip() + "\n"
    title = entry.splitlines()[0].removeprefix("## ")
    ws.write_files({CHANGELOG: text}, author="environment", message=f"Change summary: {title}")
    return ws.head()
