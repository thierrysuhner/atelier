"""The trace view (steps 18 and 25, C5): from a requirement to everything it leads to, and
back from a code file, as lists and as an interactive graph."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Query

from app.api.deps import ApiError, project, readable_path
from app.core.trace_view import graph_data, impact_of
from app.core.workspace import WorkspaceError
from app.services import trace as service

router = APIRouter(tags=["trace"])


@router.get("/projects/{name}/trace")
def overview(name: str) -> dict[str, Any]:
    """Coverage gaps, the requirements to start from, the files to go back from."""
    ws = project(name)
    try:
        return service.overview(ws)
    except WorkspaceError as error:
        raise ApiError(409, f"Nothing can be traced until this is fixed: {error}") from error


@router.get("/projects/{name}/trace/requirements/{requirement}")
def from_requirement(name: str, requirement: str) -> dict[str, Any]:
    chain = service.from_requirement(project(name), requirement)
    if chain is None:
        raise ApiError(404, f"{requirement} isn't in the trace graph.")
    return chain


@router.get("/projects/{name}/trace/files")
def from_code(name: str, path: str) -> dict[str, Any]:
    ws = project(name)
    readable_path(ws, path)
    return service.from_code(ws, path)


@router.get("/projects/{name}/trace/graph")
def graph(
    name: str,
    focus: str | None = None,
    kinds: Annotated[list[str] | None, Query()] = None,
) -> dict[str, Any]:
    """Nodes (with file and line, test result, stale cause, coverage gap) and edges.
    `focus`: only what that element comes from and what is built from it; `kinds`: only
    these kinds of elements."""
    ws = project(name)
    try:
        return graph_data(ws, focus=focus, kinds=kinds)
    except KeyError as error:
        raise ApiError(404, f"{focus} isn't in the trace graph.") from error
    except WorkspaceError as error:
        raise ApiError(409, f"Nothing can be traced until this is fixed: {error}") from error


@router.get("/projects/{name}/trace/impact")
def impact(name: str, node: str) -> dict[str, Any]:
    """What may need updating if this element changed (R9), by artefact."""
    try:
        reached = impact_of(project(name), node)
    except KeyError as error:
        raise ApiError(404, f"{node} isn't in the trace graph.") from error
    return {
        "node": node,
        "reached": reached,
        "all": sorted({n for ids in reached.values() for n in ids}),
    }
