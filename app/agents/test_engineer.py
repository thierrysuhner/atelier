"""P5 — the Test Engineer (step 14).

Writes tests from the requirements and the design. Of the code it sees only signatures
(class and method names, parameters, routes), never a method body (R4), so the tests
check what the requirements say and not what the code happens to do.

Flow:
    first tests: work in a proposal, accepted automatically as the draft (R5), then run.
    later:       an added test is a proposal the developer accepts or discards.
    both:        our checks (coverage, traceability, assertions) run after each round. A
                 test that fails because the code is wrong stays failing: that's its job.
    explain:     "what does this test check?", read-only.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agents import function_tool
from agents.exceptions import MaxTurnsExceeded
from pydantic import BaseModel, Field

from app.core import diagram_check, escalation, fix_log, mutation, test_weakening, untrusted
from app.core.chat import ChatLog, Reply, discussion, no_message, not_an_answer, title
from app.core.jobs import Progress
from app.core.llm import LLMError, log_event, make_agent, more_reasoning, run_agent
from app.core.phases import PHASES
from app.core.schemas import DesignModel, RequirementsDoc
from app.core.structure_check import read_structure
from app.core.test_results import (
    coverage_gaps,
    failing,
    known_ids,
    last_run,
    property_gaps,
    read_tests,
    save_run,
    traceability_problems,
)
from app.core.workspace import Workspace
from app.languages import adapter_for
from app.languages.base import CodeStructure, LanguageAdapter
from app.tools import sandbox
from app.tools.files_mcp import DELETE_TOOL, FileAccessError, file_server

AGENT_NAME = "Test Engineer"
MAX_ROUNDS = 3
MAX_TURNS = 25  # a real run spent 40 steps on diagnostics for two wrong assumptions
MAX_RUNS = 3  # run_tests calls per round
MAX_TEST_CHARS = 30_000  # test code shown to explain mode
VIRTUAL_TESTS = "/project/tests"  # the path the agent sees
# delete_file (step 51, N3): a file the change makes obsolete can go, in the proposal.
FILE_TOOLS = frozenset({"read_text_file", "write_file", "edit_file", "list_directory", DELETE_TOOL})

INSTRUCTIONS = f"""\
You are the Test Engineer in a software engineering environment. You write tests from
the requirements and the design. You can't see how the code is implemented, only its
signatures: test what the requirements say, not what the code happens to do.

Rules:
- At least one test per acceptance criterion and at least one per scenario.
- Name tests test_<use case>_<what>, for example test_uc03_borrow_available_book.
- Each test starts with a docstring naming what it verifies, for example
  "Verifies: REQ-003-AC1, SC-01". Use only IDs from the input.
- Take expected values from the acceptance criteria. Test behaviour through the public
  methods in CODE SIGNATURES, never through private names.
- Two levels: acceptance-criterion tests call the service classes directly. If ROUTES
  are listed, scenario tests go through the web framework's test client, so the
  scenario's entry point is covered too.
- Tests are independent: each one builds what it needs and shares no data.

Tools:
1. write_file: write the test files (paths start with {VIRTUAL_TESTS}/). A test file for
   code that no longer exists: remove it with delete_file (the developer sees it as removed).
2. run_tests: when they are written.
3. If a test fails, decide why. If your test is wrong (setup, import, a wrong call), fix
   it. If the test is right and the code doesn't do what the criterion says, KEEP THE
   TEST AS IT IS: finding that is your job. Never weaken an expectation to get a pass.
   You have 3 test runs. Never write temporary or diagnostic tests: if you can't tell why
   a test fails, keep it and say so. The Bug Fixer can look at the code.
4. Then answer in a few sentences: what you tested, and any test you believe shows a
   real bug.
"""

EXPLAIN_INSTRUCTIONS = """\
You are the Test Engineer in a software engineering environment. Answer the developer's
question about the tests: what a test checks, which requirement it verifies, what a
result means. Name the IDs (REQ-003-AC1, SC-01). You see the tests and the requirements,
not the implementation, so if the question is why the code fails, say what the test
expected and that the Bug Fixer can look at the cause. You change nothing. Answer in the
language of the question.
"""


class TestExplanation(BaseModel):
    __test__ = False  # not a test class for pytest

    answer: str = Field(description="the answer for the developer")


# ---------------------------------------------------------------- input


def signatures(code: CodeStructure) -> str:
    """Names, parameters, and return types: never a method body (R4)."""

    def params(items) -> str:
        return ", ".join(f"{p.name}: {p.type}" if p.type else p.name for p in items)

    lines: list[str] = []
    for file in sorted({c.file for c in code.classes} | {f.file for f in code.functions}):
        lines.append(f"{file} (import from {Path(file).stem})")
        for item in code.classes:
            if item.file != file or not item.top_level:
                continue
            lines.append(f"  class {item.name}")
            methods = {m.name for m in item.methods}
            fields = [a for a in item.attributes if a.name not in methods]
            if fields and not methods & {"__init__", "constructor"}:
                shown = ", ".join(f"{a.name}: {a.type}" if a.type else a.name for a in fields)
                lines.append(f"    fields, in order: {shown}")
            for method in item.methods:
                if method.name.startswith("_") and method.name != "__init__":
                    continue
                arrow = f" -> {method.returns}" if method.returns else ""
                lines.append(f"    {method.name}({params(method.params)}){arrow}")
        for function in code.functions:
            if function.file == file and not function.name.startswith("_"):
                arrow = f" -> {function.returns}" if function.returns else ""
                word = "def" if file.endswith(".py") else "function"  # JS/TS (step 19)
                lines.append(f"  {word} {function.name}({params(function.params)}){arrow}")
    return "\n".join(lines)


def _requirements_text(requirements: RequirementsDoc) -> str:
    lines = []
    for requirement in requirements.requirements:
        lines.append(
            f"{requirement.id} ({requirement.priority}): {requirement.title}. "
            f"{requirement.description}"
        )
        lines += [f"  {c.id}: {c.text}" for c in requirement.acceptance_criteria]
    return "\n".join(lines)


NO_DATABASE_SERVER = (
    "The tests run in a container with no network and no database server, so {database} "
    "isn't there. Give them an in-memory stand-in for the storage layer (for example in a "
    "conftest or setup file that replaces the repository classes, from their signatures), "
    "or a database that runs inside the test process if the code can use one. Never let a "
    "test skip or fail because the server is missing: such a test shows nothing."
)


def build_input(
    requirements: RequirementsDoc,
    design: DesignModel,
    code: CodeStructure,
    adapter: LanguageAdapter,
    message: str | None = None,
    element: str | None = None,
    existing: list[str] | None = None,
) -> str:
    """The agent's input (R4): requirements, design behaviour, and signatures only.
    Deterministic (no dates, no real paths), so answers can be replayed."""
    behaviour = design.model_dump(
        by_alias=True,
        mode="json",
        exclude_none=True,
        include={"tech_stack", "actors", "use_cases", "scenarios", "activities"},
    )
    parts = [
        f"REQUIREMENTS:\n{_requirements_text(requirements)}",
        f"USE CASES, SCENARIOS, ACTIVITIES:\n{json.dumps(behaviour, indent=1)}",
        f"CODE SIGNATURES (no method bodies):\n{signatures(code) or '(not available)'}",
    ]
    if code.routes:
        parts.append("ROUTES:\n" + "\n".join(code.routes))
    hints = adapter.test_hints()
    if hints:
        parts.append(f"LANGUAGE RULES:\n{hints}")
    database = diagram_check.server_database(design)
    if database:
        # Found in the comparison on Claude (2026-12-11): Haiku's tests connected to a
        # PostgreSQL server the test run doesn't have, and then skipped all of them. Only
        # for such a design, so the other prompts (and their recorded answers) stay.
        parts.append(f"TEST RUN:\n{NO_DATABASE_SERVER.format(database=database)}")
    if existing:
        parts.append("TESTS THAT EXIST:\n" + "\n".join(existing))
    if element:
        parts.append(f"THE DEVELOPER SELECTED THIS ELEMENT: {element}")
    if message:
        parts.append(
            "REQUEST FROM THE DEVELOPER (add or change only what it needs; if it describes "
            f"behaviour that fails, add a test for it):\n{message}"
        )
    else:
        parts.append("YOUR TASK:\nWrite the complete tests.")
    return "\n\n".join(parts)


# ---------------------------------------------------------------- running tests


def run_and_save(ws: Workspace) -> dict[str, Any]:
    """Runs the project's tests in Docker and keeps the result (R10)."""
    try:
        return save_run(ws, sandbox.run_tests(ws.root))
    except sandbox.SandboxError as error:
        raise LLMError(str(error)) from error


