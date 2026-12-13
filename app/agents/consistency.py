"""P7 — the Consistency Keeper (step 17).

A change request, a bug report, or a new requirement after the deployment phase comes
here. The Keeper classifies it and writes a change plan: which artefacts change, in
which order, and what each one's agent should do. It uses the trace graph (`impact`)
to see what a change reaches. It never changes an artefact itself: each step goes to
the agent that owns the artefact, and each result is a proposal the developer accepts
or discards (R5). Our code (app/core/change.py) checks the plan, keeps it, and says what
happens next; approvals stay the developer's (R1).
"""

from __future__ import annotations

import json
import re
from typing import Any, Literal

from agents import function_tool
from agents.exceptions import MaxTurnsExceeded
from pydantic import BaseModel, Field

from app.agents import (
    architect,
    bug_fixer,
    developer,
    devops,
    escalation,
    requirements,
    test_engineer,
)
from app.core import change as plans
from app.core import drift
from app.core.chat import ChatLog, Reply, no_message
from app.core.deploy_check import last_smoke, smoke_is_current
from app.core.jobs import Progress
from app.core.llm import LLMError, log_event, make_agent, run_agent
from app.core.phases import ARTEFACTS, LABELS, PHASES
from app.core.test_results import last_run, run_is_current
from app.core.trace import TraceError
from app.core.workspace import Workspace
from app.services import sessions

AGENT_NAME = "Consistency Keeper"
MAX_ATTEMPTS = 3
MAX_TURNS = 10
MAX_LOOKUPS = 4  # impact calls per answer; then the tool switches off (seen: it kept looking)
ANNOUNCED = re.compile(r"\b(let me|i'll|i will|i am going to|i'm going to|next,? i)\b", re.I)
Kind = Literal[
    "new_requirement",
    "changed_requirement",
    "design_change",
    "bug_report",
    "code_change",
    "deployment_change",
]
# F6 (2026-12-10 run): "the Dockerfile's ENTRYPOINT is wrong" became a bug report with the
# Dockerfile in the code step (the Bug Fixer's), because a bug report must change tests and
# code. These files are the deployment's (DevOps); no other step may change them.
DEPLOYMENT_FILE = re.compile(
    r"(^|[\s/:])(deploy/|Dockerfile\b|(docker-)?compose\.ya?ml\b|RUNNING\.md\b)", re.I
)
Artefact = Literal["requirements", "design", "code", "tests", "deployment"]


class PlanStep(BaseModel):
    artefact: Artefact
    action: Literal["update", "keep"] = Field(
        description="update: its agent changes it; keep: not affected, only approved again"
    )
    instruction: str = Field(
        description="for update: what exactly its agent must change; for keep: why nothing changes"
    )
    affects: list[str] = Field(
        description="the IDs or elements it touches: REQ-004, REQ-004-AC2, UC-02, SC-01, "
        "class:Loan, method:LoanService.return_book, a file, a test, a deployment node"
    )


class KeeperResult(BaseModel):
    message: str = Field(description="one to three sentences to the developer")
    kind: Kind | None = Field(description="null if this isn't a change (e.g. a question)")
    summary: str = Field(
        description="a few words naming the change (at most 10), e.g. 'Late fee 1.00 per day'"
    )
    steps: list[PlanStep] = Field(description="the change plan; empty if this isn't a change")

    @classmethod
    def repair(cls, data: dict[str, Any]) -> dict[str, Any]:
        """Fields an answer may leave out without losing its meaning (app/core/llm.py,
        _repaired): seen on 2026-12-13, a plan without "summary" or a step's "affects", and a
        "no change" answer without "message", five times in a row. The summary is then made
        from the request (plan_change), a step reaches what the impact finds anyway."""
        data = {"message": "", "summary": "", **data}
        steps = data.get("steps")
        if isinstance(steps, list):
            data["steps"] = [
                {"affects": [], **step} if isinstance(step, dict) else step for step in steps
            ]
        return data


