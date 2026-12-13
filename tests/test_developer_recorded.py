"""Step 13: the plan's "Done when" with the real model, replayed from recorded answers
in tests/llm_cache/ (free, same result every time). Needs Node.js for the file tool.

To re-record (under a cent):
    LLM_CACHE_MODE=record pytest tests/test_developer_recorded.py
"""

import asyncio
import shutil

import pytest

from app.agents import developer
from app.core.phases import PhaseController
from app.core.structure_check import check_folder, expected_tags, read_structure
from app.tools.example import create

needs_npx = pytest.mark.skipif(shutil.which("npx") is None, reason="needs Node.js (npx)")


@needs_npx
def test_the_example_design_becomes_code_that_matches_it(monkeypatch):
    # Replays the same way with or without Docker and internet (tested in test_developer).
    monkeypatch.setattr(developer, "_import_problem", lambda ws, folder, adapter: None)
    ws = create("library-code")
    controller = PhaseController(ws)
    controller.approve("design")
    controller.start("code")
    reply = asyncio.run(developer.run_developer(ws, lambda text: None))
    design = ws.read_design()
    assert check_folder(ws.root, design) == [], reply.text

    # Every class and method of the class diagram exists, with its trace tag.
    code = {c.name: c for c in read_structure(ws.root, design).classes}
    tags = expected_tags(design)
    for item in design.classes:
        assert set(tags[f"class:{item.name}"]) <= set(code[item.name].tags)
        methods = {m.name: m for m in code[item.name].methods}
        for method in item.methods:
            assert methods[method.name].tags
            assert set(tags[f"method:{item.name}.{method.name}"]) <= set(methods[method.name].tags)

    # The trace graph knows where each one is.
    graph = ws.trace()
    assert graph.links_from("class:LoanService", "implemented_in") == ["file:src/loan_service.py"]
    assert graph.links_from("method:LoanService.borrow", "implemented_in")
    assert controller.can_approve("code") == (True, "")
