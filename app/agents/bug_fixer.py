"""P5 — the Bug Fixer (step 14).

When a test fails, it explains why in terms of the requirement and decides who is wrong:
the code, the test, or the design. It proposes a patch only for the first two, and only
one that really makes the test pass in Docker without breaking another. The developer
accepts it (R5), then the tests run again.

"Inject bug" (the C7 demo) is the same agent in reverse: one small, realistic change
that breaks one acceptance criterion and that a test catches. "Undo" restores the code.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from agents import ToolsToFinalOutputResult, function_tool
from agents.exceptions import MaxTurnsExceeded
from pydantic import BaseModel, Field

from app import config
from app.core import change as plans
from app.core import code_quality, fix_log, system_tests, test_weakening, untrusted
from app.core.chat import ChatLog, Reply, not_an_answer, title
from app.core.escalation import tier as escalation_tier
from app.core.jobs import Progress
from app.core.llm import LLMError, log_event, make_agent, run_agent
from app.core.schemas import DesignModel, RequirementsDoc
from app.core.structure_check import check_folder
from app.core.test_results import (
    BUG_RECORD,
    FAILED,
    base_name,
    coverage_gaps,
    failing,
    fingerprint,
    last_run,
    open_failures,
    read_tests,
    run_is_current,
)
from app.core.workspace import PROPOSALS_DIR, Workspace, WorkspaceError, write_atomically
from app.languages import adapter_for
from app.tools import sandbox
from app.tools.files_mcp import FileAccessError, file_server

AGENT_NAME = "Bug Fixer"
MAX_TURNS = 16
MAX_PATCHES = 4
MAX_BUG_CHARS = 200  # an injected bug is one small change
MAX_GROUP = 20  # other failing tests with the same error, fixed in the same run (step 50)
VIRTUAL_ROOT = "/project"
FILE_TOOLS = frozenset({"read_text_file", "list_directory"})

CAUSES = {
    "code_bug": "the code is wrong",
    "test_bug": "the test is wrong",
    "design_gap": "the design can't meet the requirement",
}

INSTRUCTIONS = f"""\
You are the Bug Fixer in a software engineering environment. A test fails. The
requirement is the judge of who is right.

1. Read the failing test and the code it calls (read_text_file, paths start with
   {VIRTUAL_ROOT}/src/ and {VIRTUAL_ROOT}/tests/).
2. Decide the cause:
   - code_bug: the code doesn't do what the acceptance criterion says. Fix the code.
   - test_bug: the test expects something the requirement doesn't say, or is set up
     wrongly. Fix the test, and never weaken what the criterion requires.
   - design_gap: the requirement can't be met with THE DESIGN'S CLASSES as they are: it
     needs a new or changed class, attribute, method, or parameter. Never work around
     that in the code, for example with getattr or a value the design doesn't have. Make
     no patch, and say what the Architect has to change. A fix inside a method or a
     constructor (a condition, a return annotation, a connection option) is a code_bug.
3. For code_bug and test_bug, call propose_patch with the smallest exact edits. It
   applies them, runs all tests, and tells you the result. If it doesn't work, it is
   undone: try again.
4. Then call finish. In 'explanation', use plain language: what the requirement wants,
   what happened instead, why, and what your fix does.
"""

BUG_INSTRUCTIONS = f"""\
You help demonstrate that the tests catch bugs. Read the code (read_text_file, paths
start with {VIRTUAL_ROOT}/src/) and choose ONE small, realistic mistake that breaks one
acceptance criterion: for example an off-by-one, a wrong comparison, a wrong constant,
or a forgotten step. Never change a name, a signature, or a docstring.