INSTRUCTIONS = """\
You are the Consistency Keeper of a software engineering environment. The project went
through all phases (requirements, design, code, tests, deployment). The developer now
asks for a change. You write the CHANGE PLAN; specialists carry it out, one artefact
after the other, and the developer approves each result.

1. Classify the request (kind):
   - new_requirement: something the software should do that no requirement covers;
   - changed_requirement: an existing requirement or acceptance criterion changes;
   - design_change: a comment on the design (a class, method, diagram), requirements
     stay the same;
   - bug_report: the software doesn't do what a requirement or the design says;
   - code_change: the developer changed the code by hand and the design should follow;
   - deployment_change: only how the software is built, started, or run changes or is
     wrong (the Dockerfile, the compose file, RUNNING.md, the configuration): only the
     deployment step is "update", everything else "keep".
   If it is only a question, or nothing should change, return kind null, no steps, and
   answer in "message".
2. Find what it reaches: call impact with the IDs it starts at (e.g. REQ-004-AC2,
   class:Loan, method:LoanService.return_book). Look at the requirements, the design,
   and the tests in your input.
3. Write one step per artefact, from the highest one the change touches down:
   requirements -> design -> code -> tests -> deployment. "update" if its agent must
   change it, "keep" if it isn't affected (say why). The instruction for an update says
   exactly what to change, by ID, so the agent can do it without the conversation:
   - requirements: the requirement and criteria to add or change, with their wording;
   - design: the classes, methods, contracts, scenarios to add or change;
   - code: what to implement, in terms of the design (classes, methods, contracts);
     the code agent sees only the design, not the requirements;
   - tests: which criteria or scenarios need new or changed tests;
   - deployment: only if configuration, services, or ports change. The Dockerfile, the
     compose file, RUNNING.md, and everything under deploy/ belong to this step only.
   For a bug_report: first a tests step (a test that reproduces the bug and fails on
   the current code), then a code step (the fix); requirements and design are kept. If
   they are wrong too, it isn't a bug report but a changed_requirement or design_change.
"keep" only if nothing in that artefact uses what changes: if a method gets another
parameter, the tests that call it must be updated; if the design gets a new method or
class, the code needs its trace tag (a code update). Keep the plan as small as the
change allows. Never add features the developer didn't ask for.
"""


# ---------------------------------------------------------------- input


def _requirements_lines(ws: Workspace) -> list[str]:
    doc = ws.read_requirements()
    lines = []
    for r in doc.requirements if doc else []:
        lines.append(f"{r.id} ({r.priority}) {r.title}: {r.description}")
        lines += [f"  {c.id}: {c.text}" for c in r.acceptance_criteria]
    return lines


def _design_lines(ws: Workspace) -> list[str]:
    design = ws.read_design()
    if design is None:
        return []
    lines = [f"tech stack: {design.tech_stack.model_dump_json(exclude_none=True)}"]
    lines += [f"{u.id} {u.name} covers {', '.join(u.requirement_ids)}" for u in design.use_cases]
    for cls in design.classes:
        lines.append(f"class {cls.name} (use cases {', '.join(cls.use_case_ids)})")
        for m in cls.methods:
            params = ", ".join(p.name for p in m.params)
            criteria = m.contract.acceptance_criteria if m.contract else []
            lines.append(
                f"  {cls.name}.{m.name}({params})"
                + (f" implements {', '.join(criteria)}" if criteria else "")
            )
    lines += [
        f"{s.id} {s.name}: " + ", ".join(f"{m.from_}->{m.to}.{m.call}" for m in s.messages)
        for s in design.scenarios
    ]
    lines += [f"node {n.name} runs {', '.join(n.runs)}" for n in design.deployment_nodes]
    return lines


def _test_lines(ws: Workspace) -> list[str]:
    design = ws.read_design()
    if design is None:
        return []
    from app.core.test_results import read_tests

    return [f"{t.name} verifies {', '.join(t.verifies)}" for t in read_tests(ws.root, design)]


def build_input(ws: Workspace, request: str, report: drift.DriftReport | None = None) -> str:
    """Deterministic (no times, no paths), so answers can be replayed."""
    state = ws.load_state()
    parts = [
        f"PROJECT: {ws.name}",
        "STATUS: " + ", ".join(f"{a}={state.artefacts[a]}" for a in ARTEFACTS),
        "REQUIREMENTS:\n" + ("\n".join(_requirements_lines(ws)) or "(none)"),
        "DESIGN:\n" + ("\n".join(_design_lines(ws)) or "(none)"),
        "TESTS:\n" + ("\n".join(_test_lines(ws)) or "(none)"),
    ]
    if report is not None and report.items:
        parts.append(
            "DRIFT (code differs from the design):\n"
            + "\n".join(f"- {i.message}" for i in report.items)
        )
    parts.append(f"THE DEVELOPER'S REQUEST:\n{request}")
    return "\n\n".join(parts)


