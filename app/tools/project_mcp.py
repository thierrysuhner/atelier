"""The projects, read-only, for Claude Code and other MCP clients (step 32).

Another agent can look up a project's requirements, design, diagrams, trace links, test
results, drift, and change plan, but can't change anything: changes stay in the environment,
where the developer approves them (R1, R5). Every project is opened through a read-only view
(`ReadOnlyWorkspace`): a method that would write raises, and derived data (the trace graph) is
computed without being saved. Files are read only through the file server's guard (no .env,
no .git, nothing outside the project).

Add it to Claude Code:
    claude mcp add se-env -- .venv/bin/python -m app.tools.project_mcp
Run on its own (stdio):  python -m app.tools.project_mcp
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer

from app.core import change as plans
from app.core import system_tests
from app.core import test_results as stored
from app.core.diagrams import all_diagrams
from app.core.trace import TraceError, TraceGraph
from app.core.workspace import CHANGELOG, State, Workspace, WorkspaceError
from app.tools.files_mcp import blocked

MAX_HITS = 50
MAX_TESTS = 200
SEARCHED = ("src/", "tests/", "deploy/", "requirements/", "design/")
TEXT = {".py", ".js", ".ts", ".mjs", ".tsx", ".jsx", ".json", ".yaml", ".yml", ".md",
        ".txt", ".html", ".css", ".toml", ".ini", ".cfg", ".java", ".go", ".rs", ".rb",
        ".sql", ".puml"}  # fmt: skip

server = MCPServer(
    name="atelier",
    instructions=(
        "Read-only access to the projects in Atelier: requirements (REQ-001, "
        "REQ-001-AC1), the design (classes, use cases UC-01, scenarios SC-01, deployment), "
        "diagrams as PlantUML, trace links between them and to code and tests, test results, "
        "drift, and the change plan. Start with list_projects. Nothing can be changed here: "
        "changes are made in the environment, where the developer approves them."
    ),
)


class ReadOnlyError(PermissionError):
    pass


# The Workspace methods that only read. Every other one is refused, also one added to
# Workspace later: read-only doesn't depend on each new tool remembering it (found in the
# review of PR #2: a list of the writing methods had missed eight).
_READS = frozenset({
    "base_dir", "open", "list", "name", "project_id", "_created_at", "description", "_git",
    "head", "load_state", "trace_path", "_link_code", "_link_tests", "path", "read_file",
    "read_requirements", "read_design", "read_decisions", "_read_same_kind", "diff",
    "diff_artefact", "_approval_tags", "_files_in", "_existing_files", "all_files",
    "files_of", "changes_since_approval", "hand_edits", "tags_by_commit",
    "file_at_approval", "file_at", "commit_changes", "history", "_proposal",
    "_recorded_renames", "proposal_is_current", "proposal_renames", "read_proposed",
    "list_proposals", "proposal_changes",
})  # fmt: skip


class ReadOnlyWorkspace(Workspace):
    """A workspace that can be read but not written (step 32)."""

    def __getattribute__(self, name: str) -> Any:
        if name in _REFUSED:
            raise ReadOnlyError(f"{name}: the MCP server is read-only.")
        return super().__getattribute__(name)

    def refresh_status(self) -> State:
        return self.load_state()  # as last saved: refreshing would save it

    def trace(self) -> TraceGraph:
        """As Workspace.trace, but not saved."""
        graph = TraceGraph.load(self.trace_path)
        try:
            requirements, design = self.read_requirements(), self.read_design()
        except WorkspaceError:
            return graph
        graph.rebuild_from(requirements, design)
        self._link_code(graph, design)
        self._link_tests(graph, design)
        return graph


_REFUSED = frozenset(
    name
    for name, value in vars(Workspace).items()
    if not name.startswith("__")
    and (callable(value) or isinstance(value, (property, staticmethod, classmethod)))
    and name not in _READS
    and name not in vars(ReadOnlyWorkspace)
)


def _project(name: str) -> ReadOnlyWorkspace:
    """Only a project in the workspaces folder, by its name (never a path)."""
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", name or ""):
        raise WorkspaceError(f"{name!r} isn't a project name. Use list_projects.")
    return ReadOnlyWorkspace(Workspace.open(name).root)


def _safely(action) -> Any:
    try:
        return action()
    except (WorkspaceError, ReadOnlyError, TraceError, OSError, ValueError) as error:
        return {"error": str(error)}


# ---------------------------------------------------------------- projects


@server.tool()
def list_projects() -> list[dict]:
    """The projects: name, description, current phase, and each artefact's status."""
    found = []
    for name in Workspace.list():
        try:
            ws = _project(name)
        except WorkspaceError:
            continue
        state = ws.load_state()
        found.append({"name": name, "description": ws.description(), "phase": state.phase,
                      "artefacts": dict(state.artefacts)})  # fmt: skip
    return found


