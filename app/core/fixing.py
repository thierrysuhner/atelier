"""Findings that are being fixed (review of PR #25): kept until their fix is settled.

*Fix* on a reviewer's finding (the Design Reviewer's, step 10; the Requirements Reviewer's,
step 62) used to drop the finding as soon as the fix was a proposal or a change plan. When
that proposal was then discarded (or the plan was discarded or stopped), the finding was
gone though nothing was fixed, until the next review.

Now the finding is remembered with what carries its fix, and whether it is settled is worked
out from the project as it is, like the change plan's next action:
- the proposal is still open, or the change is planned or runs: it stays out of the list;
- the proposal was accepted, or the change is finished: it is fixed, and forgotten;
- otherwise (discarded, stopped): it comes back to its review, unless that review already
  has the same finding again or it was ignored since.
Runtime data next to the reviews (`.proposals/fixing-findings.json`).
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from app.core import change as plans
from app.core.workspace import CHANGELOG, PROPOSALS_DIR, write_atomically

if TYPE_CHECKING:
    from app.core.workspace import Workspace

FILE = "fixing-findings.json"


def _path(ws: Workspace) -> Path:
    return ws.root / PROPOSALS_DIR / FILE


def _entries(ws: Workspace) -> list[dict[str, Any]]:
    try:
        data = json.loads(_path(ws).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return data if isinstance(data, list) else []


def _save(ws: Workspace, entries: list[dict[str, Any]]) -> None:
    path = _path(ws)
    if not entries:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(exist_ok=True)
    write_atomically(path, json.dumps(entries, indent=1, ensure_ascii=False))


def remember(
    ws: Workspace,
    reviewer: str,
    findings: list[dict[str, Any]],
    proposals: list[str] | None = None,
    change: dict[str, Any] | None = None,
) -> None:
    """These findings are being fixed by these proposals, or by this change plan."""
    if not findings:
        return
    by = (
        {"proposals": sorted(proposals or [])}
        if not change
        else {"change": change.get("id"), "request": change.get("request", "")}
    )
    entries = _entries(ws)
    entries += [{"reviewer": reviewer, "finding": f, **by} for f in findings]
    _save(ws, entries)


def _finished(ws: Workspace) -> dict[str, bool]:
    """C-00n -> whether it was stopped, for every change in CHANGELOG.md."""
    path = ws.root / CHANGELOG
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    found: dict[str, bool] = {}
    for part in re.split(r"^(?=## C-\d+)", text, flags=re.MULTILINE):
        head = re.match(r"## (C-\d+)", part)
        if head:
            kind = re.search(r"^\*[^*\n]*\*\s*$", part, re.MULTILINE)
            found[head.group(1)] = bool(kind and kind.group(0).rstrip().endswith(", stopped*"))
    return found


def _same(a: str | None, b: str | None) -> bool:
    return " ".join((a or "").split()) == " ".join((b or "").split())


def _state(ws: Workspace, entry: dict[str, Any], open_ids: set[str], accepted: set[str]) -> str:
    """ "open" (the fix is still under way), "fixed", or "back" (nothing was fixed)."""
    if "change" in entry:
        current = plans.load(ws)
        if current and current.get("id") == entry["change"]:
            if _same(current.get("request"), entry.get("request")):
                return "open"
        stopped = _finished(ws).get(entry["change"])
        return "fixed" if stopped is False else "back"
    proposals = set(entry.get("proposals") or [])
    if proposals & open_ids:
        return "open"
    return "fixed" if proposals & accepted else "back"


def settle(
    ws: Workspace,
    reviewer: str,
    review_path: Path,
    prefix: str,
    ignored: Callable[[dict[str, Any]], bool] = lambda finding: False,
) -> None:
    """Forget the fixed findings of this reviewer, and put back those whose fix came to
    nothing. `review_path` is the reviewer's review file ({..., "findings": [...]}),
    `prefix` its finding IDs' ("F-", "R-"), `ignored` says if a finding was ignored since."""
    entries = _entries(ws)
    mine = [e for e in entries if e.get("reviewer") == reviewer]
    if not mine:
        return
    open_ids = {p.id for p in ws.list_proposals()}
    accepted = set(plans.accepted_proposals(ws))
    keep = [e for e in entries if e.get("reviewer") != reviewer]
    back: list[dict[str, Any]] = []
    for entry in mine:
        state = _state(ws, entry, open_ids, accepted)
        if state == "open":
            keep.append(entry)
        elif state == "back":
            back.append(entry["finding"])
    if back:
        _put_back(review_path, prefix, [f for f in back if not ignored(f)])
    _save(ws, keep)


def _key(finding: dict[str, Any]) -> tuple:
    return (finding.get("type"), tuple(sorted(finding.get("elements") or [])))


def _put_back(review_path: Path, prefix: str, findings: list[dict[str, Any]]) -> None:
    try:
        data = json.loads(review_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return  # no review anymore: the next review finds it again if it's still there
    current = data.get("findings", [])
    keys = {_key(f) for f in current}
    used = {f.get("id") for f in current}
    for finding in findings:
        if _key(finding) in keys:
            continue  # a later review reported it again
        if finding.get("id") in used:  # a later review gave its ID to another finding
            numbers = [int(i[len(prefix) :]) for i in used if str(i).startswith(prefix)
                       and str(i)[len(prefix) :].isdigit()]  # fmt: skip
            finding = {**finding, "id": f"{prefix}{max(numbers, default=0) + 1}"}
        current.append(finding)
        keys.add(_key(finding))
        used.add(finding["id"])
    data["findings"] = current
    write_atomically(review_path, json.dumps(data, indent=1, ensure_ascii=False))
