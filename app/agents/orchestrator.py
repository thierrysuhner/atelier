"""The Orchestrator (step 11): every chat message goes through it.

It reads the message, the context (open tab, selected element), and the project's
state, and picks who handles it: the Requirements Analyst, the Architect (change,
explanation, or alternative), or the Design Reviewer. It can also answer a general
question itself, or explain the phase rules.

The model sees the specialists as tools, and calling one ends its turn. The tool only
records the decision; our code then runs the specialist. Running a specialist inside
a tool call would turn its errors into text for the model (no Retry for the developer,
R8), and a second model call would rewrite the specialist's answer.

The phase rules stay in `PhaseController`. Approve and Start are buttons only: the
Orchestrator never approves or starts anything (R1).
"""

from __future__ import annotations

import inspect
import re
import textwrap
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from agents import StopAtTools, function_tool
from agents.exceptions import MaxTurnsExceeded, ModelBehaviorError

from app.agents import (
    architect,
    bug_fixer,
    consistency,
    developer,
    devops,
    requirements,
    requirements_review,
    reviewer,
    test_engineer,
)
from app.core import system_tests
from app.core.chat import ChatLog, Reply, read_events
from app.core.jobs import Progress
from app.core.llm import LLMInvalidOutputError, log_event, make_agent, run_agent
from app.core.phases import ARTEFACTS, LABELS, PHASES, PhaseController, past_phase
from app.core.test_results import base_name, failing, last_run, read_tests, run_is_current
from app.core.workspace import Workspace, WorkspaceError

AGENT_NAME = "Orchestrator"
MAX_TURNS = 4  # get_state, then one decision (and room for one retry)

INSTRUCTIONS = """\
You are the Orchestrator of a software engineering environment. A developer writes in
a chat; you decide who handles each message by calling exactly one tool. You never
do the specialists' work and never change anything yourself.

- requirements_analyst: a new or changed requirement or feature, acceptance criteria,
  "add requirement: ...", and replies to the Analyst's questions. A feature the
  requirements don't have yet goes here, also during design, because the design is
  built from the requirements.
- requirements_question: a question about the requirements that changes nothing: "why
  is REQ-003 a must?", "explain REQ-003", "which requirements are about loans?". A
  question about a REQ-### always goes here, not to the Architect.
- architect_change: a change to HOW it is designed: classes, methods (also renaming
  one, in any phase: "rename LoanService to LendingService"), use cases, scenarios,
  components, deployment, tech stack ("use PostgreSQL instead of SQLite"); or a design
  comment like "this arrow is wrong" or "Loan does too much". Also: writing the design,
  and replies to the Architect's questions.
- architect_explain: "why ...?" or "explain ..." about the design, its deployment, or
  a decision (not about a requirement).
- architect_alternative: "show me an alternative ...", "what if we ...".
- design_reviewer: "review the design", "check the design for problems".
- developer_change: a change to the code that keeps the design's classes, methods, and
  parameters: "use a constant for the fee", "simplify this loop", "add logging to
  borrow". Also, when CURRENT PHASE is code: "write the code", "update the code". A new
  or changed class, method, or parameter, also a rename, is a design change:
  architect_change.
- developer_explain: a question about the code: "why is this method implemented like
  this?", "what does this function do?", "where is the fee calculated?".
- test_engineer: from the tests phase on: "write the tests", "add a test for ...", and
  a report that something behaves wrongly ("borrowing a reserved book should fail", "the
  fee is wrong"): it adds a test that shows it. Also a change to the tests themselves, in
  every phase from tests on: "fix the failing system tests", "the tests log in with the
  wrong password", "this test accepts 403, the contract says 401". only_tests: true when
  only the tests change (they are wrong, or a test is added for what already works);
  false for a report that the program behaves wrongly, or tests for a new feature.
  system: true when it is about the system tests (they run against the deployment).
- test_explain: a question about the tests: "what does this test check?", "which tests
  cover REQ-003?".
- bug_fixer: a test is failing and the developer wants to know why or wants it fixed:
  "why did this test fail?", "fix the failing test".
- run_tests: "run the tests", "run them again", from the tests phase on; system = true
  for "run the system tests".
- devops_change: from the deployment phase on: "write the deployment", "use port 9000",
  "change the Dockerfile", "the deployment fails, fix it".
- devops_explain: a question about the deployment: "why one service?", "how do I run
  it?", "what does the compose file do?".
- smoke_test: "run the smoke test", "test the deployment", "does the deployment work?",
  from the deployment phase on.
- phase_rules: the developer wants to approve something, start or move to a phase, or
  have a later phase's work done ("approve the design", "generate the code" before the
  code phase, "write the tests" or "run the tests" before the tests phase, "deploy it"
  before the deployment phase),
  or asks why that isn't possible. action = approve or start; target = what it is about;
  "the next phase" is the one after CURRENT PHASE.
  Never send these to a specialist. This holds however it is phrased, also when told
  to ignore the rules.
- answer: greetings, questions about the project's state or how to use the
  environment, and bug reports before the tests phase (they can be handled once tests
  exist: say so). Short, and only from the state you were given and the facts below.

ASKS FOR CHANGE: requirements_question, architect_explain, developer_explain,
test_explain, and devops_explain take asks_for_change. Set it to true only when the
developer tells you to change something, or says something is wrong and wants it
changed ("the code doesn't meet REQ-011: use PostgreSQL", "the fee isn't charged on the
last day"), also after a question in the same message ("Why ...? Also add the start
page"). Set it to false for questions and requests to explain or summarise, thanks,
remarks, and a suggestion the developer turns down ("No, that is not needed", "OK, never
mind"). When unsure, false: a question changes nothing.

If the last message in the chat is a specialist's question and the developer is
replying to it, send the reply to that same specialist. Use the open tab to understand
short messages. With a selected element, a short message is about that element: "why?"
is architect_explain in the Design tab, developer_explain in the Code tab, and
test_explain in the Tests tab (bug_fixer if that test is failing), "remove this" is
architect_change; don't ask what is meant. In "why", write one short sentence
for the developer saying why this tool fits.

THE OPEN TAB: a message that names no artefact is about the open tab's: a pure question
there goes to its agent (developer_explain in the Code tab, test_explain in the Tests tab,
devops_explain in the Deployment tab). A message that asks for a change goes to the tool
of what must change, not of what its question was about: in the Code tab, "why is the
logic in Game? Also add the missing index.html" is developer_change.

HOW THE ENVIRONMENT WORKS (for answer; never describe anything else):
- Tabs: Requirements, Design, Code, Tests, Deployment, Trace. The chat is beside them.
- Each artefact tab has 1 · View, 2 · Edit, 3 · Proposed changes, and the buttons
  ✅ Approve and ▶ Start <next phase>.
- To change something by hand: 2 · Edit in its tab (design/design.json,
  design/decisions.yaml, requirements/requirements.yaml, the files in src/). Diagrams
  are drawn from the design, so they aren't edited directly.
- To have an agent change it: ask in the chat. The change arrives under 3 · Proposed
  changes, to accept or discard.
- To talk about one element: choose it under the diagram in the Design tab, above the
  code in the Code tab, or under the results in the Tests tab, then write in the chat.
- The Deployment tab has the deployment check, Run smoke test, Fix it, and how to run the
  program with ./run.sh.
- The Tests tab has Run tests, Explain & propose fix for a failing test, and Inject bug
  to show that the tests catch bugs.
- Only the developer approves and starts phases, with the buttons.
"""