def impact_text(ws: Workspace, ids: list[str]) -> str:
    """What a change to these elements reaches, from the trace graph."""
    graph = ws.trace()
    known = [i for i in ids if i in graph.nodes]
    unknown = [i for i in ids if i not in graph.nodes]
    lines = []
    if known:
        try:
            for artefact, nodes in graph.impact(known).items():
                lines.append(f"{artefact}: {', '.join(nodes[:25])}")
        except TraceError as error:
            lines.append(str(error))
    if unknown:
        lines.append(f"Not in the trace graph: {', '.join(unknown)}")
    return "\n".join(lines) or "Nothing else depends on these."


def _tools(ws: Workspace) -> list:
    used = [0]

    def enabled(*args: Any) -> bool:
        return used[0] < MAX_LOOKUPS

    @function_tool(is_enabled=enabled)
    def impact(ids: list[str]) -> str:
        """What a change to these elements reaches, grouped by artefact (from the trace
        graph). IDs: REQ-004, REQ-004-AC2, UC-02, SC-01, class:Loan,
        method:LoanService.return_book, component:web, deploy:<node>."""
        used[0] += 1
        log_event(ws.root, AGENT_NAME, f"Looked up the impact of {', '.join(ids[:4])}")
        return impact_text(ws, ids)

    return [impact]


# ---------------------------------------------------------------- the plan


def _problems(result: KeeperResult) -> list[str]:
    """What makes a plan unusable (it is sent back)."""
    if result.kind is None:
        if not result.steps and ANNOUNCED.search(result.message):
            # Seen in the step 17 live runs: "Let me find what it reaches." and no plan.
            return [
                "Your answer only announced the work. Do the lookups now and return the "
                "complete plan (or kind null with the real answer)."
            ]
        return []
    found = []
    updates = [s for s in result.steps if s.action == "update"]
    if not updates:
        found.append("The plan updates nothing. Mark the artefacts to change as 'update'.")
    if len({s.artefact for s in result.steps}) != len(result.steps):
        found.append("Each artefact may appear only once.")
    for step in updates:
        if len(step.instruction.split()) < 4:
            found.append(f"The {step.artefact} step needs a concrete instruction.")
    if result.kind == "bug_report":
        artefacts = {s.artefact for s in updates}
        if "tests" not in artefacts or "code" not in artefacts:
            found.append(
                "A bug report needs a tests step (a test that shows the bug) and a code step "
                "(the fix), both 'update'."
            )
        if artefacts & {"requirements", "design"}:
            # The failing test comes before the fix, but a test is written only from
            # approved code, which a design change makes stale (step 17 check).
            found.append(
                "A bug report changes only the tests and the code. If the requirement or the "
                "design is wrong too, it is a changed_requirement or design_change."
            )
    if result.kind == "code_change" and "design" not in {s.artefact for s in updates}:
        found.append("For code changed by hand, the design step must be 'update'.")
    if result.kind == "deployment_change" and {s.artefact for s in updates} != {"deployment"}:
        found.append(
            "A deployment change updates only the deployment step; everything else is 'keep'. "
            "If the code or the tests must change too, it is another kind."
        )
    for step in updates:
        files = [a for a in step.affects if DEPLOYMENT_FILE.search(a)]
        if step.artefact != "deployment" and files:
            found.append(
                f"{', '.join(files)} belong(s) to the deployment step (DevOps), not to the "
                f"{step.artefact} step."
            )
    return found


