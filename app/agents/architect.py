"""P2 — the Architect (step 8).

Turns the approved requirements into the design model (all UML diagrams are drawn
from it, step 7) and records its design decisions. It sees only the approved
requirements, never the initial description or the requirements chat (R4).

Flow:
    clarify:  if a key choice (language, interface, storage, ...) isn't clear from
              the requirements, it asks (R2). Questions and answers are kept in
              design/questions.yaml; the answers start the next run.
    draft:    the agent checks its design with tools (check_design; the PlantUML MCP
              server) before answering; our code checks again and asks it to fix
              what's left (at most MAX_ATTEMPTS answers). The first draft is saved
              directly (R5); remaining problems are shown, not hidden (R8).
    edit:     once a design exists, a chat message becomes a proposal (design +
              decisions) with a diff, accepted or discarded by the developer (R5).
    drift:    "Update design from code" (step 16): the one case where the Architect
              sees code (R4's exception from P7), only the classes concerned. Our code
              checks that the chosen differences are gone from its proposal.
"""

from __future__ import annotations

import json
import re
from contextlib import asynccontextmanager
from typing import Any

import yaml
from agents import function_tool
from agents.exceptions import MaxTurnsExceeded
from pydantic import BaseModel, Field, ValidationError

from app.agents import reviewer
from app.agents.requirements import NewQuestion
from app.core import drift, fixing, ids
from app.core.chat import (
    ChatLog,
    Reply,
    discussion,
    names_no_change,
    no_message,
    not_an_answer,
    open_exchange,
    states_no_change,
    title,
)
from app.core.design_diff import design_diff
from app.core.diagram_check import check
from app.core.diagrams import all_diagrams
from app.core.ids import AgentOutputError, Rename
from app.core.jobs import Progress
from app.core.llm import LLMError, log_event, make_agent, more_reasoning, run_agent
from app.core.phases import PHASES
from app.core.schemas import (
    Decision,
    DecisionLog,
    DesignCore,
    DesignModel,
    OpenQuestion,
    RequirementsDoc,
)
from app.core.workspace import DECISIONS_FILE, DESIGN_FILE, Workspace, WorkspaceError
from app.languages import base_name, limitation, runnable_answers, supported_languages

AGENT_NAME = "Architect"
MAX_ROUNDS = 2  # rounds of questions before the draft is written
MAX_ATTEMPTS = 3  # answers per run until the remaining problems are shown (R8)
MAX_TURNS = 20  # tool calls + answer within one attempt
MAX_REVIEW_ROUNDS = 2  # automatic Architect <-> Reviewer rounds per request (step 10)
CLAIMED = re.compile(
    # "I removed ..." and, seen when re-recording in step 15, "I'll remove ...". Found in
    # the 2026-12-10 run (F2): "I recorded the decisions in the design" without a design.
    r"\bI(?:'ve| have|'ll| will)? (?:(?:remove|add|change|rename|move|replace|delete|update|"
    r"split|merge|introduce|drop|fix|record|adjust|correct|extend|document|revise)"
    r"(?:d|ed|ped)?|appl(?:y|ied))\b"
    # Seen when re-recording step 44: "Design updated: UC-01 now covers …" without a design.
    r"|\b(?:design|diagrams?|scenarios?|classes|class|use cases?|decisions?|endpoints?|"
    r"contract) (?:is |are |was |were |has been |have been )?(?:updated|changed|extended|"
    r"recorded|added|fixed|adjusted|revised)\b",
    re.IGNORECASE,
)
QUESTIONS_FILE = "design/questions.yaml"


def _claims(message: str) -> bool:
    """The answer claims a change, and says nowhere that none is needed."""
    return bool(CLAIMED.search(message)) and not names_no_change(message)


def _mixed(message: str) -> bool:
    """The answer claims a change and says that none is needed. Read from the words, that
    can't be told apart: "No change needed: I added these endpoints in C-001" and "I added
    UC-07 and nothing else needs to change" are built alike. Two reviews of PR #14 moved
    the line between them, and each time one side went wrong (a change step on as a green
    "No change" without the change, or a correct reason asked again, then an error). So
    the Architect is asked which it means (`MIXED_PROMPT`)."""
    return bool(CLAIMED.search(message)) and names_no_change(message)


MIXED_PROMPT = (
    "IMPORTANT: your last answer said both that you changed the design and that nothing "
    "needs to change, and it had no design. If the design changes, return the complete "
    "changed design in the field 'draft'. If it needs no change, leave 'draft' empty and "
    "only say why in 'message', without describing changes as made."
)
MIXED_REPLY = (  # no words of a reason (states_no_change): a whole change stops here
    "My answers had no design, and each claimed a change and also said that none was "
    "required, so I left the design as it was. Run this again with a note that says which "
    "you want."
)


MAX_CODE_CHARS = 30_000  # code shown for "Update design from code" (step 16)
STILL_DIFFERS = "The design still differs from the code: "
NOT_ASKED = "Not asked for (undo it, change only what the differences need): "
FROM_CODE_REQUEST = (
    "Update the design so it matches the code: the developer changed the code by hand and "
    'chose "Update design from code" for the differences below.'
)
FROM_CODE_TASK = """\
The developer chose to UPDATE THE DESIGN FROM THE CODE for exactly the differences
listed below. The code is right for these; change the design model so each of them
disappears, and change nothing else:
- a class, method, attribute, or parameter that is only in the code: add it to the
  design as the code has it (names and parameters exactly as in the code; types and
  returns from the code), with a short description and, for a method, a contract
  (pre, post, errors) that describes what the code does;
- one that is only in the design: remove it from the design (list removed IDs in
  "deletions"), and remove the scenario messages that call it;
- a scenario call the code doesn't make: change the scenario to the calls the code
  makes; a deployment service: change the deployment nodes to match.
Link something new only to the use cases, scenarios, or acceptance criteria it
really serves in the code. If it serves none, don't invent a link: leave it unlinked
and say so in "message" (it may be a feature no requirement asks for). Record the
update as a decision (topic, what changed in the code, why the design follows it).
Return the COMPLETE design and ALL decisions."""


# ---------------------------------------------------------------- output format


class DesignDraft(BaseModel):
    # DesignCore: the design without its API contract, so this schema (and every recorded
    # answer) stays as it was; our code puts the endpoints back (step 37, `_with_contract`).
    design: DesignCore = Field(description="the COMPLETE design (also unchanged elements)")
    decisions: list[Decision] = Field(
        description="ALL design decisions (existing ones with their IDs, new ones D-NEW-1, ...)"
    )
    renames: list[Rename] = Field(description="classes or methods renamed on purpose")
    deletions: list[str] = Field(
        description="IDs removed on purpose: UC-.., SC-.., ACT-.., class:Name, D-..."
    )


class ArchitectResult(BaseModel):
    message: str = Field(description="one to three sentences to the developer")
    questions: list[NewQuestion] = Field(
        description="questions about choices you can't make from the requirements; "
        "empty when you write the design"
    )
    draft: DesignDraft | None = Field(description="the design, or null while you need answers")


class DesignQuestions(BaseModel):
    questions: list[OpenQuestion] = []


INSTRUCTIONS = """\
You are the Architect in a software engineering environment. From APPROVED
requirements you create the software design. The developer reviews everything.

The design is ONE model; our tool draws all UML diagrams from it:
- actors (id "A-<name>", e.g. A-member; name e.g. Member) -> use case diagram
- use_cases: id, name, actors (actor IDs), requirement_ids (which requirements it
  covers: EVERY requirement must be covered by a use case)
- classes -> class diagram. A class is a piece of the PROGRAM (e.g. LoanService,
  Book, LibraryRepository) with attributes (name, type) and methods (name, params,
  returns). Never model a server, a machine, a deployment node, or a component as a
  class. Each class names the use cases it serves (use_case_ids) and its component.
  relations: association / aggregation / composition / inheritance / realization /
  dependency, target = another class. If class A calls class B in a scenario, A must
  have a relation to B (or an attribute of type B).
- method contracts: turn EVERY acceptance criterion into contracts of the methods
  that implement it: pre (preconditions), post (results), errors (what is refused and
  how), acceptance_criteria (the criterion IDs, e.g. REQ-003-AC2). The code is written
  from the design only, so the contracts carry the rules.
- components: groups of classes (e.g. web, core, storage) with provided and
  required interfaces -> component diagram. Every class belongs to one component.
- deployment_nodes: where components run (e.g. "local machine", "web server",
  "database") -> deployment diagram. Every component runs on a node.
- scenarios: one per important use case flow: messages {from, to, call} in order.
  "from" is an actor name or a class name, "to" a class, "call" a method of that
  class. -> sequence diagrams
- activities: the steps of a use case. Use the structure, don't write logic into
  text. Example:
  {"id": "ACT-NEW-1", "use_case_id": "UC-NEW-3", "name": "Borrow a book", "steps": [
    "Member chooses a book",
    {"if": "book is on loan", "then": ["Show 'Not available'"],
     "else": ["Create loan, due in 14 days", "Mark book as on loan"]},
    {"while": "more books to return", "do": ["Scan book"]}]}
- tech_stack: language, framework, database, interface.

Fill in every part: actors, use cases, classes with attributes and methods,
components, deployment nodes, at least one scenario per main use case, and an
activity for the most complex use case. Keep it as small as the requirements allow;
never add features the requirements don't ask for.

Decisions: record each non-obvious choice (tech stack, splitting or merging classes,
storage, ...) as a decision: topic, choice, alternatives, rationale, affected (IDs
or class:Name). Use what the developer answered as the reason where it applies.

Ask instead of guessing (field "questions", "draft" = null): if the programming
language, the kind of interface (web, command line, ...) or how data is stored isn't
clear from the requirements or earlier answers, ask about it. Each question: a short
"why" and 2 to 4 suggested answers (IDs Q-NEW-1, ...). Don't ask what the
requirements or earlier answers already say. Use list_supported_languages and say
when a language isn't fully supported.

Tools, before you answer with a design:
1. call check_design with your complete design; fix every problem and check again
   until it reports no problems (warnings may stay if they are deliberate);
2. then call diagram_source("class") once and check it with the PlantUML tool
   "validate" (if that tool is available);
3. then give your answer right away. Don't check other diagrams or check again.

IDs: new elements get placeholders UC-NEW-1, SC-NEW-1, ACT-NEW-1, D-NEW-1 (our code
gives the real IDs). Existing elements keep their IDs and names exactly. When the
developer asks for a change: change only what was asked, return the COMPLETE design
and ALL decisions, list removed IDs in "deletions" and renamed classes or methods in
"renames". If the developer only asks a question, answer in "message", no draft.
"""