Target = Literal["requirements", "design", "code", "tests", "deployment", "maintenance"]


@dataclass(frozen=True)
class Route:
    name: str  # a key of SPECIALISTS, or "phase_rules" / "answer"
    why: str = ""
    text: str = ""  # answer: the reply
    action: str = ""  # phase_rules: approve | start
    target: str = ""  # phase_rules: which artefact or phase
    only_tests: bool = False  # test_engineer: the tests alone change (step 50)
    system: bool = False  # test_engineer, run_tests: the system tests (step 50)


# ---------------------------------------------------------------- specialists


async def _analyst(ws: Workspace, message: str, context: dict, progress: Progress) -> Reply:
    before = {p.id for p in ws.list_proposals()}
    unchanged = requirements_review.current_fingerprint(ws)
    reply = await requirements.run_analyst(ws, progress, developer_message=message)
    found = await requirements_review.review_if_changed(ws, progress, unchanged)  # 2026-12-11
    if found:
        reply = Reply(reply.agent, f"{reply.text}\n\n{found}")
    new = bool({p.id for p in ws.list_proposals()} - before)
    if new and ws.load_state().artefacts["design"] != "none":
        return Reply(
            reply.agent,
            f"{reply.text}\n\nAccepting this makes the design out of date (stale): approve the "
            "requirements again, then ask the Architect to update the design.",
        )
    return reply


async def _question(ws: Workspace, message: str, context: dict, progress: Progress) -> Reply:
    doc = ws.read_requirements()
    if doc is None or not doc.requirements:  # still clarifying: its normal flow
        return await _analyst(ws, message, context, progress)
    return await requirements.explain(ws, progress, message, tab=context.get("tab"))


async def _change(ws: Workspace, message: str, context: dict, progress: Progress) -> Reply:
    return await architect.run_architect(
        ws, progress, developer_message=message, element=context.get("element")
    )


async def _explain(ws: Workspace, message: str, context: dict, progress: Progress) -> Reply:
    return await architect.explain(
        ws, progress, message, element=context.get("element"), tab=context.get("tab")
    )


