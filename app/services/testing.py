"""P5: the tests' results by use case, explaining and fixing failures, accepting failures
and gaps, and the injected-bug demo (step 14)."""

from __future__ import annotations

from typing import Any

from app.agents import bug_fixer, test_engineer
from app.core import change as plans
from app.core import mutation, test_weakening
from app.core.chat import ChatLog, Reply, sentence
from app.core.llm import LLMError, log_event
from app.core.phases import PHASES
from app.core.schemas import DesignModel, RequirementsDoc
from app.core.system_tests import level
from app.core.test_results import (
    accept_failures,
    accepted_failures,
    base_name,
    coverage_gaps,
    failing,
    last_run,
    open_failures,
    open_gaps,
    property_gaps,
    read_tests,
    revoke_gap,
    run_is_current,
    skipped_only_gaps,
    traceability_problems,
)
from app.core.workspace import Proposal, Workspace, WorkspaceError
from app.languages import adapter_for, is_supported
from app.services import JobSpec, Notice, artefacts
from app.services.artefacts import rerun_tests_job
from app.tools import sandbox


def use_case_of(test, requirements: RequirementsDoc, design: DesignModel) -> str:
    """The use case a test belongs to, from what it verifies."""
    ids = set(test.verifies)
    for use_case in design.use_cases:
        if use_case.id in ids:
            return use_case.id
    for scenario in design.scenarios:
        if scenario.id in ids:
            return scenario.use_case_id
    parents = {i.rsplit("-AC", 1)[0] for i in ids}
    for use_case in design.use_cases:
        if parents & set(use_case.requirement_ids):
            return use_case.id
    return "Other"


def result_groups(ws: Workspace, design, requirements, run) -> dict[str, list[dict[str, Any]]]:
    """The last run's results, grouped by use case."""
    tests = {f"{t.file}::{t.name}": t for t in read_tests(ws.root, design)}
    record = bug_fixer.injected_bug(ws)
    caught = set(record["tests"]) if record else set()
    groups: dict[str, list[dict[str, Any]]] = {}
    for result in run.get("tests", []):
        key = f"{result.get('file')}::{base_name(result['name'])}"
        info = tests.get(key)
        group = use_case_of(info, requirements, design) if info else "Other"
        full = f"{result.get('file')}::{result['name']}"
        groups.setdefault(group, []).append(
            {
                "id": f"test:{full}",
                "name": result["name"],
                "file": result.get("file"),
                "status": result["status"],
                "caught_bug": full in caught and result["status"] != "passed",
                "level": level(info) if info else "unit",
                "verifies": list(info.verifies) if info else [],
                "seconds": round(result.get("duration") or 0, 3),
                "message": result.get("message"),
                "counterexample": result.get("counterexample"),
            }
        )
    return groups