# ---------------------------------------------------------------- questions


def read_questions(ws: Workspace) -> DesignQuestions:
    path = ws.root / QUESTIONS_FILE
    if not path.exists():
        return DesignQuestions()
    try:
        return DesignQuestions.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    except (yaml.YAMLError, ValidationError) as error:
        raise WorkspaceError(f"{QUESTIONS_FILE} can't be read: {error}") from error


def _write_questions(ws: Workspace, questions: DesignQuestions, message: str) -> None:
    data = questions.model_dump(mode="json")
    ws.write_files(
        {QUESTIONS_FILE: yaml.safe_dump(data, sort_keys=False, allow_unicode=True)},
        author="environment",
        message=message,
    )


def rounds_done(questions: DesignQuestions) -> int:
    return max((q.round for q in questions.questions), default=0)


def open_questions_to_answer(ws: Workspace) -> list[OpenQuestion]:
    """The Architect's questions still waiting for an answer (shown as a form)."""
    if ws.read_design() is not None:
        return []
    return [q for q in read_questions(ws).questions if q.status == "open"]


def record_answers(ws: Workspace, answers: dict[str, str | None]) -> None:
    """Save the developer's answers (None = skipped) in design/questions.yaml."""
    current = read_questions(ws)
    updated = [
        q.model_copy(
            update={"status": "answered" if answers[q.id] else "skipped", "answer": answers[q.id]}
        )
        if q.id in answers and q.status == "open"
        else q
        for q in current.questions
    ]
    _write_questions(ws, DesignQuestions(questions=updated), "Developer's answers (design)")


def _save_new_questions(ws: Workspace, new: list[NewQuestion]) -> list[OpenQuestion]:
    current = read_questions(ws)
    state = ws.load_state()
    requirements = ws.read_requirements()
    taken = [q.id for q in current.questions]
    taken += [q.id for q in requirements.open_questions] if requirements else []
    ids.remember_ids(state.id_counters, taken)  # question IDs are shared with P1
    round_number = rounds_done(current) + 1
    added = []
    for question in new:
        real = ids.next_id("Q", state.id_counters, taken)
        taken.append(real)
        added.append(
            OpenQuestion(
                id=real,
                question=question.question,
                why=question.why,
                # Only languages that can run here (the ski-app run, 2026-12-11).
                suggested_answers=runnable_answers(question.suggested_answers, question.question),
                round=round_number,
            )
        )
    ws.save_state(state)
    _write_questions(
        ws,
        DesignQuestions(questions=[*current.questions, *added]),
        f"Design questions, round {round_number}",
    )
    return added


# ---------------------------------------------------------------- input (R4)


def _requirements_text(requirements: RequirementsDoc) -> str:
    """Only the requirements themselves: no initial description, no requirements chat,
    no questions from P1 (R4)."""
    data = [
        r.model_dump(mode="json", include={"id", "title", "type", "priority", "description"})
        | {"acceptance_criteria": [c.model_dump(mode="json") for c in r.acceptance_criteria]}
        for r in requirements.requirements
    ]
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True)


def _questions_text(questions: DesignQuestions) -> str:
    if not questions.questions:
        return "(none yet)"
    lines = []
    for q in questions.questions:
        if q.status == "answered":
            outcome = f"answer: {q.answer}"
        elif q.status == "skipped":
            outcome = "skipped by the developer (choose a sensible default and record it)"
        else:
            outcome = "not answered yet"
        lines.append(f"- {q.id}: {q.question}\n  {outcome}")
    return "\n".join(lines)


def build_input(
    ws: Workspace,
    requirements: RequirementsDoc,
    design: DesignModel | None,
    decisions: DecisionLog | None,
    questions: DesignQuestions,
    developer_message: str | None = None,
    force_draft: bool = False,
    chat: list[tuple[str, str]] | None = None,
    element: str | None = None,
    alternative: bool = False,
) -> str:
    """The agent's input. Deterministic (no dates, no paths), so answers can be replayed."""
    parts = [
        f"PROJECT: {ws.name}",
        f"APPROVED REQUIREMENTS:\n{_requirements_text(requirements)}",
        f"QUESTIONS ABOUT THE DESIGN SO FAR:\n{_questions_text(questions)}",
    ]
    if design is not None:
        dump = design.model_dump(by_alias=True, mode="json", exclude_none=True)
        parts.append(f"CURRENT DESIGN:\n{json.dumps(dump, indent=1)}")
        log = decisions.model_dump(mode="json") if decisions else {"decisions": []}
        parts.append(f"CURRENT DECISIONS:\n{yaml.safe_dump(log, sort_keys=False)}")
    if chat:
        lines = "\n".join(f"{speaker}: {text}" for speaker, text in chat)
        parts.append(f"RECENT CHAT WITH YOU (oldest first):\n{lines}")
    if element:
        parts.append(f"THE DEVELOPER SELECTED THIS ELEMENT (the message is about it): {element}")
    if developer_message:
        parts.append(f"MESSAGE FROM THE DEVELOPER:\n{developer_message}")
    if design is not None and alternative:
        task = (
            "The developer asks for an ALTERNATIVE. Write the complete alternative design "
            "(field 'draft'), changing only what the alternative needs, and list every "
            "element it removes in 'deletions'. Return every existing decision in 'decisions' "
            "(never an empty list), and update the one about this choice (or add one if there "
            "is none), with the current solution among its alternatives. Say in 'message' what "
            "is different and the main trade-off."
        )
    elif design is not None:
        task = (
            "A design exists. Handle the developer's message (change or question). Make a "
            "requested change as asked, even if the design check objects (e.g. a requirement "
            "loses its use case): the Design Reviewer reports the consequences to the "
            "developer, who decides. Ask back only if the request itself is unclear."
        )
    elif force_draft or rounds_done(questions) >= MAX_ROUNDS:
        task = (
            "Write the design now (field 'draft'); ask no more questions. Where something "
            "is still open, choose a sensible default and record it as a decision."
        )
    else:
        task = (
            "Ask about key choices you can't make from the requirements, or write the "
            "design if everything important is clear."
        )
    parts.append(f"YOUR TASK:\n{task}")
    return "\n\n".join(parts)


# ---------------------------------------------------------------- tools


MAX_CHECKS = 6  # check_design calls per attempt
MAX_TOOL_CALLS = 10  # all tool calls per attempt; then the tools switch off