async def plan_change(ws: Workspace, progress: Progress, message: str, *, provider=None) -> Reply:
    """Write a change plan for the developer's request (it isn't run yet)."""
    ws = Workspace(ws.root)
    state = ws.refresh_status()
    if PHASES.index(state.phase) < PHASES.index("code"):
        return Reply(
            AGENT_NAME,
            "Until the design is approved, the requirements and the design are changed directly "
            "in their tabs (or in the chat). Change plans start with the code phase.",
        )
    current = plans.load(ws)
    if current is not None and current["status"] != "done":
        return Reply(
            AGENT_NAME,
            f"Change {current['id']} ({current['summary']}) isn't finished yet: "
            f"{plans.progress_text(current, ws)}. Finish or end it in the Maintenance tab "
            "first, then ask again.",
        )
    report = drift.detect(ws)
    prompt = build_input(ws, message, report)
    progress("The Consistency Keeper reads the request and what it reaches …")
    result: KeeperResult | None = None
    for _ in range(MAX_ATTEMPTS):
        # A fresh lookup budget per answer; the first step is a lookup (C4: it uses the
        # trace graph instead of guessing what a change reaches).
        agent = make_agent(
            AGENT_NAME,
            INSTRUCTIONS,
            "thinking",
            tools=_tools(ws),
            output_type=KeeperResult,
            tool_choice="impact",
        )
        try:
            run = await run_agent(
                agent,
                prompt,
                ws.root,
                action="Plan the change",
                why="Propagate a change through all artefacts (P7)",
                provider=provider,
                max_turns=MAX_TURNS,
            )
        except MaxTurnsExceeded:  # seen live: it kept looking up impacts
            log_event(ws.root, AGENT_NAME, "Ran out of steps; asking again")
            prompt += "\n\nIMPORTANT: everything you need is in this input; answer now."
            result = None
            continue
        result = run.final_output
        problems = _problems(result)
        if not problems:
            break
        log_event(ws.root, AGENT_NAME, f"Sent back: {problems[0]}")
        prompt += "\n\nYOUR LAST PLAN HAD THESE PROBLEMS (fix them):\n" + "\n".join(
            f"- {p}" for p in problems
        )
    if result is None or _problems(result):
        raise LLMError("The Consistency Keeper couldn't write a usable plan. Please try again.")
    if result.kind is None or not result.steps:
        text = result.message.strip()
        return Reply(AGENT_NAME, text if not no_message(text) else "There is nothing to change.")
    if (
        result.kind == "bug_report"
        and state.phase == "code"
        and state.artefacts["code"] == "draft"
        # _problems already refuses a bug report that changes the requirements or the
        # design, or nothing at all; said here too, so the shortcut never skips an approved
        # document and is only taken for a change of the code (reviews of PR #10).
        and "code" in (changed := {s.artefact for s in result.steps if s.action == "update"})
        and changed <= {"tests", "code"}
    ):
        # Found in the physio-practice test: a request in the Code tab ("the code keeps the
        # records in lists, REQ-022 needs PostgreSQL") came here because the design was
        # approved, and the answer below sent the developer back to the Code tab. While the
        # code is a draft, the Developer simply changes it; no plan or failing test needed.
        log_event(ws.root, AGENT_NAME, "A bug in the draft code: handed to the Developer")
        progress("The code is still a draft, so the Developer changes it directly …")
        reply = await developer.run_developer(
            ws, progress, developer_message=message, provider=provider
        )
        return Reply(
            reply.agent,
            "The code isn't approved yet, so no change plan is needed: the Developer changed "
            f"it directly.\n\n{reply.text}",
        )
    if result.kind == "bug_report" and state.artefacts["tests"] == "none":
        # Found in the review of the larger showcase: the tests step was left out (there are
        # no tests), and the fix then waited for a failing test that no step would write.
        return Reply(
            AGENT_NAME,
            "That sounds like a bug in the code, but there are no tests yet, so no test can "
            "show it before the fix. While the code isn't approved, tell the Developer in the "
            "Code tab what goes wrong; once it is, let the Test Engineer write the tests "
            "(Tests tab) and report the bug again.",
        )
    extra: dict[str, Any] = {}
    if result.kind == "code_change":
        if not report.drift:
            return Reply(
                AGENT_NAME,
                "The code and the design match, so there is nothing to bring into the design. "
                "If you changed the code in another editor, save the files and ask again.",
            )
        extra["from_code"] = [i.to_dict() for i in report.items if "design" in i.directions]
    steps = plans.complete_steps(ws, result.kind, [s.model_dump() for s in result.steps])
    if result.kind == "bug_report":
        for step in steps:
            if step["artefact"] == "tests" and step["action"] == "update":
                if _shown_in_system_tests(step):
                    step["instruction"] += f"\n\n{SYSTEM_ONLY_NOTE}"
    recorded = sessions.recorded_part(message)
    if recorded and result.kind == "bug_report":
        # Step 27: the bug's test repeats what the developer did, so "first a failing test"
        # reproduces exactly that (and step 28's system tests can run it from outside).
        for step in steps:
            if step["artefact"] == "tests" and step["action"] == "update":
                step["instruction"] += (
                    "\n\nWhat the developer did when the bug showed (recorded while using the "
                    "running software). Write the test so it repeats these steps and fails the "
                    "same way:\n" + recorded
                )
    # An answer without a summary (repaired, see KeeperResult.repair): the request's first line.
    summary = " ".join(result.summary.split()) or " ".join(message.strip().split("\n")[0].split())
    if len(summary) > 80:  # seen live: a whole paragraph as the "short" summary
        summary = summary[:79].rsplit(" ", 1)[0] + " …"
    change = plans.new_change(ws, message, result.kind, summary, steps, extra)
    log_event(ws.root, AGENT_NAME, f"Planned change {change['id']}: {len(steps)} step(s)")
    # Found in the 2026-12-11 run: the message was "continue", shown above the plan.
    lead = "" if no_message(result.message) else f"{result.message.strip()}\n\n"
    return Reply(
        AGENT_NAME,
        f"{lead}**Change {change['id']}** "
        f"({plans.KINDS[result.kind]}): {plans.plan_text(change)}\n\n"
        "Check the plan in the Maintenance tab: change a step if needed, then approve it. "
        "Nothing changes before that.",
    )