Call inject_bug with the criterion, the file, the exact text to replace (as short as
possible, and appearing once in the file), and the new text. It tells you whether a test
caught it. If none did, it is undone: choose a different mistake.
"""


STILL_FAILS = "The test still fails:"


class Edit(BaseModel):
    file: str = Field(description="e.g. src/loan_service.py or tests/test_uc03.py")
    old_text: str = Field(description="the exact text to replace; must appear once")
    new_text: str


class FixResult(BaseModel):
    explanation: str = Field(description="plain language: wanted, happened, why, the fix")
    cause: Literal["code_bug", "test_bug", "design_gap"]
    affected_ids: list[str] = Field(description="the REQ, AC, UC, SC, class, or method IDs")


# ---------------------------------------------------------------- task records


def _task_path(ws: Workspace, proposal_id: str) -> Path:
    # Named <id>.*, so it is removed together with its proposal.
    return ws.root / PROPOSALS_DIR / f"{proposal_id}.task.json"


def proposal_task(ws: Workspace, proposal_id: str) -> dict[str, Any] | None:
    """What a fix or bug proposal is about (None for an ordinary proposal)."""
    try:
        return json.loads(_task_path(ws, proposal_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def injected_bug(ws: Workspace) -> dict[str, Any] | None:
    try:
        return json.loads((ws.root / PROPOSALS_DIR / BUG_RECORD).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


DESIGN_GAP = plans.DESIGN_GAP  # the last "design can't meet it", for a change plan


def take_design_gap(ws: Workspace) -> str | None:
    """The Bug Fixer's last design-gap explanation, once (then it's gone)."""
    path = ws.root / PROPOSALS_DIR / DESIGN_GAP
    if not path.exists():
        return None
    text = path.read_text(encoding="utf-8")
    path.unlink()
    return text


def _keep_partial(ws: Workspace, proposal_id: str, session: _FixSession) -> str:
    """A session that ends without a verified fix but kept patches (they make other tests
    pass and break none): those stay proposed, marked partial. Found in the review of PR
    #16: they were discarded with the rest, so the work on the first cause was lost.
    Returns the sentence for the reply, or "" (then the proposal is discarded)."""
    if not session.kept:
        ws.discard_proposal(proposal_id)
        return ""
    # A kept test patch is checked for weakened tests like any test fix (step 50).
    cause = "test_bug" if "test_bug" in session.kept_causes else "code_bug"
    task = {"kind": "fix", "test": session.target, "cause": cause,
            "explanation": f"Partial: makes {', '.join(session.kept)} pass.",
            "affected_ids": [], "partial": True,
            # For the next level, which goes on from here (review of PR #16).
            "kept": session.kept, "kept_causes": sorted(session.kept_causes),
            "statuses": session.before}  # fmt: skip
    write_atomically(_task_path(ws, proposal_id), json.dumps(task, ensure_ascii=False))
    ws.proposal_files(proposal_id)
    listed = ", ".join(session.kept[:5]) + (" and more" if len(session.kept) > 5 else "")
    return (
        f" The patches it kept make {len(session.kept)} other test(s) pass ({listed}) and "
        "break none: they are proposed as a partial fix in the Tests tab. This test still "
        "fails with them."
    )


def _partial_proposal(ws: Workspace, proposal_id: str, target: str):
    """The partial proposal `proposal_id` if it is still open and for this test."""
    task = proposal_task(ws, proposal_id) or {}
    if not task.get("partial") or not _matches(task.get("test", ""), target):
        return None
    return next((p for p in ws.list_proposals() if p.id == proposal_id), None)


def _weakened(ws: Workspace, proposal_id: str) -> list[str]:
    """The tests a fix weakens (step 50, K3), as the Tests tab warns about them."""
    design = ws.read_design()
    files = ws.proposal_files(proposal_id)
    if design is None or not any(f.startswith("tests/") for f in files):
        return []
    proposal = next(p for p in ws.list_proposals() if p.id == proposal_id)
    return test_weakening.weakened(ws.root, proposal.path, files, design)


def no_result_message(attempts: int, test: str) -> str:
    """Found in the check after step 21: after two patches that didn't work and running out
    of steps, the message said only "didn't give an explanation"."""
    if attempts:
        return (
            f"The Bug Fixer tried {attempts} patch(es) for {test}, but none made it pass without "
            "breaking another test, and it ran out of steps. Look at the test and the code in "
            "the Tests tab, ask again with a hint, or accept the failure with a reason."
        )
    return "The Bug Fixer didn't give an explanation. Please try again."


def _forget_bug(ws: Workspace) -> None:
    (ws.root / PROPOSALS_DIR / BUG_RECORD).unlink(missing_ok=True)


# ---------------------------------------------------------------- applying edits


def _project_path(file: str) -> str:
    return file.strip().removeprefix(f"{VIRTUAL_ROOT}/").removeprefix("./")


def _apply(folder: Path, edits: list[Edit], prefix: str) -> tuple[dict[Path, str], str | None]:
    """Applies all edits or none. Returns what to restore, and a problem if any."""
    planned: dict[Path, str] = {}
    for edit in edits:
        relative = _project_path(edit.file)
        parts = Path(relative).parts
        if not relative.startswith(prefix) or ".." in parts or len(parts) < 2:
            return {}, f"{edit.file}: you may only change files in {prefix}."
        path = folder / relative
        real_folder = (folder / prefix).resolve()
        if (
            path.is_symlink()
            or not path.is_file()
            or not path.resolve().is_relative_to(real_folder)
        ):
            return {}, f"{edit.file} doesn't exist."
        text = planned.get(path, path.read_text(encoding="utf-8"))
        if not edit.old_text or text.count(edit.old_text) != 1:
            return {}, (
                f"{edit.file}: old_text must appear exactly once "
                f"(found {text.count(edit.old_text) if edit.old_text else 0} times)."
            )
        planned[path] = text.replace(edit.old_text, edit.new_text)
    if not planned:
        return {}, "There are no edits."
    backup = {path: path.read_text(encoding="utf-8") for path in planned}
    for path, text in planned.items():
        path.write_text(text, encoding="utf-8")
    return backup, None


def _restore(backup: dict[Path, str]) -> None:
    for path, text in backup.items():
        path.write_text(text, encoding="utf-8")


def _statuses(run: dict[str, Any]) -> dict[str, str]:
    return {f"{t.get('file')}::{t['name']}": t["status"] for t in run.get("tests", [])}


def _error_kind(test: dict[str, Any]) -> str:
    """The first line of a test's error, the way tests failing for one reason share it
    ("AssertionError: assert 'home' == 'HOME'"); object addresses don't count."""
    lines = [line.strip() for line in (test.get("message") or "").splitlines() if line.strip()]
    first = " ".join(lines[0].split()) if lines else ""
    return re.sub(r"0x[0-9a-fA-F]+", "0x…", first)[:300]


def same_error(chosen: dict[str, Any], broken: list[dict[str, Any]]) -> list[str]:
    """Step 50 (KS10): the other failing tests with the chosen test's error. Found on the
    large showcase: 15 tests failed for one reason ("home" vs "HOME"), and the Bug Fixer
    needed 15 runs, one test each."""
    kind = _error_kind(chosen)
    if not kind:
        return []
    return [
        f"{t.get('file')}::{t['name']}"
        for t in broken
        if t is not chosen and _error_kind(t) == kind
    ][:MAX_GROUP]


def _matches(key: str, target: str) -> bool:
    file, _, name = key.partition("::")
    wanted_file, _, wanted = target.partition("::")
    return file == wanted_file and base_name(name) == base_name(wanted)


# ---------------------------------------------------------------- fixing


