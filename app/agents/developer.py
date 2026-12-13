"""P4 — the Developer (step 13).

Writes the code from the approved design. It sees the design, the decisions, and the
language's file layout: never the initial description, the requirement texts, or the
chat (R4). Only the current request reaches it.

Flow:
    first code: works in a proposal, which is accepted automatically as the draft (R5).
    changes:    a proposal with a diff, which the developer accepts or discards.
    both:       our structure check runs after each round. What's left after the last
                round is shown in the Code tab (R8), and blocks the approval until it
                is fixed or the developer accepts it.
    explain:    "why is this method implemented like this?", read-only.
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path
from typing import Any

from agents import function_tool
from agents.exceptions import MaxTurnsExceeded
from pydantic import BaseModel, Field

from app.core import code_quality, escalation, fix_log
from app.core.chat import ChatLog, Reply, no_message, not_an_answer, title
from app.core.jobs import Progress
from app.core.llm import LLMError, log_event, make_agent, more_reasoning, run_agent
from app.core.phases import PHASES
from app.core.schemas import DecisionLog, DesignModel
from app.core.structure_check import (
    Difference,
    accepted_keys,
    check_folder,
    difference_key,
    expected_tags,
    read_structure,
    tag_choices,
)
from app.core.workspace import Workspace, render_decisions
from app.languages import adapter_for
from app.languages.base import LanguageAdapter
from app.languages.generic import UnknownToolchain
from app.languages.quality import Finding
from app.tools import sandbox
from app.tools.files_mcp import DELETE_TOOL, FileAccessError, file_server

AGENT_NAME = "Developer"
MAX_ROUNDS = 3  # the first answer, then at most 2 rounds of fixing differences
MAX_TURNS = 40  # one file per step, plus checks and fixes
MAX_CHECKS = 4  # check_structure calls per round
MAX_CODE_CHARS = 40_000  # code shown to explain mode
IMPORT_TIMEOUT = 30  # seconds for loading the code in Docker
VIRTUAL_SRC = "/project/src"  # the path the agent sees (not the developer's real folders)
# delete_file (step 51, N3): a file the change makes obsolete can go, in the proposal.
FILE_TOOLS = frozenset({"read_text_file", "write_file", "edit_file", "list_directory", DELETE_TOOL})

INSTRUCTIONS = f"""\
You are the Developer in a software engineering environment. You implement an approved
design. The design is your only source of truth: you don't know anything else about
the project.

Rules:
- Create exactly the classes, attributes, methods, and parameter names of the design,
  with the same spelling. Add no features that aren't in the design.
- Follow FILE LAYOUT: one file per class.
- Implement every method's contract: its preconditions, postconditions, and errors
  (the exact exception and message).
- Make each scenario's messages real calls, in order: for "A -> B : m", a method of A
  calls m on its attribute of type B.
- Every class and method starts with a docstring containing its line from TRACE TAGS,
  exactly as given ("Implements: UC-03, SC-01, REQ-003-AC1").
- You can't ask questions here. Where the design leaves a detail open, choose the
  simplest thing that fulfils the contract and name that choice in your final answer.
  If something essential is missing, say so instead of inventing it.

Tools:
1. write_file: write each file (paths start with {VIRTUAL_SRC}/). Write only there.
2. set_dependencies: once, if the code needs third-party packages.
3. check_structure: when all files are written. Fix what it lists with edit_file, then
   check again.
4. Then answer in a few sentences: what you built, and each detail you decided
   yourself because the design doesn't say.

