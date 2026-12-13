"""Step 20: exporting a project into showcases/."""

import json

import pytest

from app.core import test_results
from app.core.deploy_check import save_smoke
from app.core.llm import _append_jsonl, _usage_log_path, project_ref
from app.core.workspace import CHANGELOG, PROPOSALS_DIR, Workspace
from app.tools import export
from app.tools.example import example_design
from tests import factories
from tests.test_diagrams import needs_renderer


@pytest.fixture
def ws() -> Workspace:
    ws = Workspace.create("expenses", description="Track expenses in a JSON file.")
    ws.write_requirements(factories.requirements(), "environment")
    ws.approve("requirements", "Approve requirements")
    ws.write_design(example_design(), "environment")
    ws.write_files(
        {
            "src/expenses.py": "def total():\n    return 0\n",
            "tests/test_expenses.py": "def test_total():\n    assert True\n",
            "node_modules/left-pad/index.js": "module.exports = 1\n",
            "src/__pycache__/expenses.cpython-312.pyc": "x",
            ".venv/bin/python": "x",
        },
        "environment",
        "Code",
    )
    ws.write_file("src/expenses.py", "def total():\n    return 1\n", "developer", "Hand fix")
    (ws.root / ".env").write_text("OPENROUTER_API_KEY=sk-or-v1-secret\n")
    (ws.root / ".env.local").write_text("X=1\n")
    (ws.root / CHANGELOG).write_text("# Changelog\n\n## C-001 — Due dates\n\nDone.\n")
    ws.start_proposal("open proposal")
    return ws


def test_copies_the_project_without_secrets_history_or_dependencies(ws, tmp_path):
    folder = export.export(ws, root=tmp_path / "showcases")
    assert folder.name == "01-expenses"
    files = {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()}
    expected = {"src/expenses.py", "tests/test_expenses.py", "design/design.json"}
    assert expected | {"requirements/requirements.yaml"} <= files
    assert (folder / "src/expenses.py").read_text() == "def total():\n    return 1\n"
    for part in (".git", PROPOSALS_DIR, "node_modules", "__pycache__", ".venv"):
        assert not any(part in f.split("/") for f in files), part
    assert ".env" not in files and ".env.local" not in files
    assert all("sk-or-v1" not in (folder / f).read_text(errors="ignore") for f in files)


def test_no_exported_file_is_hidden_from_git_by_the_projects_own_gitignore(ws, tmp_path):
    """Found when exporting the step 20 showcases: the project's .gitignore lists trace.json
    (state there), so an exported trace.json, at any depth, would never be committed."""
    import subprocess

    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    folder = export.export(ws, root=tmp_path / "showcases")
    files = [str(p.relative_to(tmp_path)) for p in folder.rglob("*") if p.is_file()]
    ignored = subprocess.run(
        ["git", "-C", str(tmp_path), "check-ignore", *files], capture_output=True, text=True
    ).stdout.split()
    assert ignored == []
    assert json.loads((folder / "reports/trace-graph.json").read_text())


def test_the_changelog_keeps_the_change_summaries_and_adds_the_history(ws, tmp_path):
    text = (export.export(ws, root=tmp_path) / CHANGELOG).read_text()
    assert text.startswith("# Changelog: expenses")
    assert "## C-001 — Due dates" in text
    assert "## Full history" in text
    assert "Hand fix (developer)" in text  # hand edits are marked
    assert "**approved requirements**" in text  # and approvals


def test_usage_lists_only_this_projects_calls(ws, tmp_path):
    ref = project_ref(ws.root)
    common = {"input_tokens": 100, "output_tokens": 10, "cost_usd": 0.01, "model": "m"}
    _append_jsonl(_usage_log_path(), {**common, "agent": "Architect", "project_id": ref.id})
    _append_jsonl(_usage_log_path(), {**common, "agent": "Developer", "project_id": "other"})
    text = (export.export(ws, root=tmp_path) / "usage.md").read_text()
    assert "1 model calls, $0.0100 in total" in text
    assert "Architect" in text and "Developer" not in text


def test_last_test_run_and_smoke_test_are_included(ws, tmp_path):
    test_results.save_run(
        ws,
        {
            "ok": True,
            "status": "passed",
            "message": "1 passed, 0 failed",
            "log": "long log",
            "tests": [{"name": "test_total", "file": "tests/test_expenses.py", "status": "passed"}],
        },
    )
    save_smoke(ws, {"ok": True, "message": "It builds, starts, and works."})
    folder = export.export(ws, root=tmp_path)
    run = json.loads((folder / "reports/test-results.json").read_text())
    assert run["of_the_exported_code"] is True
    assert "fingerprint" not in run and "log" not in run
    assert (
        "| test_total | tests/test_expenses.py | passed |"
        in (folder / "reports/test-results.md").read_text()
    )
    smoke = json.loads((folder / "reports/smoke-test.json").read_text())
    assert smoke["message"] == "It builds, starts, and works."


def test_an_outdated_test_run_is_marked(ws, tmp_path):
    test_results.save_run(ws, {"ok": True, "status": "passed", "message": "ok", "tests": []})
    ws.write_file("src/expenses.py", "def total():\n    return 2\n", "developer")
    folder = export.export(ws, root=tmp_path)
    assert (
        json.loads((folder / "reports/test-results.json").read_text())["of_the_exported_code"]
        is False
    )
    assert "Run before the last change" in (folder / "reports/test-results.md").read_text()


def test_diagram_sources_are_written(ws, tmp_path, monkeypatch):
    from app.tools import plantuml

    def unavailable(sources):
        raise plantuml.RendererUnavailable("no java")

    monkeypatch.setattr(plantuml, "render_many", unavailable)
    folder = export.export(ws, root=tmp_path)
    names = {p.name for p in (folder / "design/diagrams").iterdir()}
    assert {"use_case.puml", "class.puml", "component.puml"} <= names
    assert not any(n.endswith(".svg") for n in names)  # without a renderer: sources only


@needs_renderer
def test_diagrams_are_rendered_to_svg(ws, tmp_path):
    folder = export.export(ws, root=tmp_path)
    svg = (folder / "design/diagrams/class.svg").read_text()
    assert svg.lstrip().startswith("<") and "svg" in svg[:300]


def test_notes_survive_a_new_export_and_the_number_is_kept(ws, tmp_path):
    (tmp_path / "01-other").mkdir()
    folder = export.export(ws, root=tmp_path)
    assert folder.name == "02-expenses"
    template = (folder / "NOTES.md").read_text()
    assert "Track expenses in a JSON file." in template and "## Manual interventions" in template
    (folder / "NOTES.md").write_text("# My notes\n")
    (folder / "leftover.txt").write_text("from an older export")
    again = export.export(ws, root=tmp_path)
    assert again == folder
    assert (folder / "NOTES.md").read_text() == "# My notes\n"
    assert not (folder / "leftover.txt").exists()


def test_the_command_line(ws, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(export, "SHOWCASES", tmp_path / "showcases")
    assert export.main(["expenses", "--number", "03"]) == 0
    assert (tmp_path / "showcases/03-expenses/src/expenses.py").exists()
    assert export.main(["missing"]) == 1
    assert "missing" in capsys.readouterr().err
