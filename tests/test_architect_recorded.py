"""Step 8: the Architect's behaviour with the real model, replayed from recorded answers
in tests/llm_cache/ (free, same result every time).

Needs Java and tools/plantuml.jar: the Architect validates a diagram through the
PlantUML MCP server, and that tool's answer is part of the replayed conversation.

To re-record after changing the Architect's instructions or tools (a few cents):
    LLM_CACHE_MODE=record pytest tests/test_architect_recorded.py
"""

import asyncio

from app.agents import architect
from app.core.diagram_check import check
from app.core.phases import PhaseController
from app.core.workspace import Workspace
from app.tools.example import example_requirements
from tests.test_diagrams import needs_renderer


def step(ws, **kwargs):
    return asyncio.run(architect.run_architect(ws, lambda text: None, **kwargs))


@needs_renderer
def test_requirements_without_tech_hints_to_questions_to_design_to_change():
    ws = Workspace.create("library-recorded")
    ws.write_requirements(example_requirements(), author="environment")
    controller = PhaseController(ws)
    controller.approve("requirements")
    controller.start("design")

    # Nothing in the requirements says which language, interface, or storage: it asks.
    step(ws)
    questions = architect.open_questions_to_answer(ws)
    assert questions and ws.read_design() is None
    assert all(q.why and len(q.suggested_answers) >= 2 for q in questions)
    asked = " ".join(q.question.lower() for q in questions)
    assert "language" in asked

    # With the answers, it writes a design that passes our check.
    architect.record_answers(ws, {q.id: q.suggested_answers[0] for q in questions})
    step(ws)
    design, requirements = ws.read_design(), ws.read_requirements()
    assert design is not None
    assert [p.message for p in check(design, requirements) if p.blocking] == []
    covered = {r for uc in design.use_cases for r in uc.requirement_ids}
    assert {r.id for r in requirements.requirements if r.priority == "must"} <= covered
    in_contracts = {
        c for cls in design.classes for m in cls.methods if m.contract
        for c in m.contract.acceptance_criteria
    }  # fmt: skip
    criteria = {c.id for r in requirements.requirements for c in r.acceptance_criteria}
    assert criteria <= in_contracts
    assert ws.read_decisions().decisions  # a filled decisions.md
    graph = ws.trace()
    assert any(e[2] == "covers" and e[1] == "REQ-003" for e in graph.edges)
    assert any(e[2] == "specifies" and e[1] == "REQ-003-AC3" for e in graph.edges)
    assert PhaseController(ws).can_approve("design") == (True, "")

    # A change request becomes a proposal; nothing else is lost.
    before = ws.head()
    use_cases_before = {u.id for u in design.use_cases}
    step(ws, developer_message="Books also have an ISBN (text). Add it to the book class.")
    assert ws.head() == before
    proposals = ws.list_proposals()
    assert len(proposals) == 1
    ws.accept_proposal(proposals[0].id)
    changed = ws.read_design()
    attributes = {a.name.lower() for c in changed.classes for a in c.attributes}
    assert "isbn" in attributes
    assert use_cases_before <= {u.id for u in changed.use_cases}
