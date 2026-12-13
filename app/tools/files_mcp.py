"""File access for agents through the official MCP file-system server (step 12).

Each job gets a server limited to one folder: the proposal's folder (or the subfolder
it may write to, like `src/`), or the main workspace for read-only jobs. On top of the
server's own limit, a guard keeps agents away from git internals, secrets, and the
environment's runtime files such as the chat (R4).
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from agents.mcp import MCPServerStdio, create_static_tool_filter
from mcp.types import CallToolResult, TextContent, Tool

from app.core.workspace import PROPOSALS_DIR, RUNTIME_FILES

PACKAGE = "@modelcontextprotocol/server-filesystem@2.4.0"  # pinned: it runs on this machine

READ_TOOLS = frozenset(
    {
        "read_file",
        "read_text_file",
        "read_multiple_files",
        "list_directory",
        "list_directory_with_sizes",
        "directory_tree",
        "search_files",
        "get_file_info",
        "list_allowed_directories",
    }
)
WRITE_TOOLS = frozenset({"write_file", "edit_file", "create_directory"})
# Ours, not the server's (it has no delete). Only for jobs that name it in `tools`: every
# tool is part of a recorded answer's key, so other agents' recordings stay valid. Found in
# the 2026-12-09 run: a check said "remove deploy/config.example" and no agent could (step 48).
DELETE_TOOL = "delete_file"
_DELETE_SPEC = Tool(
    name=DELETE_TOOL,
    description=(
        "Delete one file this job may change, for example one a check says must be removed. "
        "The deletion is part of the proposal the developer reviews."
    ),
    inputSchema={
        "type": "object",
        "properties": {"path": {"type": "string", "description": "The file to delete."}},
        "required": ["path"],
        "additionalProperties": False,
    },
)

_ENVIRONMENT = ("PATH", "HOME", "TMPDIR", "NPM_CONFIG_CACHE", "NODE_EXTRA_CA_CERTS")
_PATH_ARGUMENTS = ("path", "paths", "source", "destination")
# Left out of listings: .git alone is thousands of entries in the agent's context.
_NOT_LISTED = (
    "**/.git/**",
    f"**/{PROPOSALS_DIR}/**",
    "**/.env",
    "**/.env.*",
    *RUNTIME_FILES,
)


class FileAccessError(RuntimeError):
    """The file-system server couldn't be started."""


def project_root(folder: str | os.PathLike) -> Path:
    """The project (or proposal) this folder belongs to."""
    resolved = Path(os.path.realpath(folder))
    for candidate in (resolved, *resolved.parents):
        if (candidate / ".git").exists():
            return candidate
    return resolved


def blocked(path: str, folder: str | os.PathLike) -> bool:
    """Is this path off limits for a job on `folder`? Decided on the real location, so
    a link can't lead around it, and relative to the project, because a proposal itself
    lives under .proposals/. Compared without case: on macOS, .GIT is the same as .git."""
    allowed = Path(os.path.realpath(folder))
    target = Path(os.path.realpath(allowed / path))  # an absolute path replaces `allowed`
    if not target.is_relative_to(allowed):
        return True
    parts = [p.casefold() for p in target.relative_to(project_root(allowed)).parts]
    if any(p in (".git", PROPOSALS_DIR) for p in parts):
        return True
    if any(p == ".env" or (p.startswith(".env.") and p != ".env.example") for p in parts):
        return True
    return len(parts) == 1 and parts[0] in RUNTIME_FILES


def stdio_params(folder: str | os.PathLike) -> dict:
    """How to start the server for one folder. No API key in its environment."""
    return {
        "command": "npx",
        "args": ["-y", PACKAGE, os.path.realpath(folder)],
        "env": {k: os.environ[k] for k in _ENVIRONMENT if k in os.environ},
    }


def _refused(text: str) -> CallToolResult:
    """An answer the model can read and act on (an exception would end the agent's run)."""
    return CallToolResult(content=[TextContent(type="text", text=text)], is_error=True)