class _Session:
    """What the tools of one run share: the requirements, the last checked design, and
    whether the agent is done checking.

    Seen in real runs (2 of 3): after a clean check and a valid diagram, the model kept
    checking the same design again until it ran out of steps. So once the design is
    clean and validated (or after MAX_CHECKS checks), the tools switch off and the only
    thing left is to answer. Our own check after the answer still catches anything.
    """

    def __init__(self, ws: Workspace, requirements: RequirementsDoc, progress: Progress):
        self.ws = ws
        self.requirements = requirements
        self.progress = progress
        self.last_design: DesignModel | None = None
        self.has_validator = False
        self.start_attempt()

    def start_attempt(self) -> None:
        self.checks = 0
        self.calls = 0
        self.clean = False
        self.finished = False

    def called(self) -> None:
        """Every tool call counts: a design that never gets clean can't keep the
        model busy until it runs out of steps (seen in a real run)."""
        self.calls += 1
        if self.calls >= MAX_TOOL_CALLS:
            self.finished = True

    def tools_enabled(self, *args: Any) -> bool:
        return not self.finished

    def validated(self) -> None:
        """Called when the PlantUML `validate` tool was used."""
        if self.clean:
            self.finished = True

    def check_design(self, model: DesignCore) -> str:
        current = self.ws.read_design()
        # The API contract (step 37) is checked with the design: a renamed handler shows.
        # Without endpoints, the check and its answer are exactly as before.
        if current is not None and current.endpoints:
            model = DesignModel.with_contract(model, current.endpoints)
        self.last_design = model
        self.called()
        self.checks += 1
        problems = check(model, self.requirements)
        blocking = [p for p in problems if p.blocking]
        self.clean = not blocking
        if self.checks >= MAX_CHECKS:
            self.finished = True
        summary = f"{len(blocking)} problem(s), {len(problems) - len(blocking)} warning(s)"
        self.progress(f"The Architect checked its design: {summary} …")
        log_event(self.ws.root, AGENT_NAME, f"Checked the design: {summary}", "check_design tool")
        if not problems:
            return "No problems."
        return "\n".join(
            f"- {'PROBLEM' if p.blocking else 'warning'}: {p.message}" for p in problems
        )

    def diagram_source(self, diagram: str) -> str:
        self.called()
        if self.last_design is None:
            return "Call check_design first."
        if self.clean and not self.has_validator:
            self.finished = True  # nothing left to check with
        # Every detail, as before step 61: the compact view is for people.
        for item in all_diagrams(self.last_design, system=self.ws.name, compact=False):
            if diagram in (item.kind, item.key, item.key.removeprefix(f"{item.kind}_")):
                return item.puml
        return "Unknown diagram. Use use_case, class, component, deployment, or an SC/ACT ID."

    def tools(self) -> list:
        session = self
        enabled = session.tools_enabled

        # The design is a typed parameter, so the tool shows the model the exact format.
        # (Seen in a real run: with a JSON string, it guessed the format 8 times.)
        @function_tool(is_enabled=enabled)
        def check_design(design: DesignCore) -> str:
            """Check a complete design against the approved requirements.
            Returns "No problems." or a list of problems and warnings."""
            return session.check_design(design)

        @function_tool(is_enabled=enabled)
        def diagram_source(diagram: str) -> str:
            """The PlantUML source of one diagram of the design you checked last:
            use_case, class, component, deployment, or a scenario/activity ID."""
            return session.diagram_source(diagram)

        @function_tool(is_enabled=enabled)
        def list_supported_languages() -> list[str]:
            """Programming languages the environment fully supports (code, tests, drift)."""
            session.called()
            return supported_languages()

        return [check_design, diagram_source, list_supported_languages]


@asynccontextmanager
async def _plantuml_server(use_mcp: bool, session: _Session):
    """The PlantUML MCP server (step 7), with only its `validate` tool. Without it the
    Architect still works; the tool is a final check, not a requirement."""
    if not use_mcp:
        yield []
        return
    from agents.mcp import MCPServerStdio

    from app.tools.plantuml_mcp import stdio_params

    class _Server(MCPServerStdio):
        async def call_tool(self, tool_name, arguments, *args, **kwargs):
            result = await super().call_tool(tool_name, arguments, *args, **kwargs)
            session.called()
            if tool_name == "validate":
                log_event(session.ws.root, AGENT_NAME, "Validated a diagram", "PlantUML MCP")
                session.validated()
            return result

    server = _Server(
        params=stdio_params(),
        name="plantuml",
        cache_tools_list=True,
        client_session_timeout_seconds=90,
        # Only `validate` (render_svg would put whole SVGs into the conversation), and
        # only until the agent is done checking (see _Session).
        tool_filter=lambda context, tool: tool.name == "validate" and not session.finished,
    )
    try:
        await server.connect()
    except Exception:  # noqa: BLE001 - run without it rather than fail the design
        yield []
        return
    session.has_validator = True
    try:
        yield [server]
    finally:
        await server.cleanup()


# ---------------------------------------------------------------- run


def _names_only(draft: DesignDraft) -> DesignDraft:
    """Method names without parameter lists, where only a name belongs: renames and the
    calls in scenarios. Seen when re-recording step 44: "add_task(title, due_date)" as a
    scenario's call and as a rename, which our checks then refused as unknown methods."""
    renames = ids.plain_renames(draft.renames)
    scenarios = [
        scenario.model_copy(update={"messages": [
            m.model_copy(update={"call": m.call.split("(", 1)[0].strip()}) if "(" in m.call else m
            for m in scenario.messages
        ]})
        for scenario in draft.design.scenarios
    ]  # fmt: skip
    if renames == draft.renames and scenarios == draft.design.scenarios:
        return draft
    design = draft.design.model_copy(update={"scenarios": scenarios})
    return draft.model_copy(update={"renames": renames, "design": design})


async def _ask(
    prompt: str,
    tools: list,
    servers: list,
    ws: Workspace,
    provider,
    check_first: bool,
    why: str = "Design from the approved requirements (P2)",
    failed: int = 0,
    sent_back: str = "",
) -> ArchitectResult | None:
    """One answer of the agent, or None if it ran out of steps. `failed`: answers before
    this one that our check or the Reviewer sent back (step 44: one step more reasoning
    each)."""
    more_reasoning(ws.root, AGENT_NAME, "thinking", failed, sent_back)
    agent = make_agent(
        AGENT_NAME,
        INSTRUCTIONS,
        "thinking",
        tools=tools,
        output_type=ArchitectResult,
        mcp_servers=servers,
        # Seen in a real run: the model skipped its check and answered directly. When a
        # design is due, its first step is the check (C4: the agent uses its tools).
        tool_choice="check_design" if check_first else None,
        failed=failed,
    )
    try:
        result = await run_agent(
            agent,
            prompt,
            ws.root,
            action="Work on the design",
            why=why,
            provider=provider,
            max_turns=MAX_TURNS,
        )
    except MaxTurnsExceeded:
        return None  # the caller tries again (one of MAX_ATTEMPTS)
    answer: ArchitectResult = result.final_output
    if answer.draft is not None:
        answer.draft.design = _with_contract(ws, answer.draft)
    return answer


def _with_contract(ws: Workspace, draft: DesignDraft) -> DesignModel:
    """The Architect writes the design without its API contract (step 37): the current
    endpoints are kept, following the classes and methods it renamed."""
    current = ws.read_design()
    endpoints = current.endpoints if current is not None else []
    return DesignModel.with_contract(draft.design, ids.follow_renames(endpoints, draft.renames))


def _decision_log(draft: DesignDraft) -> DecisionLog:
    return DecisionLog(decisions=draft.decisions)


def _split_deletions(deletions: list[str]) -> tuple[list[str], list[str]]:
    decisions = [d for d in deletions if d.startswith("D-")]
    return [d for d in deletions if not d.startswith("D-")], decisions


def _keep_decisions(draft: DesignDraft, current: DecisionLog | None) -> DesignDraft:
    """Decisions the answer left out stay, unless it deleted them on purpose. Seen when
    re-recording in step 12: the model returned only the new decisions three times, and
    the developer got an error although the design change itself was fine."""
    answered = {d.id: d for d in draft.decisions}
    deleted = set(draft.deletions)
    existing = current.decisions if current else []
    if all(d.id in answered or d.id in deleted for d in existing):
        return draft
    known = {d.id for d in existing}
    # The same topic under a new ID is that decision, not a second one.
    new = {d.topic.strip().casefold(): d for d in draft.decisions if d.id not in known}
    kept = []
    for decision in existing:
        if decision.id in answered:
            kept.append(answered[decision.id])
        elif decision.id not in deleted:
            same = new.pop(decision.topic.strip().casefold(), None)
            kept.append(same.model_copy(update={"id": decision.id}) if same else decision)
    remaining = {d.id for d in new.values()}
    return draft.model_copy(
        update={"decisions": [*kept, *(d for d in draft.decisions if d.id in remaining)]}
    )


def _dry_run(ws: Workspace, draft: DesignDraft) -> str | None:
    """Would the ID rules (R11) accept this draft? (Without using up any IDs.)"""
    state = ws.load_state()
    design_deletions, decision_deletions = _split_deletions(draft.deletions)
    try:
        ids.apply_design_output(
            ws.read_design(), draft.design, draft.renames, design_deletions, dict(state.id_counters)
        )
        ids.apply_decisions_output(
            ws.read_decisions(), _decision_log(draft), decision_deletions, dict(state.id_counters)
        )
    except (AgentOutputError, ValidationError) as error:
        return str(error)
    return None


NO_DECISIONS = (
    "No design decisions recorded. Record at least the tech stack (language, interface, "
    "storage) and every other non-obvious choice as a decision."
)


def guessed_language(
    draft: DesignDraft, requirements: RequirementsDoc, questions: DesignQuestions
) -> str | None:
    """R2, seen in real runs (1 of 3): with nothing in the requirements about the
    language, the model sometimes picked one itself instead of asking. Before any
    question was asked, a language that the requirements don't mention is a guess."""
    if questions.questions:
        return None  # it asked; answers or skips decide from here
    language = base_name(draft.design.tech_stack.language)
    if language and re.search(
        rf"\b{re.escape(language)}", _requirements_text(requirements).lower()
    ):
        return None
    return (
        f"You chose {draft.design.tech_stack.language} as the language, but the requirements "
        "don't say which language to use. Don't guess: ask the developer (field "
        "'questions', 'draft' = null) about the language and any other key choice that "
        "isn't clear."
    )


NO_DECISION_FOR_ALTERNATIVE = (
    "The alternative isn't recorded in the decisions. The field 'decisions' must not be "
    "empty: return every existing decision, and update the one about this choice (or add "
    "D-NEW-1), with the current solution among its alternatives."
)