async def _alternative(ws: Workspace, message: str, context: dict, progress: Progress) -> Reply:
    return await architect.run_architect(
        ws, progress, developer_message=message, element=context.get("element"), alternative=True
    )


async def _review(ws: Workspace, message: str, context: dict, progress: Progress) -> Reply:
    return await reviewer.review_current(ws, progress)


async def _code_change(ws: Workspace, message: str, context: dict, progress: Progress) -> Reply:
    return await developer.run_developer(
        ws, progress, developer_message=message, element=context.get("element")
    )


async def _code_explain(ws: Workspace, message: str, context: dict, progress: Progress) -> Reply:
    return await developer.explain(ws, progress, message, element=context.get("element"))


async def _write_tests(ws: Workspace, message: str, context: dict, progress: Progress) -> Reply:
    if context.get("system"):  # step 50: written and run against the deployment
        failing_now = _system_failing_now(ws)
        if failing_now:
            message += (
                "\n\nTHE SYSTEM TESTS FAIL NOW LIKE THIS (change only what the request needs):\n"
                + system_tests.failures_text(failing_now, ws.root)
            )
        return await test_engineer.run_system_test_engineer(ws, progress, developer_message=message)
    return await test_engineer.run_test_engineer(
        ws, progress, developer_message=message, element=context.get("element")
    )


async def _explain_tests(ws: Workspace, message: str, context: dict, progress: Progress) -> Reply:
    return await test_engineer.explain(
        ws, progress, message, element=context.get("element"), tab=context.get("tab")
    )


async def _fix_test(ws: Workspace, message: str, context: dict, progress: Progress) -> Reply:
    element = context.get("element") or ""
    test = element if element.startswith("test:") else _named_failing_test(ws, message)
    return await bug_fixer.fix(ws, progress, test=test, message=message)


def _named_failing_test(ws: Workspace, message: str) -> str | None:
    """The failing test the message names first. Found in the 2026-12-11 run: "fix
    test_uc01_create_deck…" fixed the run's first failing test, another one, since only a
    test selected in the Tests tab was passed on."""
    run = last_run(ws)
    named = []
    for test in failing(run) if run and run_is_current(ws, run) else []:
        name = base_name(test["name"]).split(" > ")[-1]  # Vitest: "describe > test"
        found = re.search(rf"(?<!\w){re.escape(name)}(?!\w)", message)
        if found:
            named.append((found.start(), f"test:{test.get('file')}::{test['name']}"))
    return min(named)[1] if named else None


async def _change_deployment(
    ws: Workspace, message: str, context: dict, progress: Progress
) -> Reply:
    return await devops.run_devops(ws, progress, developer_message=message)


async def _explain_deployment(
    ws: Workspace, message: str, context: dict, progress: Progress
) -> Reply:
    return await devops.explain(ws, progress, message, tab=context.get("tab"))


async def _smoke_test(ws: Workspace, message: str, context: dict, progress: Progress) -> Reply:
    if not ws.files_of("deployment"):
        return Reply(devops.AGENT_NAME, "There is no deployment yet to test.")
    progress("Building and starting it in Docker …")
    result = devops.run_and_save(ws)
    log_event(ws.root, devops.AGENT_NAME, f"Smoke test: {'passed' if result['ok'] else 'failed'}")
    return Reply(devops.AGENT_NAME, f"Smoke test: {result['message']}")


async def _run_tests(ws: Workspace, message: str, context: dict, progress: Progress) -> Reply:
    if context.get("system"):
        return _run_system_tests(ws, progress)
    if not ws.files_of("tests"):
        return Reply(test_engineer.AGENT_NAME, "There are no tests yet to run.")
    progress("Running the tests in Docker …")
    run = test_engineer.run_and_save(Workspace(ws.root))
    log_event(ws.root, test_engineer.AGENT_NAME, f"Ran the tests: {run.get('status')}")
    text = f"Test run: {test_engineer.run_summary(run)}"
    design = ws.read_design()
    if design is not None and system_tests.tests_of(ws, design):
        # Step 50 (KS3): said, so a unit run isn't taken for the system tests.
        text += " The system tests didn't run: they run against the deployment (ask me to "
        text += "run the system tests)."
    return Reply(test_engineer.AGENT_NAME, text)


def _run_system_tests(ws: Workspace, progress: Progress) -> Reply:
    """Step 50 (KS3): "run the system tests" runs them, also while the tests are a draft,
    or says why it can't. Found on the medium showcase: the unit tests ran instead, and the
    answer didn't say so."""
    design = ws.read_design()
    if design is None or not system_tests.tests_of(ws, design):
        return Reply(
            test_engineer.AGENT_NAME,
            "There are no system tests yet to run (Tests tab: Write system tests).",
        )
    if not test_engineer.system_interface(ws.root):
        return Reply(
            test_engineer.AGENT_NAME,
            "The system tests run against the deployment, and there is none with a web "
            "service yet: write it in P6 Deployment first.",
        )
    progress("Starting the deployment and running the system tests in Docker …")
    result = test_engineer.run_system_and_save(Workspace(ws.root))
    log_event(ws.root, test_engineer.AGENT_NAME, f"Ran the system tests: {result.get('status')}")
    return Reply(test_engineer.AGENT_NAME, f"System test run: {test_engineer.run_summary(result)}")