def run_summary(run: dict[str, Any]) -> str:
    if run.get("structured"):
        text = f"{run['passed']} passed, {run['failed'] + run['errors']} failed"
        text += f", {run['skipped']} skipped." if run.get("skipped") else "."
    else:
        text = run.get("message") or run.get("status", "")
    names = [t["name"] for t in failing(run)]
    if names:
        shown = ", ".join(names[:5]) + (f", and {len(names) - 5} more" if len(names) > 5 else "")
        text += f" Failing: {shown}."
    if run.get("status") in ("timeout", "error", "no_tests") and run.get("message"):
        if run.get("structured"):
            text = run["message"] if not names else f"{text} {run['message']}"
        # else the message opens the text already (a timeout may name the test it stopped at)
    return text


def test_run_job(ws: Workspace, announcement: str):
    """The background job for "Run tests": no AI involved."""
    chat = ChatLog(ws.root)
    announced: list[bool] = []

    async def run(progress: Progress) -> Reply:
        if not announced:
            chat.append("system", announcement)
            announced.append(True)
        progress("Running the tests in Docker …")
        result = run_and_save(Workspace(ws.root))
        log_event(ws.root, AGENT_NAME, f"Ran the tests: {result.get('status')}")
        reply = Reply(AGENT_NAME, f"Test run: {run_summary(result)}")
        chat.append("assistant", reply.text, agent=reply.agent, context={"tab": "tests"})
        return reply

    return run


def _error_lines(log: str) -> str:
    """What went wrong without the traceback, which would show code (R4)."""
    lines = [line[1:].strip() for line in log.splitlines() if line.startswith("E  ")]
    return "\n".join(lines[:12])


def _failures(run: dict[str, Any]) -> list[str]:
    """Each failing test with its short error: no traceback, no code bodies (R4)."""
    found = []
    for test in failing(run):
        message = (test.get("message") or "").strip().split("\n")[0][:220]
        example = test.get("counterexample")
        smallest = f" (smallest failing input: {example})" if example else ""  # step 29
        found.append(f"{test['name']}: {message}{smallest}")
    if not found and not run.get("ok"):
        found.append(f"The run failed: {run.get('message')}\n{_error_lines(run.get('log', ''))}")
    elif any("collection failure" in f for f in found):
        found.append(_error_lines(run.get("log", "")))
    return found


def _try_run(folder: Path) -> tuple[dict[str, Any] | None, str | None]:
    try:
        return sandbox.run_tests(folder), None
    except sandbox.SandboxError as error:
        return None, str(error)


# ---------------------------------------------------------------- run


def _refusal(ws: Workspace) -> str | None:
    """R1 and R4: tests are built only from approved inputs, in the tests phase."""
    state = ws.refresh_status()
    if PHASES.index(state.phase) < PHASES.index("tests"):
        return "The tests phase hasn't started. Approve the code, then click ▶ Start tests."
    for artefact in ("requirements", "design", "code"):
        status = state.artefacts[artefact]
        if status != "approved":
            return (
                f"I write tests only from approved inputs, and {artefact} is {status} now. "
                f"Approve it first ({artefact.capitalize()} tab)."
            )
    return None


def _open_problems(
    folder: Path,
    requirements: RequirementsDoc,
    design: DesignModel,
    adapter: LanguageAdapter,
    ignored: set[str],
) -> list[str]:
    tests = read_tests(folder, design)
    syntax = adapter.extract_structure(folder / "tests").problems
    found = [*syntax, *adapter.test_mistakes(folder / "tests")]
    extra = adapter.extra_dependency_file()
    if extra and (folder / extra).is_file():
        problem = adapter.dependency_problem((folder / extra).read_text(errors="replace"))
        if problem:
            found.append(f"{extra}: {problem}")
    if read_structure(folder, design).supported:
        found += coverage_gaps(tests, requirements, design)
        found += traceability_problems(tests, requirements, design)
    found += _system_import_problems(folder, design)
    return [p for p in found if p not in ignored]


@dataclass
class _Mode:
    instructions: str
    tools: Callable[[list[list[str]]], list]
    problems: Callable[[], list[str]]
    try_run: Callable[[], tuple[dict[str, Any] | None, str | None]]
    action: str
    why: str


def _asking_for_properties(
    folder: Path,
    requirements: RequirementsDoc,
    design: DesignModel,
    adapter: LanguageAdapter,
    ignored: set[str],
) -> Callable[[], list[str]]:
    """Our checks, plus (step 29) each contract that states a rule for many inputs without a
    property-based test, asked for once per job: if it isn't added, the job goes on."""
    asked: set[str] = set()

    def problems() -> list[str]:
        found = _open_problems(folder, requirements, design, adapter, ignored)
        hint = adapter.property_hints()
        if not hint or not read_structure(folder, design).supported:
            return found
        gaps = [g for g in property_gaps(read_tests(folder, design), design) if g not in asked]
        asked.update(gaps)
        return found + [f"{g} {hint}" for g in gaps]

    return problems


def _tools(folder: Path, ws: Workspace, seen: list[list[str]]) -> list:
    runs: list[int] = []

    @function_tool
    def run_tests() -> str:
        """Run all tests in Docker. Lists each failing test with its error."""
        runs.append(1)
        if len(runs) > MAX_RUNS:
            return "Enough runs. Give your final answer now."
        result, problem = _try_run(folder)
        if result is None:
            return f"The tests can't run: {problem}"
        log_event(ws.root, AGENT_NAME, f"Ran the tests: {result.get('status')}")
        found = _failures(result)
        seen.append(found)
        if not found:
            return f"All {result.get('passed')} tests pass."
        return f"{result.get('passed')} passed. Failing:\n" + "\n".join(found)

    return [run_tests]


