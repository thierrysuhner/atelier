"""Step 41: the review page of a whole change, and the developer's one decision.

The page shows every step from top to bottom: what changed (requirements and design element
by element, the design's diagrams before and after, the files of the code, tests and
deployment), each step's checks (design check, structure check, tests, smoke test), and the
trace links that say why something later changed ("test_due_date verifies REQ-004-AC2,
which changed").
"""

from __future__ import annotations

import re
from typing import Any

from app.agents import consistency, whole_change
from app.core import change as plans
from app.core import whole_change as whole
from app.core.design_diff import Change, changed_diagrams, design_diff, diagram_of
from app.core.phases import LABELS
from app.core.trace import TraceGraph
from app.core.workspace import DESIGN_FILE, Workspace, WorkspaceError, _parse_structured
from app.services import JobSpec, Notice
from app.services.change import approve_plan, said
from app.services.design import _rendered, render

MAX_FILES = 30  # per step, on the page
MAX_TEXT = 60_000  # characters of one file's version
_ID = re.compile(r"^((?:REQ|UC|SC|ACT|API)-[\w-]+)")


def can_prepare(ws: Workspace, change: dict[str, Any], action: plans.Action) -> bool:
    """*Prepare the whole change* is offered for a plan waiting for approval and whenever
    the next thing is to run a step (also after some steps were done one by one)."""
    if whole.load(ws) is not None:
        return False
    return change["status"] == "planned" or action.kind == "run"


def prepare(
    ws: Workspace, steps: list[dict[str, str]] | None
) -> tuple[list[Notice], JobSpec | None]:
    change = plans.load(ws)
    if change is None:
        return [Notice("error", "There is no change.")], None
    if whole.load(ws) is not None:
        return [Notice("error", "The whole change is prepared already: review it first.")], None
    problem = whole.refusal(ws)
    if problem:
        return [Notice("error", problem)], None
    notices: list[Notice] = []
    if change["status"] == "planned":  # one click: the plan as shown (or as edited) is approved
        edits = steps or [{"action": s["action"], "instruction": s["instruction"]}
                          for s in change["steps"]]  # fmt: skip
        notices = approve_plan(ws, edits)
        if any(n.kind == "error" for n in notices):
            return notices, None
    elif plans.next_action(ws, change).kind != "run":
        return [Notice("error", "Not possible now: finish what the change plan waits for.")], None
    return notices, JobSpec(
        f"Change {change['id']}: preparing the whole change", whole_change.prepare_job(ws)
    )


def accept_all(ws: Workspace) -> list[Notice]:
    """The developer's one click (R1): every step accepted and every artefact approved, in
    order; then the change is finished (its summary goes to CHANGELOG.md)."""
    try:
        approved = whole.accept_all(ws)
    except WorkspaceError as error:
        return [Notice("error", str(error))]
    notices = [Notice("success", f"Accepted the whole change and approved {_listed(approved)}.")]
    change = plans.load(ws)
    if change is not None and plans.next_action(ws, change).kind == "finish":
        notices.append(said(ws, consistency.finish(ws)))
    return notices


def reject(ws: Workspace, step: int | None, note: str) -> tuple[list[Notice], JobSpec | None]:
    """N7: a rejected step runs again at once, with the developer's note (it waited for a
    click on "Run this step", and nothing said so). After a stopped run (`step` None), the
    step-by-step mode shows what is next."""
    from app.services.change import run_step_job

    try:
        at = whole.reject(ws, step, note)
    except WorkspaceError as error:
        return [Notice("error", str(error))], None
    change = plans.load(ws) or {"steps": []}
    label = LABELS[change["steps"][at]["artefact"]] if at < len(change["steps"]) else ""
    before = "What came before it is accepted and approved; " if at else ""
    text = f"{before}the change goes on step by step from step {at + 1} ({label})."
    if step is None or not change.get("steps"):
        return [Notice("info", text)], None
    action = plans.next_action(ws, change)
    if action.kind != "run" or action.step != at:
        return [Notice("info", text)], None
    again = " It runs again now, with your note." if note.strip() else " It runs again now."
    return [Notice("info", text + again)], run_step_job(ws, at)


def _listed(artefacts: list[str]) -> str:
    return ", ".join(LABELS[a] for a in whole.phase_order(artefacts)) or "nothing"


# ---------------------------------------------------------------- the review page


def review(ws: Workspace) -> dict[str, Any] | None:
    record = whole.load(ws)
    if record is None:
        return None
    view = whole.preview(ws)
    change = (plans.load(view) if view else None) or plans.load(ws)
    if change is None:
        return None
    result: dict[str, Any] = {
        "change": {k: change[k] for k in ("id", "summary", "request")}
        | {"kind": plans.KINDS.get(change["kind"], change["kind"])},
        "status": record["status"],
        "stopped": record.get("stopped"),
        "branch": whole.branch_of(record),
        "approvals": [LABELS[a] for a in whole.approvals(record)],
        "steps": [],
    }
    if record["status"] == "preparing" or view is None:
        result["steps"] = [_step_head(change, i, record) for i in range(len(change["steps"]))]
        return result
    graph = view.trace()
    commits = whole.order_by_step(record)
    changed_ids: set[str] = set()
    for index, step in enumerate(change["steps"]):
        entry = _step_head(change, index, record)
        own = commits.get(index, [])
        if own:
            before, last, files = view.commit_changes(own)
            entry["changes"] = plans._what_changed(view, {**step, "commits": own})
            entry["files"] = _files(view, before, last, files)
            if step["artefact"] == "design":
                entry["diagrams"], entry["renderer_note"] = _diagrams(view, before, last)
            entry["because"], ids = _because(view, graph, step["artefact"], before, last,
                                             files, changed_ids)  # fmt: skip
            changed_ids |= ids
        result["steps"].append(entry)
    return result


