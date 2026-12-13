"""Step 32: the read-only MCP server that offers the projects to Claude Code."""

import asyncio
import json
import sys

import pytest

from app.core import test_results
from app.core.workspace import Workspace
from app.tools import project_mcp
from tests.test_drift import add_method, maintenance_project
from tests.test_test_engineer import passed

TOOLS = {"list_projects", "project_status", "get_requirements", "get_design", "get_diagram",
         "trace", "impact", "test_results", "drift", "change_plan", "changelog",
         "search"}  # fmt: skip


@pytest.fixture
def library(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    ws = maintenance_project("library")
    test_results.save_run(Workspace(ws.root), passed(("test_uc01_add_book", "test_uc04_late_fee")))
    return Workspace(ws.root)


def call(tool: str, **arguments):
    result = asyncio.run(project_mcp.server.call_tool(tool, arguments))
    if getattr(result, "structured_content", None):
        data = result.structured_content
        return data.get("result", data) if set(data) == {"result"} else data
    return json.loads(result.content[0].text)


def snapshot(ws: Workspace) -> dict[str, bytes]:
    return {
        p.relative_to(ws.root).as_posix(): p.read_bytes()
        for p in ws.root.rglob("*")
        if p.is_file()
        and ".git/" not in p.relative_to(ws.root).as_posix() + "/"
        and not p.relative_to(ws.root).as_posix().startswith(".git/")
    }


def test_every_tool_answers_about_the_example(library):
    assert {t.name for t in asyncio.run(project_mcp.server.list_tools())} == TOOLS
    (project,) = call("list_projects")
    assert project["name"] == "library" and project["phase"] == "maintenance"
    status = call("project_status", project="library")
    assert set(status["artefacts"].values()) == {"approved"}
    assert status["tests"]["passed"] == 2 and status["change"] is None
    requirements = call("get_requirements", project="library")
    assert [r["id"] for r in requirements["requirements"]][:2] == ["REQ-001", "REQ-002"]
    classes = call("get_design", project="library", part="classes")["classes"]
    assert "LoanService" in {c["name"] for c in classes}
    assert "error" in call("get_design", project="library", part="nothing")
    listed = call("get_diagram", project="library")["diagrams"]
    assert {"use_case", "class", "sequence_SC-01"} <= {d["diagram"] for d in listed}
    diagram = call("get_diagram", project="library", diagram="sequence_SC-01")
    assert diagram["plantuml"].startswith("@startuml")


def test_trace_impact_and_tests_answer_the_example_questions(library):
    """ "Which tests cover REQ-004, and did they pass?" and "what does a change reach?" """
    traced = call("trace", project="library", element="REQ-004-AC2")
    assert "REQ-004" in {e["id"] for e in traced["comes_from"]}
    assert "method:LoanService.return_book" in {e["id"] for e in traced["built_from_it"]}
    assert call("trace", project="library", element="LoanService")["element"] == "class:LoanService"
    assert "isn't in the trace graph" in call("trace", project="library", element="nope")["error"]
    reached = call("impact", project="library", elements=["REQ-004-AC2"])["impact"]
    assert "design" in reached and "tests" in reached
    covered = call("test_results", project="library", verifies="REQ-004")
    assert [(t["test"], t["status"]) for t in covered["tests"]] == [
        ("test_uc04_late_fee", "passed")
    ]
    assert covered["tests"][0]["verifies"] == ["REQ-004-AC2"] and covered["run"]["current"]
    assert call("test_results", project="library", failing_only=True)["tests"] == []


def test_drift_changes_changelog_and_search(library):
    assert call("drift", project="library") == {"drift": False, "items": []}
    add_method(library)
    items = call("drift", project="library")["items"]
    assert items and items[0]["source"] == "structure"
    assert call("change_plan", project="library") == {"change": None}
    assert "changelog" in call("changelog", project="library")
    hits = call("search", project="library", text="late_fee")["hits"]
    assert {h["file"] for h in hits} >= {"src/loan_service.py"}
    assert "two characters" in call("search", project="library", text="x")["error"]


def test_nothing_is_changed_by_any_tool(library):
    """Read-only: no file of the project changes, nothing is committed, and derived data
    (the trace graph, the state) isn't saved either."""
    (library.root / "trace.json").unlink(missing_ok=True)
    before, head = snapshot(library), library.head()
    for tool, arguments in [
        ("list_projects", {}), ("project_status", {}), ("get_requirements", {}),
        ("get_design", {}), ("get_diagram", {"diagram": "class"}),
        ("trace", {"element": "UC-01"}), ("impact", {"elements": ["REQ-001"]}),
        ("test_results", {}), ("drift", {}), ("change_plan", {}), ("changelog", {}),
        ("search", {"text": "book"}),
    ]:  # fmt: skip
        call(tool, **({"project": "library"} | arguments if tool != "list_projects" else {}))
    assert snapshot(library) == before and library.head() == head
    assert not (library.root / "trace.json").exists()
    with pytest.raises(project_mcp.ReadOnlyError):
        project_mcp._project("library").write_files({"x.txt": "x"}, "developer", "no")


def test_only_projects_by_name_and_no_secrets(library):
    for name in ("../library", "/etc", "library/../../x", "Library"):
        assert "isn't a project name" in call("project_status", project=name)["error"]
    assert "error" in call("project_status", project="missing")
    secret = library.root / "deploy" / ".env"
    secret.write_text("API_TOKEN=hunter2-secret\n")
    assert call("search", project="library", text="hunter2")["hits"] == []


def test_resources_give_the_files(library):
    text = asyncio.run(project_mcp.server.read_resource("project://library/requirements.yaml"))
    assert "REQ-001" in str(text)
    design = asyncio.run(project_mcp.server.read_resource("project://library/design.json"))
    assert "LoanService" in str(design)


def test_it_works_as_its_own_process_like_claude_code_starts_it(library, tmp_path):
    from agents.mcp import MCPServerStdio

    async def use_it():
        env = {"WORKSPACES_DIR": str(library.root.parent), "PATH": "/usr/bin:/bin"}
        params = {"command": sys.executable, "args": ["-m", "app.tools.project_mcp"], "env": env}
        async with MCPServerStdio(params=params, client_session_timeout_seconds=60) as server:
            names = {t.name for t in await server.list_tools()}
            result = await server.call_tool("test_results", {"project": "library",
                                                             "verifies": "REQ-004"})  # fmt: skip
            return names, result

    names, result = asyncio.run(use_it())
    assert names == TOOLS
    assert "test_uc04_late_fee" in json.dumps(result.model_dump())


def test_only_the_reading_methods_are_allowed(library):
    """An allowlist: a Workspace method that isn't known to only read is refused, also one
    added later (the review of PR #2 found eight writing methods a blocklist had missed)."""
    ws = project_mcp._project("library")
    for name in ("write_file", "save_trace", "restore", "revert_commit", "rename",
                 "propose_structured", "apply_agent_output", "_write_structured",
                 "save_state", "approve", "proposal_diff", "_changed"):  # fmt: skip
        with pytest.raises(project_mcp.ReadOnlyError):
            getattr(ws, name)
    assert project_mcp._READS <= set(vars(Workspace))  # no name that isn't a method anymore
    assert ws.read_requirements() and ws.head()
