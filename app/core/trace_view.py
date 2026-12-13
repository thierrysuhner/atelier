"""The data behind the Trace tab (step 18, C5: "navigate from a requirement to the
diagram to the code and back").

Everything comes from the trace graph (app/core/trace.py), which is rebuilt from the
files whenever it is read, plus the last test run. No AI. Two directions:

- `requirement_chain(ws, "REQ-001")`: its acceptance criteria, use cases, scenarios
  and activities, the classes and methods that implement it (with where each one is in
  the code), the tests that verify it (with their last result), and the deployment
  nodes it runs on;
- `code_chain(ws, "src/loan_service.py")`: the classes and methods in a file, and the
  requirements, criteria, use cases, and tests they come from.

`stale_causes(ws)` says which elements may be out of date, and because of which change:
what changed in the requirements, the design, or the code since they were last
approved, and everything that depends on it (the graph's `impact`).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import yaml

from app.core.test_results import last_run, run_is_current
from app.core.trace import TraceError, TraceGraph

if TYPE_CHECKING:
    from app.core.workspace import Workspace


@dataclass
class Item:
    id: str  # the trace node, e.g. REQ-001-AC1, class:Loan, file:src/loan.py:12
    kind: str
    label: str
    file: str | None = None  # where it is in the code
    line: int | None = None
    result: str | None = None  # a test's last result: passed | failed | error | skipped
    stale: str | None = None  # why it may be out of date
    links: list[str] = field(default_factory=list)  # what it is linked to (IDs)


# ---------------------------------------------------------------- helpers


def _location(graph: TraceGraph, node: str) -> tuple[str | None, int | None]:
    """Where a class or method is in the code (from its implemented_in link)."""
    for target in graph.links_from(node, "implemented_in"):
        _, _, rest = target.partition("file:")
        path, _, line = rest.partition(":") if rest.count(":") else (rest, "", "")
        if re.fullmatch(r"\d+", line or ""):
            return path, int(line)
        return rest, None
    return None, None


def _test_results(ws: Workspace) -> tuple[dict[str, str], bool]:
    """test node -> its last result, and whether that run is of the code as it is now."""
    run = last_run(ws)
    if not run:
        return {}, False
    results = {f"test:{t.get('file')}::{t['name']}": t["status"] for t in run.get("tests", [])}
    return results, run_is_current(ws, run)


def class_lines(ws: Workspace) -> dict[str, int]:
    """class:X -> the line it starts on (the graph links a class to its file only)."""
    from app.core.structure_check import read_structure

    design = ws.read_design()
    if design is None:
        return {}
    return {f"class:{c.name}": c.line for c in read_structure(ws.root, design).classes}


def test_lines(ws: Workspace) -> dict[str, tuple[str, int]]:
    """test:<file>::<name> -> (file, line), to open a test where it is written."""
    from app.languages import adapter_for

    design = ws.read_design()
    if design is None or not (ws.root / "tests").is_dir():
        return {}
    tests = adapter_for(design.tech_stack.language).extract_tests(ws.root / "tests")
    return {t.id: (t.file, t.line) for t in tests}


def _with_lines(items: list[Item], lines: dict[str, tuple[str, int]]) -> list[Item]:
    for item in items:
        if item.id in lines:
            item.file, item.line = lines[item.id]
    return items


def _item(graph: TraceGraph, node: str, stale: dict[str, str], results=None, lines=None) -> Item:
    data = graph.nodes.get(node, {})
    file, line = _location(graph, node)
    if line is None and lines:
        line = lines.get(node)
    return Item(
        id=node,
        kind=data.get("kind", ""),
        label=data.get("label", node),
        file=file,
        line=line,
        result=(results or {}).get(node),
        stale=stale.get(node),
    )


def _of_kind(graph: TraceGraph, nodes, kind: str) -> list[str]:
    return sorted(n for n in set(nodes) if n in graph.nodes and graph.kind(n) == kind)


# ---------------------------------------------------------------- requirement -> everything


def requirement_chain(ws: Workspace, requirement: str) -> dict[str, Any] | None:
    """Everything a requirement leads to, by kind (None if there is no such requirement)."""
    graph = ws.trace()
    if requirement not in graph.nodes or graph.kind(requirement) != "requirement":
        return None
    stale = stale_causes(ws, graph)
    results, current = _test_results(ws)
    criteria = _of_kind(graph, graph.links_to(requirement, "part_of"), "criterion")
    use_cases = _of_kind(graph, graph.links_to(requirement, "covers"), "use_case")
    flows = [n for uc in use_cases for n in graph.links_to(uc, "realizes")]
    scenarios = _of_kind(graph, flows, "scenario")
    activities = _of_kind(graph, flows, "activity")
    endpoints = _of_kind(graph, flows, "endpoint")  # step 37
    classes = _of_kind(graph, flows, "class")
    # The methods that implement it: their contracts name its criteria, or its scenarios
    # call them.
    methods = _of_kind(
        graph,
        [m for c in criteria for m in graph.links_to(c, "specifies")]
        + [m for s in scenarios for m in graph.links_from(s, "uses")]
        + [m for e in endpoints for m in graph.links_from(e, "uses")],
        "method",
    )
    classes = sorted(set(classes) | {f"class:{m.split(':', 1)[1].split('.')[0]}" for m in methods})
    classes = [c for c in classes if c in graph.nodes]
    verified = [requirement, *criteria, *use_cases, *scenarios, *endpoints]
    tests = sorted({t for v in verified for t in graph.links_from(v, "tested_by")})
    components = {c for cls in classes for c in graph.links_from(cls, "in_component")}
    nodes = sorted({d for c in components for d in graph.links_from(c, "deployed_as")})

    lines = class_lines(ws)

    def items(ids, **kw):
        return [_item(graph, i, stale, lines=lines, **kw) for i in ids]

    chain = {
        "requirement": _item(graph, requirement, stale),
        "criteria": items(criteria),
        "use_cases": items(use_cases),
        "scenarios": items(scenarios),
        "activities": items(activities),
        "endpoints": items(endpoints),
        "classes": items(classes),
        "methods": items(methods),
        "tests": _with_lines(items(tests, results=results), test_lines(ws)),
        "deployment": items(nodes),
        "tests_current": current,
        "mutation": _mutation_scores(ws, criteria),
    }
    for item in chain["criteria"]:
        item.links = sorted(t for t in graph.links_from(item.id, "tested_by"))
    for item in chain["methods"]:
        item.links = sorted(
            graph.links_to(item.id, "uses") + graph.links_from(item.id, "specifies")
        )
    return chain


def _mutation_scores(ws: Workspace, criteria: list[str]) -> dict[str, Any] | None:
    """Step 35: each criterion's mutation score from the last mutation run, if there is one."""
    from app.core import mutation

    result = mutation.last_run(ws)
    if not result:
        return None
    scores = mutation.scores(result)
    return {
        "current": mutation.is_current(ws, result),
        "criteria": {
            c: {k: scores[c][k] for k in ("caught", "total", "score")}
            for c in criteria
            if c in scores
        },  # fmt: skip
    }