@dataclass
class _FixSession:
    ws: Workspace
    folder: Path
    design: DesignModel
    requirements: RequirementsDoc
    target: str
    before: dict[str, str]
    differences: set[str]
    gaps: set[str]
    verified: bool = False
    cause: str | None = None
    attempts: int = 0
    result: FixResult | None = None
    whole_file: bool = False  # the "test" is a file that couldn't even be loaded
    run: dict[str, Any] | None = None  # the run that verified the patch
    errors_before: set[str] | None = None  # lint and type errors before the patch (step 38)
    tried: list[str] = field(default_factory=list)  # the patches that didn't work (step 42)
    group: list[str] = field(default_factory=list)  # failing with the same error (step 50)
    # The run before stopped at the time limit: only the test it was running has a status.
    incomplete_before: bool = False
    last: dict[str, Any] | None = None  # the run of the last patch that was checked
    kept: list[str] = field(default_factory=list)  # tests that kept patches make pass
    kept_causes: set[str] = field(default_factory=set)  # code_bug and/or test_bug

    def _broken(self, now: dict[str, str]) -> list[str]:
        """Every test that fails now and didn't before: also one skipped before or new
        (review of PR #5: those were reported as failing "as they did before").
        Not after a run that stopped at the time limit: found in the 2026-12-10 run, the
        right fix of a test that looped "broke" every test that had failed all along."""
        return [
            k
            for k, status in now.items()
            if status in FAILED
            and self.before.get(k) not in FAILED
            and not _matches(k, self.target)
            and not (self.incomplete_before and k not in self.before)
        ]

    def keeps(self, cause: str) -> list[str]:
        """After a patch that left the test failing: the other tests it makes pass, if it
        breaks none (and, in the code, adds no lint or type error); then it stays. Found in
        the ski-app run (2026-12-11): the test failed for two reasons, two code bugs and an
        async property in the test, so every patch alone was undone and nothing was left."""
        now = _statuses(self.last or {})
        fixed = [
            k
            for k, status in now.items()
            if status == "passed" and self.before.get(k) in FAILED and not _matches(k, self.target)
        ]
        if not fixed or self._broken(now):
            return []
        if cause == "code_bug":
            if self.errors_before is None:
                self.errors_before = code_quality.errors_before(self.ws)
            if code_quality.added_errors(self.ws, self.folder, self.errors_before):
                return []
        self.before = {**self.before, **now}
        return [k.split("::")[-1] for k in fixed]

    def check(self, cause: str) -> str | None:
        """What's wrong with the applied patch, or None if it really works."""
        if cause == "code_bug":
            new = [
                d.message
                for d in check_folder(self.folder, self.design)
                if d.message not in self.differences
            ]
            if new:
                listed = "; ".join(new[:4])
                return f"It changes the design's structure ({listed}). That is a design_gap."
        tests = read_tests(self.folder, self.design)
        if cause == "test_bug":
            names = {f"{t.file}::{t.name}": t for t in tests}
            target = next((t for k, t in names.items() if _matches(k, self.target)), None)
            if target is None and not self.whole_file:
                return "The failing test must stay: fix it, don't remove or rename it."
            if target is not None and not target.checks:
                return "The test must keep an assertion."
            lost = set(coverage_gaps(tests, self.requirements, self.design)) - self.gaps
            if lost:
                return f"It loses coverage: {'; '.join(sorted(lost))}"
        try:
            run = sandbox.run_tests(self.folder)
        except sandbox.SandboxError as error:
            return f"The tests can't run: {error}"
        self.last = run
        now = _statuses(run)
        if self.whole_file:  # a file that couldn't load: now its tests must run and pass
            file = self.target.split("::", 1)[0]
            target_results = [s for k, s in now.items() if k.startswith(f"{file}::")]
        else:
            target_results = [s for k, s in now.items() if _matches(k, self.target)]
        if not target_results or any(s != "passed" for s in target_results):
            message = next(
                (
                    t.get("message")
                    for t in failing(run)
                    if _matches(f"{t.get('file')}::{t['name']}", self.target)
                ),
                run.get("message"),
            )
            return f"{STILL_FAILS} {(message or '')[:300]}"
        broken = self._broken(now)
        if broken:
            return f"It breaks other tests: {', '.join(k.split('::')[-1] for k in broken[:5])}."
        if cause == "code_bug":  # step 38: a patch must not add a lint or type error
            if self.errors_before is None:
                self.errors_before = code_quality.errors_before(self.ws)
            added = code_quality.added_errors(self.ws, self.folder, self.errors_before)
            if added:
                listed = "; ".join(f.text() for f in added[:4])
                return f"It adds lint or type errors: {listed}. Fix them."
        self.run = run
        return None

    def still_failing(self) -> list[str]:
        """The other tests that still fail with the patch (they failed before it too)."""
        return [
            t["name"]
            for t in failing(self.run or {})
            if not _matches(f"{t.get('file')}::{t['name']}", self.target)
        ]

    def group_fixed(self) -> list[str]:
        """The tests with the same error that pass with the patch too (step 50)."""
        now = _statuses(self.run or {})
        return [
            key.split("::")[-1]
            for key in self.group
            if any(_matches(k, key) and status == "passed" for k, status in now.items())
        ]


def _fix_tools(session: _FixSession) -> list:
    @function_tool
    def propose_patch(cause: Literal["code_bug", "test_bug"], edits: list[Edit]) -> str:
        """Apply exact edits, run all tests, and report. A patch that doesn't work is undone."""
        if session.verified:
            return "A working patch is already in place. Call finish."
        session.attempts += 1
        if session.attempts > MAX_PATCHES:
            # Found in the 2026-12-10 run: "with cause design_gap" sent a test the Bug Fixer
            # had found wrong up to the Architect.
            return (
                "No more attempts. Call finish with the cause you found: design_gap only if "
                "the design can't meet the requirement."
            )
        backup, problem = _apply(session.folder, edits, "src/" if cause == "code_bug" else "tests/")
        files = ", ".join(sorted({_project_path(e.file) for e in edits})) or "no file"
        if problem:
            session.tried.append(f"a {cause} patch to {files}: {problem}")
            return problem
        session.last = None
        problem = session.check(cause)
        kept = problem.startswith(STILL_FAILS) and session.keeps(cause) if problem else []
        if kept:
            session.kept += kept
            session.kept_causes.add(cause)
            listed = ", ".join(kept[:5])
            session.tried.append(f"a {cause} patch to {files}: kept, {listed} pass now; {problem}")
            log_event(session.ws.root, AGENT_NAME, "A patch made other tests pass; kept")
            return (
                f"Kept: {problem} But the patch makes {len(kept)} other test(s) pass ({listed}) "
                "and breaks none, so it stays. The test has a second cause: look again, in "
                "the code it calls and in the test itself (then propose a test_bug patch)."
            )
        if problem:
            session.tried.append(f"a {cause} patch to {files}: {problem}")
            _restore(backup)
            log_event(session.ws.root, AGENT_NAME, "A patch didn't work; undone")
            return f"Undone. {problem}"
        session.verified, session.cause = True, cause
        log_event(session.ws.root, AGENT_NAME, "The patch works: the tests pass")
        others = session.still_failing()
        same = (
            f" {len(session.group_fixed())} of the {len(session.group)} tests with the same "
            "error pass too."
            if session.group
            else ""
        )
        # Found in the large end-to-end test: "All tests now pass" with 12 still failing.
        still = (
            f" {len(others)} other test(s) still fail, as before: don't say all tests pass."
            if others
            else ""
        )
        return f"It works: the test passes and no other test broke.{same}{still} Call finish."

    return [propose_patch]


def _finish_tool(session: _FixSession):
    @function_tool
    def finish(
        explanation: str,
        cause: Literal["code_bug", "test_bug", "design_gap"],
        affected_ids: list[str],
    ) -> str:
        """End the job. explanation: in plain language, what the requirement wants, what
        happened instead, why, and what your fix does."""
        if not_an_answer(explanation):
            return "Not accepted: write the full explanation."
        if cause != "design_gap" and not session.verified and session.attempts < MAX_PATCHES:
            return "Not accepted: no working patch is in place. Call propose_patch first."
        session.result = FixResult(
            explanation=explanation.strip(),
            cause=session.cause or cause,
            affected_ids=affected_ids,
        )
        return "Done."

    return finish