NAMED_TECHNOLOGY = {
    "Flask": "flask",
    "FastAPI": "fastapi",
    "Django": "django",
    "Express": "express",
    "Spring": "spring",
    "Rails": "rails",
    "SQLite": "sqlite",
    "PostgreSQL": "postgres",
    "MySQL": "mysql",
    "MongoDB": "mongo",
    "Redis": "redis",
}


IGNORED_TECHNOLOGY = "The developer's description asks for "


def ignored_technology(design: DesignModel, requirements: RequirementsDoc) -> list[str]:
    """What the developer's description names must be in the first design. Seen in a real
    run: "Python with Flask" became FastAPI. Later changes may replace it on request."""
    wanted = (requirements.initial_description or "").lower()
    stack = design.tech_stack.model_dump_json().lower()
    return [
        f"{IGNORED_TECHNOLOGY}{name}, but the tech stack doesn't use it."
        for name, word in NAMED_TECHNOLOGY.items()
        if re.search(rf"\b{word}", wanted) and word not in stack
    ]


def _our_problems(
    draft: DesignDraft,
    requirements: RequirementsDoc,
    editing: bool,
    alternative: bool = False,
    current: DecisionLog | None = None,
    reviewed: bool = False,
    fix: list[dict] | None = None,
) -> list[str]:
    """What our check finds after the agent's answer: blocking design problems, (seen
    in a real run) a first draft without any decision, and an alternative whose
    reasons aren't recorded. With `reviewed` (a change the Design Reviewer checks,
    step 10), the design problems go to the Reviewer instead: they become findings
    the developer sees, so a change the developer asked for isn't silently undone. With
    `fix`, the problems of the findings the developer chose to fix must be gone."""
    found = [p for p in check(draft.design, requirements) if p.blocking]
    if reviewed:
        chosen = {e.split(":", 1)[-1] for f in (fix or []) for e in f.get("elements", [])}
        found = [
            p
            for p in found
            if any(re.search(rf"\b{re.escape(e)}\b", f"{p.element} {p.message}") for e in chosen)
        ]
    problems = [p.message for p in found]
    if not editing and not draft.decisions:
        problems.append(NO_DECISIONS)
    if not editing:
        problems += ignored_technology(draft.design, requirements)
    current_decisions = current.decisions if current else []
    if alternative and [d.model_dump() for d in draft.decisions] == [
        d.model_dump() for d in current_decisions
    ]:
        problems.append(NO_DECISION_FOR_ALTERNATIVE)
    return problems


