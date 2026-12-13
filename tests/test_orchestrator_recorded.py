"""Step 11: the plan's three scenarios with the real model, replayed from recorded
answers in tests/llm_cache/ (free, same result every time).

To re-record (a few cents):
    LLM_CACHE_MODE=record pytest tests/test_orchestrator_recorded.py
"""

import asyncio

from app.agents import orchestrator as o
from app.core.chat import ChatLog
from app.core.phases import PhaseController
from app.tools.example import create

CONTEXT = {"tab": "design"}


def say(ws, message, context=CONTEXT):
    ChatLog(ws.root).append("developer", message, context=context)
    return asyncio.run(o.chat_job(ws, message, context)(lambda text: None))


def line(ws) -> str:
    return [m for m in ChatLog(ws.root).messages() if m.role == "system"][-1].text


def test_why_goes_to_the_architect():
    ws = create("orchestrator-why")
    before = ws.head()
    reply = say(ws, "Why is Loan a separate class?", {"tab": "design", "element": "class:Loan"})
    assert reply.agent == "Architect" and "D-002" in reply.text
    assert line(ws).startswith("Orchestrator → Architect (explanation)")
    assert ws.head() == before and ws.list_proposals() == []


def test_a_new_requirement_goes_to_the_analyst_and_makes_the_design_stale():
    ws = create("orchestrator-requirement")
    PhaseController(ws).approve("design")
    reply = say(
        ws,
        "add requirement: export to CSV. The librarian can export the whole catalogue as a "
        "CSV file with the columns title, author, and on loan (yes or no).",
    )
    assert reply.agent == "Requirements Analyst", reply.text
    assert line(ws).startswith("Orchestrator → Requirements Analyst")
    proposals = ws.list_proposals()
    assert len(proposals) == 1, reply.text
    assert "out of date" in reply.text
    assert ws.load_state().artefacts["design"] == "approved"  # nothing changed yet (R5)
    ws.accept_proposal(proposals[0].id)
    assert ws.load_state().artefacts["design"] == "stale"
    assert any("csv" in r.title.lower() for r in ws.read_requirements().requirements)


def test_generating_code_before_the_design_is_approved_is_refused():
    ws = create("orchestrator-refusal")
    before = ws.load_state().to_json()
    reply = say(ws, "generate the code")
    assert reply.agent == "Orchestrator"
    assert reply.text == "The code phase can't start yet: Approve the design first."
    assert line(ws).startswith("Orchestrator: checking the phase rules")
    assert ws.load_state().to_json() == before


# Reviews of PR #5: questions, remarks, and a declined suggestion must not become paid
# change jobs; a demanded change on a question route must. The router decides with the
# asks_for_change flag of the question tools.
CHANGES = {"requirements_analyst", "architect_change", "architect_alternative",
           "developer_change", "test_engineer", "devops_change", "consistency_keeper"}  # fmt: skip
NOT_CHANGES = [
    ("Please explain why the hold worker is needed instead of a cron job.", "code"),
    ("I'd like to know which tests use the database.", "code"),
    ("I don’t understand REQ-003.", "requirements"),
    ("Walk me through how a loan is returned and what happens when a fee is not paid.", "design"),
    ("No, that is not needed.", "design"),
    ("OK thanks, it is not used anywhere anyway.", "code"),
    ("I see, so the fee must be charged per day.", "code"),
    ("Write a short summary of what the LoanService does.", "code"),
    ("That isn’t related to REQ-003, never mind.", "requirements"),
    ("Make sure I understand: a member can borrow at most three books.", "design"),
]
DEMANDS = [
    (
        "Two things in the code don't meet the requirements: the late fee is 0.40 per day "
        "instead of 0.50 (REQ-004), and returning a book that isn't on loan doesn't raise "
        "an error.",
        "code",
    ),
    ("Store the loans in a SQLite database instead of a JSON file.", "design"),
]


def _project():
    ws = create("orchestrator-asks")  # routing changes nothing, so one project for all
    PhaseController(ws).approve("design")
    PhaseController(ws).start("code")
    return ws


def _route(ws, message, tab):
    return asyncio.run(o.decide(ws, message, {"tab": tab}))


def test_questions_remarks_and_declines_stay_questions():
    ws = _project()
    wrong = [(m, r.name) for m, tab in NOT_CHANGES if (r := _route(ws, m, tab)).name in CHANGES]
    assert wrong == []


def test_a_demanded_change_becomes_a_change():
    ws = _project()
    assert [_route(ws, m, tab).name in CHANGES for m, tab in DEMANDS] == [True, True]


def test_the_message_from_the_large_test_becomes_a_change():
    """Review of PR #5: the exact message that went to the Analyst as a question in the
    large end-to-end test, in the Code tab of a project past the code phase. Whichever tool
    the model picks (a change tool, or a question tool with asks_for_change), it must
    become a change: a change plan, as the code was approved."""
    from tests.test_orchestrator import REPORTED
    from tests.test_test_engineer import project

    ws = project("orchestrator-reported")
    route = _route(ws, REPORTED, "code")
    assert route.name == "consistency_keeper", route


def test_a_fix_of_the_system_tests_after_deployment_reaches_the_test_engineer():
    """Step 50 (K8), the "Done when": on the medium showcase this became a change plan, and
    the Consistency Keeper answered that code and design match."""
    from tests.test_drift import maintenance_project

    ws = maintenance_project("orchestrator-test-fix")
    message = (
        "The system tests log in with a guessed admin password, so most of them fail. Fix "
        "the tests: take the login from config.example."
    )
    route = o._changes_after_deployment(ws, _route(ws, message, "tests"))
    assert (route.name, route.only_tests, route.system) == ("test_engineer", True, True), route
    route = _route(ws, "run the system tests", "tests")
    assert (route.name, route.system) == ("run_tests", True), route


def test_a_question_with_a_code_change_in_p4_reaches_the_developer():
    """Step 50 (N5): on 2026-12-09 a message like this, in the Code tab of the code phase,
    went to the Consistency Keeper."""
    from tests.test_test_engineer import project

    ws = project("orchestrator-p4", phase="code")
    message = (
        "Why is the fee calculated in LoanService and not in Loan? Also, the program can't be "
        "used in a browser yet: add the missing start page."
    )
    assert _route(ws, message, "code").name == "developer_change"
