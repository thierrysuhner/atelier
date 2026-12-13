"""The trace view (step 18, C5): from a requirement to the diagram, the code, the tests,
and the deployment, and back from the code."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from app.core.deploy_check import service_name
from app.core.trace_view import Item, class_lines, code_chain, code_files, requirement_chain
from app.core.workspace import Workspace
from app.languages import is_supported, limitation

# Which diagram shows an element of this kind (the jump "Diagram").
DIAGRAM_OF = {
    "use_case": "use_case",
    "class": "class",
    "method": "class",
    "scenario": "sequence",
    "activity": "activity",
    "component": "component",
    "deploy": "deployment",
}


def _item(item: Item) -> dict[str, Any]:
    return {**asdict(item), "diagram": DIAGRAM_OF.get(item.kind)}


def _items(items: list[Item]) -> list[dict[str, Any]]:
    return [_item(i) for i in items]


def overview(ws: Workspace) -> dict[str, Any]:
    """The coverage gaps, the requirements to start from, and the files to go back from.
    Raises WorkspaceError if a file can't be read (with a broken file the graph would be
    an old one, step 18 check)."""
    doc, design = ws.read_requirements(), ws.read_design()
    coverage = [f.message for f in ws.trace().coverage()]
    if design and not is_supported(design.tech_stack.language):
        # As in the Tests tab (2026-12-11 night check): a Go project listed "… has no test."
        # for every criterion, though nothing can be said about its tests.
        coverage = [m for m in coverage if not m.endswith(" has no test.")] + [
            f"Which test verifies which requirement can't be read for "
            f"{design.tech_stack.language}, so coverage isn't checked."
        ]
    files = code_files(ws)
    return {
        "language_note": limitation(design.tech_stack.language) if design else None,
        "coverage": coverage,
        "requirements": [{"id": r.id, "title": r.title} for r in (doc.requirements if doc else [])],
        "files": [{"path": f, "classes": classes_by_file(ws).get(f, [])} for f in files],
        "code_unreadable": not files and bool(ws.files_of("code")),
    }


def classes_by_file(ws: Workspace) -> dict[str, list[str]]:
    """The plan asks to pick "a file or class": each file is listed with its classes."""
    graph = ws.trace()
    found: dict[str, list[str]] = {}
    for node in class_lines(ws):
        if node in graph.nodes:
            for target in graph.links_from(node, "implemented_in"):
                found.setdefault(target.removeprefix("file:"), []).append(node[6:])
    return found


def from_requirement(ws: Workspace, requirement: str) -> dict[str, Any] | None:
    chain = requirement_chain(ws, requirement)
    if chain is None:
        return None
    deployed = bool(ws.files_of("deployment"))
    return {
        "requirement": _item(chain["requirement"]),
        "criteria": _items(chain["criteria"]),
        "use_cases": _items(chain["use_cases"]),
        "scenarios": _items(chain["scenarios"]),
        "activities": _items(chain["activities"]),
        "classes": _items(chain["classes"]),
        "methods": _items(chain["methods"]),
        "tests": _items(chain["tests"]),
        "tests_current": chain["tests_current"],
        "deployment": [
            {**_item(item), "service": service_name(item.label) if deployed else None}
            for item in chain["deployment"]
        ],
    }


def from_code(ws: Workspace, path: str) -> dict[str, Any]:
    chain = code_chain(ws, path)
    return {
        "elements": _items(chain["elements"]),
        "requirements": _items(chain["requirements"]),
        "criteria": _items(chain["criteria"]),
        "use_cases": _items(chain["use_cases"]),
        "tests": _items(chain["tests"]),
        "tests_current": chain["tests_current"],
    }