If you get a CHANGE REQUEST: read the files you need, and change only what it asks for.
A file the change makes useless (nothing imports it any more): remove it with delete_file.
A change that needs a new or different class, method, or parameter is a design change:
don't make it. Say that the Architect has to change the design first.
"""

EXPLAIN_INSTRUCTIONS = """\
You are the Developer in a software engineering environment. Explain the code to the
developer. Base the answer on the code and on what the design says about it: name the
class, method, contract, scenario, or decision (D-002, SC-01, REQ-003-AC1) that a piece
of code implements. If the code does something the design doesn't ask for, say so. If
the reason isn't recorded, say that plainly instead of inventing one. You change
nothing. Answer in the language of the question.
"""


class CodeExplanation(BaseModel):
    answer: str = Field(description="the explanation for the developer")


# ---------------------------------------------------------------- input


def _tag_lines(design: DesignModel) -> str:
    fixed, choices = expected_tags(design), tag_choices(design)
    lines = []
    for element, ids in fixed.items():
        name = element.split(":", 1)[1]
        if ids:
            lines.append(f"{name}: Implements: {', '.join(ids)}")
        elif element in choices:
            lines.append(
                f"{name}: Implements: <the ones it serves of {', '.join(choices[element])}>"
            )
    return "\n".join(lines)


def _design_parts(design: DesignModel, decisions: DecisionLog | None) -> list[str]:
    data = design.model_dump(by_alias=True, mode="json", exclude_none=True)
    return [
        f"APPROVED DESIGN:\n{json.dumps(data, indent=1)}",
        "DESIGN DECISIONS:\n" + (render_decisions(decisions) if decisions else "(none)"),
    ]


def build_input(
    design: DesignModel,
    decisions: DecisionLog | None,
    adapter: LanguageAdapter,
    message: str | None = None,
    element: str | None = None,
    existing: list[str] | None = None,
    known: list[str] | None = None,
) -> str:
    """The agent's input (R4): only approved design documents and the current request.
    Deterministic (no dates, no real paths), so answers can be replayed."""
    layout = "\n".join(
        f"{path}: {purpose}" for path, purpose in adapter.project_layout(design).items()
    )
    parts = [
        *_design_parts(design, decisions),
        f"FILE LAYOUT:\n{layout}",
        f"TRACE TAGS:\n{_tag_lines(design)}",
    ]
    hints = adapter.coding_hints()
    if hints:
        parts.append(f"LANGUAGE RULES:\n{hints}")
    if existing:
        files = "\n".join(f"{VIRTUAL_SRC}/{f.removeprefix('src/')}" for f in existing)
        parts.append(f"FILES THAT EXIST:\n{files}")
    if known:
        lines = "\n".join(f"- {text}" for text in known)
        parts.append(
            "KNOWN DIFFERENCES FROM THE DESIGN (the developer's own, for example hand edits). "
            f"Leave them alone unless the request is about them:\n{lines}"
        )
    if element:
        parts.append(f"THE DEVELOPER SELECTED THIS ELEMENT: {element}")
    if message:
        parts.append(f"CHANGE REQUEST:\n{message}")
    else:
        parts.append("YOUR TASK:\nWrite the complete code for this design.")
    return "\n\n".join(parts)


# ---------------------------------------------------------------- tools


def _difference_lines(differences: list[Difference]) -> str:
    return "\n".join(f"- {d.message}" for d in differences)


def _open(folder: Path, design: DesignModel, ignored: set[str]) -> list[Difference]:
    return [d for d in check_folder(folder, design) if d.message not in ignored]


def _tools(
    folder: Path,
    design: DesignModel,
    adapter: LanguageAdapter,
    ws: Workspace,
    ignored: set[str],
    progress: Progress | None = None,
) -> list:
    checks: list[int] = []

    @function_tool
    def check_structure() -> str:
        """Compare the code you wrote with the design. Lists every difference."""
        checks.append(1)
        if len(checks) > MAX_CHECKS:
            return "Enough checks. Give your final answer now."
        if not read_structure(folder, design).supported:
            return "This language has no structure check. Give your final answer."
        found = _open(folder, design, ignored)
        verdict = (
            f"{len(found)} difference(s) → shown to the Developer"
            if found
            else "the code matches the design"
        )
        log_event(ws.root, AGENT_NAME, f"Structure check: {verdict}")
        if progress is not None:
            # Found in the 2026-12-10 run: "reading the approved design" stayed for minutes
            # while the Developer wrote and checked its code.
            progress(
                f"The Developer compares its code with the design: {len(found)} difference(s) "
                "left …"
                if found
                else "The Developer's code matches the design; it finishes …"
            )
        if not found:
            return "No differences. Give your final answer now."
        return f"{len(found)} difference(s):\n{_difference_lines(found)}"

    @function_tool
    def set_dependencies(content: str) -> str:
        """Write the project's dependency file (full content, e.g. one package per line)."""
        if len(content) > 20_000:
            return "That is too long for a dependency file."
        problem = adapter.dependency_problem(content)
        if problem:
            return problem
        try:
            name = adapter.dependency_file()
        except UnknownToolchain:
            return "No dependency file is known for this language."
        (folder / name).write_text(content.rstrip() + "\n", encoding="utf-8")
        return f"Saved {name}."

    return [check_structure, set_dependencies]