def _tool_only_agent(instructions: str, tools: list, files, session, tier: config.Tier = "working"):
    """Every step is a tool call, and only a successful end stops it. Seen in real runs:
    as free text, it answered "Let me look at the code", or described a fix it never made."""
    agent = make_agent(
        AGENT_NAME,
        instructions,
        tier,
        tools=tools,
        mcp_servers=[files],
        tool_choice="required",
    )
    agent.reset_tool_choice = False

    def ended(context, results) -> ToolsToFinalOutputResult:
        done = bool(getattr(session, "result", None) or getattr(session, "caught", None))
        return ToolsToFinalOutputResult(is_final_output=done, final_output="done" if done else None)

    agent.tool_use_behavior = ended
    return agent


def _context(
    ws: Workspace, design: DesignModel, requirements: RequirementsDoc, test: dict[str, Any]
) -> str:
    key = f"{test.get('file')}::{test['name']}"
    info = next(
        (t for t in read_tests(ws.root, design) if _matches(f"{t.file}::{t.name}", key)), None
    )
    verifies = info.verifies if info else []
    wanted = []
    for requirement in requirements.requirements:
        criteria = [c for c in requirement.acceptance_criteria if c.id in verifies]
        if requirement.id in verifies or criteria:
            wanted.append(f"{requirement.id}: {requirement.title}. {requirement.description}")
            wanted += [f"  {c.id}: {c.text}" for c in criteria]
    methods = []
    for item in design.classes:
        for method in item.methods:
            contract = method.contract
            if contract and set(contract.acceptance_criteria) & set(verifies):
                data = contract.model_dump(mode="json", exclude_none=True)
                methods.append(f"{item.name}.{method.name}: {json.dumps(data)}")
    scenarios = [
        f"{s.id} {s.name}: " + "; ".join(f"{m.from_} -> {m.to}.{m.call}" for m in s.messages)
        for s in design.scenarios
        if s.id in verifies
    ]
    files = "\n".join(f"{VIRTUAL_ROOT}/{f}" for f in [*ws.files_of("code"), *ws.files_of("tests")])
    # Step 29: a property test's smallest failing input, found by shrinking.
    example = test.get("counterexample")
    smallest = (
        [
            "THE SMALLEST INPUT THAT BREAKS IT (property test):\n"
            + untrusted.framed(ws.root, str(example), "the property test", AGENT_NAME)
        ]
        if example
        else []
    )
    # A mistake in the test file that its error doesn't show (the ski-app run, 2026-12-11).
    file = key.split("::", 1)[0]
    mistakes = [
        m
        for m in adapter_for(design.tech_stack.language).test_mistakes(ws.root / "tests")
        if m.startswith(f"{file}:")
    ]
    return "\n\n".join(
        [
            f"THE FAILING TEST: {key}\nIt verifies: {', '.join(verifies) or '(nothing recorded)'}",
            "ITS ERROR:\n"
            + untrusted.framed(
                ws.root, test.get("message") or "(no message)", "the test run", AGENT_NAME, 1500
            ),  # fmt: skip
            *(
                ["A MISTAKE IN ITS TEST FILE (fix it too):\n" + "\n".join(mistakes)]
                * bool(mistakes)
            ),
            *smallest,
            "WHAT THE REQUIREMENT SAYS:\n" + ("\n".join(wanted) or "(not recorded)"),
            "THE DESIGN'S CONTRACTS FOR IT:\n" + ("\n".join(methods) or "(none)"),
            "THE DESIGN'S CLASSES:\n" + _classes_text(design),
            "THE SCENARIOS IT COVERS:\n" + ("\n".join(scenarios) or "(none)"),
            f"PROJECT FILES:\n{files}",
        ]
    )


def _classes_text(design: DesignModel) -> str:
    lines = []
    for item in design.classes:
        attributes = ", ".join(a.name for a in item.attributes) or "-"
        methods = ", ".join(m.name for m in item.methods) or "-"
        lines.append(f"{item.name}: attributes {attributes}; methods {methods}")
    return "\n".join(lines)


def _current_run(ws: Workspace) -> dict[str, Any]:
    run = last_run(ws)
    if run is not None and run_is_current(ws, run):
        return run
    from app.agents.test_engineer import run_and_save

    return run_and_save(ws)


CODE_FIX_PATH = (
    "Where a system test still fails because the code is wrong, ask for a unit or web test "
    "that shows it, with the requirement or endpoint it breaks: once that test fails, the "
    "Bug Fixer fixes the code."
)


async def _fix_system_tests(
    ws: Workspace, progress: Progress, wanted: str | None, provider
) -> Reply | None:
    """Failing system tests (step 28) are fixed where they can run: the Test Engineer writes
    them against the deployment and runs them there; this patch loop only runs the unit
    tests. Found in the end-to-end check: all system tests failed, and the Bug Fixer
    answered that no test was failing. None if no system test fails."""
    run = system_tests.last_run(ws)
    broken = system_tests.open_failures(ws, run)  # accepted ones were accepted with a reason
    if wanted:

        def named(tests):
            return [t for t in tests if _matches(f"{t.get('file')}::{t['name']}", wanted)]

        if named(system_tests.failing(run)) and not named(broken):
            saved = system_tests.accepted(ws)
            first = named(system_tests.failing(run))[0]
            key = f"{first.get('file')}::{first['name']}"
            reason = saved["reasons"].get(key) or saved["reason"]
            return Reply(
                AGENT_NAME,
                f"{wanted.split('::')[-1]} fails, but you accepted that: {reason}",
            )
        broken = named(broken)
    if not broken:
        return None
    if not system_tests.run_is_current(ws, run):
        return Reply(
            AGENT_NAME,
            "The system tests failed, but the code, the tests or the deployment changed since. "
            "Run them again in the Deployment tab, then ask me again if they still fail.",
        )
    if plans.tab_refusal(ws, "tests"):
        return Reply(
            AGENT_NAME,
            "A change is in progress, so the system tests are fixed from its plan in P7 "
            'Maintenance: "Let the Test Engineer fix them" is offered there once the other '
            "steps are done.",
        )
    from app.agents.test_engineer import run_system_test_engineer

    progress("The system tests fail against the deployment: the Test Engineer fixes them …")
    reply = await run_system_test_engineer(
        ws, progress, developer_message=system_tests.fix_request(broken, ws.root), provider=provider
    )
    # The Test Engineer changes only tests: one that still fails shows a fault of the code.
    # Found in the 2026-12-11 run: it kept two such tests, as it should, and the answer ended
    # there, with no way to the code fix named.
    ws = Workspace(ws.root)
    waiting = system_tests.waiting_proposal(ws)
    after = system_tests.proposal_run(ws, waiting) if waiting else system_tests.last_run(ws)
    if after is not None and system_tests.open_failures(ws, after):
        reply = Reply(reply.agent, f"{reply.text}\n\n{CODE_FIX_PATH}")
    return reply


