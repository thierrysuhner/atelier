"""The service layer (step 22) on its own: rules the UI relies on."""

import pytest

from app.core.workspace import Workspace
from app.services.requirements import COLUMNS, save_table
from app.tools.example import example_requirements


@pytest.fixture
def ws(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    workspace = Workspace.create("demo", description="A small to-do app.")
    workspace.write_requirements(example_requirements(), author="environment")
    return Workspace.open("demo")


def test_table_refuses_empty_cells_and_saves_valid_rows(ws):
    doc = ws.read_requirements()
    row = {c: getattr(doc.requirements[0], c) for c in COLUMNS}
    for column, value in [("title", ""), ("description", None), ("priority", None)]:
        kind, text = save_table(ws, doc, [{**row, column: value}])
        assert kind == "error" and f"{row['id']} {column}" in text
    assert ws.read_requirements() == doc  # nothing saved
    rows = [{c: getattr(r, c) for c in COLUMNS} for r in doc.requirements]
    rows[0]["priority"] = "could"
    kind, _ = save_table(ws, doc, rows)
    assert kind == "success" and ws.read_requirements().requirements[0].priority == "could"
    assert "requirements/requirements.yaml" in ws.hand_edits()
