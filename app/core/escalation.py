"""Step 42: one escalation ladder for all agents.

    1. the agent tries again with the check's concrete problems (as before);
    2. after that: one round on the thinking tier;
    3. still failing: the problem goes up a level: is the design wrong (the Architect),
       or the requirement (the Requirements Analyst)? The Orchestrator decides, unless
       the agent already said so (the Bug Fixer's "design gap");
    4. still failing: the developer is asked, with the fix log.

Levels 1 and 2 are rounds inside an agent's run (the Developer's and the Test Engineer's
last round, the Bug Fixer's second session). Level 3 starts a change plan whose first step
proposes the design or requirement change: a proposal changes nothing, so accepting and
approving stay the developer's (R1). Every attempt is written to the fix log.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

from app import config
from app.core import change as plans
from app.core import fix_log

if TYPE_CHECKING:
    from app.core.workspace import Workspace

LEVELS = {
    1: "the agent tries again with the check's problems",
    2: "one round on the thinking tier",
    3: "up a level: the design or the requirement",
    4: "you decide, with what was tried",
}
TOP = max(LEVELS)
Target = Literal["design", "requirements"]
TARGET_AGENT = {"design": "Architect", "requirements": "Requirements Analyst"}


def tier(level: int, base: config.Tier = "working") -> config.Tier:
    """The tier of a round on this level: from level 2 on, the thinking tier."""
    return "thinking" if level >= 2 else base


def round_tier(number: int, rounds: int, base: config.Tier = "working") -> config.Tier:
    """An agent's own rounds (the Developer's, the Test Engineer's): the last one is level
    2, on the thinking tier; the ones before it level 1."""
    return tier(round_level(number, rounds), base)


def round_settings(
    number: int, rounds: int, base: config.Tier = "working"
) -> tuple[config.Tier, int]:
    """The tier of an agent's round and how many rounds before it failed. With the cascade
    (step 44) every failed round raises the effort one step (low, medium, high for the
    working tier); without it, only the last round runs on the thinking tier (step 42)."""
    if config.cascade():
        return base, number - 1
    return round_tier(number, rounds, base), 0


def round_level(number: int, rounds: int) -> int:
    return 2 if rounds > 1 and number == rounds else 1


def reached(ws: Workspace, problem: str) -> int:
    """The highest level this problem reached since it was last solved (0: not tried)."""
    return max((e["level"] for e in fix_log.since_solved(ws, problem)), default=0)


def went_up(ws: Workspace, problem: str) -> dict[str, Any] | None:
    """The level 3 attempt, if the problem already went up a level."""
    return next((e for e in reversed(fix_log.since_solved(ws, problem)) if e["level"] == 3), None)


def describe(level: int) -> str:
    return f"level {level} of {TOP}: {LEVELS[level]}"


# ---------------------------------------------------------------- level 3: a change plan


def up_plan(ws: Workspace, target: Target, problem: str, explanation: str) -> dict[str, Any] | None:
    """The plan that takes a problem up a level: the design (then the code) or the
    requirement (then the design and the code). In a running change, its design step comes
    first (as "Change the design first" did by hand). None if no plan can be made (another
    change waits for approval, or nothing below the target exists)."""
    log = fix_log.short(ws, [problem])
    what = problem.split(":", 1)[1].split("::")[-1]
    why = f"{what} still fails, and the code can't fix it:\n{explanation}"
    instruction = why + (f"\n\n{log}" if log else "")
    running = plans.load(ws)
    if running is not None:
        if running["status"] != "running" or target != "design":
            return None
        index = next((i for i, s in enumerate(running["steps"]) if s["artefact"] == "code"), None)
        if index is None:
            return None
        running["steps"][index]["design_gap"] = instruction
        change = plans.design_first(running, index)
    else:
        steps = [{"artefact": target, "action": "update", "instruction": instruction}]
        if target == "requirements":
            steps.append(
                {
                    "artefact": "design",
                    "action": "update",
                    "instruction": "Change the design for the changed requirement.",
                }
            )
        steps.append(
            {
                "artefact": "code",
                "action": "update",
                "instruction": f"Implement the changed design, so that {what} passes.",
            }
        )
        complete = plans.complete_steps(ws, "design_change", steps)
        if not complete:
            return None
        kind = "design_change" if target == "design" else "changed_requirement"
        change = plans.new_change(
            ws,
            why,
            kind,
            f"{what} needs a {'design' if target == 'design' else 'requirement'} change",
            complete,
        )
    # The ladder starts the plan: its first step only proposes (R5); every acceptance
    # and approval stays the developer's (R1).
    change.update(status="running", escalated={"problem": problem, "target": target})
    return plans.save(ws, change)