def state(ws: Workspace) -> dict[str, Any] | None:
    """Everything the tests view shows above the files."""
    design, requirements = ws.read_design(), ws.read_requirements()
    if design is None or requirements is None:
        return None
    current_state = ws.refresh_status()
    result: dict[str, Any] = {"has_tests": bool(ws.files_of("tests")), "can_write": False,
                              "blocked": None}  # fmt: skip
    if not result["has_tests"]:
        # From P4 on (W4 of the 2026-12-11 night check: a restored older version in P7).
        if PHASES.index(current_state.phase) >= PHASES.index("tests"):
            # A running change writes them in its own step (review of PR #15).
            if refusal := plans.tab_refusal(ws, "tests"):
                result["blocked"] = refusal
            elif current_state.artefacts["code"] == "approved":
                result["can_write"] = True
            else:
                result["blocked"] = (
                    "The Test Engineer works from the approved code. Approve it first."
                )
        return result
    in_change = plans.tab_refusal(ws, "tests")
    readable = is_supported(design.tech_stack.language)
    run = last_run(ws)
    current = bool(run and run_is_current(ws, run))
    record = bug_fixer.injected_bug(ws)
    tests = read_tests(ws.root, design)
    names = {u.id: u.name for u in design.use_cases}
    saved = accepted_failures(ws)
    can_inject = bool(run and run.get("ok") and current) and record is None and not in_change
    result.update(
        run=(
            {
                "current": current,
                "ok": bool(run.get("ok")),
                "failing": bool(failing(run)),
                "summary": test_engineer.run_summary(run),
                "groups": [
                    {
                        "id": group,
                        "title": f"{group}: {names[group]}" if group in names else group,
                        "tests": rows,
                    }  # fmt: skip
                    for group, rows in sorted(result_groups(ws, design, requirements, run).items())
                ],
                "failures": [
                    {
                        "key": f"{t.get('file')}::{t['name']}",
                        "name": t["name"],
                        "message": (t.get("message") or "")[:1500],
                        "counterexample": t.get("counterexample"),
                    }  # fmt: skip
                    for t in failing(run)
                ]
                if current
                else [],
            }
            if run
            else None
        ),
        injected_bug=(
            {"description": record["description"], "criterion": record["criterion"]}
            if record
            else None
        ),
        can_inject=can_inject,
        fix_refusal=in_change,
        accept=(
            {
                "failures": [f"{t.get('file')}::{t['name']}" for t in open_failures(ws, run)],
                "gaps": open_gaps(ws),
            }
            if current
            else None
        ),
        accepted={
            "tests": saved["tests"],
            "reason": saved["reason"],
            "gaps": saved["accepted_gaps"],
        },
        warnings=[
            *(
                [
                    *coverage_gaps(tests, requirements, design),
                    *(skipped_only_gaps(tests, run, requirements, design) if run else []),
                    *traceability_problems(tests, requirements, design),
                    *property_gaps(tests, design),
                ]
                if readable
                # Found in the 2026-12-11 night check: a Go project showed "… has no test."
                # for all 44 criteria, as open_gaps already knows nothing can be said.
                else [
                    f"Which test verifies which requirement can't be read for "
                    f"{design.tech_stack.language}, so coverage isn't checked."
                ]
            ),
            *(mutation.warnings(mutation.last_run(ws)) if mutation.is_current(ws) else []),
        ],
        mutation=mutation_state(ws, design, can_inject, in_change),
        proposals=[
            task_proposal(ws, p) for p in ws.list_proposals() if bug_fixer.proposal_task(ws, p.id)
        ],  # fmt: skip
    )
    return result


def mutation_state(
    ws: Workspace, design: DesignModel, can_inject: bool, refusal: str | None
) -> dict[str, Any]:
    """Step 35: the last mutation run, its scores per criterion, and each mutant."""

    available = adapter_for(design.tech_stack.language).mutation_test_command([]) is not None
    result = mutation.last_run(ws)
    current = bool(result) and mutation.is_current(ws, result)
    return {
        "available": available,
        "note": None
        if available
        else f"Mutation testing isn't available for {design.tech_stack.language}.",
        # Running the mutants changes nothing (a copy runs in Docker), so it is allowed
        # during a change too; writing a test or injecting a mutant is not.
        "can_run": available,
        "refusal": refusal,
        "run": (
            {
                "current": current,
                "time": result.get("time"),
                "summary": mutation.summary(result),
                "min_score": mutation.MIN_SCORE,
                "criteria": [{"id": c, **entry} for c, entry in mutation.scores(result).items()],
                "requirements": [
                    {"id": r, **entry} for r, entry in mutation.requirement_scores(result).items()
                ],
                "mutants": [
                    {
                        "id": m.id,
                        "file": m.file,
                        "line": m.line,
                        "function": m.function,
                        "rule": m.rule,
                        "change": m.site.description,
                        "old": m.old,
                        "new": m.new,
                        "criteria": m.criteria,
                        "tests": len(m.tests),
                        "status": m.status,
                    }  # fmt: skip
                    for m in mutation.mutants_of(result)
                ],
                "can_write_test": current and not refusal,
                "can_inject": current and can_inject,
            }
            if result
            else None
        ),
    }


