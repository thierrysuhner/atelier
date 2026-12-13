"""MCP server for running generated code in Docker (PDF section 6, step 12, R10).

`path` is a project folder or one of its proposal folders, so an agent can test its
proposal before the developer sees it. The work happens in `app/tools/sandbox.py`.

Run on its own (stdio):  python -m app.tools.sandbox_mcp
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from mcp.server.mcpserver import MCPServer

from app.tools import sandbox

MAX_TESTS_FOR_AGENT = 30
# For MCPServerStdio: a run can include installing dependencies, then the tests.
CLIENT_TIMEOUT_SECONDS = sandbox.BUILD_TIMEOUT + sandbox.COMPOSE_TIMEOUT + 60

server = MCPServer(
    name="sandbox",
    instructions="Run a project's tests, images, and commands inside Docker containers.",
)


def _safely(action: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    """Problems the agent or developer can act on come back as a clear message (R8)."""
    try:
        return action()
    except (sandbox.SandboxError, OSError) as error:
        return {"ok": False, "error": str(error)}


def _for_agent(result: dict[str, Any]) -> dict[str, Any]:
    """The counts plus what needs attention: a thousand passing tests would otherwise
    go into the agent's context (and cost) on every run."""
    if "tests" not in result:
        return result
    open_tests = [t for t in result["tests"] if t["status"] != "passed"]
    return {
        **result,
        "tests": open_tests[:MAX_TESTS_FOR_AGENT],
        "tests_not_shown": max(len(result["tests"]) - MAX_TESTS_FOR_AGENT, 0)
        if len(open_tests) > MAX_TESTS_FOR_AGENT
        else 0,
    }


@server.tool()
def run_tests(path: str) -> dict:
    """Run the project's tests in a container. Returns the status, the counts, the tests
    that didn't pass, and the log."""
    return _for_agent(_safely(lambda: sandbox.run_tests(path)))


@server.tool()
def build_image(path: str) -> dict:
    """Build the project's Dockerfile. Returns {ok, image, log}."""
    return _safely(lambda: sandbox.build_image(path))


@server.tool()
def compose_up(path: str) -> dict:
    """Start the project's compose file and wait for its services. Returns {ok, ports, log}."""
    return _safely(lambda: sandbox.compose_up(path))


@server.tool()
def compose_down(path: str) -> dict:
    """Stop the project's compose services and remove them. Returns {ok, log}."""
    return _safely(lambda: sandbox.compose_down(path))


@server.tool()
def http_check(path: str, url: str, expect_status: int = 200) -> dict:
    """Request a page of a running service of this project (http://<service>:<port>/...).
    Returns {ok, status, body_excerpt}."""
    return _safely(lambda: sandbox.http_check(path, url, expect_status))


@server.tool()
def compose_run(path: str, service: str, cmd: str) -> dict:
    """Run one command in a compose service, for command line programs. Returns
    {ok, exit_code, stdout, stderr, timed_out}."""
    return _safely(lambda: sandbox.compose_run(path, service, cmd))


@server.tool()
def run_command(path: str, cmd: str) -> dict:
    """Run a shell command in a container without network. Returns
    {exit_code, stdout, stderr, timed_out}."""
    return _safely(lambda: sandbox.run_command(path, cmd))


# What the server process needs. The API key is deliberately not on this list (R10).
_ENVIRONMENT = (
    "PATH",
    "HOME",
    "TMPDIR",
    "WORKSPACES_DIR",
    "DOCKER_HOST",
    "DOCKER_CONFIG",
    "DOCKER_CONTEXT",
    "DOCKER_CERT_PATH",
    "DOCKER_TLS_VERIFY",
)


def stdio_params() -> dict:
    """How an agent starts this server (for agents.mcp.MCPServerStdio)."""
    import os
    import sys

    from app import config

    return {
        "command": sys.executable,
        "args": ["-m", "app.tools.sandbox_mcp"],
        "cwd": str(config.PROJECT_ROOT),
        # The second entry keeps the key out: the app's config would load it from .env.
        "env": {
            **{k: os.environ[k] for k in _ENVIRONMENT if k in os.environ},
            "SE_NO_ENV_FILE": "1",
        },
    }


if __name__ == "__main__":
    server.run()