# ---------------------------------------------------------------- run


def _refusal(ws: Workspace) -> str | None:
    """R1 and R4: code is written only from the approved design, in the code phase."""
    state = ws.refresh_status()
    if ws.read_design() is None:
        return "There is no design yet, so there is nothing to implement."
    if PHASES.index(state.phase) < PHASES.index("code"):
        return "The code phase hasn't started. Approve the design, then click ▶ Start code."
    status = state.artefacts["design"]
    if status != "approved":
        return (
            f"I write code only from the approved design, and the design is {status} now. "
            "Approve it first (Design tab)."
        )
    return None


def _move_dependency_file(folder: Path, adapter: LanguageAdapter) -> str | None:
    """Seen in a real run: requirements.txt written into src/, where nothing installs it.
    Moved to the project root under the same rules as set_dependencies."""
    try:
        name = adapter.dependency_file()
    except UnknownToolchain:
        return None
    misplaced = folder / "src" / name
    if not misplaced.is_file():
        return None
    text = misplaced.read_text(encoding="utf-8", errors="replace")
    misplaced.unlink()
    problem = adapter.dependency_problem(text)
    if problem:
        return f"The dependency file was refused: {problem} Use set_dependencies."
    if not (folder / name).exists():
        (folder / name).write_text(text.rstrip() + "\n", encoding="utf-8")
    return None


def _no_code(path: Path) -> bool:
    """Only a docstring or comments left in a source file."""
    text = path.read_text(encoding="utf-8", errors="replace")
    if path.suffix == ".py":
        try:
            body = ast.parse(text).body
        except SyntaxError:
            return False
        return all(isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant) for n in body)
    text = re.sub(r"/\*.*?\*/|//[^\n]*", "", text, flags=re.S)
    return not re.sub(r"\bexport\s*\{\s*\}\s*;?", "", text).strip()


def _remove_emptied(ws: Workspace, folder: Path, adapter: LanguageAdapter) -> list[str]:
    """Seen in a step 20 showcase: after renaming a class, the old file was left with only
    "Superseded by json_expense_store.py" in it (the file tools can't delete). A source
    file that had code and was emptied by the Developer is deleted."""
    removed = []
    for path in _source_files(folder):
        relative = path.relative_to(folder).as_posix()
        before = ws.root / relative
        if (
            path.suffix in adapter.file_extensions
            and before.is_file()
            and not _no_code(before)
            and _no_code(path)
        ):
            path.unlink()
            removed.append(relative)
    if removed:
        log_event(ws.root, AGENT_NAME, f"Deleted the emptied file(s): {', '.join(removed)}")
    return removed


def _import_problem(ws: Workspace, folder: Path, adapter: LanguageAdapter) -> str | None:
    """Does the code load at all? Seen in real runs: an app that opened its database while
    being imported crashed, although its structure was perfect. Runs in Docker (R10). If
    Docker isn't available or the packages can't be installed, this check is skipped."""
    command = adapter.import_check()
    if command is None:
        return None
    try:
        result = sandbox.run_command(folder, command, timeout=IMPORT_TIMEOUT)
    except sandbox.SandboxError as error:
        log_event(ws.root, AGENT_NAME, "Couldn't try loading the code", str(error)[:200])
        return None
    if result["ok"]:
        log_event(ws.root, AGENT_NAME, "Loaded the code in Docker: no errors")
        return None
    if result["timed_out"]:
        return (
            f"Importing a module didn't finish within {IMPORT_TIMEOUT} s: it must not start "
            "the program while being imported."
        )
    return (result["stdout"] + result["stderr"]).strip()[-1500:] or "Importing the code failed."


