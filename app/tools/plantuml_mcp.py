"""MCP server for rendering and checking PlantUML (PDF section 6: tools as MCP servers).

Agents (e.g. the Architect, step 8) use it to check that a diagram renders before
proposing it. It wraps `app/tools/plantuml.py`, the same renderer the UI uses.

Run on its own (stdio):  python -m app.tools.plantuml_mcp
"""

from __future__ import annotations

from mcp.server.mcpserver import MCPServer

from app.tools import plantuml

server = MCPServer(
    name="plantuml",
    instructions="Render PlantUML source to SVG, or check that it is valid.",
)


@server.tool()
def render_svg(puml: str) -> dict:
    """Render PlantUML source (@startuml ... @enduml) to SVG.
    Returns {"svg": ...} or {"error": ..., "line": <1-based line or null>}."""
    try:
        result = plantuml.render_svg(puml)
    except plantuml.RendererUnavailable as error:
        return {"error": str(error), "line": None}
    if result.ok:
        return {"svg": result.svg}
    return {"error": result.error, "line": result.line}


@server.tool()
def validate(puml: str) -> dict:
    """Check PlantUML source. Returns {"ok": true} or {"ok": false, "error": ..., "line": ...}."""
    try:
        result = plantuml.validate(puml)
    except plantuml.RendererUnavailable as error:
        return {"ok": False, "error": str(error), "line": None}
    if result.ok:
        return {"ok": True}
    return {"ok": False, "error": result.error, "line": result.line}


# The settings the renderer needs, passed on to the server process.
_ENVIRONMENT = (
    "PATH",
    "HOME",
    "JAVA_HOME",
    "GRAPHVIZ_DOT",
    "PLANTUML_JAR",
    "PLANTUML_SERVER",
    "DIAGRAM_CACHE_DIR",
)


def stdio_params() -> dict:
    """How an agent starts this server (for agents.mcp.MCPServerStdio)."""
    import os
    import sys

    from app import config

    return {
        "command": sys.executable,
        "args": ["-m", "app.tools.plantuml_mcp"],
        "cwd": str(config.PROJECT_ROOT),
        "env": {k: os.environ[k] for k in _ENVIRONMENT if k in os.environ},
    }


if __name__ == "__main__":
    server.run()