def mutation_job(ws: Workspace) -> JobSpec:
    """Runs the mutants in Docker (no AI) and saves the result."""
    chat = ChatLog(ws.root)
    announced: list[bool] = []

    async def run(progress) -> Reply:
        if not announced:
            chat.append(
                "system",
                "Mutation testing changes the code in small ways, one place at a time, and "
                "runs the tests of each criterion on every change (no AI, in Docker).",
            )
            announced.append(True)
        try:
            result = mutation.run(Workspace(ws.root), progress)
        except (mutation.MutationError, sandbox.SandboxError) as error:
            raise LLMError(str(error)) from error
        found = mutation.summary(result)
        log_event(ws.root, mutation.AGENT_NAME, f"Ran {found['total']} mutants")
        if not found["total"]:
            text = (
                "No mutants: no method is linked to an acceptance criterion (by its contract "
                "or an Implements: tag)."
            )
        else:
            text = (
                f"The tests caught {found['caught']} of {found['total']} mutants "
                f"(mutation score {round(100 * found['score'])} %)."
            )
            if found["survived"]:
                text += (
                    f" {found['survived']} survived: see them in the Tests tab, where the "
                    "Test Engineer can write a test for each."
                )
            if found["no_tests"]:
                text += f" {found['no_tests']} are in methods whose criteria have no test."
        reply = Reply(mutation.AGENT_NAME, text)
        chat.append("assistant", reply.text, agent=reply.agent, context={"tab": "tests"})
        return reply

    return JobSpec("Running the mutants", run)


def mutant_test_job(ws: Workspace, mutant: mutation.Mutant) -> JobSpec:
    """The Test Engineer writes a test that catches a surviving mutant (a proposal)."""
    requirements = ws.read_requirements()
    return JobSpec(
        f"Writing a test for {mutant.id}",
        test_engineer.test_engineer_job(
            ws,
            f"The Test Engineer writes a test that notices {mutant.id} ({mutant.description}).",
            developer_message=mutation.test_request(mutant, requirements),
            element=mutant.criteria[0] if mutant.criteria else None,
            mutant=mutant,
        ),
    )


def mutants_test_job(ws: Workspace, mutants: list[mutation.Mutant]) -> JobSpec:
    """The Test Engineer writes tests for all surviving mutants at once (one proposal)."""
    requirements = ws.read_requirements()
    return JobSpec(
        f"Writing tests for {len(mutants)} mutants",
        test_engineer.test_engineer_job(
            ws,
            f"The Test Engineer writes tests that notice the {len(mutants)} surviving mutants "
            f"({', '.join(m.id for m in mutants)}).",
            developer_message=mutation.tests_request(mutants, requirements),
            mutants=mutants,
        ),
    )


def inject_mutant_job(ws: Workspace, mutant_id: str) -> JobSpec:
    return JobSpec(
        f"Injecting {mutant_id}",
        bug_fixer.mutant_bug_job(
            ws, f"{mutant_id} from mutation testing is proposed as the injected bug.", mutant_id
        ),
    )


def task_proposal(ws: Workspace, proposal: Proposal) -> dict[str, Any]:
    """A Bug Fixer's fix or a proposed bug, shown with the tests."""
    task = bug_fixer.proposal_task(ws, proposal.id) or {}
    # Without saving: the page asks on every refresh, also while the Bug Fixer commits its
    # work at the end of its job, which already saves it (found in the review of PR #4).
    base = {"id": proposal.id, "label": proposal.label, "kind": task.get("kind"),
            "diff": ws.proposal_diff(proposal.id, save=False)}  # fmt: skip
    if task.get("kind") == "fix":
        # Step 50 (K3): a fixed test that checks less. Whenever the fix changes a test, not
        # only for cause test_bug: found in the review of PR #16, a kept test patch and then
        # a code fix made a "code_bug" fix that changed the test, unchecked.
        changes = ws.proposal_changes(proposal.id)
        changes_test = task["cause"] == "test_bug" or any(f.startswith("tests/") for f in changes)
        weak = artefacts.weakened_tests(ws, proposal, changes) if changes_test else []
        return {
            **base,
            "test": task["test"].split("::")[-1],
            "cause": bug_fixer.CAUSES[task["cause"]],
            "changes_test": changes_test,
            "explanation": task["explanation"],
            "weakened": {"heading": test_weakening.HEADING, "tests": weak} if weak else None,
        }
    return {**base, "criterion": task.get("criterion"), "description": task.get("description")}