@server.tool()
def project_status(project: str) -> dict:
    """Phase, artefact statuses, the last test run and smoke test (and whether they're
    current), system tests, and the change in progress."""

    def status() -> dict:
        from app.core.deploy_check import last_smoke, smoke_is_current

        ws = _project(project)
        state = ws.load_state()
        run = stored.last_run(ws)
        smoke = last_smoke(ws)
        system = system_tests.last_run(ws)
        change = plans.load(ws)
        return {
            "name": ws.name,
            "description": ws.description(),
            "phase": state.phase,
            "artefacts": dict(state.artefacts),
            "tests": _run_summary(run, stored.run_is_current(ws, run) if run else False),
            "smoke_test": {
                "ok": bool(smoke.get("ok")),
                "message": smoke.get("message"),
                "current": smoke_is_current(ws, smoke),
            }
            if smoke
            else None,  # fmt: skip
            "system_tests": _run_summary(system, system_tests.run_is_current(ws, system))
            if system
            else None,
            "change": {"id": change["id"], "summary": change["summary"], "status": change["status"]}
            if change
            else None,  # fmt: skip
        }

    return _safely(status)


def _run_summary(run: dict | None, current: bool) -> dict | None:
    if not run:
        return None
    return {"ok": bool(run.get("ok")), "passed": run.get("passed"), "failed": run.get("failed"),
            "errors": run.get("errors"), "skipped": run.get("skipped"), "current": current,
            "time": run.get("time"), "message": run.get("message")}  # fmt: skip


# ---------------------------------------------------------------- requirements and design


@server.tool()
def get_requirements(project: str) -> dict:
    """The requirements with their acceptance criteria (IDs like REQ-001, REQ-001-AC1),
    priorities, and open questions."""
    return _safely(lambda: _model(_project(project).read_requirements(), "requirements"))


@server.tool()
def get_design(project: str, part: str = "") -> dict:
    """The design model. `part` (optional) narrows it: classes, use_cases, scenarios,
    activities, actors, components, deployment, tech_stack."""

    def design() -> dict:
        data = _model(_project(project).read_design(), "design")
        if part:
            if part not in data:
                return {"error": f"No part {part!r}. Parts: {', '.join(sorted(data))}."}
            return {part: data[part]}
        return data

    return _safely(design)


def _model(model, what: str) -> dict:
    if model is None:
        raise WorkspaceError(f"The project has no {what} yet.")
    return model.model_dump(mode="json", by_alias=True, exclude_none=True)


@server.tool()
def get_diagram(project: str, diagram: str = "") -> dict:
    """A diagram's PlantUML source, generated from the design. `diagram`: use_case, class,
    sequence_SC-01, activity_ACT-01, component, deployment; empty lists them."""

    def source() -> dict:
        ws = _project(project)
        design = ws.read_design()
        if design is None:
            raise WorkspaceError("The project has no design yet.")
        diagrams = {d.key: d for d in all_diagrams(design, ws.name, compact=False)}  # an agent
        if not diagram or diagram not in diagrams:
            listed = [{"diagram": d.key, "title": d.title} for d in diagrams.values()]
            return {"diagrams": listed} if not diagram else {
                "error": f"No diagram {diagram!r}.", "diagrams": listed}  # fmt: skip
        found = diagrams[diagram]
        return {"diagram": found.key, "title": found.title, "plantuml": found.puml}

    return _safely(source)


