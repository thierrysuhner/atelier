"""Step 49 (K1): the Architect's API contract for a web design with the real model,
replayed from recorded answers in tests/llm_cache/ (free, same result every time).

To re-record after changing the contract mode's instructions (under a cent):
    LLM_CACHE_MODE=record pytest tests/test_api_contract_recorded.py
"""

import asyncio

from app.agents import api_contract
from app.core.diagram_check import check, is_start_page
from app.core.schemas import DesignModel
from app.tools.example import create


def test_a_web_design_gets_its_start_page_in_the_contract():
    # Karla's showcases: the contract had only the JSON endpoints, never GET /. Here there
    # is no code yet, so the page can't be copied from its routes.
    ws = create("library-contract")
    assert ws.read_design().tech_stack.interface == "web" and not (ws.root / "src").exists()
    reply = asyncio.run(api_contract.write_contract(ws, lambda text: None))
    (proposal,) = ws.list_proposals()
    proposed = DesignModel.model_validate_json(
        (proposal.path / "design" / "design.json").read_text(encoding="utf-8")
    )
    assert [e.route for e in proposed.endpoints if is_start_page(e)] == ["GET /"], reply.text
    problems = check(proposed, ws.read_requirements())
    assert [p.message for p in problems if p.kind.startswith("endpoint_") and p.blocking] == []