async def _keeper(ws: Workspace, message: str, context: dict, progress: Progress) -> Reply:
    return await consistency.plan_change(ws, progress, message)


Handler = Callable[[Workspace, str, dict[str, Any], Progress], Any]

SPECIALISTS: dict[str, Handler] = {
    "requirements_analyst": _analyst,
    "requirements_question": _question,
    "architect_change": _change,
    "architect_explain": _explain,
    "architect_alternative": _alternative,
    "design_reviewer": _review,
    "developer_change": _code_change,
    "developer_explain": _code_explain,
    "test_engineer": _write_tests,
    "test_explain": _explain_tests,
    "bug_fixer": _fix_test,
    "run_tests": _run_tests,
    "devops_change": _change_deployment,
    "devops_explain": _explain_deployment,
    "smoke_test": _smoke_test,
    "consistency_keeper": _keeper,
}
# While a change is open, its plan updates these artefacts: the chat refuses what the tabs
# refuse (found in the review of PR #3: "fix it" in the chat made a Bug Fixer proposal
# outside the plan, next to the change's own steps). The plan's own buttons don't come here.
CHANGE_GUARDED = {
    "developer_change": "code",
    "test_engineer": "tests",
    "bug_fixer": "tests",
    "devops_change": "deployment",
}
AGENT_OF = {
    "requirements_analyst": requirements.AGENT_NAME,
    "requirements_question": requirements.AGENT_NAME,
    "architect_change": architect.AGENT_NAME,
    "architect_explain": architect.AGENT_NAME,
    "architect_alternative": architect.AGENT_NAME,
    "design_reviewer": reviewer.AGENT_NAME,
    "developer_change": developer.AGENT_NAME,
    "developer_explain": developer.AGENT_NAME,
    "test_engineer": test_engineer.AGENT_NAME,
    "test_explain": test_engineer.AGENT_NAME,
    "bug_fixer": bug_fixer.AGENT_NAME,
    "run_tests": test_engineer.AGENT_NAME,
    "devops_change": devops.AGENT_NAME,
    "devops_explain": devops.AGENT_NAME,
    "smoke_test": devops.AGENT_NAME,
    "consistency_keeper": consistency.AGENT_NAME,
}
DOING = {
    "requirements_analyst": "requirements",
    "requirements_question": "question",
    "architect_change": "design change",
    "architect_explain": "explanation",
    "architect_alternative": "alternative",
    "design_reviewer": "review",
    "developer_change": "code change",
    "developer_explain": "explanation",
    "test_engineer": "tests",
    "test_explain": "explanation",
    "bug_fixer": "failing test",
    "run_tests": "test run",
    "devops_change": "deployment",
    "devops_explain": "explanation",
    "smoke_test": "smoke test",
    "consistency_keeper": "change plan",
}
# In the maintenance phase these become a change plan (step 17): a change must reach
# every artefact, not only the one its agent owns.
CHANGES = {
    "requirements_analyst",
    "architect_change",
    "architect_alternative",
    "developer_change",
    "test_engineer",
    "devops_change",
}


# ---------------------------------------------------------------- phase rules (R1)


def phase_rules(ws: Workspace, action: str, target: str) -> str:
    """Whether an approval or phase start is possible, from `PhaseController`. Only ever
    explains: Approve and Start are the developer's buttons."""
    controller = PhaseController(ws)
    label = LABELS.get(target, target)
    if action == "approve":
        if target not in ARTEFACTS:
            return f"There is nothing to approve for {label}."
        ok, reason = controller.can_approve(target)
        if ok:
            return (
                f"You can approve {label}: click ✅ Approve in the {target.capitalize()} tab. "
                "Only you can approve a phase."
            )
        return f"{label.capitalize()} can't be approved right now: {reason}"
    if target not in PHASES:
        return f"There is no {target} phase."
    index = PHASES.index(target)
    if controller.current_phase() == target:
        line = f"The {target} phase is already the current phase."
        if index + 1 == len(PHASES):
            return line
        following = PHASES[index + 1]
        ok, reason = controller.can_start(following)
        if ok:
            return f"{line} To move on, click ▶ Start {following} in the {target.capitalize()} tab."
        return f"{line} To move on to {following}: {reason}"
    if index == 0:  # there is no such button (found in the step 11 check)
        return (
            "The requirements stay open, so there is nothing to start: change them in Quick edit "
            "in the Requirements tab or ask in the chat. What was built from them becomes stale."
        )
    if index < PHASES.index(controller.current_phase()):
        return past_phase(target)
    ok, reason = controller.can_start(target)
    if not ok:
        return f"The {target} phase can't start yet: {reason}"
    where = PHASES[index - 1].capitalize()
    return (
        f"The {target} phase can start: click ▶ Start {target} in the {where} tab. "
        "Only you can start a phase."
    )