async def _write(
    ws: Workspace,
    folder: Path,
    requirements: RequirementsDoc,
    design: DesignModel,
    adapter: LanguageAdapter,
    prompt: str,
    progress: Progress,
    provider,
    ignored: set[str],
    mode: _Mode | None = None,
    mutant: mutation.Mutant | list[mutation.Mutant] | None = None,
) -> tuple[str, list[str], dict[str, Any] | None, str | None]:
    """The rounds in the proposal: last message, open problems, last run, why it couldn't run.
    mode: what differs for system tests (step 28); the unit and scenario tests' default.
    mutant: a surviving mutant the new tests must catch (step 35), or all of them at once."""
    checks = _asking_for_properties(folder, requirements, design, adapter, ignored)
    mode = mode or _Mode(
        INSTRUCTIONS,
        lambda seen: _tools(folder, ws, seen),
        _catching(folder, design, mutant, checks, progress) if mutant else checks,
        lambda: _try_run(folder),
        "Write the tests",
        "Derive tests from the requirements and design (P5)",
    )
    base = prompt
    message, problems, run, cannot_run = "", [], None, None
    told: list[str] = []  # the failures it was told about
    try:
        async with file_server(
            folder / "tests", write=True, virtual=VIRTUAL_TESTS, tools=FILE_TOOLS
        ) as files:
            sent_back = ""  # why the last round was sent back
            for number in range(1, MAX_ROUNDS + 1):
                seen: list[list[str]] = []
                ran_out = False
                # Step 44: each round sent back reasons one step more (step 42 without it).
                tier, failed = escalation.round_settings(number, MAX_ROUNDS)
                more_reasoning(ws.root, AGENT_NAME, tier, failed, sent_back)
                agent = make_agent(
                    AGENT_NAME,
                    mode.instructions,
                    tier,
                    tools=mode.tools(seen),
                    mcp_servers=[files],
                    failed=failed,
                )
                try:
                    result = await run_agent(
                        agent,
                        prompt,
                        ws.root,
                        action=mode.action,
                        why=mode.why,
                        provider=provider,
                        max_turns=MAX_TURNS,
                    )
                    message = str(result.final_output or "").strip()
                except MaxTurnsExceeded:
                    ran_out = True
                    log_event(ws.root, AGENT_NAME, "Ran out of steps; continuing")
                problems = mode.problems()
                run, cannot_run = None, None
                if not problems:
                    progress("Running the tests in Docker …")
                    run, cannot_run = mode.try_run()
                found = _failures(run) if run else []
                # It has seen these failures and kept the tests: they may be real bugs.
                judged = bool(found) and ((bool(seen) and seen[-1] == found) or found == told)
                # Out of steps with only failing tests left: more steps won't help, and
                # the Bug Fixer can see the code that this agent can't.
                if number == MAX_ROUNDS or (not problems and (not found or judged or ran_out)):
                    # Step 42: what our checks still find goes into the fix log (failing
                    # tests go to the Bug Fixer's ladder, not here).
                    fix_log.note_rounds(ws, AGENT_NAME, "check", problems, number,
                                        escalation.round_level(number, MAX_ROUNDS))  # fmt: skip
                    break
                progress("The Test Engineer fixes what the checks found …")
                sent_back = (
                    f"Our check found {len(problems)} problem(s) → sent back"
                    if problems
                    else f"{len(found)} test(s) fail → sent back"
                )
                if problems:
                    detail = "OUR CHECK FOUND (fix these):\n" + "\n".join(
                        f"- {p}" for p in problems
                    )
                else:
                    detail = (
                        "THESE TESTS FAIL. Fix a test only if the test itself is wrong. If it "
                        "correctly shows that the code breaks a criterion, keep it:\n"
                        + untrusted.framed(
                            ws.root, "\n".join(f"- {f}" for f in found), "the test run", AGENT_NAME
                        )  # fmt: skip
                    )
                    told = found
                tried = fix_log.short(ws, fix_log.keys_of("check", problems))
                prompt = (f"{base}\n\n{tried}" if tried else base) + (
                    f"\n\nTHE TEST FILES ARE ALREADY WRITTEN.\n{detail}"
                )
    except FileAccessError as error:
        raise LLMError(str(error)) from error
    return message, problems, run, cannot_run


STILL_PASS = "The tests still pass when "  # a surviving mutant, not a broken test


def _still_passes(mutant: mutation.Mutant) -> str:
    return (
        f"{STILL_PASS}{mutant.site.description} in {mutant.function}: add a test for "
        f"{', '.join(mutant.criteria)} that notices it (its exact values and limits)."
    )


def _catching(
    folder: Path,
    design: DesignModel,
    mutant: mutation.Mutant | list[mutation.Mutant],
    checks: Callable[[], list[str]],
    progress: Progress,
) -> Callable[[], list[str]]:
    """Our checks, then (step 35) whether the tests now catch the surviving mutant (or each
    of several, in one run). It runs only when everything else is in order, since each try
    runs the tests in Docker."""

    def problems() -> list[str]:
        found = checks()
        if found:
            return found
        if isinstance(mutant, list):
            progress(f"Checking whether the tests catch the {len(mutant)} mutants …")
            statuses = mutation.check_mutants(folder, design, mutant)
            return [_still_passes(m) for m in mutant if statuses.get(m.id) == "survived"]
        progress(f"Checking whether the tests catch {mutant.id} …")
        if mutation.check_mutant(folder, design, mutant) == "survived":
            return [_still_passes(mutant)]
        return []

    return problems