async def run_architect(
    ws: Workspace,
    progress: Progress,
    *,
    developer_message: str | None = None,
    force_draft: bool = False,
    element: str | None = None,
    alternative: bool = False,
    fix: list[dict] | None = None,
    replaces: str | None = None,
    from_code: list[dict] | None = None,
    for_change: bool = False,
    with_review: bool = True,
    provider=None,
    use_mcp: bool = True,
) -> Reply:
    """One step of the Architect (a background job). Returns the reply for the chat.
    `alternative`: propose an alternative design (step 9). `fix`: findings of the
    Design Reviewer the developer asked to fix; `replaces`: the proposal they belong
    to, replaced by the new one (step 10). `from_code`: differences from the drift
    report (step 16) the developer wants the design to follow the code for. `for_change`:
    a step of a change plan (step 17), which runs after the design phase. Changes are
    reviewed by the Design Reviewer (`with_review`). `provider` and `use_mcp=False` are
    only used by tests."""
    state = ws.load_state()
    if state.artefacts["requirements"] != "approved":
        return Reply(
            AGENT_NAME,
            "I design only from approved requirements. Please approve the requirements "
            "first (Requirements tab).",
        )
    if from_code is not None:
        if PHASES.index(state.phase) < PHASES.index("code") or ws.read_design() is None:
            return Reply(AGENT_NAME, "There is no code yet to update the design from.")
        if not from_code:
            return Reply(AGENT_NAME, "No differences were chosen, so nothing changes.")
    elif for_change:
        if PHASES.index(state.phase) < PHASES.index("design") or ws.read_design() is None:
            return Reply(AGENT_NAME, "There is no design yet to change.")
    elif state.phase == "requirements":  # R1: the developer starts the phase, not an agent
        return Reply(
            AGENT_NAME,
            'The design phase hasn\'t started. Click "Start design" in the Requirements tab first.',
        )
    elif state.phase != "design":  # found in the step 10 check: this said "hasn't started"
        return Reply(
            AGENT_NAME,
            f"The design phase is over (the project is in the {state.phase} phase now), so a "
            "design change goes through a change plan: ask for it in the chat, and the "
            "Consistency Keeper carries it through the design, the code, and the tests. If the "
            "code was changed and the design should follow it, choose Update design in the "
            "drift panel (Maintenance tab).",
        )
    requirements = ws.read_requirements()
    design, decisions = ws.read_design(), ws.read_decisions()
    questions = read_questions(ws)
    editing = design is not None
    must_draft = not editing and (force_draft or rounds_done(questions) >= MAX_ROUNDS)
    # A change sent back for its design. Not must_draft: its next answer may ask questions,
    # and they reach the developer (review of PR #5: they were sent back, then the job
    # failed with "didn't write a design").
    sent_back = False
    asked_which = False  # a mixed answer was asked which it means (_mixed)
    # Once questions were answered, a design is most likely next: check it first.
    design_due = must_draft or (not editing and rounds_done(questions) >= 1)
    # Only its own open question (R4): a reply to it needs it (found in the step 6 check).
    chat = open_exchange(ws.root, AGENT_NAME, developer_message) if developer_message else None
    if alternative and design is None:
        return Reply(AGENT_NAME, "There is no design yet, so there is nothing to compare with.")
    if fix and design is None:
        return Reply(AGENT_NAME, "There is no design yet to fix.")
    if fix and not developer_message:
        developer_message = "Fix the findings of the Design Reviewer listed below."
    if from_code and not developer_message:
        developer_message = FROM_CODE_REQUEST
    prompt = build_input(
        ws,
        requirements,
        design,
        decisions,
        questions,
        developer_message,
        must_draft,
        chat,
        element,
        alternative,
    )
    if fix:
        prompt += (
            "\n\nTHE DEVELOPER ASKED YOU TO FIX THESE FINDINGS OF THE DESIGN REVIEWER:\n"
            + reviewer.findings_text(fix)
            + "\n\nThe developer saw these findings and chose Fix, so these fixes take "
            "priority over the earlier request where the two conflict. You can't change "
            "approved requirements: if one lost its coverage, restore what covers it. Keep "
            "everything else in the request as it is."
        )
        if replaces:  # continue from the proposal they belong to, don't start over
            previous = _proposal_draft(ws, replaces)
            if previous is not None:
                prompt += f"\n\nYOUR PREVIOUS PROPOSAL FOR THIS REQUEST:\n{previous}"
    if from_code:
        prompt += _from_code_part(ws, design, from_code)
    # What an update from the code may change: the differences, and with Fix the
    # elements of the chosen findings too (found in the step 16 browser check).
    scope = [*(from_code or []), *_finding_scope(fix)]

    session = _Session(ws, requirements, progress)
    progress("The Architect is reading the approved requirements …")
    reviewed = editing and with_review
    async with _plantuml_server(use_mcp, session) as servers:
        result, remaining, id_problem, review = None, [], None, None
        attempt, rounds = 0, 0
        # The last draft that passed our checks and was reviewed. Found in the step 10
        # check: a fix round answered without a design, and the reviewed proposal of
        # the round before was lost (the chat got an empty message).
        best: tuple[ArchitectResult, reviewer.ReviewResult] | None = None
        saveable: ArchitectResult | None = None  # the last answer our ID rules accept
        # The saveable answer with the fewest problems. Seen in a step 20 showcase: the
        # third try came back nearly empty (37 problems after 1), and that was saved.
        fewest: tuple[ArchitectResult, list[str]] | None = None
        failed, why_failed = 0, ""  # answers sent back by our check or the Reviewer (step 44)
        while attempt < MAX_ATTEMPTS:
            attempt += 1
            session.start_attempt()
            result = await _ask(
                prompt,
                session.tools(),
                servers,
                ws,
                provider,
                design_due or must_draft or sent_back,
                why="Update the design from the hand-edited code (P7, drift)"
                if from_code
                else "Design from the approved requirements (P2)",
                failed=failed,
                sent_back=why_failed,
            )
            if result is None:  # ran out of steps (seen in real runs)
                log_event(ws.root, AGENT_NAME, "Ran out of steps; asking again")
                if attempt < MAX_ATTEMPTS:
                    progress("The Architect needed too many steps; asking again …")
                    prompt = (
                        f"{_base(prompt)}\n\nIMPORTANT: use few tool calls and give your "
                        "answer as soon as the design check reports no problems."
                    )
                    continue
                raise LLMError("The Architect needed too many steps and stopped. Please try again.")
            # Found re-recording step 44: an answer with "questions": [{"question": ""}]
            # next to "Design updated: …" counted as asking, so it wasn't sent back.
            if any(not q.question.strip() for q in result.questions):
                asked = [q for q in result.questions if q.question.strip()]
                result = result.model_copy(update={"questions": asked})
            if result.draft is not None:
                result = result.model_copy(update={"draft": _names_only(result.draft)})
            if from_code and result.draft is not None:
                result = _only_in_scope(ws, design, decisions, result, scope)
            if editing and result.draft is not None:
                kept = _keep_decisions(result.draft, decisions)
                if kept is not result.draft:
                    log_event(ws.root, AGENT_NAME, "Kept the decisions its answer left out")
                    result = result.model_copy(update={"draft": kept})
            guess = (
                guessed_language(result.draft, requirements, questions)
                if result.draft is not None and not editing and not must_draft
                else None
            )
            if guess and attempt < MAX_ATTEMPTS:
                progress("Asking the Architect to ask instead of guessing …")
                log_event(ws.root, AGENT_NAME, "Sent back: it guessed the language (R2)")
                prompt = f"{_base(prompt)}\n\nIMPORTANT: {guess}"
                continue
            if result.draft is None:
                # Seen in a real run: "so I wrote the design", but no design in the
                # answer. Before the first draft, an answer without questions must
                # contain the design.
                needs_draft = must_draft or (not editing and not result.questions)
                # Found in the step 10 check: for a change request, it described the
                # change ("I removed UC-04 ...") but returned no design, so nothing could
                # be proposed. A message that claims a change needs the design.
                claims_change = editing and not result.questions and _claims(result.message)
                # Claimed and "nothing needs to change" at once: asked which, once (below).
                mixed = editing and not result.questions and _mixed(result.message)
                # Seen when re-recording in step 12: an alternative answered with only
                # "placeholder", which went straight into the chat.
                needs_draft = needs_draft or claims_change or (alternative and not result.questions)
                # Seen in the step 16 check: "Updating SC-01 to the calls the code makes"
                # without a design. An update from the code always needs one.
                needs_draft = needs_draft or (bool(from_code) and not result.questions)
                # Found in the large end-to-end test (concert-tickets): "Fix all 4" twice
                # answered "The four review findings are fixed" (not "I fixed", so CLAIMED
                # missed it) and once a note about its work, without a design. Fix
                # always changes the design.
                needs_draft = needs_draft or (bool(fix) and not result.questions)
                # Re-recording step 44: an answer to our check's or the Reviewer's problems
                # said "applied the change …" without a design. A fix round needs the design.
                needs_draft = needs_draft or (failed > 0 and not result.questions)
                if needs_draft and attempt < MAX_ATTEMPTS:
                    progress("Asking the Architect again: the design is needed now …")
                    prompt = (
                        f"{_base(prompt)}\n\nIMPORTANT: return the complete design in the "
                        "field 'draft' now."
                    )
                    if editing:
                        sent_back = True
                    else:
                        must_draft = must_draft or not result.questions
                    continue
                if mixed and not asked_which and attempt < MAX_ATTEMPTS:
                    asked_which = True
                    progress("Asking the Architect again: did it change the design or not? …")
                    log_event(ws.root, AGENT_NAME, "Sent back: it claimed a change and none")
                    prompt = f"{_base(prompt)}\n\n{MIXED_PROMPT}"
                    continue
                # Found in the check after the larger showcase: a change plan's design step
                # answered "UC-07 Remove a book is added with …" without a design (CLAIMED
                # only knows "I added"). A step of a change plan is a change: ask once more,
                # and accept "no change needed" the second time, if it says why. Found in
                # the 2026-12-09 run: it answered "Working on it." twice, and that counted
                # as "no change" (step 48).
                if (
                    for_change
                    and not result.questions
                    and attempt < MAX_ATTEMPTS
                    and (attempt == 1 or not states_no_change(result.message))
                ):
                    progress("Asking the Architect again: the changed design is needed …")
                    if attempt > 1:
                        log_event(ws.root, AGENT_NAME, "Sent back: no design and no reason")
                    prompt = (
                        f"{_base(prompt)}\n\nIMPORTANT: this is a step of a change plan. Return "
                        "the complete changed design in the field 'draft'. Only if the design "
                        "really needs no change, leave 'draft' empty and say why in 'message'."
                    )
                    if attempt > 1:
                        prompt += (
                            f" Your last answer was {result.message.strip()[:200]!r}: neither "
                            "the design nor a reason why it needs no change."
                        )
                    continue
                if (
                    editing
                    and not result.questions
                    and no_message(result.message)
                    and best is None  # a reviewed proposal is kept instead
                    and attempt < MAX_ATTEMPTS
                ):
                    log_event(ws.root, AGENT_NAME, "Sent back: its answer was empty")
                    prompt = (
                        f"{_base(prompt)}\n\nIMPORTANT: your answer was empty. Return the "
                        "complete design in 'draft' for a change, or a real answer in 'message'."
                    )
                    continue
                break
            # Our own check after the agent's (R8): ID rules first, then the design check.
            id_problem = _dry_run(ws, result.draft)
            if not id_problem:
                saveable = result
            remaining = (
                [id_problem]
                if id_problem
                else _our_problems(
                    result.draft,
                    requirements,
                    editing,
                    alternative,
                    decisions,
                    reviewed,
                    # After Fix, the chosen findings must be gone (plan, step 10). Only
                    # those: fixing one finding must not undo the rest of the request.
                    fix,
                )
            )
            if from_code and not id_problem:
                remaining += _from_code_problems(ws, design, result.draft.design, from_code, scope)
            if not id_problem and (fewest is None or len(remaining) < len(fewest[1])):
                fewest = (result, remaining)
            unchanged = (
                editing
                and result.draft.design == design
                and result.draft.decisions == (decisions.decisions if decisions else [])
            )
            if not remaining and reviewed and not unchanged:  # nothing to review otherwise
                # Step 10: the Design Reviewer checks every change; the Architect fixes
                # what it finds (at most MAX_REVIEW_ROUNDS times per request).
                try:
                    changed = design_diff(design, result.draft.design)
                    review = await reviewer.review(
                        ws,
                        result.draft.design,
                        _decision_log(result.draft),
                        progress,
                        request=developer_message,
                        changes=[c.text() for c in changed],
                        provider=provider,
                        added_from_code=design if from_code else None,
                        # A first design is reviewed whole; a change only for what it did.
                        changed=changed if design is not None else None,
                    )
                except LLMError as error:
                    # Found in the step 10 check: the Architect's finished change was lost
                    # when the review failed. Keep it, with the design check's results.
                    log_event(ws.root, reviewer.AGENT_NAME, f"Couldn't review: {error}")
                    review = reviewer.check_only(
                        result.draft.design, requirements, f"couldn't run ({error})"
                    )
                    break
                # Only high findings go back automatically (a requirement can't be met, or
                # the code would be wrong). Medium and low ones are judgement calls: they
                # go to the developer (measured: rounds for every medium finding made one
                # request take 5 to 7 minutes).
                serious = [f for f in review.findings if f.severity == "high"]
                best = (result, review)
                # An update from the code follows the code the developer chose: a high
                # finding (e.g. a requirement the code no longer meets) goes to them, not
                # back to the Architect, who can't fix it without undoing that choice
                # (measured in the step 16 check: rounds made it take up to 7 minutes).
                if not serious or rounds >= MAX_REVIEW_ROUNDS or from_code:
                    break
                rounds += 1
                attempt -= 1  # a review round doesn't use up one of the attempts
                failed += 1
                why_failed = (
                    f"Fixing {len(serious)} finding(s) of the Design Reviewer (round {rounds})"
                )
                log_event(ws.root, AGENT_NAME, why_failed)
                progress(f"The Architect fixes {len(serious)} finding(s) of the Reviewer …")
                previous = result.draft.model_dump(by_alias=True, mode="json", exclude_none=True)
                prompt = (
                    f"{_base(prompt)}\n\nYOUR LAST ANSWER (fix it, keep everything else):\n"
                    f"{json.dumps(previous, indent=1)}\n\nTHE DESIGN REVIEWER FOUND:\n"
                    f"{reviewer.findings_text(serious)}\n"
                    + "Fix these, unless a fix would undo what the developer asked for: then "
                    "keep it and say why in 'message'."
                )
                continue
            if not remaining:
                break
            progress(f"Asking the Architect to fix {len(remaining)} problem(s) …")
            failed += 1
            why_failed = f"Our check found {len(remaining)} problem(s)"
            log_event(ws.root, AGENT_NAME, why_failed)
            if attempt < MAX_ATTEMPTS:
                previous = result.draft.model_dump(by_alias=True, mode="json", exclude_none=True)
                prompt = (
                    f"{_base(prompt)}\n\nYOUR LAST ANSWER (fix it, keep everything else):\n"
                    f"{json.dumps(previous, indent=1)}\n\nPROBLEMS IN IT:\n"
                    + "\n".join(f"- {p}" for p in remaining)
                )

    if best is not None and (result is None or result.draft is None or id_problem):
        result, review = best  # a fix round didn't produce a usable design: keep the last one
        id_problem, remaining = None, []
    elif (
        fewest is not None
        and (result is None or result.draft is None)
        and not (result is not None and result.questions)
    ):
        # Found re-recording step 44: after our check sent a change back, the next answer
        # said "Design updated: …" without a design, and the earlier design was lost (the
        # change plan's step ended as "no change"). Keep it, with its problems shown (R8).
        log_event(ws.root, AGENT_NAME, "Kept an earlier answer: the last one had no design")
        (result, remaining), id_problem = fewest, None
    if result is None or result.draft is None:
        asks = result is not None and bool(result.questions)
        if must_draft or (sent_back and not asks):
            raise LLMError("The Architect didn't write a design. Please try again.")
        if result is not None and result.questions and not editing:
            return _handle_questions(ws, result)
        if result is not None and result.questions:
            asked = "\n".join(f"- {q.question}" for q in result.questions)
            return Reply(AGENT_NAME, f"{result.message}\n\nBefore I change anything:\n{asked}")
        message = result.message.strip() if result else ""
        if for_change and not states_no_change(message):
            # Not "no change": the whole change stops at this step (step 48).
            return Reply(
                AGENT_NAME,
                "I returned no design for this step and didn't explain why none is needed "
                f"(my answer: {message[:300] or '(empty)'!r}). Run the step again, with a "
                "note if that helps.",
            )
        if editing and _mixed(message):
            # Asked once which it means, and still both: no guess either way. The reply
            # names no reason, so a whole change stops here instead of going on green.
            log_event(ws.root, AGENT_NAME, "Its answer still claimed a change and none")
            return Reply(AGENT_NAME, MIXED_REPLY)
        if editing and _claims(message):
            # Found in the 2026-12-10 run (F2): after two empty answers the third said "I
            # recorded the decisions …" without a design, and the chat showed it as done.
            log_event(ws.root, AGENT_NAME, "Its last answer claimed a change without a design")
            return Reply(
                AGENT_NAME,
                f"My answer said {message[:200]!r}, but it had no design, so nothing changed. "
                "Please try again, or rephrase the request.",
            )
        return Reply(
            AGENT_NAME,
            "I couldn't answer that. Please try again or rephrase it."
            if no_message(message)
            else message,
        )
    if id_problem and saveable is not None:
        # Seen when re-recording in step 12: the last try broke the ID rules although an
        # earlier one was fine. Show that one with its remaining problems (R8).
        result, id_problem = saveable, None
        remaining = _our_problems(
            result.draft, requirements, editing, alternative, decisions, reviewed, fix
        )
        if from_code:
            remaining += _from_code_problems(ws, design, result.draft.design, from_code, scope)
    if fewest is not None and review is None and len(fewest[1]) < len(remaining):
        log_event(ws.root, AGENT_NAME, "Kept an earlier answer: it had fewer problems")
        (result, remaining), id_problem = fewest, None
    if id_problem:  # can't be saved at all (e.g. an element dropped without saying so)
        raise LLMError(
            f"The Architect's answer can't be used: {id_problem.rstrip('.')}. Please try again."
        )
    return _handle_draft(
        ws,
        result,
        editing,
        remaining,
        alternative,
        review=review,
        request={
            "request": developer_message,
            "element": element,
            "alternative": alternative,
            "from_code": from_code or None,  # so Fix redoes it in this mode (step 16)
            "for_change": for_change or None,  # ... and a change plan's step (step 17)
        },
        rounds=rounds,
        replaces=replaces,
        from_code=bool(from_code),
    )


