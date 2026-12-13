"""Step 16: the plan's "Done when" with the real model, replayed from recorded answers in
tests/llm_cache/ (free, same result every time). The project is the example after all
phases (in maintenance); the edits are made the way another editor makes them.

To re-record (a few cents):
    LLM_CACHE_MODE=record pytest tests/test_drift_recorded.py
"""

import asyncio

from app.agents import architect, developer, reviewer, test_engineer
from app.core import drift
from app.core.design_diff import changed_diagrams
from app.core.workspace import DESIGN_FILE, Workspace
from app.services.drift import _lines
from tests.test_developer import needs_npx
from tests.test_diagrams import needs_renderer
from tests.test_drift import add_method, maintenance_project
from tests.test_sandbox import needs_docker


def progress(text):
    pass


@needs_renderer
def test_a_method_added_by_hand_is_found_and_update_design_adds_it_to_the_class_diagram():
    ws = maintenance_project("library-drift-design")
    add_method(ws)  # in another editor, while the app is closed

    # Reopening the project: the drift report finds it.
    report = drift.detect(Workspace(ws.root))
    assert [i.message for i in report.items] == [
        "Method Catalog.count_books is in the code but not the design."
    ]
    assert report.hand_edits == {"code": ["src/catalog.py"]}

    # Update design from code: the Architect proposes it, the Reviewer checks it.
    fresh = Workspace(ws.root)
    reply = asyncio.run(
        architect.run_architect(
            fresh, progress, from_code=[item.to_dict() for item in report.items]
        )
    )
    assert fresh.list_proposals(), reply.text
    proposal = fresh.list_proposals()[0]
    proposed = fresh.proposal_result(proposal.id, DESIGN_FILE)
    catalog = next(c for c in proposed.classes if c.name == "Catalog")
    added = next(m for m in catalog.methods if m.name == "count_books")
    assert added.params == []
    changed = {after.kind for _, after in changed_diagrams(fresh.read_design(), proposed) if after}
    assert "class" in changed

    # It serves no use case: the Reviewer says so (unless the Architect linked it).
    linked = any(
        m.to == "Catalog" and m.call == "count_books"
        for s in proposed.scenarios
        for m in s.messages
    ) or bool(added.contract and added.contract.acceptance_criteria)
    review = reviewer.proposal_review(fresh, proposal.id)
    flagged = [f for f in review["findings"] if "method:Catalog.count_books" in f["elements"]]
    assert linked or flagged, review

    fresh.accept_proposal(proposal.id)
    left = drift.detect(Workspace(ws.root)).items
    # Only details of the code may be left (its trace tag), never the method itself.
    assert all(i.kind in drift.CODE_ONLY for i in left), [i.message for i in left]


@needs_docker
@needs_npx
def test_a_class_deleted_by_hand_comes_back_with_change_code_and_the_tests_pass():
    ws = maintenance_project("library-drift-code")
    (ws.root / "src" / "member.py").unlink()  # deleted in another editor

    report = drift.detect(Workspace(ws.root))
    assert "Class Member is in the design but not the code." in [i.message for i in report.items]

    # Change code to match design, for everything the drift report lists.
    fresh = Workspace(ws.root)
    reply = asyncio.run(
        developer.run_developer(
            fresh,
            progress,
            developer_message="Change the code so it matches the approved design for these "
            f"differences (leave the others alone):\n{_lines(report.items)}",
            fix_only=[item.message for item in report.items],
        )
    )
    assert fresh.list_proposals(), reply.text
    fresh.accept_proposal(fresh.list_proposals()[0].id)

    after = Workspace(ws.root)
    assert (after.root / "src" / "member.py").exists()
    assert not drift.detect(after).drift, [i.message for i in drift.detect(after).items]
    run = test_engineer.run_and_save(after)  # what Accept starts in the app
    assert run["ok"], run["message"]