async def run_test_engineer(
    ws: Workspace,
    progress: Progress,
    *,
    developer_message: str | None = None,
    element: str | None = None,
    mutant: mutation.Mutant | None = None,
    mutants: list[mutation.Mutant] | None = None,
    provider=None,
) -> Reply:
    """One job of the Test Engineer. Returns the reply for the chat.
    mutants: all surviving mutants at once, in one proposal (from the Tests tab)."""
    ws = Workspace(ws.root)  # the page's cached status can be old, above all on a Retry
    refusal = _refusal(ws)
    if refusal:
        return Reply(AGENT_NAME, refusal)
    requirements, design = ws.read_requirements(), ws.read_design()
    adapter = adapter_for(design.tech_stack.language)
    code = read_structure(ws.root, design)
    first = not ws.files_of("tests")
    existing = [f"{t.name} (verifies {', '.join(t.verifies)})" for t in read_tests(ws.root, design)]
    ignored = set() if first else set(_open_problems(ws.root, requirements, design, adapter, set()))
    prompt = build_input(requirements, design, code, adapter, developer_message, element, existing)
    summary = " ".join((developer_message or "from the requirements and design").split())
    if mutant is not None:  # the developer message is long; the label names the mutant
        summary = f"a test that catches {mutant.id} ({mutant.function})"
    if mutants:
        summary = f"tests that catch {len(mutants)} surviving mutants"
    proposal = ws.start_proposal(f"Tests: {title(summary)}")
    (proposal.path / "tests").mkdir(exist_ok=True)
    progress("The Test Engineer reads the requirements and the design …")
    try:
        message, problems, run, cannot_run = await _write(
            ws, proposal.path, requirements, design, adapter, prompt, progress, provider,
            ignored, mutant=mutants or mutant,
        )  # fmt: skip
        changed = ws.proposal_files(proposal.id)
        if mutant is not None and changed:
            refusal = _mutant_refusal(ws, proposal.path, design, mutant, run)
            if refusal:
                ws.discard_proposal(proposal.id)
                return Reply(AGENT_NAME, refusal)
        caught_note = ""
        if mutants and changed:
            # A mutant that survives every round doesn't stop the others' tests: the run
            # waits only for our other checks.
            problems = [p for p in problems if not p.startswith(STILL_PASS)]
            if run is None and not problems:
                progress("Running the tests in Docker …")
                run, cannot_run = _try_run(proposal.path)
            refusal, caught_note = _mutants_outcome(
                ws, proposal.path, design, mutants, run, problems=problems, cannot_run=cannot_run
            )
            if refusal:
                ws.discard_proposal(proposal.id)
                return Reply(AGENT_NAME, refusal)
    except BaseException:
        ws.discard_proposal(proposal.id)  # no half-written tests stay behind
        raise
    written = [f for f in changed if f.startswith("tests/") and not f.endswith(".txt")]
    if first and not written:
        ws.discard_proposal(proposal.id)
        raise LLMError("The Test Engineer wrote no tests. Please try again.")
    if not changed:
        ws.discard_proposal(proposal.id)
        usable = message and not no_message(message)
        return Reply(AGENT_NAME, message if usable else "No test needed to change.")

    count = len(read_tests(proposal.path, design))
    text = f"{message}\n\n" if not no_message(message) else ""
    weak = [] if first else test_weakening.weakened(ws.root, proposal.path, changed, design)
    if weak:  # step 50 (K3): said above everything else, as above the diff
        log_event(ws.root, AGENT_NAME, f"The proposal weakens {len(weak)} test(s)")
        text = f"{test_weakening.warning(weak)}\n\n{text}"
    if caught_note:
        text += f"{caught_note}\n\n"
    if problems:
        shown = "\n".join(f"- {p}" for p in problems[:5])
        more = f"\n- … and {len(problems) - 5} more" if len(problems) > 5 else ""
        text += f"Still open:\n{shown}{more}\n\n"
    if cannot_run:
        text += f"The tests couldn't run: {cannot_run}\n\n"
    if first:
        ws.accept_proposal(proposal.id, "First draft of the tests")
        result = ""
        if run is not None:
            result = f" Test run: {run_summary(save_run(Workspace(ws.root), run))}"
        return Reply(
            AGENT_NAME,
            f"{text}I wrote {f'{count} test(s)' if count else 'the tests'} from the "
            f"requirements and the design.{result}\n\n"
            "See the results in the Tests tab.",
        )
    result = f" In the proposal: {run_summary(run)}" if run is not None else ""
    return Reply(
        AGENT_NAME,
        f"{text}I've proposed this change.{result} Review the diff under "
        '"Proposed changes" in the Tests tab and accept or discard it.',
    )


def _mutant_refusal(
    ws: Workspace,
    folder: Path,
    design: DesignModel,
    mutant: mutation.Mutant,
    run: dict[str, Any] | None,
) -> str | None:
    """A test for a surviving mutant is shown only if it passes on the real code and fails
    on the mutant (step 35); otherwise why not."""
    before = {f"{t.get('file')}::{t['name']}" for t in failing(last_run(ws))}
    new_failures = [
        f"{t.get('file')}::{t['name']}" for t in failing(run)
        if f"{t.get('file')}::{t['name']}" not in before
    ] if run else []  # fmt: skip
    if run is None or new_failures:
        shown = ", ".join(n.split("::")[-1] for n in new_failures[:3])
        return (
            f"The new tests don't pass on the code as it is{f' ({shown})' if shown else ''}, "
            "so nothing is proposed. If the code breaks the criterion, use Explain & propose "
            "fix in the Tests tab."
        )
    status = mutation.check_mutant(folder, design, mutant)
    if status not in mutation.CAUGHT:
        return (
            f"The new tests still pass when {mutant.site.description} in {mutant.function}, "
            f"so they don't catch {mutant.id}, and nothing is proposed. Some changes can't be "
            "noticed from outside (the code does the same either way); then it can be left."
        )
    return None


def _mutants_outcome(
    ws: Workspace,
    folder: Path,
    design: DesignModel,
    mutants: list[mutation.Mutant],
    run: dict[str, Any] | None,
    *,
    problems: list[str] | None = None,
    cannot_run: str | None = None,
) -> tuple[str | None, str]:
    """Tests for several surviving mutants are proposed if they pass on the real code and
    catch at least one of them: (why not, or None; which they catch and which they don't)."""
    if run is None and (problems or cannot_run):
        # Not run at all: found in the review of PR #16, the reply said the tests failed on
        # the code, when our checks had found problems (or Docker couldn't run them).
        why = (
            "our checks still find problems in them:\n" + "\n".join(f"- {p}" for p in problems[:5])
            if problems
            else f"they couldn't run: {cannot_run}"
        )
        return (
            f"Whether the new tests catch the mutants couldn't be checked, because {why}\n\n"
            "So nothing is proposed. Try again, or write the tests for one mutant at a time."
        ), ""
    before = {f"{t.get('file')}::{t['name']}" for t in failing(last_run(ws))}
    new_failures = [
        f"{t.get('file')}::{t['name']}" for t in failing(run)
        if f"{t.get('file')}::{t['name']}" not in before
    ] if run else []  # fmt: skip
    if run is None or new_failures:
        shown = ", ".join(n.split("::")[-1] for n in new_failures[:3])
        return (
            f"The new tests don't pass on the code as it is{f' ({shown})' if shown else ''}, "
            "so nothing is proposed. If the code breaks a criterion, use Explain & propose "
            "fix in the Tests tab."
        ), ""
    statuses = mutation.check_mutants(folder, design, mutants)
    caught = [m for m in mutants if statuses.get(m.id) in mutation.CAUGHT]
    if not caught:
        return (
            f"The new tests still pass on all {len(mutants)} mutants, so they don't catch any "
            "of them, and nothing is proposed. Some changes can't be noticed from outside "
            "(the code does the same either way); then they can be left."
        ), ""
    missed = [m for m in mutants if m not in caught]
    note = (
        f"The new tests catch {len(caught)} of the {len(mutants)} mutants "
        f"({', '.join(m.id for m in caught)})."
    )
    if missed:
        note += (
            f" Not caught: {', '.join(f'{m.id} ({m.function})' for m in missed)}. Some "
            "changes can't be noticed from outside (the code does the same either way)."
        )
    return None, note


