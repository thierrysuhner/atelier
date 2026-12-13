"""Step 7: rendering PlantUML (jar or server), the cache, and the MCP server."""

import asyncio
import json
import subprocess

import pytest

from app.tools import plantuml, plantuml_mcp
from tests.test_diagrams import needs_renderer

GOOD = "@startuml\nclass Alpha\n@enduml\n"
BROKEN = "@startuml\nclass Alpha\nthis is not plantuml at all\n@enduml\n"


@needs_renderer
def test_render_and_cache(monkeypatch, tmp_path):
    monkeypatch.setenv("DIAGRAM_CACHE_DIR", str(tmp_path))
    first = plantuml.render_svg(GOOD)
    assert first.ok and "Alpha" in first.svg

    def no_java(*args, **kwargs):
        raise AssertionError("rendered again instead of using the cache")

    monkeypatch.setattr(subprocess, "run", no_java)
    assert plantuml.render_svg(GOOD).svg == first.svg


@needs_renderer
def test_syntax_error_has_message_and_line(monkeypatch, tmp_path):
    monkeypatch.setenv("DIAGRAM_CACHE_DIR", str(tmp_path))
    result = plantuml.render_svg(BROKEN)
    assert not result.ok and result.line == 3 and "Syntax Error" in result.error
    assert not list(tmp_path.iterdir())  # errors aren't cached


@needs_renderer
def test_batch_with_one_broken_diagram(monkeypatch, tmp_path):
    monkeypatch.setenv("DIAGRAM_CACHE_DIR", str(tmp_path))
    results = plantuml.render_many([GOOD, BROKEN, GOOD.replace("Alpha", "Beta")])
    assert [r.ok for r in results] == [True, False, True]
    assert results[1].line == 3 and "Beta" in results[2].svg


