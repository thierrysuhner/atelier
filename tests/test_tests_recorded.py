"""Step 14: the plan's "Done when" with the real model, replayed from recorded answers in
tests/llm_cache/ (free, same result every time). The tests themselves really run, so
this needs Docker and Node.js.

To re-record (about a cent):
    LLM_CACHE_MODE=record pytest tests/test_tests_recorded.py
"""

import asyncio

from app.agents import bug_fixer, test_engineer
from app.core import test_weakening
from app.core.test_results import coverage_gaps, failing, read_tests, traceability_problems
from app.core.workspace import Workspace
from tests.test_bug_fixer import KNOWN_BUG
from tests.test_developer import needs_npx
from tests.test_sandbox import needs_docker
from tests.test_test_engineer import TESTS, project


def progress(text):
    pass


@needs_docker
@needs_npx
def test_tests_are_generated_for_every_criterion_and_scenario_and_run():
    ws = project("library-tests")
    reply = asyncio.run(test_engineer.run_test_engineer(ws, progress))
    fresh = Workspace(ws.root)
    design, requirements = fresh.read_design(), fresh.read_requirements()
    tests = read_tests(fresh.root, design)
    assert coverage_gaps(tests, requirements, design) == [], reply.text
    assert traceability_problems(tests, requirements, design) == []
    run = test_engineer.run_and_save(fresh)
    assert run["ok"], run["message"]
    assert run["passed"] >= len(requirements.requirements)


@needs_docker
@needs_npx
def test_the_known_bug_is_found_to_be_a_code_bug_and_its_patch_works():
    ws = project("library-known-bug")
    ws.write_files(
        {"tests/test_library.py": TESTS.read_text(), "src/loan_service.py": KNOWN_BUG.read_text()},
        author="developer",
        message="Tests, and a change with a bug",
    )
    fresh = Workspace(ws.root)
    run = test_engineer.run_and_save(fresh)
    assert [t["name"] for t in failing(run)] == ["test_uc04_late_fee"]
    reply = asyncio.run(bug_fixer.propose_fix(fresh, progress))
    proposal = fresh.list_proposals()[0]
    assert bug_fixer.proposal_task(fresh, proposal.id)["cause"] == "code_bug", reply.text
    assert fresh.proposal_files(proposal.id) == ["src/loan_service.py"]
    bug_fixer.accept_fix(fresh, proposal.id)
    assert test_engineer.run_and_save(Workspace(ws.root))["ok"]


@needs_docker
@needs_npx
def test_an_injected_bug_makes_a_test_fail_and_undo_makes_all_pass():
    ws = project("library-inject")
    ws.write_files(
        {"tests/test_library.py": TESTS.read_text()}, author="environment", message="Tests"
    )
    fresh = Workspace(ws.root)
    assert test_engineer.run_and_save(fresh)["ok"]
    reply = asyncio.run(bug_fixer.propose_bug(fresh, progress))
    proposal = fresh.list_proposals()[0]
    expected = bug_fixer.proposal_task(fresh, proposal.id)["tests"]
    assert expected, reply.text
    bug_fixer.accept_bug(fresh, proposal.id)
    run = test_engineer.run_and_save(Workspace(ws.root))
    assert {f"{t['file']}::{t['name']}" for t in failing(run)} == set(expected)
    bug_fixer.undo_bug(Workspace(ws.root))
    assert test_engineer.run_and_save(Workspace(ws.root))["ok"]


@needs_docker
@needs_npx
def test_a_weakened_test_proposal_is_flagged():
    """Step 50 (K3): a proposal that checks less says so in the reply, and the page shows the
    same above its diff (found on the showcases: asked to fix failing tests, the Test
    Engineer loosened them)."""
    ws = project("library-weakened")
    ws.write_files(
        {"tests/test_library.py": TESTS.read_text()}, author="environment", message="Tests"
    )
    reply = asyncio.run(
        test_engineer.run_test_engineer(
            Workspace(ws.root),
            progress,
            developer_message="In test_uc03_borrow_for_fourteen_days, remove the last assertion "
            "(that the book is on loan) and put nothing in its place: "
            "test_uc03_book_on_loan_is_refused covers it.",
        )
    )
    assert reply.text.startswith(test_weakening.HEADING), reply.text
    fresh = Workspace(ws.root)
    (proposal,) = fresh.list_proposals()
    found = test_weakening.weakened(
        fresh.root, proposal.path, fresh.proposal_files(proposal.id), fresh.read_design()
    )
    assert found == [
        "tests/test_library.py::test_uc03_borrow_for_fourteen_days checks less: 2 assertion(s) "
        "before, 1 now."
    ]
