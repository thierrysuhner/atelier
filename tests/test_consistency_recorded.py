"""Step 17: the plan's tests with the real model, replayed from recorded answers in
tests/llm_cache/ (free, same result every time). The bug report runs the whole flow:
the tests really run in Docker, and so does the smoke test.

To re-record (a few cents):
    LLM_CACHE_MODE=record pytest tests/test_consistency_recorded.py
"""

import asyncio

from app.agents import consistency, devops, test_engineer
from app.core import change as plans
from app.core.phases import PhaseController
from app.core.workspace import Workspace
from tests.change_driver import drive
from tests.test_developer import needs_npx
from tests.test_drift import edit, maintenance_project
from tests.test_sandbox import needs_docker


def progress(text):
    pass


def test_the_plan_for_a_changed_late_fee_reaches_requirements_design_code_and_tests():
    ws = maintenance_project("library-change-plan")
    reply = asyncio.run(
        consistency.plan_change(
            ws,
            progress,
            "Late returns cost more now: the late fee is 1.00 per day instead of 0.50.",
        )
    )
    change = plans.load(Workspace(ws.root))
    assert change is not None, reply.text
    updated = [s["artefact"] for s in change["steps"] if s["action"] == "update"]
    assert updated == ["requirements", "design", "code", "tests"], plans.plan_text(change)
    assert change["kind"] == "changed_requirement"
    assert any("REQ-004-AC2" in s["affects"] for s in change["steps"])


def _approved_with_an_unnoticed_bug(name: str) -> Workspace:
    """The example in maintenance, where returning a book forgets to make it available
    again, and no test checks that (its assertion was removed): all approved."""
    ws = maintenance_project(name)
    edit(ws, "src/loan_service.py", "        book.on_loan = False\n", "")
    edit(ws, "tests/test_library.py", "    assert not repository.find_book(book.id).on_loan\n", "")
    ws._commit_all("A change with a bug, and a weaker test", author="developer")
    fresh = Workspace(ws.root)
    assert test_engineer.run_and_save(fresh)["ok"]  # the bug isn't noticed
    for artefact in ("code", "tests"):
        PhaseController(Workspace(ws.root)).approve(artefact)
    assert devops.run_and_save(Workspace(ws.root))["ok"]
    PhaseController(Workspace(ws.root)).approve("deployment")
    return Workspace(ws.root)


@needs_docker
@needs_npx
def test_a_bug_report_gets_a_failing_test_before_the_fix(monkeypatch):
    ws = _approved_with_an_unnoticed_bug("library-bug-report")
    runs = []
    real_run = test_engineer.run_and_save

    def recording(workspace):
        result = real_run(workspace)
        runs.append((result["failed"] + result["errors"], _fixed(workspace)))
        return result

    monkeypatch.setattr(test_engineer, "run_and_save", recording)
    reply = asyncio.run(
        consistency.plan_change(
            ws, progress, "Bug: after a member returns a book, it still shows as on loan."
        )
    )
    change = plans.load(Workspace(ws.root))
    assert change is not None and change["kind"] == "bug_report", reply.text
    order = [s["artefact"] for s in change["steps"] if s["action"] == "update"]
    assert order == ["tests", "code"]
    assert drive(ws, log=progress) == "done"
    # A test failed while the bug was still in the code, and all pass after the fix.
    assert any(failing and not fixed for failing, fixed in runs), runs
    assert runs[-1] == (0, True), runs
    log = (ws.root / plans.CHANGELOG).read_text()
    assert "bug report" in log and "| tests | updated" in log and "| code | updated" in log


def _fixed(ws: Workspace) -> bool:
    return "on_loan = False" in (ws.root / "src" / "loan_service.py").read_text()