# ---------------------------------------------------------------- code -> requirements


def code_files(ws: Workspace) -> list[str]:
    """The source files that implement something in the design."""
    graph = ws.trace()
    files = {_location(graph, n)[0] for n in graph.nodes if graph.kind(n) in ("class", "method")}
    return sorted(f for f in files if f)


def code_chain(ws: Workspace, path: str) -> dict[str, Any]:
    """The design elements in a source file, and what they come from and are tested by."""
    graph = ws.trace()
    stale = stale_causes(ws, graph)
    results, current = _test_results(ws)
    here = sorted(
        (n for n in graph.nodes if graph.kind(n) in ("class", "method")
         and _location(graph, n)[0] == path),
        key=lambda n: (_location(graph, n)[1] or 0, n),
    )  # fmt: skip
    upstream: set[str] = set()
    for node in here:
        upstream |= graph.upstream(node)
    try:
        tests = set(graph.impact(here).get("tests", [])) if here else set()
    except TraceError:
        tests = set()
    return {
        "file": path,
        "elements": [_item(graph, n, stale, lines=class_lines(ws)) for n in here],
        "requirements": [_item(graph, n, stale) for n in _of_kind(graph, upstream, "requirement")],
        "criteria": [_item(graph, n, stale) for n in _of_kind(graph, upstream, "criterion")],
        "use_cases": [_item(graph, n, stale) for n in _of_kind(graph, upstream, "use_case")],
        "scenarios": [_item(graph, n, stale) for n in _of_kind(graph, upstream, "scenario")],
        "tests": _with_lines(
            [_item(graph, n, stale, results=results) for n in sorted(tests)], test_lines(ws)
        ),
        "tests_current": current,
    }