# ---------------------------------------------------------------- running a step


# Found in the comparison on Claude (2026-12-11). The tests step's Test Engineer writes the
# unit and web tests, and the code step's Bug Fixer runs only those: a bug shown only in
# tests/system (against the deployment) gave it nothing to fix from.
SYSTEM_ONLY_NOTE = (
    "The Bug Fixer, who fixes the code next, can run only the unit and web tests, not "
    "tests/system (they run against the deployment). So show the bug in a unit or web test "
    "(through the framework's test client, outside tests/system) that fails on the current "
    "code. Keep the system test as it is."
)


def _shown_in_system_tests(step: dict[str, Any]) -> bool:
    """A bug report's tests step that names a system test to show the bug: by its file or
    its name. Not "system tests" in passing (found in the review of PR #17: "the failing
    system tests should then pass" added the note to a plan with a unit test only)."""
    named = " ".join([step.get("instruction", ""), *step.get("affects", [])])
    return bool(re.search(r"tests/system/|\btest_system_", named, re.I))


def _instruction(change: dict[str, Any], step: dict[str, Any]) -> str:
    note = f"\n\nThe developer adds: {step['note']}" if step.get("note") else ""
    if step.get("bug_not_shown") == plans.SYSTEM_ONLY:
        if SYSTEM_ONLY_NOTE not in step["instruction"]:  # the plan may say it already
            note += f"\n\n{SYSTEM_ONLY_NOTE}"
    elif step.get("bug_not_shown"):
        # Run again after its test didn't show the bug: change that test, don't add a
        # second one next to it (found in the check after step 21: two pairs of tests with
        # the same names, one of them skipped for good). Only then: found in the review of
        # the larger showcase, an adjust after the fix also got this note, and the Test
        # Engineer could replace the test that now proves the fix.
        note += (
            "\n\nThe test you added before didn't fail on the current code (it passed or was "
            "skipped). Change or replace that test; don't add another one next to it."
        )
    return f"{step['instruction']}{note}\n\n(Step of change {change['id']}: {change['summary']}.)"