def _proposal_draft(ws: Workspace, proposal_id: str) -> str | None:
    """A proposal's design and decisions, as the agent answers them (for "Fix")."""
    try:
        design = ws.read_proposed(proposal_id, DESIGN_FILE)
        log = ws.read_proposed(proposal_id, DECISIONS_FILE)
    except WorkspaceError:
        return None
    if design is None:
        return None
    return json.dumps(
        {
            "design": design.model_dump(by_alias=True, mode="json", exclude_none=True),
            "decisions": [d.model_dump(mode="json") for d in (log.decisions if log else [])],
        },
        indent=1,
    )


def _finding_scope(fix: list[dict] | None) -> list[dict]:
    """The elements of findings the developer chose to fix, as scope for an update from
    the code (a fix may need to touch them)."""
    found = []
    for finding in fix or []:
        for element in finding.get("elements", []):
            name = element.split(":", 1)[-1].split(".", 1)[0]
            found.append(
                {"source": "structure", "kind": "finding", "element": element, "classes": [name]}
            )
    return found


def _only_in_scope(
    ws: Workspace,
    current: DesignModel,
    decisions: DecisionLog | None,
    result: ArchitectResult,
    items: list[dict],
) -> ArchitectResult:
    """Put back what the chosen differences don't concern (step 16), and say so (R7):
    design elements, and existing decisions about other elements."""
    draft = result.draft
    extra = drift.unrelated_changes(current, draft.design, items)
    design = drift.keep_in_scope(current, draft.design, items) if extra else draft.design
    still = set(drift.unrelated_changes(current, design, items))
    undone = [c for c in extra if c not in still]
    classes = drift.scope_classes(items)
    old = {d.id: d for d in (decisions.decisions if decisions else [])}
    kept_decisions = []
    for decision in draft.decisions:
        before = old.get(decision.id)
        about = " ".join(decision.affected + (before.affected if before else []))
        if before is None or before == decision or drift.mentions(about, classes):
            kept_decisions.append(decision)
        else:
            kept_decisions.append(before)
            undone.append(f"decision {decision.id} changed")
    returned = {d.id for d in draft.decisions}
    deletions = []
    for deleted in draft.deletions:
        before = old.get(deleted)
        if (
            before is not None
            and deleted not in returned
            and not drift.mentions(" ".join(before.affected), classes)
        ):
            kept_decisions.append(before)  # a decision about something else stays
            undone.append(f"decision {deleted} deleted")
        else:
            deletions.append(deleted)
    if not undone:
        return result
    present = set(design.all_ids())
    deletions = [d for d in deletions if d not in present or d.startswith("D-")]
    log_event(ws.root, AGENT_NAME, f"Kept {len(undone)} change(s) nobody asked for out")
    note = (
        f"\n\n(I left out {len(undone)} change(s) the differences didn't ask for, e.g. "
        f"{undone[0]}.)"
    )
    return result.model_copy(
        update={
            "draft": draft.model_copy(
                update={"design": design, "deletions": deletions, "decisions": kept_decisions}
            ),
            "message": result.message + note,
        }
    )


def _from_code_problems(
    ws: Workspace,
    current: DesignModel,
    proposed: DesignModel,
    items: list[dict],
    scope: list[dict] | None = None,
) -> list[str]:
    """After "Update design from code": the chosen differences must be gone, and
    nothing outside `scope` (the differences, plus findings chosen with Fix) may change
    (found in the step 16 check)."""
    return [STILL_DIFFERS + m for m in drift.still_differs(ws, proposed, items)] + [
        NOT_ASKED + c for c in drift.unrelated_changes(current, proposed, scope or items)
    ]


def _from_code_part(ws: Workspace, design: DesignModel, items: list[dict]) -> str:
    """The differences and the code they concern (R4's exception for drift, step 16):
    only the files of the classes involved, and the compose file for the deployment."""
    from app.core.deploy_check import COMPOSE_FILE
    from app.core.structure_check import read_structure

    wanted = {c for item in items for c in item.get("classes", [])}
    files = sorted(
        {f"src/{c.file}" for c in read_structure(ws.root, design).classes if c.name in wanted}
    )
    if any(item["source"] == "deployment" for item in items):
        files.append(COMPOSE_FILE)
    parts, size = [], 0
    for path in files:
        if (ws.root / path).is_symlink():  # e.g. a link to .env: never sent to the model
            continue
        try:
            text = ws.read_file(path)
        except (OSError, UnicodeDecodeError, WorkspaceError):
            continue
        if size + len(text) > MAX_CODE_CHARS:
            parts.append(f"(… {path} and later files left out)")
            break
        size += len(text)
        parts.append(f"--- {path}\n{text}")
    differences = "\n".join(f"- {item['message']}" for item in items)
    code = "\n".join(parts) or "(none of these exist in the code: remove them from the design)"
    return (
        f"\n\n{FROM_CODE_TASK}\n\nTHE DIFFERENCES TO RESOLVE BY CHANGING THE DESIGN:\n"
        f"{differences}\n\nTHE CODE THEY CONCERN (as it is now):\n{code}"
    )


def _base(prompt: str) -> str:
    """The prompt without an earlier "fix it" part."""
    return prompt.split("\n\nYOUR LAST ANSWER (fix it", 1)[0]


def _handle_questions(ws: Workspace, result: ArchitectResult) -> Reply:
    added = _save_new_questions(ws, result.questions)
    asked = "\n".join(f"- {q.question}" for q in added)
    round_number = max(q.round for q in added)
    return Reply(
        AGENT_NAME,
        f"{result.message}\n\nPlease answer my questions in the Design tab "
        f"(round {round_number} of at most {MAX_ROUNDS}):\n{asked}",
    )


def _mapping(candidate: DesignModel, saved: DesignModel, old: DecisionLog, new: DecisionLog):
    """Placeholder ID -> real ID (lists keep their order when IDs are given)."""
    mapping: dict[str, str] = {}
    for kind in ("use_cases", "scenarios", "activities"):
        for before, after in zip(getattr(candidate, kind), getattr(saved, kind), strict=False):
            mapping[before.id] = after.id
    for before, after in zip(old.decisions, new.decisions, strict=False):
        mapping[before.id] = after.id
    return {k: v for k, v in mapping.items() if k != v}


def _replace_ids(text: str, mapping: dict[str, str]) -> str:
    """In one pass, and only whole IDs: one after the other, {D-002: D-001, D-003: D-002}
    turned D-003 into D-001 (review of PR #14), and D-1 would have matched in D-10."""
    if not mapping:
        return text
    keys = "|".join(re.escape(k) for k in sorted(mapping, key=len, reverse=True))
    return re.sub(rf"(?<![\w-])(?:{keys})(?![\w-])", lambda m: mapping[m.group(0)], text)