# ---------------------------------------------------------------- stale markers


def _requirement_changes(old_text: str | None, ws: Workspace) -> list[str]:
    """Requirement and criterion IDs that differ from the approved version."""
    current = ws.read_requirements()
    if current is None or old_text is None:
        return []
    try:
        old = yaml.safe_load(old_text) or {}
    except yaml.YAMLError:
        return []
    before: dict[str, Any] = {}
    for req in old.get("requirements", []):
        before[req.get("id")] = {k: req.get(k) for k in ("title", "description", "priority")}
        for crit in req.get("acceptance_criteria", []):
            before[crit.get("id")] = crit.get("text")
    changed = []
    for req in current.requirements:
        if before.get(req.id) != {
            "title": req.title,
            "description": req.description,
            "priority": req.priority,
        }:
            changed.append(req.id)
        changed += [c.id for c in req.acceptance_criteria if before.get(c.id) != c.text]
    return changed


def _design_changes(old_text: str | None, ws: Workspace) -> list[str]:
    """Design elements (as trace nodes) that differ from the approved version."""
    from app.core.design_diff import design_diff
    from app.core.schemas import DesignModel

    current = ws.read_design()
    if current is None or old_text is None:
        return []
    try:
        old = DesignModel.model_validate(json.loads(old_text))
    except (ValueError, TypeError):
        return []
    nodes = []
    for change in design_diff(old, current):
        name = change.element
        if change.kind == "class":
            nodes.append(f"class:{name}")
        elif change.kind == "method":
            nodes.append(f"method:{name}")
        elif change.kind in ("attribute", "relation"):
            nodes.append(f"class:{name.split('.')[0].split(' → ')[0]}")
        elif change.kind in ("use case", "scenario", "message", "activity"):
            nodes.append(name)
        elif change.kind == "component":
            nodes.append(f"component:{name}")
        elif change.kind == "deployment node":
            nodes.append(f"deploy:{name}")
    return nodes


def stale_causes(ws: Workspace, graph: TraceGraph | None = None) -> dict[str, str]:
    """node -> why it may be out of date. What changed since its approval (requirements,
    design, code files) is marked as changed; what depends on it, as stale because of it."""
    from app.core.workspace import DESIGN_FILE, REQUIREMENTS_FILE

    graph = graph or ws.trace()
    state = ws.load_state()
    changed: dict[str, str] = {}
    sources = [
        ("requirements", REQUIREMENTS_FILE, _requirement_changes),
        ("design", DESIGN_FILE, _design_changes),
    ]
    for artefact, path, differ in sources:
        if artefact not in state.approved_commits or state.artefacts[artefact] == "approved":
            continue
        for node in differ(ws.file_at_approval(artefact, path), ws):
            if node in graph.nodes:
                since = "the requirements were" if artefact == "requirements" else "the design was"
                changed[node] = f"{node} changed since {since} approved"
    if "code" in state.approved_commits and state.artefacts["code"] != "approved":
        for path in ws.changes_since_approval("code"):
            for node in graph.nodes:
                if graph.kind(node) == "file" and node.removeprefix("file:").startswith(path):
                    changed[node] = f"{path} changed since the code was approved"
    causes = dict(changed)
    for node, why in changed.items():
        # What is built from it, and the tests that verify it or what is built from it.
        # Not `impact()`, which picks tests to run again and is generous on purpose: a
        # changed late fee would mark the borrowing tests stale.
        reached = graph.downstream(node)
        verified = {node, *reached}
        if graph.kind(node) == "method":  # the criteria it implements, the scenarios using it
            verified |= set(graph.links_from(node, "specifies")) | set(graph.links_to(node, "uses"))
        reached |= {t for v in verified for t in graph.links_from(v, "tested_by")}
        for other in sorted(reached):
            causes.setdefault(other, f"stale: {why}")
    return causes


