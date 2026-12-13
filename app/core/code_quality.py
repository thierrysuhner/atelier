"""Step 38: the linter and the type checker on the generated code (no AI).

They run in the project's test image without network (R10): ruff and pyright for Python,
ESLint and (for TypeScript) tsc for JavaScript; `app.languages.quality` reads their reports
and decides what is an error. A result belongs to one state of the code (a fingerprint of
src/ and the dependency file), kept as runtime data next to the proposals, so the Code tab
and the approval know whether it is current.

- The Developer gets the errors its round added, like structure differences (step 13).
- The Bug Fixer's patch is sent back if it adds an error (step 14).
- Errors that aren't accepted block the approval of the code; the developer can accept
  them with a reason in the Code tab (like structure differences). Warnings never block.
- A hand edit makes the result old: the Code tab says so and *Check now* runs it again;
  *Approve* runs it first if it is old (and Docker answers).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.core.phases import register_check
from app.core.schemas import DesignModel
from app.core.workspace import PROPOSALS_DIR, Workspace, WorkspaceError, write_atomically
from app.languages import adapter_for
from app.languages.generic import UnknownToolchain
from app.languages.quality import Finding, parse
from app.tools import sandbox

RESULT_FILE = "code-quality.json"
TIMEOUT = 180  # pyright on a larger project takes a while in a small container
KEEP = 6  # results kept (by fingerprint): the code, and the last proposals
_SKIPPED = {"__pycache__", "node_modules", ".venv", "venv"}


@dataclass
class Report:
    ran: bool  # False: the tools couldn't run (no Docker, no linter for the language)
    findings: list[Finding] = field(default_factory=list)
    note: str | None = None  # why it didn't run, or a tool whose report couldn't be read

    @property
    def errors(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == "error"]

    @property
    def warnings(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == "warning"]


def fingerprint(folder: Path, design: DesignModel) -> str:
    """The state of the code the checks look at: src/ and the dependency file."""
    folder = Path(folder)
    digest = hashlib.sha256()
    adapter = adapter_for(design.tech_stack.language)
    try:
        dependencies = [adapter.dependency_file()]
    except UnknownToolchain:  # the generic adapter may not know one
        dependencies = []
    paths = [folder / d for d in dependencies]
    src = folder / "src"
    if src.is_dir():
        paths += sorted(p for p in src.rglob("*") if p.is_file() and not _SKIPPED & set(p.parts))
    for path in paths:
        if path.is_file():
            digest.update(path.relative_to(folder).as_posix().encode() + b"\0")
            digest.update(path.read_bytes() + b"\0")
    return digest.hexdigest()[:20]


def run_tools(folder: Path, design: DesignModel) -> Report:
    """Run the linter and the type checker on the folder's code (Docker, no network)."""
    folder = Path(folder)
    adapter = adapter_for(design.tech_stack.language)
    command = adapter.quality_command(folder)
    if command is None:
        return Report(False, note="This language has no linter or type checker here.")
    src = folder / "src"
    if not src.is_dir() or not any(p.is_file() for p in src.rglob("*")):
        return Report(False, note="There is no code to check yet.")
    try:
        result = sandbox.run_command(folder, command, timeout=TIMEOUT)
    except sandbox.SandboxError as error:
        return Report(False, note=f"The linter and type checker couldn't run: {error}")
    if result["timed_out"]:
        return Report(False, note=f"The linter and type checker took over {TIMEOUT} s.")
    findings, unread = parse(result["stdout"])
    note = f"No report from {', '.join(unread)}." if unread else None
    return Report(True, findings, note)


# ---------------------------------------------------------------- kept results


def _path(ws: Workspace) -> Path:
    return ws.root / PROPOSALS_DIR / RESULT_FILE


def _load(ws: Workspace) -> dict[str, Any]:
    try:
        data = json.loads(_path(ws).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}  # runtime data: broken means "not checked yet"


def _save(ws: Workspace, data: dict[str, Any]) -> None:
    path = _path(ws)
    path.parent.mkdir(exist_ok=True)
    write_atomically(path, json.dumps(data, indent=1, ensure_ascii=False))