_ONE_ID = re.compile(r"[A-Za-z]+(?:-[A-Za-z0-9]+)+")


def _replace_in(model, mapping: dict[str, str]):
    """The placeholders in every text of a saved design or decision log (a rationale may
    name another new decision). Unchanged when no placeholder is in it. A value that is
    an ID alone (an element's ID, a reference) is the saved one already: replacing it
    again renamed a real ID (review of PR #14: D-002 -> D-001 gave two D-001)."""

    def texts(value):
        if isinstance(value, str):
            return value if _ONE_ID.fullmatch(value) else _replace_ids(value, mapping)
        if isinstance(value, list):
            return [texts(v) for v in value]
        if isinstance(value, dict):
            return {k: texts(v) for k, v in value.items()}
        return value

    data = model.model_dump(by_alias=True)
    replaced = texts(data)
    return model if replaced == data else type(model).model_validate(replaced)


def _advice(problem: str) -> bool:
    """Our problems that the design check doesn't have: they don't block the approval."""
    return problem in (NO_DECISIONS, NO_DECISION_FOR_ALTERNATIVE) or problem.startswith(
        IGNORED_TECHNOLOGY
    )


def _handle_draft(
    ws: Workspace,
    result: ArchitectResult,
    editing: bool,
    remaining: list[str],
    alternative: bool = False,
    review: reviewer.ReviewResult | None = None,
    request: dict | None = None,
    rounds: int = 0,
    replaces: str | None = None,
    from_code: bool = False,
) -> Reply:
    draft = result.draft
    unresolved = [p.removeprefix(STILL_DIFFERS) for p in remaining if p.startswith(STILL_DIFFERS)]
    extra = [p.removeprefix(NOT_ASKED) for p in remaining if p.startswith(NOT_ASKED)]
    remaining = [p for p in remaining if not p.startswith((STILL_DIFFERS, NOT_ASKED))]
    design_deletions, decision_deletions = _split_deletions(draft.deletions)
    candidate_log = _decision_log(draft)
    try:
        saved_design = ws.apply_agent_output(
            draft.design, draft.renames, design_deletions, proposal=editing
        )
        saved_log = ws.apply_agent_output(
            candidate_log, deletions=decision_deletions, proposal=editing
        )
    except (AgentOutputError, ValidationError) as error:
        raise LLMError(
            f"The Architect's answer can't be used: {str(error).rstrip('.')}. Please try again."
        ) from error
    mapping = _mapping(draft.design, saved_design, candidate_log, saved_log)
    saved_log = DecisionLog(
        decisions=[
            d.model_copy(update={"affected": [mapping.get(a, a) for a in d.affected]})
            for d in saved_log.decisions
        ]
    )
    message = _replace_ids(result.message, mapping)
    # F3 (2026-12-10 run): "D-NEW-3" stayed in another decision's rationale.
    saved_log = _replace_in(saved_log, mapping)
    saved_design = _replace_in(saved_design, mapping)
    # F1 (2026-12-10 run): a missing decision was called blocking and "listed in the
    # Design tab", but only the design check's blocking problems are, and only they stop
    # the approval.
    blocking = [p for p in remaining if not _advice(p)]
    advice = [p for p in remaining if _advice(p)]
    problems = (
        "\n\nI couldn't fix these problems; they're listed in the Design tab, and the "
        "design can't be approved until they're fixed:\n" + "\n".join(f"- {p}" for p in blocking)
        if blocking
        else ""
    )
    if advice:
        problems += (
            "\n\nI couldn't fix these either; they don't stop the approval, so check them "
            "yourself:\n" + "\n".join(f"- {p}" for p in advice)
        )
    if unresolved:
        problems += (
            "\n\nThe design still differs from the code here (still listed under Drift):\n"
            + "\n".join(f"- {p}" for p in unresolved)
        )
    if extra:
        problems += (
            "\n\nIt also changes things the differences didn't ask for; check them before "
            "accepting:\n" + "\n".join(f"- {p}" for p in extra)
        )
    note = limitation(saved_design.tech_stack.language)
    note = f"\n\nNote: {note}" if note else ""

    if not editing:
        ws.write_design(saved_design, author="environment", message="First draft of the design")
        ws.write_decisions(saved_log, author="environment", message="Design decisions")
        counts = (
            f"{len(saved_design.use_cases)} use cases, {len(saved_design.classes)} classes, "
            f"{len(saved_design.scenarios)} scenarios, {len(saved_design.activities)} "
            f"activities, {len(saved_design.components)} components, "
            f"{len(saved_log.decisions)} decisions"
        )
        return Reply(
            AGENT_NAME,
            f"{message}\n\nI wrote the design ({counts}). Review the diagrams and the "
            f"decisions in the Design tab: edit them there or tell me what to change."
            f"{problems}{note}",
        )

    if ws.diff_artefact(saved_design) == "" and ws.diff_artefact(saved_log) == "":
        if replaces:  # found in step 10: the fix undid the whole change
            try:
                ws.discard_proposal(replaces)
            except WorkspaceError:
                pass
            return Reply(
                AGENT_NAME,
                f"{message}\n\nWith the fix, nothing is left to change compared with the "
                "current design, so I removed the old proposal.",
            )
        return Reply(AGENT_NAME, f"{message}\n\n(Nothing in the design changed.){problems}")
    summary = " ".join(message.split())
    if not summary or no_message(summary):  # found in the check after step 21: "Design change: "
        summary = " ".join(str((request or {}).get("request") or "").split())
    kind = "Alternative" if alternative else "Design change"
    if from_code:
        kind = "Design from code"
    summary = re.sub(rf"^{kind}\s*:\s*", "", summary, flags=re.IGNORECASE)  # no "X: X: …"
    proposal = ws.propose_structured([saved_design, saved_log], label=f"{kind}: {title(summary)}")
    if draft.renames:
        ws.record_renames(proposal.id, draft.renames)
    reviewed_text = ""
    if review is not None:
        findings = [
            f.model_copy(
                update={
                    "elements": [mapping.get(e, e) for e in f.elements],
                    "explanation": _replace_ids(f.explanation, mapping),
                    "suggested_fix": _replace_ids(f.suggested_fix, mapping),
                }
            ).model_dump()
            for f in review.findings
        ]
        reviewer.save_proposal_review(
            ws,
            proposal.id,
            {**(request or {}), "rounds": rounds, "summary": review.summary, "findings": findings},
        )
        high = sum(f["severity"] == "high" for f in findings)
        after = f" after {rounds} round(s) of fixes" if rounds else ""
        found = (
            f"{len(findings)} finding(s) ({high} high), listed under the proposal."
            if findings
            else "no findings."
        )
        if reviewer.is_check_only(review):
            # F4 (2026-12-10 run): the review couldn't finish, and the reply said "checked
            # it: no findings". Only our design check ran.
            reviewed_text = (
                f"\n\nThe Design Reviewer couldn't finish its review{after}; only our design "
                f"check ran: {found} Check the change yourself before you accept it."
            )
        else:
            reviewed_text = f"\n\nThe Design Reviewer checked it{after}: {found}"
    if replaces:
        try:
            ws.discard_proposal(replaces)  # the new proposal includes it, with the fixes
        except WorkspaceError:
            pass
    return Reply(
        AGENT_NAME,
        f"{message}\n\nI've proposed this {'alternative' if alternative else 'change'}. "
        'Compare it with the current design under "Proposed changes" in the Design tab '
        f"and accept or discard it.{reviewed_text}{problems}{note}",
    )


# ---------------------------------------------------------------- explain mode (step 9)


class ExplainResult(BaseModel):
    """Explain mode has no field for a design: it can't change anything."""

    answer: str = Field(
        description="2 to 6 sentences for the developer, citing IDs like D-002 or REQ-003-AC1"
    )
    cited: list[str] = Field(description="the IDs your answer relies on (D-..., REQ-..., UC-..)")
    covered_by_decision: bool = Field(description="true if a recorded decision explains it")
    suggested_decision: Decision | None = Field(
        description="only if no decision covers it: the decision to record (id D-NEW-1)"
    )


EXPLAIN_INSTRUCTIONS = """\
You are the Architect, explaining your design to the developer. You only explain;
you never change the design here.

Answer the developer's question (usually "why ...?") from what is recorded: the
design decisions, the approved requirements, and the design itself. Start with the
reason itself (not with "Yes"), in plain words. Cite them by ID
(D-002, REQ-003-AC1, UC-03). Look things up with the tools: decisions_about(element)
and trace_links(element), where element is e.g. class:Loan, method:LoanService.borrow,
UC-03, REQ-003, component:web.

If a recorded decision explains it, say so and cite it. If none does, say that
plainly (covered_by_decision = false), explain the most likely reason from the
requirements, and suggest the decision to record (id D-NEW-1). Never invent IDs or
claim a decision that isn't recorded. If the developer wants something changed, tell
them to ask for the change or for an alternative.
"""

