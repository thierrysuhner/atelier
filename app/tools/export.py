"""Export a project into this repository's showcases/ folder (step 20).

    python -m app.tools.export <project>              # showcases/<nn>-<project>/
    python -m app.tools.export <project> --number 02

Projects live outside this repository (~/se-workspaces), each in its own git
repository, which can't be committed inside ours. The export copies what a reader needs:
requirements, design (with every diagram as .puml and .svg), code, tests, the last test
results and the trace graph (reports/), deployment, a change log with the whole history,
and the cost per agent. Never copied: .git, .env, the agents' unaccepted proposals, dependency
folders, and caches. NOTES.md is written by hand and survives a new export.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path
from typing import Any

from app import config
from app.core.workspace import CHANGELOG, Workspace, WorkspaceError

SHOWCASES = config.PROJECT_ROOT / "showcases"
SKIPPED_PARTS = {".git", ".proposals", "node_modules", ".venv", "venv", "__pycache__",
                 ".pytest_cache", ".vite", "dist", "coverage"}  # fmt: skip
NOTES = "NOTES.md"
NOTES_TEMPLATE = """# {name}: notes

*{description}*

## What worked

-

## What failed, and why

-

## Manual interventions

| Phase | What the developer had to do | Why |
|---|---|---|
| | | |

## Numbers

- Cost: see usage.md
- Time:
"""


def _skipped(relative: str) -> bool:
    parts = Path(relative).parts
    name = parts[-1] if parts else ""
    return bool(set(parts) & SKIPPED_PARTS) or name == ".env" or name.startswith(".env.")


def target_folder(project: str, number: str | None = None, root: Path | None = None) -> Path:
    """showcases/<nn>-<project>: the existing folder of this project, or the next number."""
    root = root or SHOWCASES
    existing = sorted(root.glob(f"[0-9][0-9]-{project}")) if root.is_dir() else []
    if number is None and existing:
        return existing[0]
    if number is None:
        used = [int(p.name[:2]) for p in root.glob("[0-9][0-9]-*")] if root.is_dir() else []
        number = f"{max(used, default=0) + 1:02d}"
    return root / f"{number}-{project}"


def _history(ws: Workspace) -> str:
    tags = ws.tags_by_commit()
    lines = ["## Full history", "", "Newest first. Approvals are marked.", ""]
    for entry in ws.history(limit=1000):
        mark = f" — **{', '.join(tags[entry['commit']])}**" if entry["commit"] in tags else ""
        who = "" if entry["author"] == "se-environment" else f" ({entry['author']})"
        lines.append(
            f"- `{entry['commit'][:7]}` {entry['date'][:16].replace('T', ' ')} | "
            f"{entry['message']}{who}{mark}"
        )
    return "\n".join(lines) + "\n"


def _changelog(ws: Workspace) -> str:
    path = ws.root / CHANGELOG
    summaries = path.read_text(encoding="utf-8") if path.exists() else ""
    body = re.sub(r"^# Changelog\s*", "", summaries).strip()
    parts = [f"# Changelog: {ws.name}", ""]
    if body:
        parts += [
            "Changes after the design was approved (change plans), newest first.",
            "",
            body,
            "",
        ]
    return "\n".join(parts) + "\n" + _history(ws)


def _usage(ws: Workspace) -> str:
    from app.core.llm import project_ref, read_usage_log
    from app.tools.usage import by_phase, format_phases, format_table, summarize

    ref = project_ref(ws.root)
    records = [r for r in read_usage_log() if ref.owns(r)]
    if not records:
        return f"# Usage: {ws.name}\n\nNo model calls are recorded for this project.\n"
    total = sum(r.get("cost_usd") or 0 for r in records)
    return (
        f"# Usage: {ws.name}\n\n{len(records)} model calls, ${total:.4f} in total.\n\n"
        "```\n" + format_table("by agent", summarize(records, "agent")) + "\n```\n\n"
        "## By phase\n\n```\n" + format_phases(by_phase(ws, records)) + "\n```\n"
    )


def _reports(ws: Workspace) -> dict[str, str]:
    """The last test run and smoke test, without the runtime fingerprints."""
    from app.core.deploy_check import last_smoke
    from app.core.test_results import last_run, run_is_current
    from app.tools import usage

    found: dict[str, str] = {}
    run = last_run(ws)
    if run:
        current = run_is_current(ws, run)
        data = {k: v for k, v in run.items() if k not in ("fingerprint", "log")}
        data["of_the_exported_code"] = current
        found["reports/test-results.json"] = json.dumps(data, indent=1, ensure_ascii=False)
        lines = [f"# Last test run: {run.get('message', run.get('status'))}", ""]
        if not current:
            lines += ["*(Run before the last change to the code or tests.)*", ""]
        lines += ["| Test | File | Result |", "|---|---|---|"]
        for test in run.get("tests", []):
            lines.append(f"| {test['name']} | {test.get('file') or ''} | {test['status']} |")
        found["reports/test-results.md"] = "\n".join(lines) + "\n"
    # Step 40: what each phase cost, and how long the models took.
    found["reports/usage-by-phase.json"] = json.dumps(usage.by_phase(ws), indent=1)
    smoke = last_smoke(ws)
    if smoke:
        data = {k: v for k, v in smoke.items() if k != "fingerprint"}
        found["reports/smoke-test.json"] = json.dumps(data, indent=1, ensure_ascii=False)
    return found


def _diagrams(ws: Workspace) -> dict[str, str]:
    """Every UML diagram as PlantUML source, and as SVG if the renderer is available."""
    from app.core.diagrams import all_diagrams
    from app.tools import plantuml

    design = ws.read_design()
    if design is None:
        return {}
    diagrams = all_diagrams(design, system=ws.name)
    found = {f"design/diagrams/{d.key}.puml": d.puml for d in diagrams}
    try:
        results = plantuml.render_many([d.puml for d in diagrams])
    except plantuml.RendererUnavailable:
        return found
    for diagram, result in zip(diagrams, results, strict=True):
        if result.ok:
            found[f"design/diagrams/{diagram.key}.svg"] = result.svg
    return found


def export(ws: Workspace, number: str | None = None, root: Path | None = None) -> Path:
    """Copy the project into showcases/; returns the folder."""
    target = target_folder(ws.name, number, root)
    notes = (target / NOTES).read_text(encoding="utf-8") if (target / NOTES).exists() else None
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    for relative in ws.all_files():
        if _skipped(relative) or relative == CHANGELOG:
            continue
        source = ws.root / relative
        if source.is_symlink() or not source.is_file():
            continue
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
    generated: dict[str, Any] = {
        CHANGELOG: _changelog(ws),
        "usage.md": _usage(ws),
        # Not "trace.json": the project's own .gitignore lists that name (it is state there).
        "reports/trace-graph.json": json.dumps(ws.trace().to_json(), indent=1, ensure_ascii=False),
        **_reports(ws),
        **_diagrams(ws),
    }
    for relative, text in generated.items():
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(text, encoding="utf-8")
    (target / NOTES).write_text(
        notes or NOTES_TEMPLATE.format(name=ws.name, description=ws.description()),
        encoding="utf-8",
    )
    return target


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("project", help="the project's name (in WORKSPACES_DIR)")
    parser.add_argument("--number", help="two digits, e.g. 01 (default: keep or next)")
    args = parser.parse_args(argv)
    try:
        folder = export(Workspace.open(args.project), args.number)
    except WorkspaceError as error:
        print(error, file=sys.stderr)
        return 1
    print(f"Exported to {folder}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