async def _run_agent_for(
    ws: Workspace, change: dict[str, Any], step: dict[str, Any], progress: Progress
) -> Reply:
    message = _instruction(change, step)
    artefact = step["artefact"]
    if artefact == "requirements":
        return await requirements.run_analyst(ws, progress, developer_message=message)
    if artefact == "design":
        if change.get("from_code") is not None:
            # The drift as it is now: the developer may have edited more since the plan.
            items = [i.to_dict() for i in drift.detect(ws).items if "design" in i.directions]
            if not items:
                return Reply(AGENT_NAME, "The code and the design match now: nothing to update.")
            return await architect.run_architect(
                ws, progress, from_code=items, developer_message=None
            )
        return await architect.run_architect(
            ws, progress, developer_message=message, for_change=True
        )
    if artefact == "code":
        if change["kind"] == "bug_report":
            # Levels 1 and 2 of the ladder here; run_step takes it up once it has noted
            # the step's result (step 42).
            return await bug_fixer.fix(ws, progress, message=message, escalate=False)
        return await developer.run_developer(
            ws, progress, developer_message=message, fix_differences=True
        )
    if artefact == "tests":
        return await test_engineer.run_test_engineer(ws, progress, developer_message=message)
    return await devops.run_devops(ws, progress, developer_message=message)


async def run_step(ws: Workspace, progress: Progress, index: int) -> Reply:
    """One step of the plan: its agent proposes the change (R5)."""
    ws = Workspace(ws.root)
    change = plans.load(ws)
    if change is None or index >= len(change["steps"]):
        return Reply(AGENT_NAME, "There is no such step anymore.")
    step = change["steps"][index]
    action = plans.next_action(ws, change)
    if action.kind != "run" or action.step != index:
        return Reply(AGENT_NAME, f"This step can't run now: {action.text}")
    before = {p.id for p in ws.list_proposals()}
    bug_fixer.take_design_gap(ws)  # an older one (e.g. from the Tests tab) isn't this step's
    step["status"] = "running"
    plans.save(ws, change)
    try:
        reply = await _run_agent_for(ws, change, step, progress)
    except BaseException:
        change = plans.load(ws) or change
        change["steps"][index]["status"] = "pending"  # Retry runs it again
        plans.save(ws, change)
        raise
    change = plans.load(ws) or change
    step = change["steps"][index]
    new = [p.id for p in Workspace(ws.root).list_proposals() if p.id not in before]
    step["reply"] = reply.text
    gap = bug_fixer.take_design_gap(ws)  # the Bug Fixer: "the design can't meet it"
    step["design_gap"] = gap if gap and not new else None
    if new:
        step.update(status="proposed", proposals=new)
    else:  # the agent changed nothing (or asked back): the developer decides
        step["status"] = "no_change"
    plans.save(ws, change)
    log_event(ws.root, AGENT_NAME, f"{change['id']} step {index + 1}: {step['status']}")
    if step["status"] == "no_change":  # the Bug Fixer couldn't fix it: the level above
        above = await escalation.climb(ws, progress)
        if above:
            return Reply(reply.agent, f"{reply.text}\n\n{above}")
    return reply


def skip_step(ws: Workspace, index: int) -> None:
    """Go on without this step's change (its agent proposed none)."""
    change = plans.load(ws)
    if change is not None:
        change["steps"][index]["status"] = "skipped"
        plans.save(ws, change)


def change_design_first(ws: Workspace, index: int) -> None:
    """The developer chose to change the design first (a bug report's design gap, or the
    Bug Fixer's answer to failing tests during the change)."""
    change = plans.load(ws)
    if change is not None:
        step = change["steps"][index]
        if not step.get("design_gap"):
            step["design_gap"] = bug_fixer.take_design_gap(ws)
        plans.save(ws, plans.design_first(change, index))
        log_event(ws.root, AGENT_NAME, f"{change['id']}: the design changes first")


def retry_step(
    ws: Workspace,
    index: int,
    note: str = "",
    *,
    bug_not_shown: bool = False,
    system_only: bool = False,
) -> None:
    """Run a step again (after it changed nothing, or was discarded), with a note.
    bug_not_shown: a bug report's tests step, because its test didn't show the bug;
    system_only: it did, but only a system test, which the Bug Fixer can't run."""
    change = plans.load(ws)
    if change is None:
        return
    step = change["steps"][index]
    step.update(status="pending", proposals=[], reply="", note=note.strip() or None)
    if bug_not_shown:
        step["bug_not_shown"] = plans.SYSTEM_ONLY if system_only else True
    if change["status"] == "stopped":
        change["status"] = "running"
        change.pop("stopped_at", None)
    plans.save(ws, change)


# ---------------------------------------------------------------- the end


