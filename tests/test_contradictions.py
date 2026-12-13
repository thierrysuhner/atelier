"""Step 36: requirements that can't all be true (Z3), the scope of a requirement meant for
the whole system, and the analyst's review for conflicts (a scripted model)."""

import asyncio
import json
import subprocess
import sys
import textwrap
from fractions import Fraction

import pytest

from app import config
from app.agents import requirements_review
from app.core import diagram_check
from app.core.contradictions import (
    design_conflicts,
    find,
    read_conditions,
    read_limits,
    requirement_conflicts,
    statements,
)
from app.core.requirements_check import blocking_problem, check
from app.core.schemas import RequirementsDoc
from app.core.workspace import Workspace
from tests import factories
from tests.test_llm import managed
from tests.test_llm_openrouter import ScriptedProvider, answer


def doc(*reqs: tuple[str, str, list[str]], kind: str = "functional") -> RequirementsDoc:
    """(id, description, [criterion texts])"""
    return RequirementsDoc.model_validate(
        {
            "project": "library",
            "initial_description": "A library.",
            "requirements": [
                {
                    "id": rid,
                    "title": f"Rule {rid}",
                    "type": kind,
                    "priority": "must",
                    "description": text,
                    "acceptance_criteria": [
                        {"id": f"{rid}-AC{n}", "text": c} for n, c in enumerate(criteria, 1)
                    ],
                }
                for rid, text, criteria in reqs
            ],
        }
    )


def limits(text: str) -> list[tuple]:
    return [(s.quantity, s.low, s.high) for s in read_limits("X", text)]


# ---------------------------------------------------------------- reading the limits


def test_the_typical_limits_are_read():
    assert limits("A member may borrow at most 3 books.") == [
        ("member · borrow · book", None, Fraction(3))
    ]
    assert limits("A member may borrow up to five books at a time.") == [
        ("member · borrow · book", None, Fraction(5))
    ]
    assert limits("A password has at least 8 characters.") == [
        ("password · hav · character", Fraction(8), None)
    ]
    assert limits("A member may have 3 or fewer open loans.") == [
        ("member · hav · open loan", None, Fraction(3))
    ]
    (fee,) = limits("The late fee is at most CHF 20.50.")
    assert fee[2] == Fraction("20.5") and fee[0].endswith("money chf")
    # A title without a subject: "per member" says whose it is.
    assert limits("At most 3 future bookings per member") == [
        ("member · hav · futur booking", None, Fraction(3))
    ]
    # "per week" is part of the quantity, not who.
    assert limits("A member may reserve at most 2 books per week.")[0][0].endswith("per week")


def test_ranges_and_units():
    day = 86400
    assert limits("A loan lasts between 1 and 30 days.") == [
        ("loan · last · seconds", Fraction(day), Fraction(30 * day))
    ]
    # Weeks and days are the same unit: 2 weeks and 14 days agree.
    two_weeks = read_limits("REQ-001", "A book can be borrowed for at most 2 weeks.")
    fourteen = read_limits("REQ-002", "Books can be borrowed for up to 14 days.")
    assert two_weeks[0].quantity == fourteen[0].quantity
    assert find(two_weeks + fourteen) == []


def test_text_that_cant_be_read_exactly_is_skipped():
    assert limits("Then they may borrow up to 5 books.") == []  # who are "they"?
    assert limits("Given a member with at least 3 loans, when they borrow, then it fails.") == []
    assert limits("A member may borrow at most 3.") == []  # three what?
    assert limits("If a member borrows more than 3 books, it is refused.") == []  # a situation
    assert limits("Pages load fast.") == []
    # Given/When describe a situation; only a criterion's Then part states a rule.
    req = doc(("REQ-001", "Borrowing.", ["Given a member may borrow at most 9 books, when x, "
                                         "then a member may borrow at most 3 books."]))  # fmt: skip
    assert [s.high for s in statements(req)] == [3]


# ---------------------------------------------------------------- Z3


