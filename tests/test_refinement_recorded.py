"""Step 10: refining the design with the real model, replayed from recorded answers in
tests/llm_cache/ (free, same result every time). Needs Java and tools/plantuml.jar.

To re-record (a few cents):
    LLM_CACHE_MODE=record pytest tests/test_refinement_recorded.py
"""

import asyncio

from app.agents import architect, reviewer
from app.core.chat import read_events
from app.core.design_diff import changed_diagrams
from app.core.diagram_check import check
from app.core.schemas import Attribute, ClassDef
from app.core.workspace import DESIGN_FILE
from app.tools.example import create
from tests.test_diagrams import needs_renderer


def change(ws, message):
    return asyncio.run(architect.run_architect(ws, lambda text: None, developer_message=message))


@needs_renderer
def test_a_comment_updates_all_diagrams_and_a_deleted_use_case_is_reported_and_fixed():
    ws = create("library-refinement")

    # "Members can reserve books" changes the use case, class, and sequence diagrams
    # together (all are drawn from the one model), and the change is reviewed.
    reply = change(
        ws,
        "Members can also reserve a book that is on loan. When it comes back, it is "
        "held for the member who reserved it. Show the reservation in a scenario.",
    )
    assert ws.list_proposals(), reply.text
    proposal = ws.list_proposals()[0]
    proposed = ws.proposal_result(proposal.id, DESIGN_FILE)
    kinds = {after.kind for _, after in changed_diagrams(ws.read_design(), proposed) if after}
    assert {"use_case", "class", "sequence"} <= kinds
    assert reviewer.proposal_review(ws, proposal.id) is not None
    ws.discard_proposal(proposal.id)

    # Deleting a use case by comment: the Reviewer reports the uncovered requirement.
    reply = change(ws, "Remove the use case Return book (UC-04) and its scenario.")
    assert ws.list_proposals(), reply.text
    proposal = ws.list_proposals()[0]
    review = reviewer.proposal_review(ws, proposal.id)
    still_open = [
        f for f in review["findings"]
        if f["type"] == "uncovered_requirement" and "REQ-004" in f["elements"]
    ]  # fmt: skip
    rounds = [e for e in read_events(ws.root, limit=50) if "of the Design Reviewer" in e["action"]]
    assert still_open or rounds  # reported: left for the developer, or fixed in a round

    result = ws.proposal_result(proposal.id, DESIGN_FILE)
    if still_open:  # Fix resolves it
        asyncio.run(architect.fix_job(ws, [still_open[0]["id"]], proposal.id)(lambda t: None))
        left = ws.list_proposals()  # restoring everything leaves nothing to propose
        result = ws.proposal_result(left[0].id, DESIGN_FILE) if left else ws.read_design()
    assert [p for p in check(result, ws.read_requirements()) if p.blocking] == []


@needs_renderer
def test_a_class_with_eight_attributes_and_no_methods_gets_a_finding():
    """Plan test: a class with no methods and 8 attributes -> unclear_responsibility
    (or at least a finding). Its attributes mix books, members, loans, and fees."""
    ws = create("library-review")
    design = ws.read_design()
    record = ClassDef(
        name="LibraryRecord",
        attributes=[
            Attribute(name=name, type=kind)
            for name, kind in [
                ("title", "str"),
                ("author", "str"),
                ("member_name", "str"),
                ("email", "str"),
                ("due_date", "date"),
                ("fee", "float"),
                ("paid", "bool"),
                ("branch", "str"),
            ]
        ],  # fmt: skip
        use_case_ids=["UC-03", "UC-04"],
        component="library",
    )
    design.classes.append(record)
    ws.write_design(design, author="developer", message="A record for everything")
    reply = asyncio.run(reviewer.review_current(ws, lambda text: None))
    findings = reviewer.current_review(ws)["findings"]
    named = [
        f
        for f in findings
        if "class:LibraryRecord" in f["elements"] or "LibraryRecord" in f["elements"]
    ]
    assert named, reply.text