# ---------------------------------------------------------------- explain mode


def _tests_for(ws: Workspace, element: str | None, message: str = "") -> str:
    design = ws.read_design()
    adapter = adapter_for(design.tech_stack.language) if design else None
    extensions = (adapter.test_extensions or adapter.file_extensions) if adapter else (".py",)
    files = [f for f in ws.files_of("tests") if f.endswith(tuple(extensions))]
    if element and element.startswith("test:"):
        path = element.removeprefix("test:").split("::", 1)[0]
        files = [path] if path in files else files
    named = set(re.findall(r"\btest_\w+", message))
    if named:
        # F11 (2026-12-10 run): the file with the test the question names came after the
        # size limit, so the answer guessed. The files that name it come first.
        def names_one(path: str) -> bool:
            try:
                return any(name in ws.read_file(path) for name in named)
            except (OSError, UnicodeDecodeError):
                return False

        files = sorted(files, key=lambda path: not names_one(path))
    parts, size = [], 0
    for path in files:
        try:
            text = ws.read_file(path)
        except (OSError, UnicodeDecodeError):
            continue
        if size + len(text) > MAX_TEST_CHARS:
            parts.append(f"(… {path} and later files left out)")
            break
        size += len(text)
        parts.append(f"--- {path}\n{text}")
    return "\n".join(parts)


async def explain(
    ws: Workspace,
    progress: Progress,
    message: str,
    *,
    element: str | None = None,
    tab: str | None = "tests",
    provider=None,
) -> Reply:
    """Questions about the tests, read-only, with the discussion in the Tests tab."""
    design, requirements = ws.read_design(), ws.read_requirements()
    if design is None or requirements is None or not ws.files_of("tests"):
        return Reply(AGENT_NAME, "There are no tests yet to explain.")
    run = last_run(ws)
    parts = [
        f"REQUIREMENTS:\n{_requirements_text(requirements)}",
        f"THE TESTS:\n{_tests_for(ws, element, message)}",
        "LAST TEST RUN:\n" + (_run_for_prompt(run) if run else "(none yet)"),
    ]
    from app.core import system_tests

    system_run = system_tests.last_run(ws)
    if system_run and system_run.get("tests"):
        # F11 (2026-12-10 run): a question about a system test got "it doesn't appear in
        # the LAST TEST RUN", which holds only the unit tests.
        parts.append(
            "LAST SYSTEM TEST RUN (tests/system/, against the deployment):\n"
            + _run_for_prompt(system_run)
        )
    chat = discussion(ws.root, tab, message)
    if chat:
        lines = "\n".join(f"{who}: {text}" for who, text in chat)
        parts.append(f"RECENT CHAT (oldest first):\n{lines}")
    if element:
        parts.append(f"THE DEVELOPER SELECTED THIS ELEMENT: {element}")
    parts.append(f"THE QUESTION:\n{message}")
    prompt = "\n\n".join(parts)
    progress("The Test Engineer reads the tests …")
    agent = make_agent(AGENT_NAME, EXPLAIN_INSTRUCTIONS, "working", output_type=TestExplanation)
    known = known_ids(requirements, design)
    answer, invented = "", []
    for _ in range(3):
        result = await run_agent(
            agent,
            prompt,
            ws.root,
            action="Explain the tests",
            why="The developer asked about the tests (P5)",
            provider=provider,
        )
        answer = result.final_output.answer.strip()
        if not_an_answer(answer):
            prompt += "\n\nIMPORTANT: write the actual answer in 'answer'."
            continue
        pattern = r"\b(?:REQ-\d+(?:-AC\d+)?|UC-\d+|SC-\d+|ACT-\d+)\b"
        invented = sorted(set(re.findall(pattern, answer)) - known)
        if not invented:
            return Reply(AGENT_NAME, answer)
        prompt += f"\n\nIMPORTANT: {', '.join(invented)} don't exist. Cite only real IDs."
    if not_an_answer(answer):
        raise LLMError("The Test Engineer didn't give an answer. Please ask again.")
    return Reply(AGENT_NAME, f"{answer}\n\n(Note: {', '.join(invented)} don't exist.)")


def _run_for_prompt(run: dict[str, Any]) -> str:
    lines = [f"{t['name']}: {t['status']}" for t in run.get("tests", [])]
    for test in failing(run):
        lines.append(f"{test['name']} error: {(test.get('message') or '')[:220]}")
    return "\n".join(lines) or str(run.get("message"))


# ---------------------------------------------------------------- job


def test_engineer_job(ws: Workspace, announcement: str, **kwargs: Any):
    """A background job for the UI buttons: announces itself (R7), runs the agent."""
    chat = ChatLog(ws.root)
    announced: list[bool] = []

    async def run(progress: Progress) -> Reply:
        if not announced:
            chat.append("system", announcement)
            announced.append(True)
        reply = await run_test_engineer(ws, progress, **kwargs)
        chat.append("assistant", reply.text, agent=reply.agent, context={"tab": "tests"})
        return reply

    return run


# ---------------------------------------------------------------- system tests (step 28)

SYSTEM_RUNS = 2  # each run starts the whole deployment

SYSTEM_INSTRUCTIONS = f"""\
You are the Test Engineer in a software engineering environment. Now you write SYSTEM
tests: they use the deployed software from outside, the way a user or another program
does, with HTTP requests to its routes. They never import the code (it isn't there when
they run) and never open its database.

Rules:
- At least one system test per use case: its main flow through the routes, checking what
  the user gets back (the status, and the page's or answer's content). Add a scenario's
  error case where the requirements say what must happen.
- Write the files in {VIRTUAL_TESTS}/system/ (Python: test_system_uc03.py; JavaScript or
  TypeScript: uc03.system.test.js). Name tests test_system_<use case>_<what>.
- Each test starts with a docstring (or a comment for JavaScript) naming what it
  verifies, for example "Verifies: UC-03, SC-01, REQ-003-AC1". Use only IDs from the input.
- The address of the software is in the environment variables listed under INTERFACE.
- One deployment serves the whole run and keeps its data: a test creates what it needs
  with unique values (add a random suffix), never assumes an empty database or fixed IDs,
  and reads IDs from the answers.
- Take expected values from the acceptance criteria. Never weaken an expectation to get a
  pass: a failing system test can show a real bug.
- Never write temporary or diagnostic tests.

Tools:
1. write_file: write the test files.
2. run_system_tests, if it is available: starts the deployment and runs them (slow; you
   have {SYSTEM_RUNS} runs). If a test fails, decide why as for any test: fix your test
   only if the test is wrong.
3. Then answer in a few sentences: what you tested, and any test you believe shows a
   real bug.
"""