def test_two_different_limits_conflict_with_exactly_those_criteria():
    req = doc(
        (
            "REQ-001",
            "Members borrow books.",
            ["Given a member, when they borrow, then a member may borrow at most 3 books."],
        ),  # fmt: skip
        ("REQ-002", "Loans are listed.", ["Then a member may borrow up to 5 books at a time."]),
        ("REQ-003", "Notes are short.", ["Then a note is at most 200 characters long."]),
    )
    (conflict,) = requirement_conflicts(req)
    assert conflict.sources == ["REQ-001-AC1", "REQ-002-AC1"]
    assert conflict.message().startswith("These can't all be true: REQ-001-AC1:")
    assert "at most 3 books" in conflict.message() and "up to 5 books" in conflict.message()
    # In the P1 quality check: a warning that names both criteria, not a block.
    (problem,) = [p for p in check(req) if p.kind == "contradiction"]
    assert problem.element == "REQ-001-AC1, REQ-002-AC1" and not problem.blocking
    assert blocking_problem(req) is None


def test_a_minimum_above_the_maximum_conflicts_and_the_same_limit_twice_doesnt():
    found = read_limits("REQ-001", "A password has at least 12 characters.")
    found += read_limits("REQ-002", "A password has at most 10 characters.")
    found += read_limits("REQ-003", "A password has at most 10 characters.")
    (conflict,) = find(found)
    assert len(conflict.statements) == 2 and conflict.sources[0] == "REQ-001"
    same = read_limits("REQ-001", "A loan lasts at most 4 hours.")
    same += read_limits("REQ-002", "A loan lasts between 1 and 4 hours.")
    assert find(same) == []


def test_contract_conditions_that_can_never_hold_together():
    pre = read_conditions("M.f (pre)", "M.f pre", "days > 30") + read_conditions(
        "M.f (pre)", "M.f pre", "days < 10"
    )
    (conflict,) = find(pre)
    assert conflict.message() == (
        'These can\'t all be true: M.f (pre): "days > 30"; M.f (pre): "days < 10".'
    )
    assert find(read_conditions("M.f (pre)", "M.f pre", "1 <= days <= 30")) == []
    assert len(read_conditions("M.f (pre)", "M.f pre", "1 <= days <= 30")) == 2
    # A line that describes a case states no fact.
    assert read_conditions("M.f (post)", "M.f post", "when count() == 0 one is created") == []


def test_the_design_check_reports_a_contract_that_contradicts_a_criterion():
    req = doc(("REQ-001", "Borrowing.", ["Then a member may borrow at most 3 books."]))
    design = factories.design()
    method = design.classes[0].methods[0]
    method.contract.pre = ["a member may borrow up to 5 books", "days > 30", "days < 10"]
    found = design_conflicts(req, design)
    assert {tuple(c.sources) for c in found} == {
        ("REQ-001-AC1", f"{design.classes[0].name}.{method.name} (pre)"),
        (f"{design.classes[0].name}.{method.name} (pre)",),
    }
    problems = [p for p in diagram_check.check(design, req) if p.kind == "contract_conflict"]
    assert len(problems) == 2 and all(not p.blocking and p.diagram == "class" for p in problems)
    # Conflicts between requirements alone are P1's, not repeated in the design check.
    both = doc(("REQ-001", "x.", ["Then a member may borrow at most 3 books."]),
               ("REQ-002", "y.", ["Then a member may borrow at most 5 books."]))  # fmt: skip
    method.contract.pre = []
    assert design_conflicts(both, design) == []


def test_a_requirement_for_every_page_linked_to_one_use_case_is_reported():
    design = factories.design()
    first = design.use_cases[0]
    for n in (2, 3):
        design.use_cases.append(first.model_copy(update={"id": f"UC-0{n}", "requirement_ids": []}))
    req = factories.requirements()
    nfr = req.requirements[0].model_copy(
        update={"type": "non-functional", "description": "Every page needs a login."}
    )
    req = req.model_copy(update={"requirements": [nfr, *req.requirements[1:]]})
    (problem,) = [p for p in diagram_check.check(design, req) if p.kind == "narrow_scope"]
    assert problem.element == "REQ-001" and not problem.blocking
    assert '"Every page"' in problem.message and "only UC-01 covers it" in problem.message
    for uc in design.use_cases:
        uc.requirement_ids = list(dict.fromkeys([*uc.requirement_ids, "REQ-001"]))
    assert not [p for p in diagram_check.check(design, req) if p.kind == "narrow_scope"]