class GuardedFileServer(MCPServerStdio):
    """Refuses tools and paths the job may not use, before they reach the server."""

    def __init__(
        self,
        folder: str | os.PathLike,
        *,
        write: bool = False,
        virtual: str | None = None,
        tools: frozenset[str] | None = None,
        writable: tuple[str, ...] | None = None,
        hidden: tuple[str, ...] = (),
    ):
        """`virtual`: the path the agent sees instead of the real folder. The real one
        has the developer's user name in it, and differs per run (recorded answers).
        `tools`: only these, of what the job may use. `writable`: if given, it may write
        only to these paths in the folder (a name, or a folder ending in /). `hidden`:
        paths in the folder the job may not read either (same form), for an artefact
        that isn't one of its inputs (R4)."""
        self.writable = writable
        self.hidden = hidden
        self.folder = os.path.realpath(folder)
        self.virtual = virtual.rstrip("/") if virtual else None
        self.allowed_tools = READ_TOOLS | WRITE_TOOLS if write else READ_TOOLS
        if tools is not None:
            self.allowed_tools &= tools
            if write and DELETE_TOOL in tools:
                self.allowed_tools |= {DELETE_TOOL}
        super().__init__(
            params=stdio_params(folder),
            name="files",
            cache_tools_list=True,
            client_session_timeout_seconds=60,
            tool_filter=create_static_tool_filter(allowed_tool_names=sorted(self.allowed_tools)),
            use_structured_content=False,
        )

    async def list_tools(self, run_context=None, agent=None):
        tools = await super().list_tools(run_context, agent)
        return [*tools, _DELETE_SPEC] if DELETE_TOOL in self.allowed_tools else tools

    async def call_tool(self, tool_name: str, arguments: dict[str, Any] | None, *args, **kwargs):
        if tool_name not in self.allowed_tools:
            return _refused(f"The tool {tool_name} isn't available in this job.")
        given, arguments = dict(arguments or {}), dict(arguments or {})
        for key in _PATH_ARGUMENTS:
            value = arguments.get(key)
            if isinstance(value, list):
                arguments[key] = [self._real(p) if isinstance(p, str) else p for p in value]
            elif isinstance(value, str):
                arguments[key] = self._real(value)
            for shown, path in zip(
                value if isinstance(value, list) else [value],
                arguments.get(key) if isinstance(value, list) else [arguments.get(key)],
                strict=True,
            ):
                if isinstance(path, str) and (blocked(path, self.folder) or self._is_hidden(path)):
                    return _refused(f"{shown} is outside this job's files.")
                changes = tool_name in WRITE_TOOLS or tool_name == DELETE_TOOL
                if changes and isinstance(path, str) and not self._may_write(path):
                    return _refused(f"{shown} can't be changed in this job.")
        if tool_name == DELETE_TOOL:
            # The agent's own path in the answer, not the real one (it names the user).
            return self._delete(str(given.get("path") or ""), arguments.get("path"))
        if tool_name in ("directory_tree", "search_files"):
            arguments["excludePatterns"] = [
                *(arguments.get("excludePatterns") or []),
                *_NOT_LISTED,
                *self._hidden_patterns(arguments.get("path")),
            ]
        result = await super().call_tool(tool_name, arguments, *args, **kwargs)
        if tool_name.startswith("list_directory") and isinstance(arguments.get("path"), str):
            result = self._without_hidden(result, arguments["path"])
        return self._shown(result)

    def _delete(self, shown: str, path: Any) -> CallToolResult:
        """Only a plain file inside the folder (the guards above checked the path): not a
        folder, and not a link, which could point at something else."""
        if not isinstance(path, str) or not path:
            return _refused("Name the file to delete.")
        target = Path(self.folder, path)
        if target.is_symlink():
            return _refused(f"{shown} is a link; it can't be deleted in this job.")
        if not target.is_file():
            return _refused(f"{shown} isn't a file.")
        target.unlink()
        return CallToolResult(content=[TextContent(type="text", text=f"Deleted {shown}.")])

    def _relative(self, path: str) -> str | None:
        """The path relative to the folder, None if it leads outside (a link, ..)."""
        target = Path(os.path.realpath(Path(self.folder, path)))
        if not target.is_relative_to(self.folder):
            return None
        return target.relative_to(self.folder).as_posix()

    @staticmethod
    def _covers(relative: str, rule: str) -> bool:
        """A rule names a file, or a folder ending in / (everything below it)."""
        return relative == rule.rstrip("/") or (rule.endswith("/") and relative.startswith(rule))

    def _may_write(self, path: str) -> bool:
        """Compared exactly: on a case-sensitive disk, Deploy/ isn't deploy/ (review of
        PR #18: compared without case, it allowed a second folder Deploy/)."""
        if self.writable is None:
            return True
        relative = self._relative(path)
        return relative is not None and any(self._covers(relative, w) for w in self.writable)

    def _is_hidden(self, path: str) -> bool:
        """Compared without case: on macOS, REQUIREMENTS is requirements, and hiding more is
        safe. A path outside the folder isn't hidden but refused by `blocked`; a listing can
        show a link that leads outside (review of PR #18: it raised ValueError)."""
        if not self.hidden:
            return False
        relative = self._relative(path)
        return relative is not None and any(
            self._covers(relative.casefold(), h.casefold()) for h in self.hidden
        )

    def _hidden_patterns(self, root: Any) -> list[str]:
        """The hidden paths as exclude patterns for `directory_tree` and `search_files`.
        The server matches them relative to the path asked for, and a bare name at any depth
        (`**/name`): found in the review of PR #18, "requirements" also left out a
        `src/requirements/` package. So: anchored globs, relative to that path."""
        start = self._relative(root) if isinstance(root, str) else "."
        if start is None:
            return []
        found = []
        for rule in self.hidden:
            name = rule.rstrip("/")
            if start != ".":
                if not name.casefold().startswith(f"{start.casefold()}/"):
                    continue  # not below the path asked for
                name = name[len(start) + 1 :]
            # A glob is matched as written; "x/**" also leaves out the folder x itself.
            found.append(f"{name}/**" if rule.endswith("/") else f"{name}*")
        return found

    def _without_hidden(self, result: CallToolResult, listed: str) -> CallToolResult:
        """A listing without the hidden entries: a job shouldn't see they're there. Found
        from the folder's own entries, not by reading names out of the lines: with sizes, a
        name of 30 characters or more runs into its size (review of PR #18)."""
        if not self.hidden:
            return result
        folder = Path(self.folder, listed)
        try:
            names = sorted(os.listdir(folder))
        except OSError:
            return result
        hidden = [n for n in names if self._is_hidden(str(folder / n))]
        if not hidden:
            return result
        # "[DIR] name", or with sizes "[FILE] name" padded to 30, a space and the size.
        entry = re.compile(
            r"^\[(?:DIR|FILE)\] (?:" + "|".join(map(re.escape, hidden)) + r")(?:$|\s{2,}|\s(?=\d))"
        )
        content = [
            c.model_copy(
                update={"text": "\n".join(x for x in c.text.split("\n") if not entry.match(x))}
            )
            if isinstance(c, TextContent)
            else c
            for c in result.content
        ]
        return result.model_copy(update={"content": content})

    def _real(self, path: str) -> str:
        if self.virtual and (path == self.virtual or path.startswith(f"{self.virtual}/")):
            return self.folder + path[len(self.virtual) :]
        return path

    def _shown(self, result: CallToolResult) -> CallToolResult:
        """The tool's answer with the agent's path instead of the real one."""
        if not self.virtual:
            return result
        content = [
            c.model_copy(update={"text": c.text.replace(self.folder, self.virtual)})
            if isinstance(c, TextContent)
            else c
            for c in result.content
        ]
        structured = result.structured_content
        if structured is not None:
            text = json.dumps(structured).replace(self.folder, self.virtual)
            structured = json.loads(text)
        return result.model_copy(update={"content": content, "structured_content": structured})


@asynccontextmanager
async def file_server(
    folder: str | os.PathLike,
    *,
    write: bool = False,
    virtual: str | None = None,
    tools: frozenset[str] | None = None,
    writable: tuple[str, ...] | None = None,
    hidden: tuple[str, ...] = (),
) -> AsyncIterator[GuardedFileServer]:
    """A connected server for one agent job."""
    options = {
        "write": write,
        "virtual": virtual,
        "tools": tools,
        "writable": writable,
        "hidden": hidden,
    }
    server = GuardedFileServer(folder, **options)
    for attempt in range(2):
        try:
            await server.connect()
            break
        except Exception as error:  # noqa: BLE001 - whatever stopped it, the cause is the same
            await server.cleanup()
            if attempt == 1:
                raise FileAccessError(
                    "The file tool couldn't start. It needs Node.js (npx) and, the first "
                    "time, internet access."
                ) from error
            # Seen on a busy machine: npx failed once and worked right after.
            await asyncio.sleep(1)
            server = GuardedFileServer(folder, **options)
    try:
        yield server
    finally:
        await server.cleanup()