@dataclass
class Attempt:
    """One Bug Fixer session on one level of the ladder (step 42)."""

    reply: Reply
    problem: str | None = None  # the fix log's key; None if there was nothing to fix
    outcome: Literal["proposed", "design_gap", "failed", "none"] = "none"
    explanation: str = ""  # what the Bug Fixer found, for the level above
    error: str | None = None  # no answer at all (propose_fix raises it)
    cause: str | None = None  # what it found wrong, if it said so
    partial: str | None = None  # the proposal with the patches it kept, for the next level


async def propose_fix(
    ws: Workspace,
    progress: Progress,
    *,
    test: str | None = None,
    message: str | None = None,
    provider=None,
) -> Reply:
    """Explains one failing test and, if the code or the test is wrong, proposes a fix
    (one session: level 1 of the ladder; `fix` climbs it)."""
    attempt = await _attempt(ws, progress, test=test, message=message, provider=provider)
    if attempt.error:
        raise LLMError(attempt.error)
    return attempt.reply


async def fix(
    ws: Workspace,
    progress: Progress,
    *,
    test: str | None = None,
    message: str | None = None,
    provider=None,
    escalate: bool = True,
) -> Reply:
    """The ladder for a failing test (step 42): a session on the working tier; if it found
    no working patch, one on the thinking tier with what the first one tried; then the
    problem goes up a level (the Architect or the Requirements Analyst), and last the
    developer is asked. `escalate=False` stops after level 2 and leaves the rest to the
    caller (a change plan's step, which first records its own result)."""
    from app.agents import escalation

    first = await _attempt(ws, progress, test=test, message=message, provider=provider)
    last = first
    if first.outcome == "failed":
        progress("No patch worked: the Bug Fixer tries once more, thinking harder …")
        last = await _attempt(ws, progress, test=first.problem, message=message,
                              provider=provider, level=2, resume=first.partial)  # fmt: skip
        if last.outcome == "none":  # the test passes now, or the run changed meanwhile
            return last.reply
    if last.outcome not in ("failed", "design_gap") or last.problem is None:
        return last.reply
    escalation.wait_above(ws, last.problem, last.explanation, last.outcome, last.cause)
    if not escalate:
        return last.reply
    above = await escalation.climb(ws, progress, provider=provider)
    return Reply(AGENT_NAME, f"{last.reply.text}\n\n{above}" if above else last.reply.text)