# ---------------------------------------------------------------- trace


@server.tool()
def trace(project: str, element: str) -> dict:
    """What an element comes from and what is built from it. Elements: REQ-004,
    REQ-004-AC2, UC-03, SC-01, class:Loan, method:LoanService.borrow, file:src/loan.py,
    test:tests/test_x.py::test_name, deploy:<node>."""

    def links() -> dict:
        graph = _project(project).trace()
        node = _find(graph, element)
        info = graph.nodes[node]
        describe = lambda ids: sorted(  # noqa: E731
            ({"id": i, "kind": graph.kind(i), "label": graph.nodes[i]["label"]} for i in ids),
            key=lambda d: d["id"],
        )
        return {
            "element": node,
            "kind": info["kind"],
            "label": info["label"],
            "comes_from": describe(graph.upstream(node)),
            "built_from_it": describe(graph.downstream(node)),
        }

    return _safely(links)


@server.tool()
def impact(project: str, elements: list[str]) -> dict:
    """What a change to these elements would reach, grouped by artefact (requirements,
    design, code, tests, deployment): what the environment would mark as stale."""

    def reached() -> dict:
        graph = _project(project).trace()
        return {"elements": [_find(graph, e) for e in elements],
                "impact": graph.impact([_find(graph, e) for e in elements])}  # fmt: skip

    return _safely(reached)


def _find(graph: TraceGraph, element: str) -> str:
    if element in graph.nodes:
        return element
    for prefix in ("class:", "method:", "file:", "test:", "deploy:", "component:"):
        if f"{prefix}{element}" in graph.nodes:
            return f"{prefix}{element}"
    close = sorted(n for n in graph.nodes if element.lower() in n.lower())[:10]
    hint = f" Similar: {', '.join(close)}." if close else ""
    raise TraceError(f"{element!r} isn't in the trace graph.{hint}")


# ---------------------------------------------------------------- tests, drift, changes


@server.tool()
def test_results(project: str, verifies: str = "", failing_only: bool = False) -> dict:
    """The last test run: each test with its status, level (unit, property, scenario,
    system), what it verifies, and a failure's message (and a property's smallest failing
    input), and the last mutation run: the score per criterion and the changes no test
    noticed. `verifies`: only tests of this ID (REQ-004 includes its criteria REQ-004-ACn)."""

    def results() -> dict:
        ws = _project(project)
        design = ws.read_design()
        run = stored.last_run(ws)
        if design is None or run is None:
            return {"error": "The tests haven't run yet."}
        infos = {f"{t.file}::{stored.base_name(t.name)}": t
                 for t in stored.read_tests(ws.root, design)}  # fmt: skip
        rows = []
        system = system_tests.last_run(ws) or {}
        for result in [*run.get("tests", []), *system.get("tests", [])]:
            info = infos.get(f"{result.get('file')}::{stored.base_name(result['name'])}")
            ids = list(info.verifies) if info else []
            if verifies and not any(i == verifies or i.startswith(f"{verifies}-") for i in ids):
                continue
            if failing_only and result["status"] not in ("failed", "error"):
                continue
            rows.append({"test": result["name"], "file": result.get("file"),
                         "status": result["status"],
                         "level": system_tests.level(info) if info else "unit",
                         "verifies": ids, "message": (result.get("message") or "")[:400] or None,
                         "counterexample": result.get("counterexample")})  # fmt: skip
        return {
            "run": _run_summary(run, stored.run_is_current(ws, run)),
            "system_tests": _run_summary(system, system_tests.run_is_current(ws, system))
            if system
            else None,
            "tests": rows[:MAX_TESTS],
            "not_shown": max(len(rows) - MAX_TESTS, 0),
            "mutation": _mutation(ws, verifies),
        }

    return _safely(results)