def _step_head(change: dict[str, Any], index: int, record: dict[str, Any]) -> dict[str, Any]:
    step = change["steps"][index]
    stopped = record.get("stopped") or {}
    if whole.order_by_step(record).get(index):
        status = "changed"
    elif stopped.get("step") == index:
        status = "stopped"
    elif step["action"] == "keep" and step["artefact"] in whole.approvals(record):
        status = "kept"
    elif step["status"] in ("no_change", "skipped"):
        status = "no change"
    else:
        status = "not reached" if record["status"] != "preparing" else step["status"]
    return {
        "index": index,
        "artefact": step["artefact"],
        "label": LABELS[step["artefact"]],
        "agent": plans.agent_of(change, step["artefact"]),
        "action": step["action"],
        "instruction": step["instruction"],
        "reply": step.get("reply") or "",
        "status": status,
        "checks": record["checks"].get(str(index), []),
        "approved": step["artefact"] in whole.approvals(record),
        "changes": [],
        "files": [],
        "diagrams": [],
        "renderer_note": None,
        "because": [],
    }


def _files(view: Workspace, before: str | None, last: str | None, files: list[str]):
    shown = []
    for line in files[:MAX_FILES]:
        path, _, how = line.rpartition(" ")
        old = view.file_at(before, path) if before and how != "added" else None
        new = view.file_at(last, path) if last and how != "removed" else None
        shown.append({
            "path": path,
            "how": how,
            "before": (old or "")[:MAX_TEXT],
            "after": (new or "")[:MAX_TEXT],
        })  # fmt: skip
    return shown


def _design_at(view: Workspace, commit: str | None):
    text = view.file_at(commit, DESIGN_FILE) if commit else None
    try:
        return _parse_structured(DESIGN_FILE, text) if text else None
    except WorkspaceError:
        return None


def _diagrams(view: Workspace, before: str | None, last: str | None):
    old, new = _design_at(view, before), _design_at(view, last)
    if new is None:
        return [], None
    changes = design_diff(old, new)
    pairs = changed_diagrams(old, new, system=view.name, changes=changes)
    sources = [d.puml for pair in pairs for d in pair if d is not None]
    results, note = render(sources)
    rendered = dict(zip(sources, results, strict=True))
    diagrams = []
    for current, proposed in pairs:
        diagram = proposed or current
        diagrams.append({
            "title": diagram.title,
            "changes": [c.text() for c in changes if diagram_of(c) == diagram.key],
            "current": _rendered(current, rendered.get(current.puml)) if current else None,
            "proposed": _rendered(proposed, rendered.get(proposed.puml)) if proposed else None,
        })  # fmt: skip
    return diagrams, note


def _node_of(change: Change) -> str | None:
    """The trace node of a design change ("method LoanService.borrow changed" ->
    method:LoanService.borrow)."""
    if change.kind == "use case" or change.kind in ("scenario", "message", "activity"):
        found = _ID.match(change.element)
        return found.group(1) if found else None
    if change.kind == "method":
        return f"method:{change.element}"
    if change.kind in ("class", "attribute", "relation"):
        return f"class:{change.element.split('.')[0].split(' ')[0]}"
    if change.kind == "component":
        return f"component:{change.element}"
    return None


def _because(view: Workspace, graph: TraceGraph, artefact: str, before: str | None,
             last: str | None, files: list[str], earlier: set[str]):  # fmt: skip
    """The trace links from this step's changes to what changed in the steps before it:
    [{"element": ..., "because": [ids]}], and the IDs this step changed (for the next)."""
    found: list[dict[str, Any]] = []
    own: set[str] = set()

    def why(element: str, nodes: set[str]) -> None:
        reached = set(nodes)
        for node in nodes:
            if node in graph.nodes:
                reached |= graph.upstream(node)
        because = sorted(reached & earlier)
        if because:
            found.append({"element": element, "because": because})

    if artefact == "requirements":
        for line in plans._what_changed(view, {"artefact": artefact, "commits": [last]}):
            match = _ID.match(line)
            if match:
                own.add(match.group(1))
        return found, own
    if artefact == "design":
        old, new = _design_at(view, before), _design_at(view, last)
        for change in design_diff(old, new) if new else []:
            node = _node_of(change)
            if node:
                own.add(node)
                if change.change != "removed":
                    why(change.text(), {node})
        return found, own
    paths = {line.rpartition(" ")[0] for line in files}
    if artefact == "code":
        for node, data in graph.nodes.items():
            if data["kind"] != "class":
                continue
            implemented = {f.removeprefix("file:").rsplit(":", 1)[0] if f.count(":") > 1
                           else f.removeprefix("file:")
                           for f in graph.links_from(node, "implemented_in")}  # fmt: skip
            changed = implemented & paths
            if changed:
                methods = set(graph.links_to(node, "part_of"))
                why(f"{', '.join(sorted(changed))} ({node.removeprefix('class:')})",
                    {node, *methods})  # fmt: skip
                own.add(node)
        return found, own
    if artefact == "tests":
        for node, data in graph.nodes.items():
            if data["kind"] != "test":
                continue
            verified = set(graph.links_to(node, "tested_by"))
            if node.removeprefix("test:").split("::")[0] in paths:
                why(f"{data.get('label') or node} verifies {', '.join(sorted(verified))}",
                    verified)  # fmt: skip
        return found, own
    return found, own