async def _attempt(
    ws: Workspace,
    progress: Progress,
    *,
    test: str | None = None,
    message: str | None = None,
    provider=None,
    level: int = 1,
    resume: str | None = None,
) -> Attempt:
    """One session. `resume`: the partial proposal of the level below, whose kept patches
    this one goes on from (found in the review of PR #16: level 2 started again from the
    project, and a fix and up to two partial ones of the same test were left side by side)."""
    ws = Workspace(ws.root)
    design, requirements = ws.read_design(), ws.read_requirements()
    if design is None or requirements is None or not ws.files_of("tests"):
        return Attempt(Reply(AGENT_NAME, "There are no tests yet."))
    wanted = test.removeprefix("test:") if test else None
    if wanted and system_tests.is_system(wanted):
        return Attempt(
            await _fix_system_tests(ws, progress, wanted, provider)
            or Reply(AGENT_NAME, f"{wanted.split('::')[-1]} isn't failing right now.")
        )
    progress("Checking the current test results …")
    run = _current_run(ws)
    broken = failing(run)
    if not broken and not run.get("ok"):
        return Attempt(
            Reply(
                AGENT_NAME,
                f"The test run itself didn't finish, so no single test can be looked at: "
                f"{run.get('message')}",
            )
        )
    if not broken and wanted:  # asked about one test: the system tests aren't meant
        return Attempt(Reply(AGENT_NAME, f"{wanted.split('::')[-1]} isn't failing right now."))
    if not broken:
        return Attempt(
            await _fix_system_tests(ws, progress, None, provider)
            or Reply(AGENT_NAME, "No test is failing right now, so there is nothing to fix.")
        )
    chosen = next(
        (t for t in broken if wanted and _matches(f"{t.get('file')}::{t['name']}", wanted)),
        None,
    )
    if wanted and chosen is None:
        return Attempt(Reply(AGENT_NAME, f"{wanted.split('::')[-1]} isn't failing right now."))
    chosen = chosen or broken[0]
    target = f"{chosen.get('file')}::{chosen['name']}"
    problem = fix_log.test_key(target)
    error = (chosen.get("message") or "fails").strip().splitlines()
    still = error[-1] if error else "fails"
    prompt = _context(ws, design, requirements, chosen)
    group = same_error(chosen, broken)
    if group:
        prompt += (
            f"\n\nOTHER TESTS THAT FAIL WITH THE SAME ERROR ({len(group)}): if they fail for "
            "the same reason, fix them in the same patch, so that one run fixes them all:\n"
            + "\n".join(f"- {key}" for key in group)
        )
    if message:
        prompt += f"\n\nTHE DEVELOPER SAYS:\n{message}"
    tried = fix_log.short(ws, [problem])  # step 42: only if something was tried before
    if tried:
        prompt += f"\n\n{tried}"
    base = prompt

    resumed = _partial_proposal(ws, resume, target) if resume else None
    proposal = resumed or ws.start_proposal(f"Fix: {title(chosen['name'])}")
    session = _FixSession(
        ws,
        proposal.path,
        design,
        requirements,
        target,
        _statuses(run),
        {d.message for d in check_folder(ws.root, design)},
        set(coverage_gaps(read_tests(ws.root, design), requirements, design)),
        whole_file=not any(
            _matches(f"{t.file}::{t.name}", target) for t in read_tests(ws.root, design)
        ),
        group=group,
        incomplete_before=run.get("status") == "timeout",
    )
    if resumed is not None:
        kept = proposal_task(ws, resumed.id) or {}
        session.before = {**session.before, **kept.get("statuses", {})}
        session.kept = list(kept.get("kept", []))
        session.kept_causes = set(kept.get("kept_causes", []))
        note = (
            f"\n\nTHE LEVEL BELOW KEPT PATCHES: they are in the files already and make "
            f"{', '.join(session.kept[:5])} pass. Build on them; don't undo them."
        )
        prompt, base = prompt + note, base + note
    progress(f"The Bug Fixer looks at {chosen['name']} …")
    try:
        async with file_server(proposal.path, virtual=VIRTUAL_ROOT, tools=FILE_TOOLS) as files:
            agent = _tool_only_agent(
                INSTRUCTIONS,
                [*_fix_tools(session), _finish_tool(session)],
                files,
                session,
                tier=escalation_tier(level),
            )
            for _ in range(2):
                try:
                    await run_agent(
                        agent,
                        prompt,
                        ws.root,
                        action="Explain a failing test"
                        + (" (level 2: thinking harder)" if level >= 2 else ""),
                        why=f"{chosen['name']} fails (P5)",
                        provider=provider,
                        max_turns=MAX_TURNS,
                    )
                    break
                except MaxTurnsExceeded:
                    if session.verified:
                        break
                    prompt = f"{base}\n\nIMPORTANT: read less, and decide now."
    except FileAccessError as error:
        if resumed is None:  # the level below's partial fix stays
            ws.discard_proposal(proposal.id)
        raise LLMError(str(error)) from error
    except BaseException:
        if resumed is None:
            ws.discard_proposal(proposal.id)
        raise
    result = session.result
    patches = "; ".join(session.tried) or "no patch"
    if result is None and not session.verified:
        partial = _keep_partial(ws, proposal.id, session)
        fix_log.record(ws, problem, AGENT_NAME, level, f"{patches}; then ran out of steps",
                       still, "failed")  # fmt: skip
        text = no_result_message(session.attempts, chosen["name"]) + partial
        return Attempt(Reply(AGENT_NAME, text), problem, "failed", text, error=text,
                       partial=proposal.id if partial else None)  # fmt: skip
    if result is None:  # the patch is verified, so it stays even without the words
        result = FixResult(
            explanation=f"{chosen['name']} failed, and the patch makes it pass.",
            cause=session.cause,
            affected_ids=[],
        )

    cause = session.cause or result.cause
    head = f"**{chosen['name']}**: {CAUSES[cause]}.\n\n{result.explanation}"
    if not session.verified:
        partial = _keep_partial(ws, proposal.id, session)
        if cause == "design_gap":
            fix_log.record(ws, problem, AGENT_NAME, level,
                           f"{patches}; found that the design can't meet it", still,
                           "escalated")  # fmt: skip
            (ws.root / PROPOSALS_DIR / DESIGN_GAP).write_text(head, encoding="utf-8")
            running = plans.load(ws)
            if running is not None and running["status"] in ("running", "stopped"):
                # A second change can't start while this one runs (review of the larger
                # showcase): the change plan (Maintenance tab) offers the design change instead.
                then = (
                    f"Change {running['id']} can change the design first: use the button "
                    "in its plan (Maintenance tab)."
                )
            else:
                then = "Ask for it in the chat: it becomes a change of the design, then the code."
            made = "Kept only the partial patch below" if partial else "I made no patch"
            return Attempt(
                Reply(
                    AGENT_NAME,
                    f"{head}\n\n{made}: this needs a design change. {then}{partial}",
                ),
                problem,
                "design_gap",
                head,
                cause=cause,
                partial=proposal.id if partial else None,
            )
        fix_log.record(ws, problem, AGENT_NAME, level, patches, still, "failed")
        return Attempt(
            Reply(
                AGENT_NAME,
                f"{head}\n\nI couldn't make a patch that makes this test pass"
                + (f".{partial}" if partial else ", so nothing is proposed."),
            ),
            problem,
            "failed",
            head,
            cause=cause,
            partial=proposal.id if partial else None,
        )
    data = {
        "kind": "fix",
        "test": target,
        "cause": cause,
        "explanation": result.explanation,
        "affected_ids": result.affected_ids,
    }
    write_atomically(_task_path(ws, proposal.id), json.dumps(data, ensure_ascii=False))
    ws.proposal_files(proposal.id)  # saves the patch in the proposal's branch
    if fix_log.since_solved(ws, problem):  # only a problem that had attempts gets a line
        fix_log.record(ws, problem, AGENT_NAME, level, f"a working {cause} patch, proposed",
                       "", "proposed")  # fmt: skip
    others = session.still_failing()
    still_others = (
        f" {len(others)} other test(s) still fail, as they did before: "
        f"{', '.join(others[:3])}{' and more' if len(others) > 3 else ''}."
        if others
        else " All tests pass with it."
    )
    fixed_too = session.group_fixed()
    if fixed_too:  # step 50 (KS10)
        listed = ", ".join(fixed_too[:5]) + (" and more" if len(fixed_too) > 5 else "")
        still_others = (
            f" It also makes {len(fixed_too)} other test(s) with the same error pass: "
            f"{listed}.{still_others}"
        )
    return Attempt(
        Reply(
            AGENT_NAME,
            f"{head}\n\nThe patch makes the test pass and breaks nothing else.{still_others} "
            "Review it in the Tests tab and accept or discard it.",
        ),
        problem,
        "proposed",
        head,
    )


async def fix_all(ws: Workspace, progress: Progress, *, provider=None) -> Reply:
    """Every failing test, one after the other (at the developer's request, 2026-12-11:
    "alle auf einmal, nicht nur einzeln"). A later fix builds on the earlier ones, so each
    fix that passes the run is applied (its own commit) before the next test is looked at.
    A test without a working fix stays as it is, for "Explain & propose fix" and its
    ladder. The system tests aren't part of it, nor the failures the developer accepted
    (review of PR #16: they were fixed and applied all the same)."""
    fixed: list[str] = []
    left: list[str] = []
    tried: set[str] = set()
    while True:
        now = Workspace(ws.root)
        broken = [f"{t.get('file')}::{t['name']}" for t in open_failures(now, _current_run(now))]
        open_now = [key for key in broken if key not in tried]
        if not open_now:
            break
        key = open_now[0]
        tried.add(key)
        name = key.split("::")[-1]
        progress(f"Test {len(tried)}: {name} ({len(open_now) - 1} more after it) …")
        # Only the proposal made now: an older fix of the same test may still be open (found
        # in the review of PR #16: one of the two was taken at random, a stale one too).
        earlier = {p.id for p in ws.list_proposals()}
        attempt = await _attempt(ws, progress, test=key, provider=provider)
        if attempt.outcome == "failed":
            progress("No patch worked: the Bug Fixer tries once more, thinking harder …")
            attempt = await _attempt(ws, progress, test=attempt.problem or key,
                                     provider=provider, level=2,
                                     resume=attempt.partial)  # fmt: skip
        proposal = next(
            (
                p
                for p in ws.list_proposals()
                if p.id not in earlier
                and (proposal_task(ws, p.id) or {}).get("kind") == "fix"
                and not proposal_task(ws, p.id).get("partial")
                and _matches(proposal_task(ws, p.id).get("test", ""), key)
            ),
            None,
        )
        partial = " (a partial fix is proposed in the Tests tab)" if attempt.partial else ""
        if attempt.outcome == "proposed" and proposal is None:
            # Review of PR #16: this was reported as "no patch passed the run".
            left.append(f"- {name}: a fix passed the run but couldn't be found to apply it; "
                        "look in the Tests tab")  # fmt: skip
        elif attempt.outcome == "proposed":
            # Step 50 (K3): a fix that weakens a test is the developer's decision (review of
            # PR #16: Fix all applied it without the warning the Tests tab shows).
            weakened = _weakened(ws, proposal.id)
            if weakened:
                left.append(f"- {name}: its fix weakens a test ({weakened[0]}), so it isn't "
                            "applied: decide in the Tests tab")  # fmt: skip
                continue
            try:
                accept_fix(ws, proposal.id)
            except WorkspaceError as error:  # review of PR #16: it ended Fix all, report lost
                left.append(f"- {name}: its fix couldn't be applied ({error}); it is proposed "
                            "in the Tests tab")  # fmt: skip
                continue
            fixed.append(f"- {name}: {attempt.explanation.splitlines()[0]}")
        elif attempt.outcome == "design_gap":
            left.append(f"- {name}: needs a design change{partial}")
        elif attempt.outcome != "none":
            left.append(f"- {name}: no patch passed the run{partial}")
    now = Workspace(ws.root)
    after = open_failures(now, _current_run(now))
    parts = [f"Fixed and applied {len(fixed)} test(s), each as its own commit:", *fixed]
    if not fixed:
        parts = ["No fix passed the run."]
    if left:
        parts += ["", "Not fixed:", *left]
    parts += [
        "",
        f"{len(after)} test(s) still fail: use Explain & propose fix on one for the next levels."
        if after
        else "All tests pass now.",
    ]
    return Reply(AGENT_NAME, "\n".join(parts))