def write_job(ws: Workspace) -> JobSpec:
    return JobSpec(
        "Writing the tests",
        test_engineer.test_engineer_job(
            ws, "The Test Engineer reads the requirements and the design and writes the tests."
        ),
    )


def run_job(ws: Workspace) -> JobSpec:
    return rerun_tests_job(ws, "The tests run in Docker.")


def explain_fix_job(ws: Workspace, test: str) -> JobSpec:
    name = test.split("::")[-1]
    return JobSpec(
        "Looking at the failure",
        bug_fixer.fix_job(ws, f"The Bug Fixer looks at {name}.", test=test),
    )


def fix_all_job(ws: Workspace) -> JobSpec:
    return JobSpec(
        "Fixing the failing tests",
        bug_fixer.fix_all_job(
            ws, "The Bug Fixer fixes the failing tests, one after the other, and applies each fix."
        ),
    )


def inject_bug_job(ws: Workspace) -> JobSpec:
    return JobSpec(
        "Choosing a bug",
        bug_fixer.bug_job(ws, "The Bug Fixer chooses a small, realistic bug to inject."),
    )


def undo_bug(ws: Workspace) -> tuple[list[Notice], JobSpec | None]:
    try:
        bug_fixer.undo_bug(ws)
    except WorkspaceError as error:
        return [Notice("error", str(error))], None
    return [Notice("success", "The injected bug is undone.")], rerun_tests_job(ws)


def accept_task(ws: Workspace, proposal: Proposal) -> tuple[list[Notice], JobSpec | None]:
    """Accept a fix or a proposed bug; the tests run again."""
    task = bug_fixer.proposal_task(ws, proposal.id) or {}
    try:
        if task.get("kind") == "fix":
            bug_fixer.accept_fix(ws, proposal.id)
        else:
            bug_fixer.accept_bug(ws, proposal.id)
    except WorkspaceError as error:
        return [Notice("error", str(error))], None
    return [Notice("success", sentence(f"Accepted: {proposal.label}"))], rerun_tests_job(ws)


def accept(ws: Workspace, reason: str) -> list[Notice]:
    """Accept the current failures and coverage gaps, with a reason."""
    run = last_run(ws)
    names = [f"{t.get('file')}::{t['name']}" for t in failing(run)] if run else []
    try:
        accept_failures(ws, names, reason, [*accepted_failures(ws)["gaps"], *open_gaps(ws)])
    except WorkspaceError as error:
        return [Notice("error", str(error))]
    return [Notice("success", "Accepted, with your reason.")]


def take_back_gap(ws: Workspace, element: str) -> list[Notice]:
    revoke_gap(ws, element)
    return [Notice("info", f"{element} needs a test again.")]


def test_exists(ws: Workspace, element: str) -> bool:
    """The test the chat is about is still in the last run."""
    from app.core import system_tests

    found = set()
    for run in (last_run(ws) or {}, system_tests.last_run(ws) or {}):  # step 28: or a system test
        found |= {f"test:{t.get('file')}::{t['name']}" for t in run.get("tests", [])}
    return element in found


# ---------------------------------------------------------------- system tests (step 28)