def remember(ws: Workspace, folder: Path, design: DesignModel, report: Report) -> None:
    """Keep a result for this state of the code (a proposal's code is the project's code
    once accepted, so its result is current then)."""
    if not report.ran:
        return
    data = _load(ws)
    results = [r for r in data.get("results", []) if isinstance(r, dict)]
    key = fingerprint(folder, design)
    results = [r for r in results if r.get("fingerprint") != key]
    results.insert(0, {
        "fingerprint": key,
        "time": datetime.now(UTC).isoformat(timespec="seconds"),
        "findings": [f.to_dict() for f in report.findings],
        "note": report.note,
    })  # fmt: skip
    data["results"] = results[:KEEP]
    _save(ws, data)


def check(ws: Workspace, folder: Path | None = None) -> Report:
    """Run the tools on the project's code (or a proposal's) and keep the result."""
    design = ws.read_design()
    if design is None:
        return Report(False, note="There is no design yet.")
    folder = Path(folder or ws.root)
    report = run_tools(folder, design)
    remember(ws, folder, design, report)
    return report


def _findings(items: list[dict[str, Any]]) -> list[Finding]:
    fields = ("tool", "file", "line", "code", "message", "severity")
    return [
        Finding(**{k: item[k] for k in fields}) for item in items if all(k in item for k in fields)
    ]


def current(ws: Workspace, folder: Path | None = None) -> dict[str, Any] | None:
    """The kept result for the code as it is now, or None if it changed since."""
    design = ws.read_design()
    if design is None:
        return None
    key = fingerprint(Path(folder or ws.root), design)
    return next((r for r in _load(ws).get("results", []) if r.get("fingerprint") == key), None)


def current_findings(ws: Workspace, folder: Path | None = None) -> list[Finding] | None:
    result = current(ws, folder)
    return None if result is None else _findings(result.get("findings", []))


def last_checked(ws: Workspace) -> dict[str, Any] | None:
    results = _load(ws).get("results", [])
    return results[0] if results else None


# ---------------------------------------------------------------- accepting errors


def accepted(ws: Workspace) -> dict[str, Any]:
    data = _load(ws).get("accepted")
    return data if isinstance(data, dict) else {"keys": [], "note": ""}


def accept(ws: Workspace, note: str) -> int:
    """The developer accepts the current errors (with a reason) for the approval."""
    found = current_findings(ws)
    if found is None:
        raise WorkspaceError("Check the code first: the last check is older than the code.")
    errors = [f for f in found if f.severity == "error"]
    if not errors:
        raise WorkspaceError("The linter and type checker find no errors to accept.")
    if not note.strip():
        raise WorkspaceError("Say why these errors are acceptable.")
    data = _load(ws)
    keys = sorted({*accepted(ws).get("keys", []), *(f.key for f in errors)})
    data["accepted"] = {
        "keys": keys,
        "note": note.strip(),
        "time": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    _save(ws, data)
    return len(errors)


def open_errors(ws: Workspace, folder: Path | None = None) -> list[Finding] | None:
    """The current errors that aren't accepted (None: not checked since the last change)."""
    found = current_findings(ws, folder)
    if found is None:
        return None
    keys = set(accepted(ws).get("keys", []))
    return [f for f in found if f.severity == "error" and f.key not in keys]


def errors_before(ws: Workspace) -> set[str]:
    """The errors the project's code has now, and the accepted ones (keys): an agent's
    change is judged by the errors it adds. Checks the code first if the last check is
    older than it (empty if the tools can't run)."""
    found = current_findings(ws)
    if found is None:
        found = check(ws).findings
    return {f.key for f in found if f.severity == "error"} | set(accepted(ws).get("keys", []))


def added_errors(ws: Workspace, folder: Path, before: set[str]) -> list[Finding]:
    """The errors in a changed copy of the code that weren't there before (and its result
    is kept)."""
    design = ws.read_design()
    if design is None:
        return []
    report = run_tools(folder, design)
    remember(ws, folder, design, report)
    return [f for f in report.errors if f.key not in before]


def ensure_current(ws: Workspace) -> Report | None:
    """Before an approval: check the code if the last check is older than it."""
    if ws.read_design() is None or current(ws) is not None or not ws.files_of("code"):
        return None
    return check(ws)


def _approval_check(ws: Workspace) -> str | None:
    try:
        left = open_errors(ws)
    except WorkspaceError as error:
        return str(error)
    if not left:
        return None
    return (
        f"The linter or type checker finds {len(left)} error(s) in the code. Fix them, or "
        "accept them in the Code tab."
    )


register_check("code", _approval_check)