BROWSER_INSTRUCTIONS = f"""\
You are the Test Engineer in a software engineering environment. Now you write BROWSER
tests: they open the deployed software's pages in a real browser (Chromium) and use them
like a user: fill in forms, click buttons, read what the page shows. They never import the
code (it isn't there when they run).

Rules:
- Python with pytest and Playwright's sync API, whatever language the software is written
  in: `from playwright.sync_api import Page, expect` and `def test_browser_uc01_x(page:
  Page):` (the page fixture is there).
- The address is in os.environ["SYSTEM_BASE_URL"] (more under INTERFACE): page.goto(BASE +
  "/").
- Find what a user sees: page.get_by_label("Title").fill(...), page.get_by_role("button",
  name="Create").click(), expect(page.get_by_text("...")).to_be_visible(). Take the labels,
  field names, and button texts from PAGES. Never time.sleep: expect waits by itself.
- One test per use case that has a page: its main flow, checking what the page shows
  afterwards. Add an error case where the requirements say what the page must show.
- Write the files in {VIRTUAL_TESTS}/browser/ (test_browser_uc03.py). Name tests
  test_browser_<use case>_<what>.
- Each test starts with a docstring naming what it verifies, for example "Verifies: UC-03,
  REQ-003-AC1". Use only IDs from the input.
- One deployment serves the whole run and keeps its data: a test creates what it needs
  with unique values (add a random suffix) and never assumes an empty page.
- Take expected values from the acceptance criteria. Never weaken an expectation to get a
  pass: a failing browser test can show a real bug.

Tools:
1. write_file: write the test files.
2. run_system_tests: starts the deployment and runs the system and browser tests (slow;
   you have {SYSTEM_RUNS} runs). If a test fails, fix your test only if the test is wrong.
3. Then answer in a few sentences: what you tested, and any test you believe shows a
   real bug.
"""


def build_browser_input(
    requirements: RequirementsDoc,
    design: DesignModel,
    targets: list[tuple[str, int]],
    pages: list[dict[str, Any]],
    message: str | None = None,
    existing: list[str] | None = None,
    settings: list[str] | None = None,
) -> str:
    """Step 39: what a user of the pages knows: the requirements, the use cases, the pages
    as the browser gets them (their forms, labels, and buttons), and the deployment's
    settings (step 50)."""
    behaviour = design.model_dump(
        by_alias=True, mode="json", exclude_none=True,
        include={"actors", "use_cases", "scenarios"},
    )  # fmt: skip
    lines = [f"{sandbox.system_variable(s)} = http://{s}:{p}" for s, p in targets]
    lines[0] += "  (also SYSTEM_BASE_URL)"
    shown = [p for p in pages if p.get("status")]
    parts = [
        f"REQUIREMENTS:\n{_requirements_text(requirements)}",
        f"USE CASES AND SCENARIOS:\n{json.dumps(behaviour, indent=1)}",
        "INTERFACE (environment variables):\n" + "\n".join(lines),
        "PAGES OF THE RUNNING SOFTWARE (GET, as the browser gets them):\n"
        + ("\n\n".join(f"GET {p['url']} -> {p['status']} {p.get('type', '')}\n"
                        f"{p.get('body', '')}" for p in shown) or "(none could be opened)"),
    ]  # fmt: skip
    if settings:
        parts.append(_settings_part(settings))
    if existing:
        parts.append("BROWSER TESTS THAT EXIST:\n" + "\n".join(existing))
    if message:
        parts.append(f"REQUEST FROM THE DEVELOPER (add or change only what it needs):\n{message}")
    else:
        parts.append("YOUR TASK:\nWrite the browser tests.")
    return "\n\n".join(parts)


def _browser_problems(
    folder: Path, requirements: RequirementsDoc, design: DesignModel
) -> list[str]:
    from app.core import system_tests

    tests = [t for t in read_tests(folder, design) if system_tests.is_browser(t)]
    python = adapter_for("python")
    found = list(python.extract_structure(folder / system_tests.BROWSER_DIR).problems)
    if not tests:
        found.append(f"Write at least one browser test in {VIRTUAL_TESTS}/browser/.")
    found += traceability_problems(tests, requirements, design)
    structure = read_structure(folder, design)
    modules = {Path(c.file).stem for c in structure.classes}
    modules |= {Path(f.file).stem for f in structure.functions}
    for path in sorted((folder / system_tests.BROWSER_DIR).rglob("*.py")):
        for module in system_tests.imports_the_code(path, modules):
            found.append(
                f"{path.relative_to(folder).as_posix()} imports {module} from the code: a "
                "browser test only uses the pages."
            )
    return found


def browser_refusal(ws: Workspace, waiting: bool = True) -> str | None:
    """Why browser tests can't be written now."""
    from app.core import system_tests

    refusal = _refusal(ws)
    if refusal:
        return refusal
    from app.core.diagram_check import serves_pages

    design = ws.read_design()
    if design is not None and not serves_pages(design):
        # Found in the 2026-12-10 run: "Write browser tests" was offered for a REST API.
        return (
            f"Browser tests need a web page, and this program has none (its interface: "
            f"{design.tech_stack.interface or 'not named'}). The system tests call it directly."
        )
    if not system_interface(ws.root):
        return "Browser tests need a deployment with a web page: write the deployment first."
    if waiting and system_tests.waiting_proposal(ws):
        return (
            "A proposed change to the system tests is waiting in the Tests tab: accept or "
            "discard it first."
        )
    return None


def system_interface(folder: Path) -> list[tuple[str, int]]:
    """The deployment's web services and ports, found as a run finds them (step 26): the
    smoke test's page first, then the compose file's ports. Empty without a deployment.
    (Seen live: an older deployment without smoke labels ran, but had no system tests.)"""
    from app.services import run

    return [(t.service, t.port) for t in run.plan(Path(folder))["targets"]]


_VARIABLE = re.compile(r"\$\{(\w+)(?::?-([^}]*))?\}|\$(\w+)")


def deployment_settings(folder: Path) -> list[str]:
    """Step 50 (K4): the settings the deployment runs with in a system test run: the values
    of config.example (the run's settings file), and each service's environment in the
    compose file with them filled in. Found on the medium showcase: without them the Test
    Engineer guessed the admin's login in 306 places (7 of 84 tests passed; 66 after a
    two-line edit that used config.example's values)."""
    from app.core.deploy_check import read_compose

    values = dict(sandbox.config_keys(folder))

    def filled(text: str) -> str:
        def one(match: re.Match[str]) -> str:
            key = match.group(1) or match.group(3)
            return values.get(key) or match.group(2) or ""

        return _VARIABLE.sub(one, text)

    lines = [f"config.example: {key}={value}" for key, value in values.items()]
    services = (read_compose(folder) or {}).get("services") or {}
    for name, service in services.items():
        environment = service.get("environment") if isinstance(service, dict) else None
        if isinstance(environment, dict):
            pairs = [(str(k), "" if v is None else str(v)) for k, v in environment.items()]
        elif isinstance(environment, list):
            pairs = [(str(e).partition("=")[0], str(e).partition("=")[2]) for e in environment]
        else:
            continue
        lines += [f"service {name}: {key}={filled(value)}" for key, value in pairs]
    return lines


def _settings_part(settings: list[str]) -> str:
    return (
        "DEPLOYMENT SETTINGS (the deployment runs with these during the system tests: take "
        "logins, passwords, and other configured values from here, never guess them):\n"
        + "\n".join(settings)
    )