def _quality(ws: Workspace, folder: Path, design: DesignModel) -> code_quality.Report:
    """Step 38: the linter and the type checker on the round's code (Docker, no network).
    Skipped (with its reason in the result) if they can't run."""
    report = code_quality.run_tools(folder, design)
    if report.ran:
        log_event(ws.root, AGENT_NAME, f"Linter and type checker: {len(report.errors)} "
                                       f"error(s), {len(report.warnings)} warning(s)")  # fmt: skip
    return report


def _finding_lines(findings: list[Finding]) -> str:
    """As the agent sees its files: /project/src/loan.py:25: …"""
    return "\n".join(
        f"- {VIRTUAL_SRC}/{f.text().removeprefix('src/')}" if f.file.startswith("src/")
        else f"- {f.text()}"
        for f in findings
    )  # fmt: skip


def _source_files(folder: Path) -> list[Path]:
    src = folder / "src"
    return [p for p in src.rglob("*") if p.is_file()] if src.is_dir() else []


async def _write(
    ws: Workspace,
    folder: Path,
    design: DesignModel,
    adapter: LanguageAdapter,
    prompt: str,
    progress: Progress,
    provider,
    ignored: set[str],
    why: str = "Implement the approved design (P4)",
    known_errors: set[str] | None = None,
) -> tuple[str, list[Difference], str | None, code_quality.Report | None]:
    """The agent's rounds in the proposal folder: its last message, the differences still
    open, the error if the code still can't be loaded, and the last lint and type check
    (step 38; errors in `known_errors` were there before and aren't the round's)."""
    message, remaining, crash = "", [], None
    report: code_quality.Report | None = None
    new_errors: list[Finding] = []
    base = prompt
    try:
        async with file_server(
            folder / "src", write=True, virtual=VIRTUAL_SRC, tools=FILE_TOOLS
        ) as files:
            sent_back = ""  # why the last round was sent back
            for number in range(1, MAX_ROUNDS + 1):
                # Step 44: each round sent back reasons one step more (step 42 without it).
                tier, failed = escalation.round_settings(number, MAX_ROUNDS)
                more_reasoning(ws.root, AGENT_NAME, tier, failed, sent_back)
                agent = make_agent(
                    AGENT_NAME,
                    INSTRUCTIONS,
                    tier,
                    tools=_tools(folder, design, adapter, ws, ignored, progress),
                    mcp_servers=[files],
                    failed=failed,
                )
                try:
                    run = await run_agent(
                        agent,
                        prompt,
                        ws.root,
                        action="Write the code",
                        why=why,
                        provider=provider,
                        max_turns=MAX_TURNS,
                    )
                    message = str(run.final_output or "").strip()
                except MaxTurnsExceeded:
                    log_event(ws.root, AGENT_NAME, "Ran out of steps; continuing")
                _remove_emptied(ws, folder, adapter)
                remaining = _open(folder, design, ignored)
                misplaced = _move_dependency_file(folder, adapter)
                if misplaced:
                    remaining = [*remaining, Difference("dependency", "dependencies", misplaced)]
                crash, report, new_errors = None, None, []
                if not remaining and _source_files(folder):
                    progress("Loading the code in Docker …")
                    crash = _import_problem(ws, folder, adapter)
                    if not crash:
                        progress("Running the linter and type checker …")
                        report = _quality(ws, folder, design)
                        new_errors = [
                            f for f in report.errors if f.key not in (known_errors or set())
                        ]
                if (not remaining and not crash and not new_errors) or number == MAX_ROUNDS:
                    _note_rounds(ws, number, remaining, crash, new_errors)
                    break
                sent_back = (
                    "Loading the code in Docker: it crashes → sent back"
                    if crash
                    else f"Structure check: {len(remaining)} difference(s) → sent back"
                    if remaining
                    else f"Linter and type checker: {len(new_errors)} new error(s) → sent back"
                )
                log_event(ws.root, AGENT_NAME, sent_back)
                progress("The Developer fixes what the checks found …")
                written = "\n".join(
                    f"{VIRTUAL_SRC}/{p.relative_to(folder / 'src').as_posix()}"
                    for p in sorted(_source_files(folder))
                )
                # Step 42: what earlier runs tried for the same problems (nothing in a
                # project's first run, so its prompts stay as they were).
                tried = fix_log.short(ws, _problem_keys(remaining, crash, new_errors))
                prompt = (
                    (f"{base}\n\n{tried}" if tried else base)
                    + (f"\n\nTHE FILES WRITTEN SO FAR:\n{written or '(none)'}\n\n")
                    + (
                        "THE CODE CRASHES WHEN IT IS IMPORTED (fix this, keep the rest; "
                        f"importing must not open files or connections):\n{crash}"
                        if crash
                        else "THE STRUCTURE CHECK STILL FINDS (fix exactly these, keep the "
                        f"rest):\n{_difference_lines(remaining)}"
                        if remaining
                        else "THE LINTER AND TYPE CHECKER FIND THESE ERRORS (fix exactly these, "
                        f"keep the rest):\n{_finding_lines(new_errors)}"
                    )
                )
    except FileAccessError as error:
        raise LLMError(str(error)) from error
    return message, remaining, crash, report