def accept_fix(ws: Workspace, proposal_id: str) -> None:
    """Applies a verified fix. If that restores the code from before an injected bug, the
    demo is over. If not, it ends with the next run in which all tests pass."""
    task = proposal_task(ws, proposal_id) or {}
    ws.accept_proposal(proposal_id, f"Fix {task.get('test', '').split('::')[-1]}")
    if task.get("test") and not task.get("partial"):  # a partial fix leaves it failing
        fix_log.solved(ws, fix_log.test_key(task["test"]), AGENT_NAME, "its fix was accepted")
    record = injected_bug(ws)
    if record and fingerprint(Workspace(ws.root)) == record["fingerprint"]:
        _restore_statuses(ws, record)
        _forget_bug(ws)


# ---------------------------------------------------------------- inject bug (C7)


@dataclass
class _BugSession:
    ws: Workspace
    folder: Path
    design: DesignModel
    known_criteria: set[str]
    before: dict[str, str]
    differences: set[str]
    caught: list[str] = field(default_factory=list)
    criterion: str = ""
    description: str = ""
    attempts: int = 0


def _bug_tools(session: _BugSession) -> list:
    @function_tool
    def inject_bug(
        criterion: str, file: str, old_text: str, new_text: str, description: str
    ) -> str:
        """Make one small change that breaks this acceptance criterion, and run the tests."""
        if session.caught:
            return "A bug is already in place."
        session.attempts += 1
        if session.attempts > MAX_PATCHES:
            return "No more attempts."
        if criterion not in session.known_criteria:
            return f"{criterion} isn't an acceptance criterion of this project."
        if max(len(old_text), len(new_text)) > MAX_BUG_CHARS or old_text == new_text:
            return f"Change one small thing (at most {MAX_BUG_CHARS} characters)."
        backup, problem = _apply(
            session.folder, [Edit(file=file, old_text=old_text, new_text=new_text)], "src/"
        )
        if problem:
            return problem
        new = [
            d.message
            for d in check_folder(session.folder, session.design)
            if d.message not in session.differences
        ]
        if new:
            _restore(backup)
            return f"Undone: it changes the structure ({new[0]}). Change only behaviour."
        try:
            run = sandbox.run_tests(session.folder)
        except sandbox.SandboxError as error:
            _restore(backup)
            return f"The tests can't run: {error}"
        now = _statuses(run)
        caught = [k for k, s in now.items() if s in FAILED and session.before.get(k) == "passed"]
        if not caught:
            _restore(backup)
            return "Undone: no test caught this. Choose a different mistake."
        session.caught, session.criterion, session.description = caught, criterion, description
        return f"Caught by {', '.join(k.split('::')[-1] for k in caught[:5])}."

    return [inject_bug]


async def propose_bug(ws: Workspace, progress: Progress, *, provider=None) -> Reply:
    """A proposal with one realistic bug that a test catches (shown before it's applied)."""
    ws = Workspace(ws.root)
    design, requirements = ws.read_design(), ws.read_requirements()
    if design is None or requirements is None or not ws.files_of("tests"):
        return Reply(AGENT_NAME, "There are no tests yet to demonstrate this with.")
    if injected_bug(ws):
        return Reply(AGENT_NAME, "A bug is already injected. Undo it first.")
    if any((proposal_task(ws, p.id) or {}).get("kind") == "bug" for p in ws.list_proposals()):
        return Reply(
            AGENT_NAME, "A proposed bug is waiting in the Tests tab. Accept or discard it."
        )
    progress("Checking that all tests pass first …")
    run = _current_run(ws)
    if not run.get("ok"):
        return Reply(AGENT_NAME, "All tests must pass first, or a new failure wouldn't show.")
    criteria = [
        f"{c.id}: {c.text}" for r in requirements.requirements for c in r.acceptance_criteria
    ]
    files = "\n".join(f"{VIRTUAL_ROOT}/{f}" for f in ws.files_of("code") if f.startswith("src/"))
    prompt = (
        "ACCEPTANCE CRITERIA:\n" + "\n".join(criteria) + f"\n\nCODE FILES:\n{files}\n\n"
        "YOUR TASK:\nInject one small, realistic bug."
    )
    proposal = ws.start_proposal("Inject bug")
    session = _BugSession(
        ws,
        proposal.path,
        design,
        {c.id for r in requirements.requirements for c in r.acceptance_criteria},
        _statuses(run),
        {d.message for d in check_folder(ws.root, design)},
    )
    progress("The Bug Fixer chooses a realistic mistake …")
    try:
        async with file_server(
            proposal.path, virtual=VIRTUAL_ROOT, tools=FILE_TOOLS
        ) as files_server:
            for attempt in range(2):
                agent = _tool_only_agent(
                    BUG_INSTRUCTIONS, _bug_tools(session), files_server, session
                )
                try:
                    await run_agent(
                        agent,
                        prompt,
                        ws.root,
                        action="Choose a bug to inject",
                        why="Show that the tests catch bugs (C7)",
                        provider=provider,
                        max_turns=MAX_TURNS,
                    )
                    break
                except MaxTurnsExceeded:
                    # Seen in the step 19 check (1 of 3 on a TypeScript project): it spent
                    # every step reading files and never tried a bug. Once more, with a hint.
                    if session.attempts or attempt:
                        break
                    log_event(ws.root, AGENT_NAME, "Ran out of steps before trying a bug")
                    prompt += (
                        "\n\nIMPORTANT: read only the one file you want to change, then "
                        "call inject_bug right away."
                    )
    except FileAccessError as error:
        ws.discard_proposal(proposal.id)
        raise LLMError(str(error)) from error
    except BaseException:
        ws.discard_proposal(proposal.id)
        raise
    if not session.caught:
        ws.discard_proposal(proposal.id)
        return Reply(
            AGENT_NAME,
            "I couldn't find a small bug that a test catches. That can mean the tests have a "
            "gap, or that I ran out of attempts.",
        )
    data = {
        "kind": "bug",
        "criterion": session.criterion,
        "description": session.description,
        "tests": session.caught,
    }
    write_atomically(_task_path(ws, proposal.id), json.dumps(data, ensure_ascii=False))
    ws.proposal_files(proposal.id)
    return Reply(
        AGENT_NAME,
        f"Proposed bug: {session.description} It breaks {session.criterion}. "
        "Accept it in the Tests tab to see the tests catch it.",
    )