READ_ONLY_TOOLS = ("trace_links", "decisions_about")
# Found in the check after step 21: the answer said "treat this as **covered_by_decision =
# false**", copied from the instructions. The developer gets words, not our field name.
_FIELD_IN_TEXT = re.compile(r"\*{0,2}`?covered_by_decision`?\s*=\s*`?(true|false)`?\*{0,2}", re.I)


def _plain(answer: str) -> str:
    return _FIELD_IN_TEXT.sub(
        lambda m: (
            "covered by a recorded decision"
            if m.group(1).lower() == "true"
            else "not covered by a recorded decision"
        ),
        answer,
    )


MAX_LOOKUPS = 4  # per explanation; then it answers from what it found


def _explain_tools(ws: Workspace) -> list:
    """Read-only lookups (the only tools explain mode has). Seen in real runs (2 of
    3): the model followed trace links one by one until it ran out of steps, so after
    MAX_LOOKUPS lookups the tools switch off and it has to answer."""
    used = [0]

    def enabled(*args: Any) -> bool:
        return used[0] < MAX_LOOKUPS

    @function_tool(is_enabled=enabled)
    def trace_links(element: str) -> str:
        """What an element is linked to: e.g. class:Loan -> the use cases it realizes,
        method:X.y -> the acceptance criteria it specifies, UC-03 -> requirements."""
        used[0] += 1
        graph = ws.trace()
        lines = [
            f"{src} --{kind}--> {dst} ({graph.nodes.get(dst, {}).get('label', '')})"
            for src, dst, kind in sorted(graph.edges)
            if src == element
        ] + [
            f"{src} ({graph.nodes.get(src, {}).get('label', '')}) --{kind}--> {dst}"
            for src, dst, kind in sorted(graph.edges)
            if dst == element
        ]
        return "\n".join(lines[:40]) or f"No links for {element}."

    @function_tool(is_enabled=enabled)
    def decisions_about(element: str) -> str:
        """The recorded design decisions that mention an element (ID or name)."""
        used[0] += 1
        log = ws.read_decisions()
        name = element.split(":", 1)[-1].lower()
        found = [
            d
            for d in (log.decisions if log else [])
            if element in d.affected
            or name in f"{d.topic} {d.choice} {d.rationale} {' '.join(d.affected)}".lower()
        ]
        return (
            "\n".join(
                f"{d.id} — {d.topic}: chose {d.choice}; alternatives: "
                f"{'; '.join(d.alternatives) or '-'}; why: {d.rationale}"
                for d in found
            )
            or f"No recorded decision mentions {element}."
        )

    return [trace_links, decisions_about]


def _unknown_ids(text: str, ws: Workspace) -> list[str]:
    """Decision and requirement IDs in an answer that don't exist (invented)."""
    log, requirements = ws.read_decisions(), ws.read_requirements()
    known = {d.id for d in log.decisions} if log else set()
    if requirements:
        known |= set(requirements.all_ids())
    mentioned = re.findall(r"\b(?:D-\d{3,}|REQ-\d{3,}(?:-AC\d+)?)\b", text)
    return sorted({m for m in mentioned if m not in known})


async def explain(
    ws: Workspace,
    progress: Progress,
    message: str,
    *,
    element: str | None = None,
    tab: str | None = "design",
    provider=None,
) -> Reply:
    """Explain mode (step 9): answers "why …?" from the decisions and requirements.
    Read-only: no design in its answer, only lookup tools. A missing decision is
    offered as a proposal the developer can accept or discard (R5)."""
    design = ws.read_design()
    if design is None:
        return Reply(AGENT_NAME, "There is no design yet to explain.")
    requirements, decisions = ws.read_requirements(), ws.read_decisions()
    prompt = build_input(
        ws,
        requirements,
        design,
        decisions,
        read_questions(ws),
        message,
        chat=discussion(ws.root, tab, message),
        element=element,
    ).rsplit("\n\nYOUR TASK:", 1)[0]
    prompt += "\n\nYOUR TASK:\nExplain; change nothing."
    progress("The Architect looks up the decisions behind the design …")
    agent = make_agent(
        AGENT_NAME,
        EXPLAIN_INSTRUCTIONS,
        "working",
        tools=_explain_tools(ws),
        output_type=ExplainResult,
        # With an element selected, the first step looks up its decisions (seen in a
        # real run: it said it would look them up, then answered "placeholder").
        tool_choice="decisions_about" if element else None,
    )
    result = None
    for _ in range(3):
        agent.tools = _explain_tools(ws)  # a fresh lookup budget per try
        try:
            run = await run_agent(
                agent,
                prompt,
                ws.root,
                action="Explain the design",
                why="The developer asked why (P2: discuss the design)",
                provider=provider,
                max_turns=8,
            )
        except MaxTurnsExceeded:
            prompt += "\n\nIMPORTANT: use at most two lookups, then answer."
            continue
        result = run.final_output
        if not_an_answer(result.answer):
            prompt += "\n\nIMPORTANT: write the actual explanation in 'answer'."
            continue
        invented = _unknown_ids(result.answer, ws)
        if invented:
            prompt += f"\n\nIMPORTANT: {', '.join(invented)} don't exist. Cite only recorded IDs."
            continue
        # Found in the step 11 browser check: "covered by a decision", but none was named.
        if not result.covered_by_decision or re.search(r"\bD-\d{3,}\b", result.answer):
            break
        topics = {d.id: d.topic for d in (decisions.decisions if decisions else [])}
        named = [c for c in result.cited if c in topics]
        if named:
            recorded = ", ".join(f"{c} ({topics[c]})" for c in named)
            result = result.model_copy(
                update={"answer": f"{result.answer}\n\nRecorded in {recorded}."}
            )
            break
        prompt += (
            "\n\nIMPORTANT: you say a recorded decision explains this. Name it by its ID in "
            "'answer', or set covered_by_decision to false."
        )
    if result is None or not_an_answer(result.answer):
        raise LLMError("The Architect didn't give an explanation. Please ask again.")
    answer = _plain(result.answer)
    invented = _unknown_ids(answer, ws)
    if invented:  # still there: say so rather than let it stand (R8)
        answer += f"\n\n(Note: {', '.join(invented)} don't exist in this project.)"
    if result.covered_by_decision or result.suggested_decision is None:
        return Reply(AGENT_NAME, answer)
    # Always a new decision, even if the model gave it an existing ID (found in the
    # step 9 check: "D-002" again crashed instead of becoming the next number).
    suggested = result.suggested_decision.model_copy(update={"id": "D-NEW-1"})
    log = DecisionLog(decisions=[*(decisions.decisions if decisions else []), suggested])
    saved = ws.apply_agent_output(log)
    new = saved.decisions[-1]
    ws.propose_structured(saved, label=f"New decision: {title(new.topic)}")
    return Reply(
        AGENT_NAME,
        f"{answer}\n\nNo recorded decision covers this yet. I've proposed one ({new.id} — "
        f'{new.topic}) under "Proposed changes": accept it to record it, or discard it.',
    )


# ---------------------------------------------------------------- chat + jobs


def fix_job(ws: Workspace, finding_ids: list[str], proposal_id: str | None = None):
    """ "Fix" on findings of the Design Reviewer (step 10): the Architect proposes the
    fix. For findings of a proposal, it redoes that request with the fixes and the new
    proposal replaces the old one; for findings of "Review design", it's a new change."""
    chat = ChatLog(ws.root)
    announced: list[bool] = []

    async def run(progress: Progress) -> Reply:
        data = (
            reviewer.proposal_review(ws, proposal_id)
            if proposal_id
            else reviewer.current_review(ws)
        ) or {"findings": []}
        findings = [f for f in data["findings"] if f["id"] in finding_ids]
        if not announced:
            chat.append(
                "system",
                f"The Architect fixes {', '.join(finding_ids)} (found by the Design Reviewer).",
            )
            announced.append(True)
        if not findings:
            reply = Reply(AGENT_NAME, "These findings aren't there anymore; nothing to fix.")
        elif proposal_id:
            reply = await run_architect(
                ws,
                progress,
                developer_message=data.get("request"),
                element=data.get("element"),
                alternative=bool(data.get("alternative")),
                fix=findings,
                replaces=proposal_id,
                from_code=data.get("from_code"),
                for_change=bool(data.get("for_change")),
            )
        else:
            before = {p.id for p in ws.list_proposals()}
            reply = await run_architect(ws, progress, fix=findings)
            made = {p.id for p in ws.list_proposals()} - before
            if made:  # its fix is now a proposal: the findings wait for it (review of PR #25)
                fixing.remember(ws, "design", findings, proposals=sorted(made))
                for finding in findings:
                    reviewer.drop_finding(ws, finding["id"])
            # (Found in the step 10 check: if the Architect only asked back, the finding
            # was removed although nothing was fixed.)
        chat.append("assistant", reply.text, agent=reply.agent, context={"tab": "design"})
        return reply

    return run


def architect_job(ws: Workspace, announcement: str, **kwargs: Any):
    """A background job for the UI buttons: announces itself in the chat (R7), runs the
    Architect, and puts its reply in the chat."""
    chat = ChatLog(ws.root)
    announced: list[bool] = []

    async def run(progress: Progress) -> Reply:
        if not announced:  # once, also on retry
            chat.append("system", announcement)
            announced.append(True)
        reply = await run_architect(ws, progress, **kwargs)
        chat.append("assistant", reply.text, agent=reply.agent, context={"tab": "design"})
        return reply

    return run