def _endpoints_part(design: DesignModel) -> str:
    """The API contract (step 37): one system test per endpoint, one per documented error."""
    lines = []
    for e in design.endpoints:
        fields = ", ".join(f"{p.name}: {p.type}" for p in e.request) or "none"
        lines.append(f"{e.id} {e.route}: {e.summary} (fields: {fields}; answers: {e.response})")
        lines += [f"  error {error}" for error in e.errors]
    return (
        "ENDPOINTS (the API contract). Write at least one test per endpoint and one per "
        "documented error, and tag each with the endpoint's ID too (Verifies: API-01, "
        "UC-02):\n" + "\n".join(lines)
    )


def build_system_input(
    requirements: RequirementsDoc,
    design: DesignModel,
    code: CodeStructure,
    adapter: LanguageAdapter,
    targets: list[tuple[str, int]],
    message: str | None = None,
    existing: list[str] | None = None,
    pages: list[dict[str, Any]] | None = None,
    settings: list[str] | None = None,
) -> str:
    """Requirements, the use cases and scenarios, and the interface: routes, addresses, the
    deployment's settings, and (with a deployment) the pages it shows. No signatures: a
    system test only sees what a user sees (R4)."""
    behaviour = design.model_dump(
        by_alias=True, mode="json", exclude_none=True,
        include={"tech_stack", "actors", "use_cases", "scenarios", "activities"},
    )  # fmt: skip
    if targets:
        lines = [f"{sandbox.system_variable(s)} = http://{s}:{p}" for s, p in targets]
        lines[0] += "  (also SYSTEM_BASE_URL)"
    else:
        lines = ["SYSTEM_BASE_URL = the web service's address (http://host:port, no slash)"]
    parts = [
        f"REQUIREMENTS:\n{_requirements_text(requirements)}",
        f"USE CASES, SCENARIOS, ACTIVITIES:\n{json.dumps(behaviour, indent=1)}",
        "ROUTES:\n" + "\n".join(code.routes),
        "INTERFACE (environment variables):\n" + "\n".join(lines),
        f"LANGUAGE RULES:\n{adapter.system_test_hints()}",
    ]
    if settings:  # step 50; without a deployment the prompt stays as it was
        parts.insert(-1, _settings_part(settings))
    if design.endpoints:  # step 37; a design without a contract keeps its prompt as it was
        parts.insert(3, _endpoints_part(design))
    shown = [p for p in pages or [] if p.get("status")]
    if shown:
        parts.append(
            "PAGES OF THE RUNNING SOFTWARE (GET, as a browser sees them; use the forms' field "
            "names):\n"
            + "\n\n".join(
                f"GET {p['url']} -> {p['status']} {p.get('type', '')}\n{p.get('body', '')}"
                for p in shown
            )
        )
    if existing:
        parts.append("SYSTEM TESTS THAT EXIST:\n" + "\n".join(existing))
    if message:
        parts.append(f"REQUEST FROM THE DEVELOPER (add or change only what it needs):\n{message}")
    else:
        parts.append("YOUR TASK:\nWrite the system tests.")
    return "\n\n".join(parts)


def _system_problems(
    folder: Path, requirements: RequirementsDoc, design: DesignModel, adapter: LanguageAdapter
) -> list[str]:
    from app.core import system_tests

    tests = [t for t in read_tests(folder, design) if system_tests.is_system(t)]
    found = list(adapter.extract_structure(folder / system_tests.SYSTEM_DIR).problems)
    found += [p for p in traceability_problems(tests, requirements, design)]
    found += system_tests.written_gaps_in(tests, design)
    return found + _system_import_problems(folder, design)


def _system_import_problems(folder: Path, design: DesignModel) -> list[str]:
    """tests/system must run on its own: no code, nothing from outside it. Checked for the
    unit tests' proposals too: they can change tests/system (a change plan's tests step
    made it import ../color.js, and no system test could load any more)."""
    from app.core import system_tests

    structure = read_structure(folder, design)
    modules = {Path(c.file).stem for c in structure.classes}
    modules |= {Path(f.file).stem for f in structure.functions}
    return system_tests.import_problems(folder, modules)


def _try_system_run(
    folder: Path, targets: list[tuple[str, int]]
) -> tuple[dict[str, Any] | None, str | None]:
    if not targets:
        return None, None  # no deployment yet (P5): they run from P6 on
    try:
        return sandbox.run_system_tests(folder, targets), None
    except sandbox.SandboxError as error:
        return None, str(error)


def _system_tools(folder: Path, ws: Workspace, seen: list[list[str]], targets) -> list:
    if not targets:
        return []
    runs: list[int] = []

    @function_tool
    def run_system_tests() -> str:
        """Start the deployment and run the system tests. Lists each failing test."""
        runs.append(1)
        if len(runs) > SYSTEM_RUNS:
            return "Enough runs. Give your final answer now."
        result, problem = _try_system_run(folder, targets)
        if result is None:
            return f"The system tests can't run: {problem}"
        log_event(ws.root, AGENT_NAME, f"Ran the system tests: {result.get('status')}")
        found = _failures(result)
        seen.append(found)
        if not found:
            return f"All {result.get('passed')} system tests pass."
        return f"{result.get('passed')} passed. Failing:\n" + "\n".join(found)

    return [run_system_tests]


def _pages(folder: Path, code: CodeStructure, targets) -> list[dict[str, Any]]:
    """The GET routes without parameters (at most 6), and "/". Seen live: knowing only
    "GET /search", the agent sent ?q= while the form's field is "query"."""
    from app.services import run

    paths = ["/"]
    for route in code.routes:
        match = re.match(r"GET\s+(/\S*)", route)
        if match and not re.search(r"[<{:]", match.group(1)) and match.group(1) not in paths:
            paths.append(match.group(1))
    try:
        return sandbox.fetch_pages(folder, targets[:2], paths[:6], run.plan(folder)["services"])
    except sandbox.SandboxError:
        return []  # without the pages, the routes still say what to call


TEST_FILE = re.compile(r"^(test_.*\.py|.*_test\.py|.*\.(test|spec)\.[cm]?[jt]sx?)$")


def _remove_testless_files(folder: Path, design: DesignModel) -> None:
    """A test file left without a test (seen live: a diagnostic test emptied out, as the
    file tools can't delete) is removed; helper modules stay. Only a file the language
    reads tests from: found in the large end-to-end test, the .js system tests of a
    TypeScript project weren't read, so all eleven were removed as "test-less"."""
    from app.core import system_tests

    adapter = adapter_for(design.tech_stack.language)
    readable = adapter.test_extensions or adapter.file_extensions
    keep = {t.file for t in read_tests(folder, design)}
    for path in (folder / system_tests.SYSTEM_DIR).rglob("*"):
        relative = path.relative_to(folder).as_posix()
        if (
            path.is_file()
            and path.suffix in readable
            and TEST_FILE.match(path.name)
            and relative not in keep
        ):
            path.unlink()