async def propose_mutant(ws: Workspace, progress: Progress, *, mutant_id: str) -> Reply:
    """Step 35: a mutant the tests caught, proposed as the injected bug. No model: the change
    comes from the mutation run's rules, and the tests run once to show which catch it."""
    from app.core import mutation

    ws = Workspace(ws.root)
    if injected_bug(ws):
        return Reply(AGENT_NAME, "A bug is already injected. Undo it first.")
    mutant = mutation.find(ws, mutant_id)
    if mutant is None:
        return Reply(
            AGENT_NAME, f"{mutant_id} isn't in a current mutation run. Run the mutants again."
        )
    if mutant.status not in mutation.CAUGHT:
        return Reply(AGENT_NAME, f"{mutant.id} wasn't caught by the tests, so it shows nothing.")
    progress("Checking that all tests pass first …")
    run = _current_run(ws)
    if not run.get("ok"):
        return Reply(AGENT_NAME, "All tests must pass first, or a new failure wouldn't show.")
    proposal = ws.start_proposal(f"Inject {mutant.id}")
    try:
        path = proposal.path / mutant.file
        path.write_bytes(mutation.apply(path.read_bytes(), mutant.site))
        progress(f"Running the tests with {mutant.id} in Docker …")
        after = sandbox.run_tests(proposal.path)
    except (ValueError, sandbox.SandboxError) as error:
        ws.discard_proposal(proposal.id)
        return Reply(AGENT_NAME, f"{mutant.id} can't be injected: {error}")
    except BaseException:
        ws.discard_proposal(proposal.id)
        raise
    before = _statuses(run)
    caught = [k for k, s in _statuses(after).items() if s in FAILED and before.get(k) == "passed"]
    if not caught:
        ws.discard_proposal(proposal.id)
        return Reply(
            AGENT_NAME,
            f"With all tests, nothing fails for {mutant.id} now (it was caught when only the "
            "tests of its criteria ran). Choose another mutant.",
        )
    description = f"{mutant.description} ({mutant.id}, from mutation testing)."
    data = {
        "kind": "bug",
        "criterion": mutant.criteria[0],
        "description": description,
        "tests": caught,
    }
    write_atomically(_task_path(ws, proposal.id), json.dumps(data, ensure_ascii=False))
    ws.proposal_files(proposal.id)
    log_event(ws.root, AGENT_NAME, f"Proposed {mutant.id} as the injected bug (no model)")
    return Reply(
        AGENT_NAME,
        f"Proposed bug: {description} It breaks {', '.join(mutant.criteria)}. Accept it in the "
        "Tests tab to see the tests catch it.",
    )


def accept_bug(ws: Workspace, proposal_id: str) -> None:
    """Applies the bug, and remembers how to take it back."""
    task = proposal_task(ws, proposal_id)
    if not task or task.get("kind") != "bug":
        raise WorkspaceError("That isn't a proposed bug.")
    statuses = dict(ws.refresh_status().artefacts)
    before = fingerprint(ws)
    commit = ws.accept_proposal(proposal_id, f"Injected bug: {title(task['description'])}")
    record = {
        "commit": commit,
        "statuses": statuses,
        "fingerprint": before,
        "criterion": task["criterion"],
        "description": task["description"],
        "tests": task["tests"],
    }
    path = ws.root / PROPOSALS_DIR / BUG_RECORD
    path.parent.mkdir(exist_ok=True)
    write_atomically(path, json.dumps(record, ensure_ascii=False))


def _restore_statuses(ws: Workspace, record: dict[str, Any]) -> None:
    """If code and tests are exactly as before the bug, so are their statuses."""
    fresh = Workspace(ws.root)
    if fingerprint(fresh) != record["fingerprint"]:
        return
    state = fresh.load_state()
    for artefact in ("code", "tests", "deployment"):
        state.artefacts[artefact] = record["statuses"][artefact]
    fresh.save_state(state)


def undo_bug(ws: Workspace) -> None:
    record = injected_bug(ws)
    if record is None:
        raise WorkspaceError("No bug is injected.")
    ws.revert_commit(record["commit"], "Undo the injected bug")
    _restore_statuses(ws, record)
    _forget_bug(ws)
    for proposal in ws.list_proposals():  # a fix for this bug has nothing left to fix
        if (proposal_task(ws, proposal.id) or {}).get("kind") == "fix":
            ws.discard_proposal(proposal.id)


# ---------------------------------------------------------------- jobs


def fix_job(ws: Workspace, announcement: str, **kwargs: Any):
    return _job(ws, announcement, fix, **kwargs)


def fix_all_job(ws: Workspace, announcement: str):
    return _job(ws, announcement, fix_all)


def bug_job(ws: Workspace, announcement: str):
    return _job(ws, announcement, propose_bug)


def mutant_bug_job(ws: Workspace, announcement: str, mutant_id: str):
    return _job(ws, announcement, propose_mutant, mutant_id=mutant_id)


def _job(ws: Workspace, announcement: str, action, **kwargs: Any):
    chat = ChatLog(ws.root)
    announced: list[bool] = []

    async def run(progress: Progress) -> Reply:
        if not announced:
            chat.append("system", announcement)
            announced.append(True)
        reply = await action(ws, progress, **kwargs)
        chat.append("assistant", reply.text, agent=reply.agent, context={"tab": "tests"})
        return reply

    return run