def _problem_keys(remaining: list[Difference], crash: str | None,
                  errors: list[Finding]) -> list[str]:  # fmt: skip
    """The fix log's names for what the checks still find (step 42)."""
    return [
        *fix_log.keys_of("structure", [d.message for d in remaining]),
        *(["import:the code crashes when it is imported"] if crash else []),
        *fix_log.keys_of("lint", [f.key for f in errors]),
    ]


def _note_rounds(ws: Workspace, number: int, remaining: list[Difference], crash: str | None,
                 errors: list[Finding]) -> None:  # fmt: skip
    """Step 42: what is left after the rounds goes into the fix log (shown in the Code tab
    as before: level 4, the developer decides); what is gone is solved."""
    level = escalation.round_level(number, MAX_ROUNDS)
    fix_log.note_rounds(ws, AGENT_NAME, "structure", [d.message for d in remaining], number, level)
    fix_log.note_rounds(
        ws,
        AGENT_NAME,
        "import",
        ["the code crashes when it is imported"] if crash else [],
        number,
        level,
    )
    fix_log.note_rounds(ws, AGENT_NAME, "lint", [f.key for f in errors], number, level)


def _outcome(remaining: list[Difference], supported: bool, earlier: int = 0) -> str:
    if not supported:
        return "This language has no structure check, so please compare it with the design."
    if not remaining and earlier:
        return (
            f"This adds no new differences from the design. The {earlier} known one(s) are "
            "still listed in the Code tab."
        )
    if not remaining:
        return "The structure check passes: the code matches the design."
    shown = "\n".join(f"- {d.message}" for d in remaining[:5])
    more = f"\n- … and {len(remaining) - 5} more" if len(remaining) > 5 else ""
    return (
        f"The structure check still finds {len(remaining)} difference(s), listed in the "
        f"Code tab:\n{shown}{more}"
    )


def _quality_outcome(report: code_quality.Report, known_errors: set[str]) -> str:
    if not report.ran:
        return ""
    new = [f for f in report.errors if f.key not in known_errors]
    if new:
        shown = "\n".join(f"- {f.text()}" for f in new[:5])
        more = f"\n- … and {len(new) - 5} more" if len(new) > 5 else ""
        return (
            f"\n\nThe linter and type checker still find {len(new)} error(s), listed in the "
            f"Code tab:\n{shown}{more}"
        )
    warnings = f" and {len(report.warnings)} warning(s)" if report.warnings else ""
    return f" The linter and type checker find no new errors{warnings}."


