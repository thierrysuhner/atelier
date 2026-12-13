"""Step 9: discussing the design with the real model, replayed from recorded answers in
tests/llm_cache/ (free, same result every time).

Needs Java and tools/plantuml.jar (the alternative is checked through the PlantUML
MCP server, and that tool's answer is part of the replayed conversation).

To re-record (a few cents):
    LLM_CACHE_MODE=record pytest tests/test_design_discussion_recorded.py
"""

import asyncio

from app.agents import architect
from app.core.design_diff import decisions_diff, design_diff
from app.core.diagram_check import check
from app.core.workspace import DECISIONS_FILE, DESIGN_FILE
from app.tools.example import create
from tests.test_diagrams import needs_renderer


@needs_renderer
def test_why_cites_a_decision_and_an_alternative_is_compared_then_discarded():
    ws = create("library-discussion")  # the hand-written example, with its decisions
    design, before = ws.read_design(), ws.head()

    # "Why …?" is answered from the recorded decisions, and nothing changes.
    reply = asyncio.run(
        architect.explain(
            ws, lambda text: None, "Why is Loan a separate class?", element="class:Loan"
        )
    )
    assert "D-002" in reply.text
    assert ws.head() == before and ws.list_proposals() == []

    # "Show me an alternative …" becomes a proposal, compared element by element.
    reply = asyncio.run(
        architect.run_architect(
            ws,
            lambda text: None,
            developer_message="Show me an alternative without a Loan class.",
            element="class:Loan",
            alternative=True,
        )
    )
    proposals = ws.list_proposals()
    assert len(proposals) == 1 and proposals[0].label.startswith("Alternative: ")
    proposed = ws.read_proposed(proposals[0].id, DESIGN_FILE)
    assert "Loan" not in {c.name for c in proposed.classes}
    assert "class Loan removed" in [c.text() for c in design_diff(design, proposed)]
    assert [p.message for p in check(proposed, ws.read_requirements()) if p.blocking] == []
    # Its reasons are recorded: a decision is added or updated (with the current
    # solution as an alternative).
    proposed_log = ws.read_proposed(proposals[0].id, DECISIONS_FILE)
    assert decisions_diff(ws.read_decisions(), proposed_log)

    # Discard: the design stays as it was.
    ws.discard_proposal(proposals[0].id)
    assert ws.read_design() == design and ws.head() == before
