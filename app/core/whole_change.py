"""Step 41: a whole change prepared at once, reviewed on one page, approved with one click.

*Prepare the whole change* runs every step of the change plan in a preview: a copy of the
project (its own git clone, in `.proposals/whole/<name>`) where each step's proposal is
accepted and each artefact approved as the step-by-step mode would, so the next step's agent
works on the previous step's *proposed* result (R4: it still sees only its inputs, approved
in the preview). The checks run there as they do step by step (design check, structure
check, tests, smoke test); a step that fails stops the run, and the record says which and why.

Nothing in the project itself moves until the developer decides (R1):
- *Accept and approve all*: the preview's commits come over one by one (one per step, so one
  per artefact) and each artefact is approved in the order the preview approved it.
- *Reject a step*: what came before it is accepted and approved the same way, and from that
  step on the change goes on step by step.

The record of a preparation is `.proposals/whole-change.json`; the preview's commits are also
the branch `change/<id>` of the project (fetched without the preview's approval tags).
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from app.core import change as plans
from app.core.phases import ARTEFACTS, LABELS, PhaseController, PhaseError
from app.core.workspace import (
    PROPOSALS_DIR,
    RUNTIME_FILES,
    Workspace,
    WorkspaceError,
    artefact_of,
    write_atomically,
)

RECORD = "whole-change.json"
PREVIEW_DIR = "whole"
EVENTS = "events.jsonl"
# Runtime files of the preview that the project keeps after Accept: the test and smoke results
# (their fingerprints are of the files, which are then the same), the trace and the plan.
RESULTS = (
    "test-results.json",
    "test-accepted-failures.json",
    "smoke-result.json",
    "system-test-results.json",
    "system-accepted.json",
)


class WholeChangeError(WorkspaceError):
    """The whole change can't be prepared, accepted or rejected now; the message says why."""


# ---------------------------------------------------------------- the record


def _record_path(ws: Workspace) -> Path:
    return ws.root / PROPOSALS_DIR / RECORD