def finish(ws: Workspace) -> Reply:
    """Write the change summary (CHANGELOG.md) once everything is updated and approved."""
    ws = Workspace(ws.root)
    change = plans.load(ws)
    if change is None:
        return Reply(AGENT_NAME, "There is no change to finish.")
    action = plans.next_action(ws, change)
    if action.kind != "finish":
        return Reply(AGENT_NAME, f"Not finished yet: {action.text}")
    tests = _current_tests(ws)
    smoke = _current_smoke(ws)
    change["status"] = "done"
    commit = plans.write_changelog(ws, plans.summary_entry(ws, change, tests, smoke))
    plans.clear(ws)
    log_event(ws.root, AGENT_NAME, f"Finished change {change['id']}")
    results = []
    if tests is not None:
        results.append(f"tests: {tests.get('message') or tests.get('status')}".rstrip("."))
    if smoke is not None:
        results.append(f"smoke test: {smoke.get('message')}".rstrip("."))
    drafts = plans.left_as_draft(change)
    goes_on = (
        f" {', '.join(LABELS[a].capitalize() for a in drafts)} stay a draft: go on with the "
        f"{change.get('phase')} phase in its tab."
        if drafts
        else ""
    )
    return Reply(
        AGENT_NAME,
        f"Change {change['id']} is complete ({'; '.join(results) or 'no tests or deployment'}). "
        f"The summary is in CHANGELOG.md (commit {(commit or '')[:7]}).{goes_on}",
    )


def end_change(ws: Workspace) -> Reply:
    """End a stopped change: its summary says what wasn't updated (it stays stale, R9)."""
    ws = Workspace(ws.root)
    change = plans.load(ws)
    if change is None:
        return Reply(AGENT_NAME, "There is no change to end.")
    if change["status"] == "planned":
        plans.clear(ws)
        return Reply(AGENT_NAME, f"Discarded the plan for change {change['id']}; nothing changed.")
    change["status"] = "stopped"
    plans.write_changelog(
        ws, plans.summary_entry(ws, change, _current_tests(ws), _current_smoke(ws))
    )
    plans.clear(ws)
    stale = [a for a, s in ws.load_state().artefacts.items() if s in ("stale", "draft")]
    left = f" Not updated and not approved: {', '.join(stale)}." if stale else ""
    return Reply(AGENT_NAME, f"Ended change {change['id']}; the summary is in CHANGELOG.md.{left}")


def _current_tests(ws: Workspace) -> dict[str, Any] | None:
    run = last_run(ws)
    if not run or not run_is_current(ws, run):
        return None
    return {**run, "message": test_engineer.run_summary(run)}


def _current_smoke(ws: Workspace) -> dict[str, Any] | None:
    smoke = last_smoke(ws)
    return smoke if smoke and smoke_is_current(ws, smoke) else None


# ---------------------------------------------------------------- jobs


def _job(ws: Workspace, announcement: str, action, tab: str = "design"):
    chat = ChatLog(ws.root)
    announced: list[bool] = []

    async def run(progress: Progress) -> Reply:
        if not announced:
            chat.append("system", announcement)
            announced.append(True)
        reply = action(progress)
        if hasattr(reply, "__await__"):
            reply = await reply
        chat.append("assistant", reply.text, agent=reply.agent, context={"tab": tab})
        return reply

    return run


def plan_job(ws: Workspace, announcement: str, message: str):
    """A change plan for a request that comes from a button, not the chat (the Design
    Reviewer's findings, fixed after the design phase)."""
    return _job(
        ws, announcement, lambda progress: plan_change(ws, progress, message), tab="maintenance"
    )


def step_job(ws: Workspace, index: int):
    change = plans.load(ws) or {"id": "?", "steps": [{"artefact": "design"}] * (index + 1)}
    artefact = change["steps"][index]["artefact"]
    return _job(
        ws,
        f"Change {change['id']}, step {index + 1}: the {plans.agent_of(change, artefact)} updates "
        f"{artefact}.",
        lambda progress: run_step(ws, progress, index),
        tab=artefact,
    )


def summary_of(change: dict[str, Any]) -> str:
    """The plan as text (for the chat and tests)."""
    return json.dumps(
        [
            {k: s[k] for k in ("artefact", "action", "instruction", "affects")}
            for s in change["steps"]
        ],
        indent=1,
    )