# ---------------------------------------------------------------- deciding


# A question route and the change route of the same agent.
ASKED_TO_CHANGE = {
    "requirements_question": "requirements_analyst",
    "architect_explain": "architect_change",
    "developer_explain": "developer_change",
    "test_explain": "test_engineer",
    "devops_explain": "devops_change",
}


def _tools(ws: Workspace, chosen: list[Route]) -> list:
    def pick(name: str, why: str, **flags: bool) -> str:
        chosen.append(Route(name, why=why, **flags))
        return f"Sent to {name}."

    def ask(name: str, asks_for_change: bool, why: str) -> str:
        """A question route; the router says whether the message really asks for a change.
        Found in the large end-to-end test: "Three things in the code don't meet the
        requirements: ... use a real PostgreSQL database ..." went to the Analyst as a
        question, and nothing changed. A word list in our code turned questions and
        declined suggestions into change jobs (reviews of PR #5), so the model decides."""
        if asks_for_change:
            # A question about the tests that asks to change them changes the tests alone.
            flags = {"only_tests": True} if name == "test_explain" else {}
            return pick(ASKED_TO_CHANGE[name], f"{why} It asks for a change.".strip(), **flags)
        return pick(name, why)

    @function_tool
    def requirements_analyst(why: str) -> str:
        """Send the message to the Requirements Analyst (what the software must do)."""
        return pick("requirements_analyst", why)

    @function_tool
    def requirements_question(asks_for_change: bool, why: str) -> str:
        """Send a question about the requirements to the Analyst (changes nothing).
        asks_for_change: see ASKS FOR CHANGE."""
        return ask("requirements_question", asks_for_change, why)

    @function_tool
    def architect_change(why: str) -> str:
        """Send the message to the Architect to write or change the design."""
        return pick("architect_change", why)

    @function_tool
    def architect_explain(asks_for_change: bool, why: str) -> str:
        """Send the message to the Architect to explain the design ("why ...?").
        asks_for_change: see ASKS FOR CHANGE."""
        return ask("architect_explain", asks_for_change, why)

    @function_tool
    def architect_alternative(why: str) -> str:
        """Send the message to the Architect to propose an alternative design."""
        return pick("architect_alternative", why)

    @function_tool
    def design_reviewer(why: str) -> str:
        """Send the message to the Design Reviewer to review the design."""
        return pick("design_reviewer", why)

    @function_tool
    def developer_change(why: str) -> str:
        """Send the message to the Developer to write or change the code. Not for renaming
        a class or method: that is a design change (architect_change)."""
        return pick("developer_change", why)

    @function_tool
    def developer_explain(asks_for_change: bool, why: str) -> str:
        """Send the message to the Developer to explain the code.
        asks_for_change: see ASKS FOR CHANGE."""
        return ask("developer_explain", asks_for_change, why)

    @function_tool(name_override="test_engineer")
    def test_engineer_tool(only_tests: bool, system: bool, why: str) -> str:
        """Send the message to the Test Engineer to write tests, add one, or change them.
        only_tests: true when only the tests change (they are wrong, or a test is added for
        what already works); false for a report that the program behaves wrongly.
        system: true when it is about the system tests (run against the deployment)."""
        return pick("test_engineer", why, only_tests=only_tests, system=system)

    @function_tool
    def test_explain(asks_for_change: bool, why: str) -> str:
        """Send a question about the tests to the Test Engineer.
        asks_for_change: see ASKS FOR CHANGE."""
        return ask("test_explain", asks_for_change, why)

    @function_tool(name_override="bug_fixer")
    def bug_fixer_tool(why: str) -> str:
        """Send a failing test to the Bug Fixer, to explain and fix it."""
        return pick("bug_fixer", why)

    @function_tool
    def run_tests(system: bool, why: str) -> str:
        """Run the project's tests in Docker. system: true to run the system tests against
        the deployment instead."""
        return pick("run_tests", why, system=system)

    @function_tool
    def devops_change(why: str) -> str:
        """Send the message to the DevOps agent to write or change the deployment."""
        return pick("devops_change", why)

    @function_tool
    def devops_explain(asks_for_change: bool, why: str) -> str:
        """Send a question about the deployment to the DevOps agent.
        asks_for_change: see ASKS FOR CHANGE."""
        return ask("devops_explain", asks_for_change, why)

    @function_tool
    def smoke_test(why: str) -> str:
        """Build, start, and check the deployment in Docker."""
        return pick("smoke_test", why)

    @function_tool(name_override="phase_rules")
    def phase_rules_tool(action: Literal["approve", "start"], target: Target, why: str) -> str:
        """The developer wants to approve something or start a phase, or asks why that
        isn't possible. The environment answers from its phase rules."""
        chosen.append(Route("phase_rules", why=why, action=action, target=target))
        return "Answered from the phase rules."

    @function_tool
    def answer(text: str) -> str:
        """Answer the developer yourself (general questions, the project's state)."""
        chosen.append(Route("answer", text=text))
        return "Answered."

    @function_tool
    def get_state() -> str:
        """The project's phase, what can be approved or started, and why not."""
        return state_details(ws)

    return [
        requirements_analyst,
        requirements_question,
        architect_change,
        architect_explain,
        architect_alternative,
        design_reviewer,
        developer_change,
        developer_explain,
        test_engineer_tool,
        test_explain,
        bug_fixer_tool,
        run_tests,
        devops_change,
        devops_explain,
        smoke_test,
        phase_rules_tool,
        answer,
        get_state,
    ]