# ---------------------------------------------------------------- the graph (step 25)

# Left to right: what comes first in the process, what is built from it after.
GRAPH_ORDER = ["requirement", "criterion", "use_case", "scenario", "activity", "endpoint",
               "class", "method", "file", "test", "component", "deploy"]  # fmt: skip


def _file_node(node: str) -> str:
    """file:src/loan.py:12 -> file:src/loan.py (one node per file in the picture)."""
    return re.sub(r":\d+$", "", node)


def graph_data(
    ws: Workspace, focus: str | None = None, kinds: list[str] | None = None
) -> dict[str, Any]:
    """The trace graph for the view: nodes with where they are, their test result, why they
    are stale or a gap, and the edges. `focus`: only what that node comes from and what is
    built from it (and the node). `kinds`: only these kinds of nodes. Derived from the
    artefacts on every call, like the rest of the trace view: the files stay the truth."""
    graph = ws.trace()
    stale = stale_causes(ws, graph)
    results, current = _test_results(ws)
    lines: dict[str, Any] = {**class_lines(ws)}
    tests_at = test_lines(ws)
    gaps: dict[str, str] = {}
    for finding in graph.coverage():
        gaps.setdefault(finding.element, finding.message)
    if focus is not None and focus not in graph.nodes:
        raise KeyError(focus)
    keep = set(graph.nodes)
    if focus is not None:
        keep = {focus} | graph.upstream(focus) | graph.downstream(focus)
        # Tests of what the focus is built into (a requirement's criteria, a method's
        # scenarios): what would show that it works.
        verified = {n for n in keep if graph.kind(n) in ("requirement", "criterion", "use_case",
                                                         "scenario")}  # fmt: skip
        keep |= {t for v in verified for t in graph.links_from(v, "tested_by")}
    nodes: dict[str, dict[str, Any]] = {}
    for node in keep:
        data = graph.nodes[node]
        kind = data["kind"]
        if kinds and kind not in kinds:
            continue
        shown = _file_node(node) if kind == "file" else node
        if shown in nodes:
            continue
        file, line = _location(graph, node)
        if kind == "class" and node in lines:
            line = lines[node]
        if kind == "test" and node in tests_at:
            file, line = tests_at[node]
        if kind == "file":
            file, line = shown.removeprefix("file:"), None
        nodes[shown] = {
            "id": shown,
            "kind": kind,
            "label": shown.removeprefix("file:") if kind == "file" else data.get("label", node),
            "file": file,
            "line": line,
            "result": results.get(node) if kind == "test" else None,
            "stale": stale.get(node),
            "gap": gaps.get(node),
            "order": GRAPH_ORDER.index(kind) if kind in GRAPH_ORDER else len(GRAPH_ORDER),
        }
    edges = set()
    for src, dst, edge_type in graph.edges:
        a = _file_node(src) if graph.kind(src) == "file" else src
        b = _file_node(dst) if graph.kind(dst) == "file" else dst
        if a in nodes and b in nodes and a != b:
            edges.add((a, b, edge_type))
    return {
        "nodes": sorted(nodes.values(), key=lambda n: (n["order"], n["id"])),
        "edges": [{"source": a, "target": b, "type": t} for a, b, t in sorted(edges)],
        "focus": focus,
        "tests_current": current,
        "gaps": [f.message for f in graph.coverage()],
    }


def impact_of(ws: Workspace, node: str) -> dict[str, list[str]]:
    """What may need updating if this node changed (R9), grouped by artefact; file nodes
    of the picture stand for the file's class and method links."""
    graph = ws.trace()
    if node.startswith("file:"):
        changed = [n for n in graph.nodes if graph.kind(n) == "file" and _file_node(n) == node]
    else:
        changed = [node]
    if not changed or any(n not in graph.nodes for n in changed):
        raise KeyError(node)
    grouped = graph.impact(changed)
    return {
        artefact: sorted({_file_node(n) if n.startswith("file:") else n for n in ids})
        for artefact, ids in grouped.items()
    }