def test_missing_java_or_jar_gives_a_fix(monkeypatch, tmp_path):
    monkeypatch.setattr(plantuml.shutil, "which", lambda name: None)
    with pytest.raises(plantuml.RendererUnavailable, match="Java isn't installed"):
        plantuml.backend()
    monkeypatch.setattr(plantuml.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setenv("PLANTUML_JAR", str(tmp_path / "nope.jar"))
    with pytest.raises(plantuml.RendererUnavailable, match="nope.jar is missing"):
        plantuml.render_svg(GOOD)


def test_without_graphviz_the_built_in_layout_is_used(monkeypatch, tmp_path):
    jar = tmp_path / "plantuml.jar"
    jar.write_text("fake")
    monkeypatch.setenv("PLANTUML_JAR", str(jar))
    monkeypatch.setenv("DIAGRAM_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.delenv("GRAPHVIZ_DOT", raising=False)
    monkeypatch.setattr(plantuml.shutil, "which", lambda name: None if name == "dot" else name)
    commands = []

    def fake_run(command, **kwargs):
        commands.append(command)
        return subprocess.CompletedProcess(
            command, 0, stdout='<svg data-diagram-type="CLASS"/>', stderr=""
        )

    monkeypatch.setattr(plantuml.subprocess, "run", fake_run)
    assert plantuml.render_svg(GOOD).ok
    assert "-Playout=smetana" in commands[0]


def test_server_backend(monkeypatch, tmp_path):
    import httpx

    monkeypatch.setenv("PLANTUML_SERVER", "http://localhost:8080/")
    monkeypatch.setenv("DIAGRAM_CACHE_DIR", str(tmp_path))
    calls = []

    def fake_post(url, content, timeout):
        calls.append(url)
        if b"not plantuml" in content:
            return httpx.Response(
                400,
                headers={
                    "X-PlantUML-Diagram-Error": "Syntax Error?",
                    "X-PlantUML-Diagram-Error-Line": "3",
                },
            )
        return httpx.Response(200, text="<svg>ok</svg>")

    monkeypatch.setattr(httpx, "post", fake_post)
    assert plantuml.render_svg(GOOD).svg == "<svg>ok</svg>"
    broken = plantuml.render_svg(BROKEN)
    assert (broken.error, broken.line) == ("Syntax Error?", 3)
    assert calls == ["http://localhost:8080/svg"] * 2

    def unreachable(*args, **kwargs):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(httpx, "post", unreachable)
    with pytest.raises(plantuml.RendererUnavailable, match="Is it running"):
        plantuml.render_svg(GOOD.replace("Alpha", "Gamma"))


def _call(tool: str, puml: str) -> dict:
    result = asyncio.run(plantuml_mcp.server.call_tool(tool, {"puml": puml}))
    return json.loads(result.content[0].text)


@needs_renderer
def test_mcp_tools(monkeypatch, tmp_path):
    monkeypatch.setenv("DIAGRAM_CACHE_DIR", str(tmp_path))
    tools = asyncio.run(plantuml_mcp.server.list_tools())
    assert {t.name for t in tools} == {"render_svg", "validate"}
    assert _call("validate", GOOD) == {"ok": True}
    assert _call("validate", BROKEN) == {
        "ok": False,
        "error": "Syntax Error? (Assumed diagram type: class)",
        "line": 3,
    }
    assert _call("render_svg", GOOD)["svg"].lstrip().startswith("<svg")


def test_mcp_tools_explain_a_missing_renderer(monkeypatch):
    monkeypatch.setattr(plantuml.shutil, "which", lambda name: None)
    assert "Java isn't installed" in _call("validate", GOOD)["error"]


# ---------------------------------------------------------------- found in the step 7 check


@needs_renderer
def test_diagrams_cant_read_local_files(monkeypatch, tmp_path):
    """Found in the check: `!include <file>` put the file's content into the picture,
    so an agent could read any file through the MCP tool and send it to the AI."""
    monkeypatch.setenv("DIAGRAM_CACHE_DIR", str(tmp_path / "cache"))
    secret = tmp_path / "secret.txt"
    secret.write_text("SECRET-12345")
    result = plantuml.render_svg(f"@startuml\n!include {secret}\nclass A\n@enduml\n")
    assert not result.ok and "cannot include" in result.error
    url = plantuml.render_svg("@startuml\n!includeurl https://example.com/a.puml\n@enduml\n")
    assert not url.ok
    assert "SECRET-12345" not in _call("render_svg", f"@startuml\n!include {secret}\n@enduml\n")


@needs_renderer
def test_only_broken_diagrams_of_a_batch_are_drawn_again(monkeypatch, tmp_path):
    monkeypatch.setenv("DIAGRAM_CACHE_DIR", str(tmp_path))
    runs = []
    original = plantuml._run_jar

    def counting(source, many):
        runs.append(many)
        return original(source, many)

    monkeypatch.setattr(plantuml, "_run_jar", counting)
    good = [GOOD.replace("Alpha", name) for name in ("One", "Two", "Three")]
    results = plantuml.render_many([good[0], BROKEN, good[1], good[2]])
    assert [r.ok for r in results] == [True, False, True, True]
    assert runs == [True, False]  # one batch, then only the broken one alone


@needs_renderer
def test_mcp_server_works_as_its_own_process(tmp_path):
    """How the Architect (step 8) will use it: started over stdio by the Agents SDK."""
    from agents.mcp import MCPServerStdio

    async def use_it():
        params = {**plantuml_mcp.stdio_params(), "env": {"DIAGRAM_CACHE_DIR": str(tmp_path)}}
        async with MCPServerStdio(params=params, client_session_timeout_seconds=60) as server:
            names = [t.name for t in await server.list_tools()]
            result = await server.call_tool("validate", {"puml": BROKEN})
            return names, json.loads(result.content[0].text)

    names, answer = asyncio.run(use_it())
    assert sorted(names) == ["render_svg", "validate"]
    assert answer["ok"] is False and answer["line"] == 3


def test_example_command_explains_an_existing_project(tmp_path):
    import os
    import sys

    env = {**os.environ, "WORKSPACES_DIR": str(tmp_path)}
    command = [sys.executable, "-m", "app.tools.example", "lib"]
    assert subprocess.run(command, env=env, capture_output=True, text=True).returncode == 0
    again = subprocess.run(command, env=env, capture_output=True, text=True)
    assert again.returncode == 1
    assert "already exists. Give another name" in again.stderr
    assert "Traceback" not in again.stderr


def test_the_error_line_is_found_after_a_java_warning():
    """Found in the review of PR #3: a CI run lost the line, with a warning before it."""
    stderr = (
        "OpenJDK 64-Bit Server VM warning: Sharing is only supported for boot loader classes\n"
        "ERROR\n2\nSyntax Error? (Assumed diagram type: class)\n"
    )
    assert plantuml._parse_error(stderr) == ("Syntax Error? (Assumed diagram type: class)", 3)
    assert plantuml._parse_error("ERROR\n0\nSyntax Error?\n") == ("Syntax Error?", 1)
    assert plantuml._parse_error("Exception in thread main\n") == ("Exception in thread main", None)