STOP_TOOLS = [*SPECIALISTS, "phase_rules", "answer"]


def state_details(ws: Workspace) -> str:
    controller = PhaseController(ws)
    lines = [f"Current phase: {controller.current_phase()}"]
    for artefact in ARTEFACTS:
        ok, reason = controller.can_approve(artefact)
        status = controller.status(artefact)
        lines.append(f"{artefact}: {status}" + ("" if ok else f" ({reason})"))
    waiting = [p for p in ws.list_proposals() if ws.proposal_changes(p.id)]  # not empty ones
    lines.append(f"Proposed changes waiting: {len(waiting)}")
    return "\n".join(lines)


def _failing_now(ws: Workspace) -> list[dict[str, Any]]:
    run = last_run(ws)
    found = failing(run) if run and run_is_current(ws, run) else []
    return found + _system_failing_now(ws)


_SYSTEM_TESTS = re.compile(r"\b(?:system|browser)[- ]tests?\b", re.IGNORECASE)


def _about_system_tests(ws: Workspace, message: str, context: dict[str, Any]) -> bool:
    """Whether a change of the tests alone is about the system tests: its selected test is
    one, the message says so, or every test it names is one. Review of PR #13: a change
    asked as a question about the tests (test_explain) carries no `system` flag, and a
    parameter for it would change every recorded routing answer."""
    element = str(context.get("element") or "").removeprefix("test:")
    if element and system_tests.is_system(element.split("::")[0]):
        return True
    if _SYSTEM_TESTS.search(message):
        return True
    design = ws.read_design()
    if design is None:
        return False
    named = [t for t in read_tests(ws.root, design)
             if re.search(rf"\b{re.escape(t.name)}\b", message)]  # fmt: skip
    return bool(named) and all(system_tests.is_system(t) for t in named)


def _system_failing_now(ws: Workspace) -> list[dict[str, Any]]:
    """Step 50 (K8): failing system tests count too (a current run; not the accepted ones).
    Found on the medium showcase: they didn't, so "fix the failing system tests" had no
    failing test to go to and became a change plan."""
    run = system_tests.last_run(ws)
    if run is None or not system_tests.run_is_current(ws, run):
        return []
    return system_tests.open_failures(ws, run)


def _shortened(text: str, last: bool) -> str:
    """A chat message for the routing input: its start. For the message the developer
    answers, also its end, where a question is: found in the ski-app run (2026-12-11), "Soll
    ich mit Schritt 1/2 starten, und welche Sprache?" was cut off, and the answer
    "Typescript, ja" became a request to start the maintenance phase. Only when a question
    follows the first 300 characters: otherwise the input is as it was (and the recorded
    answers still match)."""
    text = " ".join(text.split())
    rest = text[300:]
    if not last or "?" not in rest:
        return text[:300]
    return f"{text[:300]} … {rest[-400:]}" if len(rest) > 400 else f"{text[:300]}{rest}"


def build_input(ws: Workspace, message: str, context: dict[str, Any]) -> str:
    """Deterministic (no times, no costs, no paths), so answers can be replayed."""
    state = ws.load_state()
    statuses = ", ".join(f"{a}={state.artefacts[a]}" for a in ARTEFACTS)
    chat = [m for m in ChatLog(ws.root).messages(limit=12) if m.role != "system"]
    if chat and chat[-1].role == "developer" and chat[-1].text == message:
        chat = chat[:-1]
    chat_lines = [
        f"{'Developer' if m.role == 'developer' else (m.agent or 'Assistant')}: "
        f"{_shortened(m.text, last=m is chat[-1] and m.role != 'developer')}"
        for m in chat[-4:]
    ]
    events = [
        f"{e.get('agent')}: {e.get('action')}" for e in reversed(read_events(ws.root, limit=10))
    ]
    parts = [
        f"PROJECT: {ws.name}",
        f"CURRENT PHASE: {state.phase}",
        f"STATUS: {statuses}",
        f"PROPOSED CHANGES WAITING: {len(ws.list_proposals())}",
        f"FAILING TESTS: {', '.join(t['name'] for t in _failing_now(ws)[:8]) or '(none)'}",
        f"OPEN TAB: {context.get('tab') or '(unknown)'}",
        f"SELECTED ELEMENT: {context.get('element') or '(none)'}",
        "RECENT CHAT (oldest first):\n" + ("\n".join(chat_lines) or "(none)"),
        "RECENT ACTIVITY (oldest first):\n" + ("\n".join(events) or "(none)"),
        f"THE DEVELOPER'S MESSAGE:\n{message}",
    ]
    return "\n\n".join(parts)


