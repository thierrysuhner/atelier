"""Step 42's "Done when" with the real model, replayed from recorded answers in
tests/llm_cache/ (free, same result every time). The tests really run, so this needs
Docker and Node.js.

A criterion the design can't meet: renewing a loan (REQ-003-AC4), with a test that calls
`LoanService.renew`, which the design doesn't have. No patch to the code can make it pass
without changing the design, so the ladder takes it up to the Architect on its own, and the
developer sees what was tried.

To re-record (a few cents):
    LLM_CACHE_MODE=record pytest tests/test_escalation_recorded.py
"""

import asyncio

from app.agents import bug_fixer, test_engineer
from app.core import change as plans
from app.core import fix_log
from app.core.phases import PhaseController
from app.core.schemas import AcceptanceCriterion
from app.core.workspace import Workspace
from app.services import escalation as service
from app.tools.example import example_decisions, example_design, example_requirements
from tests.test_developer import needs_npx
from tests.test_sandbox import needs_docker
from tests.test_test_engineer import TESTS, code_files

RENEW = '''

def test_uc03_renew_a_loan(library):
    """Verifies: REQ-003-AC4"""
    repository, catalog, members, loans = library
    book, member = catalog.add_book("Dune", "H"), members.register("Ann", "a@example.org")
    loan = loans.borrow(member.id, book.id)
    due = loan.due_date
    loans.renew(loan.id)
    assert repository.find_loan(loan.id).due_date == due + timedelta(days=14)
'''


def progress(text):
    pass


def renew_project(name: str) -> Workspace:
    """The library in P5 with a criterion its design has no method for."""
    requirements = example_requirements()
    borrow = next(r for r in requirements.requirements if r.id == "REQ-003")
    borrow.acceptance_criteria.append(AcceptanceCriterion(
        id="REQ-003-AC4",
        text="Given a book on loan, when the member renews the loan, then its due date "
        "moves 14 days later.",
    ))  # fmt: skip
    ws = Workspace.create(name, description=requirements.initial_description)
    ws.write_requirements(requirements.model_copy(update={"project": name}),
                          author="environment", message="Requirements")  # fmt: skip
    controller = PhaseController(ws)
    controller.approve("requirements")
    controller.start("design")
    design = example_design()  # borrow claims the criterion, but nothing can renew a loan
    service = next(c for c in design.classes if c.name == "LoanService")
    next(m for m in service.methods if m.name == "borrow").contract.acceptance_criteria.append(
        "REQ-003-AC4"
    )
    ws.write_design(design, author="environment", message="Design")
    ws.write_decisions(example_decisions(), author="environment", message="Decisions")
    controller = PhaseController(Workspace(ws.root))
    controller.approve("design")
    controller.start("code")
    code = code_files()
    code["src/loan_service.py"] = code["src/loan_service.py"].replace(
        "REQ-003-AC2, REQ-003-AC3", "REQ-003-AC2, REQ-003-AC3, REQ-003-AC4"
    )
    ws.write_files(code, author="environment", message="Code")
    controller = PhaseController(Workspace(ws.root))
    controller.approve("code")
    controller.start("tests")
    ws.write_files({"tests/test_library.py": TESTS.read_text() + RENEW},
                   author="environment", message="Tests")  # fmt: skip
    return Workspace(ws.root)


@needs_docker
@needs_npx
def test_a_failing_test_the_code_cant_fix_reaches_the_architect():
    ws = renew_project("library-renew")
    run = test_engineer.run_and_save(ws)
    assert [t["name"] for t in run["tests"] if t["status"] != "passed"] == [
        "test_uc03_renew_a_loan"
    ]
    reply = asyncio.run(bug_fixer.fix(Workspace(ws.root), progress))
    fresh = Workspace(ws.root)
    change = plans.load(fresh)
    assert change is not None and change["escalated"]["target"] == "design", reply.text
    design = next(s for s in change["steps"] if s["artefact"] == "design")
    assert design["status"] == "proposed", reply.text  # the Architect proposed, unasked
    (proposal,) = [p for p in fresh.list_proposals() if p.id in design["proposals"]]
    assert "design/design.json" in fresh.proposal_files(proposal.id)
    assert "renew" in (proposal.path / "design" / "design.json").read_text(encoding="utf-8")
    assert "Level 3 of the ladder" in reply.text
    problem = fix_log.test_key("tests/test_library.py::test_uc03_renew_a_loan")
    assert [e["level"] for e in fix_log.entries(fresh, problem)][-1] == 3
    (shown,) = service.problems(fresh)  # Waiting for you: its level and what was tried
    assert shown["level"] == 3 and shown["attempts"][0]["agent"] == "Bug Fixer"