def system_refusal(ws: Workspace, waiting: bool = True) -> str | None:
    """Why system tests can't be written now. waiting: also because of a proposal for them
    (not while a job runs: it may be the one the job is writing)."""
    from app.core import system_tests

    refusal = _refusal(ws)
    if refusal:
        return refusal
    design = ws.read_design()
    adapter = adapter_for(design.tech_stack.language)
    if adapter.system_test_command() is None:
        return f"System tests aren't available for {design.tech_stack.language} yet."
    if not read_structure(ws.root, design).routes and not system_interface(ws.root):
        return (
            "The code has no web routes, so there's nothing to reach from outside. A command "
            "line program is checked by the smoke test."
        )
    if waiting and system_tests.waiting_proposal(ws):
        return (
            "A proposed change to the system tests is waiting in the Tests tab: accept or "
            "discard it first, then run them again."
        )
    return None


async def run_system_test_engineer(
    ws: Workspace,
    progress: Progress,
    *,
    developer_message: str | None = None,
    provider=None,
    browser: bool = False,
) -> Reply:
    """The Test Engineer writes system tests (step 28), or browser tests (step 39: its own
    mode, on request). Accepted directly while the tests are a draft; a proposal to review
    once they are approved."""
    from app.core import system_tests

    ws = Workspace(ws.root)
    refusal = browser_refusal(ws) if browser else system_refusal(ws)
    if refusal:
        return Reply(AGENT_NAME, refusal)
    requirements, design = ws.read_requirements(), ws.read_design()
    adapter = adapter_for(design.tech_stack.language)
    code = read_structure(ws.root, design)
    targets = system_interface(ws.root)
    kind = system_tests.is_browser if browser else (lambda t: not system_tests.is_browser(t))
    existing = [f"{t.name} (verifies {', '.join(t.verifies)})"
                for t in system_tests.tests_of(ws, design) if kind(t)]  # fmt: skip
    pages = []
    if targets:
        progress("Opening the pages of the running software …")
        pages = _pages(ws.root, code, targets)
    settings = deployment_settings(ws.root) if targets else []
    if browser:
        prompt = build_browser_input(
            requirements, design, targets, pages, developer_message, existing, settings
        )
    else:
        prompt = build_system_input(
            requirements,
            design,
            code,
            adapter,
            targets,
            developer_message,
            existing,
            pages,
            settings,
        )
    summary = " ".join((developer_message or "for every use case").split())
    label = f"{system_tests.PROPOSAL_LABEL} {'browser tests ' if browser else ''}{title(summary)}"
    proposal = ws.start_proposal(label)
    folder = proposal.path
    tests_dir = system_tests.BROWSER_DIR if browser else system_tests.SYSTEM_DIR
    (folder / tests_dir).mkdir(parents=True, exist_ok=True)
    if browser:
        mode = _Mode(
            BROWSER_INSTRUCTIONS,
            lambda seen: _system_tools(folder, ws, seen, targets),
            lambda: _browser_problems(folder, requirements, design),
            lambda: _try_system_run(folder, targets),
            "Write the browser tests",
            "Test the deployed pages in a browser (step 39)",
        )
    else:
        mode = _Mode(
            SYSTEM_INSTRUCTIONS,
            lambda seen: _system_tools(folder, ws, seen, targets),
            lambda: _system_problems(folder, requirements, design, adapter),
            lambda: _try_system_run(folder, targets),
            "Write the system tests",
            "Test the deployed software from outside (step 28)",
        )
    what = "browser tests" if browser else "system tests"
    progress(f"The Test Engineer writes {what} …")
    try:
        message, problems, run, cannot_run = await _write(
            ws, folder, requirements, design, adapter, prompt, progress, provider, set(), mode
        )
        if not browser:
            _remove_testless_files(folder, design)
        changed = ws.proposal_files(proposal.id)
    except BaseException:
        ws.discard_proposal(proposal.id)
        raise
    if not [f for f in changed if system_tests.is_system(f)]:
        ws.discard_proposal(proposal.id)
        usable = message and not no_message(message)
        return Reply(AGENT_NAME, message if usable else f"No {what[:-1]} needed to change.")
    text = f"{message}\n\n" if not no_message(message) else ""
    weak = test_weakening.weakened(ws.root, folder, changed, design)
    if weak:  # step 50 (K3)
        log_event(ws.root, AGENT_NAME, f"The proposal weakens {len(weak)} test(s)")
        text = f"{test_weakening.warning(weak)}\n\n{text}"
    if problems:
        shown = "\n".join(f"- {p}" for p in problems[:5])
        text += f"Still open:\n{shown}\n\n"
    if cannot_run:
        text += f"The {what} couldn't run: {cannot_run}\n\n"
    result = f" System test run: {run_summary(run)}" if run is not None else ""
    # A draft is taken over directly, but not one that weakens tests: the developer
    # decides that, with the warning above the diff (step 50).
    if ws.load_state().artefacts["tests"] != "approved" and not weak:
        ws.accept_proposal(proposal.id, what.capitalize())
        if run is not None:
            system_tests.save_run(Workspace(ws.root), run)
        later = "" if targets else " They run against the deployment from P6 on."
        return Reply(AGENT_NAME, f"{text}I wrote the {what}.{result}{later}")
    if run is not None:
        system_tests.keep_for_proposal(ws, proposal.id, run)
    return Reply(
        AGENT_NAME,
        f"{text}I've proposed {what}.{result} Review the diff under \"Proposed "
        'changes" in the Tests tab and accept or discard it.',
    )


def system_test_job(ws: Workspace, announcement: str, **kwargs: Any):
    chat = ChatLog(ws.root)
    announced: list[bool] = []

    async def run(progress: Progress) -> Reply:
        if not announced:
            chat.append("system", announcement)
            announced.append(True)
        reply = await run_system_test_engineer(ws, progress, **kwargs)
        chat.append("assistant", reply.text, agent=reply.agent, context={"tab": "tests"})
        return reply

    return run


def run_system_and_save(ws: Workspace) -> dict[str, Any]:
    """ "Run system tests": no AI. Starts the deployment, runs tests/system, keeps the result."""
    from app.core import system_tests
    from app.services import run

    try:
        result = sandbox.run_system_tests(
            ws.root, system_interface(ws.root), services=run.plan(ws.root)["services"]
        )
    except sandbox.SandboxError as error:
        raise LLMError(str(error)) from error
    return system_tests.save_run(ws, result)


def system_run_job(ws: Workspace, announcement: str):
    chat = ChatLog(ws.root)
    announced: list[bool] = []

    async def run(progress: Progress) -> Reply:
        if not announced:
            chat.append("system", announcement)
            announced.append(True)
        progress("Starting the deployment and running the system tests in Docker …")
        result = run_system_and_save(Workspace(ws.root))
        log_event(ws.root, AGENT_NAME, f"Ran the system tests: {result.get('status')}")
        reply = Reply(AGENT_NAME, f"System test run: {run_summary(result)}")
        chat.append("assistant", reply.text, agent=reply.agent, context={"tab": "deployment"})
        return reply

    return run