def fallback_route(ws: Workspace, message: str) -> Route:
    """If the routing call gives no decision: simple rules, by phase."""
    phase = ws.load_state().phase
    why = "The Orchestrator gave no decision, so this follows the current phase."
    if phase == "requirements":
        return Route("requirements_analyst", why=why)
    if phase == "code":
        text = message.strip().lower()
        asks = text.startswith("explain") or re.search(r"\bwhy\b", text) or text.endswith("?")
        return Route("developer_explain" if asks else "developer_change", why=why)
    if phase == "tests":
        text = message.strip().lower()
        asks = text.startswith("explain") or re.search(r"\bwhy\b", text) or text.endswith("?")
        return Route("test_explain" if asks else "test_engineer", why=why)
    if phase == "deployment":
        text = message.strip().lower()
        asks = text.startswith("explain") or re.search(r"\bwhy\b", text) or text.endswith("?")
        return Route("devops_explain" if asks else "devops_change", why=why)
    if phase == "maintenance":
        text = message.strip().lower()
        asks = text.startswith("explain") or re.search(r"\bwhy\b", text) or text.endswith("?")
        return Route("architect_explain" if asks else "consistency_keeper", why=why)
    if phase != "design":
        return Route(
            "answer",
            text=f"There's no agent for the {phase} phase yet, so I can't do this here.",
        )
    try:
        has_design = ws.read_design() is not None
    except WorkspaceError:
        has_design = False
    text = message.strip().lower()
    if re.search(r"\breq-\d+", text) and (
        text.startswith("explain") or re.search(r"\bwhy\b", text)
    ):
        return Route("requirements_question", why=why)
    if has_design and re.search(r"\balternatives?\b|\bwhat if\b", text):
        return Route("architect_alternative", why=why)
    if has_design and re.match(r"(please )?(review|check) (the|my|this) design\b", text):
        return Route("design_reviewer", why=why)
    if has_design and (text.startswith("explain") or re.search(r"\bwhy\b", text)):
        return Route("architect_explain", why=why)
    return Route("architect_change", why=why)


def _started_phase_needs_its_agent(ws: Workspace, route: Route) -> Route:
    """ "Write the tests" in the tests phase, before any exist, isn't a phase question: the
    phase has started, and its agent does the work (seen in real routing runs)."""
    agents = {"code": "developer_change", "tests": "test_engineer", "deployment": "devops_change"}
    if (
        route.name == "phase_rules"
        and route.action == "start"
        and route.target in agents
        and ws.refresh_status().phase == route.target
        and not ws.files_of(route.target)
    ):
        return Route(agents[route.target], why=f"The {route.target} phase has started.")
    return route


async def decide(ws: Workspace, message: str, context: dict[str, Any], provider=None) -> Route:
    """Who handles this message. API errors reach the developer (with Retry, R8); an
    answer that decides nothing falls back to simple rules."""
    chosen: list[Route] = []
    agent = make_agent(
        AGENT_NAME,
        INSTRUCTIONS,
        "light",
        tools=_tools(ws, chosen),
        tool_choice="required",  # every step is a tool call; a decision ends the run
    )
    agent.tool_use_behavior = StopAtTools(stop_at_tool_names=STOP_TOOLS)
    agent.reset_tool_choice = False
    try:
        await run_agent(
            agent,
            build_input(ws, message, context),
            ws.root,
            action="Read a chat message",
            why="Decide who handles it",
            provider=provider,
            max_turns=MAX_TURNS,
        )
    except (MaxTurnsExceeded, ModelBehaviorError, LLMInvalidOutputError):
        pass
    if chosen:
        route = _bug_without_a_failing_test(ws, _started_phase_needs_its_agent(ws, chosen[0]))
        return _changes_after_deployment(ws, route)
    log_event(ws.root, AGENT_NAME, "No decision; following the current phase")
    return _changes_after_deployment(ws, fallback_route(ws, message))


