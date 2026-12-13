"""Step 36: the Requirements Analyst's review for conflicts with the real model, replayed
from recorded answers in tests/llm_cache/ (free, same result every time).

To re-record after changing the review's instructions (costs a fraction of a cent):
    LLM_CACHE_MODE=record pytest tests/test_requirements_review_recorded.py
"""

import asyncio

from app.agents import requirements_review
from app.core.requirements_check import check
from app.core.schemas import RequirementsDoc
from app.core.workspace import Workspace


def r(rid: str, title: str, description: str, criteria: list[str]) -> dict:
    return {"id": rid, "title": title, "type": "functional", "priority": "must",
            "description": description,
            "acceptance_criteria": [{"id": f"{rid}-AC{n}", "text": t}
                                    for n, t in enumerate(criteria, 1)]}  # fmt: skip


LIBRARY = RequirementsDoc.model_validate(
    {
        "project": "limits",
        "initial_description": "A small library.",
        "requirements": [
            r("REQ-001", "Register a member", "A librarian registers a member with name, e-mail "
              "and whether the member is a child.", ["Given a librarian, when they register a "
              "member with a name and an e-mail, then the member is saved and gets an ID."]),
            r("REQ-002", "Borrow a book", "A member borrows an available book. A member may "
              "borrow at most 3 books at a time.", ["Given a member with 3 open loans, when they "
              "borrow another book, then it is refused with 'Loan limit reached'.", "Given an "
              "available book, when a member borrows it, then a loan is saved with a due date "
              "14 days later."]),
            r("REQ-003", "Any book for every member", "Every member may borrow any available "
              "book in the catalog.", ["Given any member and an available book, when the member "
              "borrows it, then the loan is saved."]),
            r("REQ-004", "Children's books", "Children may borrow only books marked as "
              "children's books.", ["Given a child and a book not marked for children, when the "
              "child borrows it, then it is refused."]),
            r("REQ-005", "Family members", "A member with a family card may borrow more.",
              ["Given a member with 4 open loans, when they borrow a book, then the loan is "
               "saved: a member may borrow up to 5 books at a time."]),
            r("REQ-006", "Return a book", "A member returns a book; the loan is closed and the "
              "book is available again.", ["Given an open loan, when the book is returned, then "
              "the loan is closed and the book is available."]),
        ],
    }
)  # fmt: skip


def test_the_analyst_finds_what_the_limit_check_cant_read():
    ws = Workspace.create("limits-recorded", description="A small library.")
    ws.write_requirements(LIBRARY, author="developer", message="Requirements")
    # Z3 finds the two loan limits …
    (limit,) = [p for p in check(LIBRARY) if p.kind == "contradiction"]
    assert limit.element == "REQ-002, REQ-005-AC1"
    # … the analyst the rules that clash in words: every member any book vs. children.
    reply = asyncio.run(requirements_review.review(ws, lambda text: None))
    review = requirements_review.last_review(ws)
    assert review["summary"] and requirements_review.is_current(review, ws.read_requirements())
    pairs = [{i.split("-AC")[0] for i in f["ids"]} for f in review["findings"]]
    assert {"REQ-003", "REQ-004"} in pairs
    assert all(f["kind"] in ("conflict", "overlap") for f in review["findings"])
    assert "REQ-003" in reply.text