def _mutation(ws, verifies: str) -> dict | None:
    """Step 35: the mutation scores per criterion and the mutants no test noticed."""
    from app.core import mutation

    result = mutation.last_run(ws)
    if not result:
        return None

    def wanted(ids: list[str]) -> bool:
        return not verifies or any(i == verifies or i.startswith(f"{verifies}-") for i in ids)

    return {
        "current": mutation.is_current(ws, result),
        "summary": mutation.summary(result),
        "criteria": {c: e for c, e in mutation.scores(result).items() if wanted([c])},
        "survived": [
            {
                "id": m.id,
                "where": f"{m.file}:{m.line}",
                "function": m.function,
                "change": m.site.description,
                "criteria": m.criteria,
            }  # fmt: skip
            for m in mutation.mutants_of(result)
            if m.status == "survived" and wanted(m.criteria)
        ][:MAX_TESTS],
    }


@server.tool()
def drift(project: str) -> dict:
    """Where the code and the design differ now (e.g. a method written by hand), with the
    use cases and requirements each difference comes from."""

    def report() -> dict:
        from app.core.drift import detect

        found = detect(_project(project))
        return {"drift": bool(found.items), "items": [i.to_dict() for i in found.items]}

    return _safely(report)


@server.tool()
def change_plan(project: str) -> dict:
    """The change in progress: what was asked, its kind, and each step (artefact, update or
    keep, instruction, status). Empty if no change runs."""

    def plan() -> dict:
        change = plans.load(_project(project))
        if change is None:
            return {"change": None}
        keep = ("id", "kind", "summary", "request", "status")
        steps = [{k: s.get(k) for k in ("artefact", "action", "instruction", "status", "affects")}
                 for s in change["steps"]]  # fmt: skip
        return {"change": {**{k: change.get(k) for k in keep}, "steps": steps}}

    return _safely(plan)


@server.tool()
def changelog(project: str) -> dict:
    """The project's change log: each change after deployment, what it updated."""

    def text() -> dict:
        path = _project(project).root / CHANGELOG
        return {"changelog": path.read_text(encoding="utf-8") if path.is_file() else ""}

    return _safely(text)


@server.tool()
def search(project: str, text: str) -> dict:
    """Find text in the project: requirement and design IDs and names, and the lines of its
    files (src, tests, deploy, requirements, design). Case is ignored; at most 50 hits."""

    def hits() -> dict:
        ws = _project(project)
        needle = text.strip().lower()
        if len(needle) < 2:
            return {"error": "Search for at least two characters."}
        found: list[dict] = []
        for relative in ws.all_files():
            if len(found) >= MAX_HITS:
                break
            path = ws.root / relative
            if not relative.startswith(SEARCHED) or Path(relative).suffix.lower() not in TEXT:
                continue
            if blocked(relative, ws.root):
                continue
            try:
                lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            for number, line in enumerate(lines, 1):
                if needle in line.lower():
                    found.append({"file": relative, "line": number, "text": line.strip()[:200]})
                    if len(found) >= MAX_HITS:
                        break
        return {"hits": found, "more": len(found) >= MAX_HITS}

    return _safely(hits)


# ---------------------------------------------------------------- resources


@server.resource("project://{name}/requirements.yaml", mime_type="application/yaml")
def requirements_file(name: str) -> str:
    """A project's requirements (requirements/requirements.yaml)."""
    return _project(name).read_file("requirements/requirements.yaml")


@server.resource("project://{name}/design.json", mime_type="application/json")
def design_file(name: str) -> str:
    """A project's design model (design/design.json)."""
    return json.dumps(_model(_project(name).read_design(), "design"), indent=1)


if __name__ == "__main__":
    server.run()