async def run_developer(
    ws: Workspace,
    progress: Progress,
    *,
    developer_message: str | None = None,
    element: str | None = None,
    fix_differences: bool = False,
    fix_only: list[str] | None = None,
    fix_quality: bool = False,
    provider=None,
) -> Reply:
    """One job of the Developer. Returns the reply for the chat. `fix_differences`: the
    developer asked for the code to match the design (Fix, Update). `fix_only`: only
    these differences (drift, step 16: the developer chose a direction for each, so the
    others must stay). Otherwise it leaves existing differences alone: they can be hand
    edits, or accepted on purpose."""
    # Its own object: the page's cached status can be old, above all on a Retry.
    ws = Workspace(ws.root)
    refusal = _refusal(ws)
    if refusal:
        return Reply(AGENT_NAME, refusal)
    design, decisions = ws.read_design(), ws.read_decisions()
    adapter = adapter_for(design.tech_stack.language)
    existing = [f for f in ws.files_of("code") if f.startswith("src/")]
    first = not ws.files_of("code")
    accepted = accepted_keys(ws)
    stale = ws.load_state().artefacts["code"] == "stale"
    current = [] if first else [d.message for d in check_folder(ws.root, design)]
    if fix_only is not None:
        known = [m for m in current if difference_key(m) in accepted or m not in fix_only]
    else:
        known = [
            m for m in current if difference_key(m) in accepted or not (fix_differences or stale)
        ]
    prompt = build_input(design, decisions, adapter, developer_message, element, existing, known)
    known_errors = set() if first or fix_quality else code_quality.errors_before(ws)

    summary = " ".join((developer_message or "from the approved design").split())
    proposal = ws.start_proposal(f"Code: {title(summary)}")
    (proposal.path / "src").mkdir(exist_ok=True)
    progress("The Developer is reading the approved design …")
    try:
        message, remaining, crash, report = await _write(
            ws,
            proposal.path,
            design,
            adapter,
            prompt,
            progress,
            provider,
            set(known),
            why="Change the code to match the design (P7, drift)"
            if fix_only is not None
            else "Implement the approved design (P4)",
            known_errors=known_errors,
        )
        changed = ws.proposal_files(proposal.id)
    except BaseException:
        ws.discard_proposal(proposal.id)  # no half-written code stays behind
        raise
    if first and not any(f.startswith("src/") for f in changed):
        ws.discard_proposal(proposal.id)
        raise LLMError("The Developer wrote no code. Please try again.")
    if not changed:
        ws.discard_proposal(proposal.id)
        usable = message and not no_message(message)
        return Reply(AGENT_NAME, message if usable else "Nothing in the code needed to change.")

    supported = read_structure(proposal.path, design).supported
    earlier = len([d for d in check_folder(proposal.path, design) if d.message in known])
    outcome = _outcome(remaining, supported, earlier)
    if crash:
        outcome += f"\n\nThe code doesn't load yet:\n```\n{crash[-600:]}\n```"
    if report is not None:
        code_quality.remember(ws, proposal.path, design, report)
        outcome += _quality_outcome(report, known_errors)
    text = f"{message}\n\n" if not no_message(message) else ""
    if first:
        count = len([f for f in changed if f.startswith("src/")])
        ws.accept_proposal(proposal.id, "First draft of the code")
        return Reply(
            AGENT_NAME,
            f"{text}I wrote {count} file(s) from the approved design. {outcome}\n\n"
            "Review it in the Code tab: edit it there or tell me what to change here.",
        )
    return Reply(
        AGENT_NAME,
        f"{text}{outcome}\n\nI've proposed this change. Review the diff under "
        '"Proposed changes" in the Code tab and accept or discard it.',
    )


# ---------------------------------------------------------------- explain mode