def test_the_check_can_run_in_parallel_threads():
    """The API answers the page's requests in parallel threads; Z3 isn't thread-safe (the
    live check's server crashed). In its own process, so a crash can't end the tests."""
    code = textwrap.dedent("""
        import app.core
        from concurrent.futures import ThreadPoolExecutor
        from app.core.contradictions import find, read_limits
        found = read_limits("A", "A member may borrow at most 3 books.")
        found += read_limits("B", "A member may borrow up to 5 books.")
        def work(_):
            return all(len(find(found)) == 1 for _ in range(100))
        with ThreadPoolExecutor(8) as pool:
            print(all(pool.map(work, range(8))))
    """)
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                          timeout=120)  # fmt: skip
    assert done.returncode == 0 and done.stdout.strip() == "True", done.stderr[-500:]


# ---------------------------------------------------------------- the analyst's review


@pytest.fixture
def ws(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    ws = Workspace.create("library", description="A library.")
    ws.write_requirements(
        doc(("REQ-001", "Members borrow books.", ["Then the loan is saved."]),
            ("REQ-002", "Children borrow only children's books.", ["Then it is refused."])),
        author="environment", message="Requirements",
    )  # fmt: skip
    return ws


class Recording(ScriptedProvider):
    """The scripted answers, and what the model was sent."""

    def __init__(self, scripts):
        super().__init__(scripts)
        self.inputs: list[str] = []

    def get_model(self, model_name):
        model = super().get_model(model_name)
        if not getattr(model, "recorded", False):
            original = model.get_response

            async def get_response(*args, **kwargs):
                self.inputs.append(f"{args} {kwargs}")
                return await original(*args, **kwargs)

            model.get_response, model.recorded = get_response, True
        return model


def review_answer(*findings, summary="Two rules clash.") -> str:
    return json.dumps({"summary": summary, "findings": list(findings)})


def test_the_review_keeps_findings_with_real_ids_and_asks_again_for_invented_ones(ws, tmp_path):
    invented = {"kind": "conflict", "ids": ["REQ-001", "REQ-009"], "reason": "Clash."}
    real = {"kind": "conflict", "ids": ["REQ-001", "REQ-002-AC1"],
            "reason": "REQ-001 lets everyone borrow any book; REQ-002 refuses kids."}  # fmt: skip
    fake = Recording(
        {config.MODELS["thinking"]: [answer(review_answer(invented)), answer(review_answer(real))]}
    )
    reply = asyncio.run(requirements_review.review(ws, lambda t: None, managed(fake, tmp_path)))
    assert "Conflict (REQ-001, REQ-002-AC1)" in reply.text
    saved = requirements_review.last_review(ws)
    assert saved["findings"] == [{**real}]
    assert requirements_review.is_current(saved, ws.read_requirements())
    # The prompt names the IDs that don't exist the second time.
    assert len(fake.inputs) == 2 and "REQ-009 don't exist" in fake.inputs[-1]
    # Once the requirements change, the review is no longer current.
    changed = ws.read_requirements()
    changed.requirements[0].description = "Members borrow up to 5 books."
    ws.write_requirements(changed, author="developer", message="Edit")
    assert not requirements_review.is_current(saved, ws.read_requirements())


def test_a_review_with_no_findings_and_one_that_still_invents_ids(ws, tmp_path):
    fake = ScriptedProvider(
        {config.MODELS["thinking"]: [answer(review_answer(summary="They are consistent."))]}
    )
    reply = asyncio.run(requirements_review.review(ws, lambda t: None, managed(fake, tmp_path)))
    assert "No conflicts or overlaps found." in reply.text
    invented = {"kind": "overlap", "ids": ["REQ-001", "REQ-007"], "reason": "Said twice."}
    fake = ScriptedProvider({config.MODELS["thinking"]: [answer(review_answer(invented))] * 2})
    asyncio.run(requirements_review.review(ws, lambda t: None, managed(fake, tmp_path / "2")))
    assert requirements_review.last_review(ws)["findings"] == []  # one real ID isn't a pair


def test_the_review_sees_what_z3_found(ws):
    changed = ws.read_requirements()
    changed.requirements[0].description = "A member may borrow at most 3 books."
    changed.requirements[1].description = "A member may borrow up to 5 books."
    prompt = requirements_review.build_input(changed)
    assert "FOUND BY THE AUTOMATIC LIMIT CHECK:\n- These can't all be true: REQ-001" in prompt


# ---------------------------------------------------------------- found by itself, resolved
# At the developer's request (2026-12-11, the ski-app run): the review runs after every
# change, each finding can be resolved by a button, and the chat starts from what was found.

REAL = {"kind": "overlap", "ids": ["REQ-001", "REQ-002-AC1"], "reason": "The same rule twice."}


def test_the_review_runs_by_itself_after_a_change(ws, tmp_path, monkeypatch):
    fake = ScriptedProvider({config.MODELS["thinking"]: [answer(review_answer(REAL))]})
    monkeypatch.setattr(requirements_review, "review", _scripted_review(fake, tmp_path))
    assert asyncio.run(requirements_review.review_if_changed(ws, lambda t: None)) is None  # off
    monkeypatch.setenv("REQUIREMENTS_AUTO_REVIEW", "1")
    text = asyncio.run(requirements_review.review_if_changed(ws, lambda t: None))
    assert "Overlap (REQ-001, REQ-002-AC1)" in text
    # Current now: no second review until the requirements change.
    assert asyncio.run(requirements_review.review_if_changed(ws, lambda t: None)) is None


def _scripted_review(fake, tmp_path):
    original = requirements_review.review

    async def review(ws, progress, provider=None):
        return await original(ws, progress, managed(fake, tmp_path))

    return review


def test_the_analyst_is_told_the_conflicts_found(ws, tmp_path):
    from app.agents import requirements

    doc_now = ws.read_requirements()
    assert "CONFLICTS AND OVERLAPS FOUND SO FAR" not in requirements.build_input(ws, doc_now, "x")
    fake = ScriptedProvider({config.MODELS["thinking"]: [answer(review_answer(REAL))]})
    asyncio.run(requirements_review.review(ws, lambda t: None, managed(fake, tmp_path)))
    prompt = requirements.build_input(ws, doc_now, "Solve the conflicts found")
    assert "CONFLICTS AND OVERLAPS FOUND SO FAR" in prompt
    assert "- Overlap (REQ-001, REQ-002-AC1): The same rule twice." in prompt
    found = requirements_review.known_conflicts(ws, doc_now)
    assert [f["key"] for f in found] == ["overlap:REQ-001,REQ-002-AC1"]
    request = requirements_review.resolve_request(found)
    assert "only these" in request and "Overlap (REQ-001, REQ-002-AC1)" in request


def test_the_review_does_not_run_when_the_analyst_changed_nothing(ws, tmp_path, monkeypatch):
    """Review of PR #16: an answer, or a proposal not yet accepted, left the requirements
    as they were, yet the review ran (a model call) whenever none was current."""
    monkeypatch.setenv("REQUIREMENTS_AUTO_REVIEW", "1")
    fake = ScriptedProvider({config.MODELS["thinking"]: [answer(review_answer(REAL))]})
    monkeypatch.setattr(requirements_review, "review", _scripted_review(fake, tmp_path))
    before = requirements_review.current_fingerprint(ws)
    assert asyncio.run(requirements_review.review_if_changed(ws, lambda t: None, before)) is None
    doc = ws.read_requirements()
    doc.requirements[0].description += " Changed."
    ws.write_requirements(doc, author="developer")
    text = asyncio.run(requirements_review.review_if_changed(ws, lambda t: None, before))
    assert "Overlap (REQ-001, REQ-002-AC1)" in text


def test_two_findings_between_the_same_requirements_have_their_own_keys(ws, tmp_path):
    """Review of PR #16: both had the key overlap:REQ-001,REQ-002-AC1, so one Resolve
    resolved both, and the page listed two items with one React key."""
    other = {**REAL, "reason": "Both say who may borrow."}
    fake = ScriptedProvider({config.MODELS["thinking"]: [answer(review_answer(REAL, other, REAL))]})
    asyncio.run(requirements_review.review(ws, lambda t: None, managed(fake, tmp_path)))
    found = requirements_review.known_conflicts(ws, ws.read_requirements())
    assert [f["key"] for f in found] == [
        "overlap:REQ-001,REQ-002-AC1",
        "overlap:REQ-001,REQ-002-AC1#2",
    ]  # the same finding twice is listed once
