"""Step 42: levels 3 and 4 of the ladder (app/core/escalation.py), for a failing test.

Level 3: the Bug Fixer couldn't fix it on levels 1 and 2. Its own "design gap" sends it to
the Architect; otherwise the Orchestrator decides from the test, the requirement, and the
fix log whether the design is wrong (the Architect) or the requirement (the Requirements
Analyst). A change plan starts with that step, and its agent proposes the change.
Level 4: nothing above can take it (it went up before, or another change waits), so the
developer is asked, with what was tried.
"""

from __future__ import annotations

import json
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.core import escalation, fix_log
from app.core.jobs import Progress
from app.core.llm import LLMError, log_event, make_agent, run_agent
from app.core.workspace import PROPOSALS_DIR, Workspace, write_atomically

AGENT_NAME = "Orchestrator"  # it decides where a problem goes (R7: named in the feed)
WAITING = "escalation.json"  # a problem waiting for the level above (in .proposals)

INSTRUCTIONS = """\
You are the Orchestrator of a software engineering environment. A test keeps failing:
the Bug Fixer tried to fix the code or the test, twice, and nothing worked. Decide where
the problem really is:

- design: the requirement is clear, but the design's classes, methods, or contracts
  can't meet it (a missing method or parameter, a contract that says something else).
  The Architect changes the design, then the Developer the code.
- requirements: the requirement itself is unclear, contradicts another one, or asks for
  something the test can't check as written. The Requirements Analyst changes it.
- code: neither; the code could be fixed, the Bug Fixer just didn't find how. The
  developer is asked.

Answer with the target and one or two sentences why, naming the IDs involved.
"""


class Decision(BaseModel):
    target: Literal["design", "requirements", "code"]
    reason: str = Field(description="one or two sentences, naming the IDs involved")


def _path(ws: Workspace):
    return ws.root / PROPOSALS_DIR / WAITING


def wait_above(
    ws: Workspace, problem: str, explanation: str, outcome: str, cause: str | None = None
) -> None:
    """The Bug Fixer's levels are done: the problem waits for the level above."""
    data = {"problem": problem, "explanation": explanation, "outcome": outcome, "cause": cause}
    write_atomically(_path(ws), json.dumps(data, ensure_ascii=False))


def _take(ws: Workspace) -> dict[str, Any] | None:
    path = _path(ws)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    path.unlink(missing_ok=True)
    return data


async def decide(ws: Workspace, problem: str, explanation: str, provider=None) -> Decision:
    test = problem.split(":", 1)[1]
    prompt = "\n\n".join([
        f"THE FAILING TEST: {test}",
        f"WHAT THE BUG FIXER FOUND:\n{explanation}",
        fix_log.short(ws, [problem]),
    ])  # fmt: skip
    agent = make_agent(AGENT_NAME, INSTRUCTIONS, "thinking", output_type=Decision)
    run = await run_agent(
        agent,
        prompt,
        ws.root,
        action="Decide where a failing test goes",
        why=f"{test.split('::')[-1]} still fails after level 2",
        provider=provider,
        max_turns=2,
    )
    if not isinstance(run.final_output, Decision):
        raise LLMError("The Orchestrator gave no decision.")
    return run.final_output


async def climb(ws: Workspace, progress: Progress, provider=None) -> str | None:
    """Levels 3 and 4 for the problem waiting above (None if none waits). Returns what
    happened, for the chat."""
    from app.agents import bug_fixer, consistency

    waiting = _take(ws)
    if waiting is None:
        return None
    problem, explanation = waiting["problem"], waiting["explanation"]
    name = problem.split("::")[-1]
    if escalation.went_up(ws, problem):
        return _ask(ws, problem, "It already went up a level, and it still fails.")
    if waiting.get("cause") == "test_bug":
        # Found in the 2026-12-10 run: a test that looped went up to the Architect, although
        # the Bug Fixer had found the test wrong (its patches of the test didn't go through).
        return _ask(
            ws,
            problem,
            "The Bug Fixer found the test wrong, but none of its patches of the test went "
            "through. A change of the design or the requirements won't fix a test: correct "
            "it in the Tests tab, or ask the Test Engineer to.",
        )
    target: escalation.Target | None = "design"
    reason = "The Bug Fixer found that the design can't meet the requirement."
    if waiting["outcome"] != "design_gap":
        progress(f"{name} still fails: the Orchestrator decides where the problem is …")
        try:
            decision = await decide(ws, problem, explanation, provider)
        except LLMError as error:
            return _ask(ws, problem, f"The Orchestrator couldn't decide: {error}")
        log_event(ws.root, AGENT_NAME, f"{name}: up to the {decision.target}", decision.reason,
                  kind="model")  # fmt: skip
        if decision.target == "code":
            return _ask(ws, problem, f"The Orchestrator: it is not a design or requirement "
                                     f"problem. {decision.reason}")  # fmt: skip
        target, reason = decision.target, decision.reason
    change = escalation.up_plan(ws, target, problem, f"{explanation}\n\n{reason}")
    if change is None:
        return _ask(
            ws,
            problem,
            "No change plan can take it now (another change waits, or "
            "only a design change can be added to the running one).",
        )
    agent = escalation.TARGET_AGENT[target]
    fix_log.record(ws, problem, AGENT_NAME, 3, f"sent it up to the {agent} ({reason})",
                   "", "escalated")  # fmt: skip
    bug_fixer.take_design_gap(ws)  # the plan has it now; no button for it
    log_event(ws.root, AGENT_NAME, f"Escalation: {name} goes up to the {agent} (level 3)",
              f"change {change['id']}")  # fmt: skip
    index = next(i for i, s in enumerate(change["steps"]) if s["status"] == "pending")
    progress(f"Level 3: the {agent} proposes a change for {name} …")
    reply = await consistency.run_step(ws, progress, index)
    return (
        f"**Level 3 of the ladder:** {name} goes up to the {agent}: {reason} Change "
        f"{change['id']} starts with its step; accept or discard its proposal, as always.\n\n"
        f"{agent}: {reply.text}"
    )


def _ask(ws: Workspace, problem: str, why: str) -> str:
    """Level 4: the developer decides, with the fix log."""
    fix_log.record(ws, problem, AGENT_NAME, 4, "asked you", why, "asked")
    tried = [fix_log.line(e) for e in fix_log.since_solved(ws, problem)[:-1]]
    listed = "\n".join(f"- {t}" for t in tried[-fix_log.MAX_SHOWN :])
    return (
        f"**Level 4 of the ladder:** {problem.split('::')[-1]} still fails. {why}\n\n"
        f"What was tried:\n{listed}\n\nYou decide: ask again with a hint, change the test or "
        "the requirement, or accept the failure with a reason in the Tests tab."
    )