def _code_for(ws: Workspace, design: DesignModel, element: str | None) -> str:
    """The selected file or class's file, or all the code (up to a limit)."""
    files = [f for f in ws.files_of("code") if f.startswith("src/")]
    chosen = files
    if element and element.startswith("file:"):
        path = element.removeprefix("file:")
        chosen = [path] if path in files else files
    elif element:
        name = element.split(":", 1)[-1].split(".", 1)[0]
        found = [c.file for c in read_structure(ws.root, design).classes if c.name == name]
        chosen = [f"src/{found[0]}"] if found and f"src/{found[0]}" in files else files
    parts, size = [], 0
    for path in chosen:
        try:
            text = ws.read_file(path)
        except (OSError, UnicodeDecodeError):
            continue
        if size + len(text) > MAX_CODE_CHARS:
            parts.append(f"(… {path} and later files left out)")
            break
        size += len(text)
        parts.append(f"--- {path}\n{text}")
    return "\n".join(parts)


def _unknown_ids(text: str, design: DesignModel, decisions: DecisionLog | None) -> list[str]:
    known = {i for ids in expected_tags(design).values() for i in ids}
    known |= {u.id for u in design.use_cases} | {s.id for s in design.scenarios}
    known |= {a.id for a in design.activities}
    known |= {r for u in design.use_cases for r in u.requirement_ids}
    known |= {d.id for d in decisions.decisions} if decisions else set()
    pattern = r"\b(?:REQ-\d+(?:-AC\d+)?|UC-\d+|SC-\d+|ACT-\d+|D-\d+)\b"
    return sorted(set(re.findall(pattern, text)) - known)


async def explain(
    ws: Workspace, progress: Progress, message: str, *, element: str | None = None, provider=None
) -> Reply:
    """Answers questions about the code, read-only. Like all the Developer's work, it
    gets no chat history (R4)."""
    design = ws.read_design()
    if design is None or not [f for f in ws.files_of("code") if f.startswith("src/")]:
        return Reply(AGENT_NAME, "There is no code yet to explain.")
    decisions = ws.read_decisions()
    parts = [*_design_parts(design, decisions), f"THE CODE:\n{_code_for(ws, design, element)}"]
    if element:
        parts.append(f"THE DEVELOPER SELECTED THIS ELEMENT: {element}")
    parts.append(f"THE QUESTION:\n{message}")
    prompt = "\n\n".join(parts)
    progress("The Developer reads the code and the design …")
    agent = make_agent(AGENT_NAME, EXPLAIN_INSTRUCTIONS, "working", output_type=CodeExplanation)
    answer, invented = "", []
    for _ in range(3):
        run = await run_agent(
            agent,
            prompt,
            ws.root,
            action="Explain the code",
            why="The developer asked about the code (P4)",
            provider=provider,
        )
        answer = run.final_output.answer.strip()
        if not_an_answer(answer):
            prompt += "\n\nIMPORTANT: write the actual explanation in 'answer'."
            continue
        invented = _unknown_ids(answer, design, decisions)
        if not invented:
            return Reply(AGENT_NAME, answer)
        prompt += f"\n\nIMPORTANT: {', '.join(invented)} don't exist. Cite only real IDs."
    if not_an_answer(answer):
        raise LLMError("The Developer didn't give an explanation. Please ask again.")
    return Reply(AGENT_NAME, f"{answer}\n\n(Note: {', '.join(invented)} don't exist.)")


# ---------------------------------------------------------------- job


def developer_job(ws: Workspace, announcement: str, **kwargs: Any):
    """A background job for the UI buttons: announces itself in the chat (R7), runs the
    Developer, and puts its reply in the chat."""
    chat = ChatLog(ws.root)
    announced: list[bool] = []

    async def run(progress: Progress) -> Reply:
        if not announced:  # once, also on retry
            chat.append("system", announcement)
            announced.append(True)
        reply = await run_developer(ws, progress, **kwargs)
        chat.append("assistant", reply.text, agent=reply.agent, context={"tab": "code"})
        return reply

    return run