def load(ws: Workspace) -> dict[str, Any] | None:
    try:
        return json.loads(_record_path(ws).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def save(ws: Workspace, record: dict[str, Any]) -> dict[str, Any]:
    _record_path(ws).parent.mkdir(exist_ok=True)
    write_atomically(_record_path(ws), json.dumps(record, indent=1, ensure_ascii=False))
    return record


def branch_of(record: dict[str, Any]) -> str:
    return f"change/{record['change']}"


def preview_root(ws: Workspace) -> Path:
    # The project's own name: the agents' prompts name the project (and recorded answers
    # replay only if the prompts stay the same).
    return ws.root / PROPOSALS_DIR / PREVIEW_DIR / ws.name


def preview(ws: Workspace) -> Workspace | None:
    root = preview_root(ws)
    return Workspace(root) if (root / ".git").exists() else None


def _uncommitted(ws: Workspace) -> list[str]:
    status = ws._git("status", "--porcelain", "-z", "--untracked-files=all").stdout
    return [entry[3:] for entry in status.split("\0") if len(entry) > 3]


def refusal(ws: Workspace) -> str | None:
    """Why the project can't be prepared (or a prepared change accepted) now."""
    # Not an empty proposal. Found in the 2026-12-11 run: a job stopped by a restart of the
    # environment left one behind; no tab shows it, so it could be neither accepted nor
    # discarded, and it refused the preparation.
    if any(ws.proposal_changes(p.id) for p in ws.list_proposals()):
        return "A proposed change is waiting in a tab: accept or discard it first."
    edited = _uncommitted(ws)
    if edited:
        return f"There are edits outside the environment ({', '.join(edited[:3])}): " \
               "they would be left out of the preview. Accept them in their tab first."  # fmt: skip
    return None


def start(ws: Workspace, change: dict[str, Any]) -> tuple[dict[str, Any], Workspace]:
    """A fresh preview: a clone of the project with its runtime files (state, trace, chat,
    the plan and the last results). The agents' activity goes to the project's own feed."""
    problem = refusal(ws)
    if problem:
        raise WholeChangeError(problem)
    discard(ws)
    root = preview_root(ws)
    root.parent.mkdir(parents=True, exist_ok=True)
    ws._git("clone", "-q", "--no-hardlinks", str(ws.root), str(root))
    for name in RUNTIME_FILES:
        source = ws.root / name
        if name == EVENTS:
            source.touch()
            (root / name).symlink_to(source)
        elif source.exists():
            shutil.copy2(source, root / name)
    if (ws.root / ".env").exists():  # the deployment's settings (ignored by git)
        shutil.copy2(ws.root / ".env", root / ".env")
    (root / PROPOSALS_DIR).mkdir(exist_ok=True)
    for source in (ws.root / PROPOSALS_DIR).iterdir():
        if source.is_file() and source.name != RECORD:
            shutil.copy2(source, root / PROPOSALS_DIR / source.name)
    record = {
        "change": change["id"],
        "base": ws.head(),
        "status": "preparing",
        "order": [],  # {"commit", "step", "artefact"} and {"approve": artefact}, as they happened
        "checks": {},  # step index -> [{"name", "ok", "text"}]
        "stopped": None,  # {"step", "artefact", "reason"}
    }
    return save(ws, record), Workspace(root)


def note_commit(ws: Workspace, record: dict[str, Any], step: int, commit: str | None) -> None:
    if commit:
        artefact = plans.load(preview(ws) or ws)["steps"][step]["artefact"]  # type: ignore[index]
        record["order"].append({"commit": commit, "step": step, "artefact": artefact})
        save(ws, record)


def note_approval(ws: Workspace, record: dict[str, Any], artefact: str) -> None:
    record["order"].append({"approve": artefact})
    save(ws, record)


def note_check(ws: Workspace, record: dict[str, Any], step: int, name: str, ok: bool,
               text: str) -> None:  # fmt: skip
    checks = record["checks"].setdefault(str(step), [])
    checks[:] = [c for c in checks if c["name"] != name] + [{"name": name, "ok": ok, "text": text}]
    save(ws, record)


def stop(ws: Workspace, record: dict[str, Any], step: int | None, reason: str) -> None:
    change = plans.load(preview(ws) or ws)
    artefact = change["steps"][step]["artefact"] if change and step is not None else None
    record.update(status="stopped", stopped={"step": step, "artefact": artefact, "reason": reason})
    _fetch(ws, record)
    save(ws, record)


def ready(ws: Workspace, record: dict[str, Any]) -> None:
    record["status"] = "ready"
    _fetch(ws, record)
    save(ws, record)


def _fetch(ws: Workspace, record: dict[str, Any]) -> None:
    """The preview's commits as one branch of the project. --no-tags: the preview's approvals
    are not the developer's (R1), they must not come along."""
    root = preview_root(ws)
    if (root / ".git").exists():
        ws._git("fetch", "-q", "--no-tags", str(root), f"+HEAD:refs/heads/{branch_of(record)}")


def discard(ws: Workspace) -> None:
    """Remove the preview, its branch and the record (the project itself is unchanged)."""
    record = load(ws)
    shutil.rmtree(ws.root / PROPOSALS_DIR / PREVIEW_DIR, ignore_errors=True)
    if record is not None:
        ws._git("branch", "-D", branch_of(record), check=False)
    _record_path(ws).unlink(missing_ok=True)


# ---------------------------------------------------------------- the decision


def _replay(ws: Workspace, record: dict[str, Any], entries: list[dict[str, Any]]) -> list[str]:
    """Bring the preview's commits over and approve as the preview did, in the same order.
    The project must still be where the preview started."""
    if ws.head() != record["base"]:
        raise WholeChangeError(
            "The project changed since the whole change was prepared: prepare it again."
        )
    problem = refusal(ws)
    if problem:
        raise WholeChangeError(problem)
    source = preview(ws)
    if source is None:
        raise WholeChangeError("The prepared change is gone: prepare it again.")
    for name in RESULTS:  # the results the approvals need (same files, so still current)
        found = source.root / PROPOSALS_DIR / name
        if found.exists():
            shutil.copy2(found, ws.root / PROPOSALS_DIR / name)
    done: list[str] = []
    for entry in entries:
        if "commit" in entry:
            ws._git("merge", "--ff-only", "-q", entry["commit"])
            files = ws._git("show", "--format=", "--name-only", entry["commit"]).stdout.split()
            ws._changed({a for f in files if (a := artefact_of(f))})
        else:
            artefact = entry["approve"]
            try:
                PhaseController(ws).approve(
                    artefact, f"Approve {LABELS[artefact]} (change {record['change']}, all at once)"
                )
            except PhaseError as error:  # what came before stays accepted and approved
                raise WholeChangeError(
                    f"{LABELS[artefact].capitalize()} couldn't be approved: {error} What came "
                    "before is accepted and approved; go on step by step."
                ) from error
            done.append(artefact)
    # The IDs the preview gave out count as given out here too, as an accepted proposal's
    # do (found in the showcase run of step 51: D-007 to D-009 came over, the counter
    # stayed at 6, and deleting them would have freed them for reuse).
    ws._remember_ids()
    trace = source.root / "trace.json"
    if trace.exists():
        shutil.copy2(trace, ws.root / "trace.json")
    return done


def accept_all(ws: Workspace) -> list[str]:
    """*Accept and approve all*: every step's commit, and every approval, in order. Returns
    the artefacts approved. The plan then has every step done (finish writes its summary)."""
    record = load(ws)
    if record is None or record["status"] != "ready":
        raise WholeChangeError("There is no prepared change to accept.")
    approved = _replay(ws, record, record["order"])
    source = preview(ws)
    change = plans.load(source) if source else None
    if change is not None:
        plans.save(ws, change)
    discard(ws)
    return approved


def reject(ws: Workspace, step: int | None, note: str = "") -> int:
    """Accept and approve what came before `step`; from `step` on the change goes on step by
    step (that step runs again, with the developer's note). With `step` None (a run that
    stopped), everything the preview did is kept, and the step-by-step mode shows what is
    next there (e.g. "Let the Developer fix it"). Returns the step the change goes on from."""
    record = load(ws)
    if record is None or record["status"] not in ("ready", "stopped"):
        raise WholeChangeError("There is no prepared change.")
    source = preview(ws)
    change = plans.load(source) if source else None
    if change is None:
        raise WholeChangeError("The prepared change is gone: prepare it again.")
    if step is None:
        entries = record["order"]
        at = (record.get("stopped") or {}).get("step") or 0
    else:
        if not 0 <= step < len(change["steps"]):
            raise WholeChangeError("There is no such step.")
        cut = next(
            (i for i, e in enumerate(record["order"]) if e.get("step", -1) >= step),
            len(record["order"]),
        )
        entries, at = record["order"][:cut], step
        for later in change["steps"][step:]:
            later.update(status="pending", proposals=[], reply="", commits=[])
            for key in ("note", "bug_not_shown", "design_gap"):
                later.pop(key, None)
        rejected = change["steps"][step]
        if rejected["action"] == "keep":
            # A kept step the developer rejects is updated, with their note (found in the
            # showcase run of step 51: it stayed "keep", so nothing ran, the note was lost,
            # and the panel offered to finish the change).
            rejected.update(
                action="update",
                instruction=f"The plan kept {LABELS[rejected['artefact']]} as it was; the "
                "developer rejected that and wants it changed.",
            )
        rejected["note"] = note.strip() or None
    _replay(ws, record, entries)
    if step is None and change["steps"][at]["status"] == "proposed":
        # Its proposal waits in its tab (e.g. for "Accept anyway"). Found in the 2026-12-11
        # run: it stayed in the preview, which is removed, and the step failed ("You
        # discarded the proposal").
        for proposal_id in change["steps"][at].get("proposals") or []:
            if (source.root / PROPOSALS_DIR / proposal_id).is_dir():
                ws.adopt_proposal(source, proposal_id)
    change["status"] = "running"
    change.pop("stopped_at", None)
    plans.save(ws, change)
    discard(ws)
    return at


def order_by_step(record: dict[str, Any]) -> dict[int, list[str]]:
    """Each step's commits in the preview."""
    found: dict[int, list[str]] = {}
    for entry in record["order"]:
        if "commit" in entry:
            found.setdefault(entry["step"], []).append(entry["commit"])
    return found


def approvals(record: dict[str, Any]) -> list[str]:
    return [e["approve"] for e in record["order"] if "approve" in e]


def phase_order(artefacts: list[str]) -> list[str]:
    return [a for a in ARTEFACTS if a in artefacts]