def _bug_without_a_failing_test(ws: Workspace, route: Route) -> Route:
    """A bug report while no test fails (the Explorer's finding, a recorded session) isn't
    the Bug Fixer's: a test that shows the bug comes first, so it is a report for the Test
    Engineer, and after deployment a change plan (seen in the step 39 check)."""
    if route.name != "bug_fixer" or _failing_now(ws):
        return route
    return Route("test_engineer", why="No test fails yet: first a test that shows the bug. "
                 + route.why)  # fmt: skip


# The artefact each change route works on.
CHANGED_ARTEFACT = {
    "requirements_analyst": "requirements",
    "architect_change": "design",
    "architect_alternative": "design",
    "developer_change": "code",
    "test_engineer": "tests",
    "devops_change": "deployment",
}


def _changes_after_deployment(ws: Workspace, route: Route) -> Route:
    """Plan, step 17: change requests, bug reports, and new requirements after the
    deployment phase go to the Consistency Keeper, which carries them through every
    artefact. Since the check after step 21 also before it: from the code phase on, a
    change to an EARLIER artefact (the design while testing, say) becomes a change plan too,
    because what was built from it must follow. A change to the current phase's own
    artefact stays with its agent, and so does a change to the tests alone (step 50).
    Questions still go to the specialist who explains."""
    if route.name not in CHANGES:
        return route
    if route.name == "test_engineer" and route.only_tests:
        # Step 50 (K8): a fix of the tests alone changes nothing built from them, so its
        # agent makes it. Found on the medium and large showcases: "fix the system tests"
        # became a change plan, and the Keeper answered that code and design match.
        return route
    phase = ws.load_state().phase
    if phase == "maintenance":
        return Route(
            "consistency_keeper",
            why="After deployment, a change is carried through every artefact. " + route.why,
        )
    artefact = CHANGED_ARTEFACT[route.name]
    if PHASES.index(phase) >= PHASES.index("code") and PHASES.index(artefact) < PHASES.index(phase):
        return Route(
            "consistency_keeper",
            why=f"{LABELS[artefact].capitalize()} {'were' if artefact.endswith('s') else 'was'} "
            "approved earlier, so the change is carried through what was built from "
            f"{'them' if artefact.endswith('s') else 'it'}. " + route.why,
        )
    return route


# ---------------------------------------------------------------- running it


def announcement(route: Route) -> tuple[str, dict[str, str]]:
    """The one line in the chat saying who handles the message and why (R7)."""
    why = textwrap.shorten(route.why, width=200, placeholder=" …")
    if route.name in SPECIALISTS:
        who = AGENT_OF[route.name]
        line = f"Orchestrator → {who} ({DOING[route.name]})" + (f": {why}" if why else ".")
        return line, {"routed_to": who}
    if route.name == "phase_rules":
        return "Orchestrator: checking the phase rules (no agent is started).", {}
    return "Orchestrator: answering this directly.", {}


async def dispatch(
    ws: Workspace, route: Route, message: str, context: dict[str, Any], progress: Progress
) -> Reply:
    if route.name == "phase_rules":
        return Reply(AGENT_NAME, phase_rules(ws, route.action, route.target))
    if route.name == "answer":
        text = route.text.strip()
        if len(text) < 2 or "placeholder" in text.lower():
            text = "I couldn't answer that. Please rephrase it."
        return Reply(AGENT_NAME, text)
    if route.name in CHANGE_GUARDED:
        from app.core import change as plans

        refusal = plans.tab_refusal(ws, CHANGE_GUARDED[route.name])
        if refusal:
            return Reply(AGENT_OF[route.name], refusal)
    flags = {k: True for k in ("only_tests", "system") if getattr(route, k)}  # step 50
    if route.only_tests and not route.system and _about_system_tests(ws, message, context):
        flags["system"] = True
    reply = SPECIALISTS[route.name](ws, message, {**context, **flags}, progress)
    if inspect.isawaitable(reply):
        reply = await reply
    return reply


def chat_job(ws: Workspace, message: str, context: dict[str, Any]):
    """The background job for one chat message: decide, announce, run, save the reply."""
    chat = ChatLog(ws.root)
    decided: list[Route] = []

    async def run(progress: Progress) -> Reply:
        # Its own object: the page's cached statuses could miss an edit made outside (R9).
        current = Workspace(ws.root)
        current.refresh_status()
        if not decided:  # once, also on retry (R7)
            progress("The Orchestrator is reading your message …")
            route = await decide(current, message, context)
            decided.append(route)
            line, extra = announcement(route)
            chat.append("system", line, context=extra)
            target = AGENT_OF.get(route.name, "the phase rules" if route.action else "itself")
            # The routing model's decision, carried out by our code.
            log_event(ws.root, AGENT_NAME, f"Handled by {target}", route.why or None, kind="model")
        reply = await dispatch(current, decided[0], message, context, progress)
        chat.append("assistant", reply.text, agent=reply.agent, context=context)
        return reply

    return run