def system_state(ws: Workspace, busy: bool = False) -> dict[str, Any] | None:
    """The system tests: written, last run (current?), failures, use cases without one."""
    from app.core import system_tests

    design = ws.read_design()
    if design is None:
        return None
    tests = system_tests.tests_of(ws, design)
    refusal = test_engineer.system_refusal(ws, waiting=not busy)
    in_change = plans.tab_refusal(ws, "tests")  # the change's plan writes and fixes them
    targets = test_engineer.system_interface(ws.root)
    run = system_tests.last_run(ws)
    current = bool(run and system_tests.run_is_current(ws, run))
    names = {u.id: u.name for u in design.use_cases}
    rows = []
    if run:
        by_key = {f"{t.file}::{base_name(t.name)}": t for t in tests}
        for result in run.get("tests", []):
            info = by_key.get(f"{result.get('file')}::{base_name(result['name'])}")
            rows.append({
                "id": f"test:{result.get('file')}::{result['name']}",
                "name": result["name"], "file": result.get("file"), "status": result["status"],
                "verifies": list(info.verifies) if info else [],
                "level": "browser" if system_tests.is_browser(str(result.get("file")))
                else "system",
                "use_case": next(
                    (u for u in names if info and system_tests.covers(info, u, design)), "Other"
                ),
                "seconds": round(result.get("duration") or 0, 3),
                "message": (result.get("message") or "")[:1500] or None,
            })  # fmt: skip
    saved = system_tests.accepted(ws)
    return {
        "count": len(tests),
        "browser_count": sum(1 for t in tests if system_tests.is_browser(t)),
        "can_write": refusal is None and in_change is None,
        # Step 39: browser tests, on request (a web page in the deployment is enough).
        "can_write_browser": in_change is None
        and test_engineer.browser_refusal(ws, waiting=not busy) is None,
        "blocked": in_change or refusal,
        "in_change": in_change,
        # A proposed change to tests/system waits: running now would run the old tests. Not
        # said while a job runs: it may be the one the job is still writing.
        "waiting": None if busy else system_tests.waiting_proposal(ws),
        "fixable": refusal is None
        and in_change is None
        and current
        and bool(system_tests.open_failures(ws, run)),
        "can_run": bool(tests) and bool(targets),
        "interface": [
            {"service": s, "port": p, "variable": system_tests_variable(s)} for s, p in targets
        ],  # fmt: skip
        "written_gaps": system_tests.written_gaps(ws, design) if tests else [],
        "run": (
            {
                "current": current,
                "ok": bool(run.get("ok")),
                "summary": test_engineer.run_summary(run),
                "message": run.get("message"),
                "time": run.get("time"),
                "tests": rows,
                "crashes": (run.get("services") or {}).get("crashes", {}),
                "log": run.get("log", "")[-4000:] if not run.get("structured") else "",
            }
            if run
            else None
        ),
        "open": (
            {
                "failures": [
                    f"{t.get('file')}::{t['name']}" for t in system_tests.open_failures(ws, run)
                ],
                "gaps": system_tests.open_gaps(ws, design, run),
            }  # fmt: skip
            if current
            else None
        ),
        "accepted": saved,
        "problem": system_tests.approval_problem(ws, design),
        "use_cases": [{"id": u, "name": n} for u, n in names.items()],
    }


def system_tests_variable(service: str) -> str:
    from app.tools import sandbox

    return sandbox.system_variable(service)


def system_write_job(ws: Workspace, message: str | None = None, browser: bool = False) -> JobSpec:
    if browser:  # step 39
        return JobSpec(
            "Writing the browser tests",
            test_engineer.system_test_job(
                ws,
                "The Test Engineer writes browser tests: each use case through the pages of "
                "the running software, in a browser.",
                developer_message=message,
                browser=True,
            ),
        )
    return JobSpec(
        "Writing the system tests",
        test_engineer.system_test_job(
            ws,
            "The Test Engineer writes system tests: each use case through the routes of the "
            "running software, from outside.",
            developer_message=message,
        ),
    )


def system_fix_job(ws: Workspace) -> JobSpec:
    """The failing system tests of the current run, fixed by the Test Engineer where they
    can run (against the deployment)."""
    from app.core import system_tests

    return JobSpec(
        "Fixing the system tests",
        test_engineer.system_test_job(
            ws,
            "The Test Engineer fixes the failing system tests against the deployment.",
            developer_message=system_tests.fix_request(system_tests.open_failures(ws), ws.root),
        ),
    )


def system_run_job(ws: Workspace) -> JobSpec:
    return JobSpec(
        "Running the system tests",
        test_engineer.system_run_job(
            ws, "The system tests run against the deployment in Docker (isolated network)."
        ),
    )


def system_accept(ws: Workspace, reason: str) -> list[Notice]:
    """Accept the current run's failing system tests and use cases without one."""
    from app.core import system_tests

    design = ws.read_design()
    run = system_tests.last_run(ws)
    try:
        system_tests.accept(
            ws,
            [f"{t.get('file')}::{t['name']}" for t in system_tests.failing(run)],
            system_tests.open_gaps(ws, design, run) if design else [],
            reason,
        )
    except WorkspaceError as error:
        return [Notice("error", str(error))]
    return [Notice("success", "Accepted, with your reason.")]
