"""Print tokens and cost from logs/usage.jsonl, per agent and per model.

Usage:
    python -m app.tools.usage                 # all projects
    python -m app.tools.usage --project NAME  # one project

With --project, an existing project counts only its own lines (by its id); for a
name that no project has any more, all lines logged under that name are shown.
"""

import argparse
import sys
from collections import defaultdict
from datetime import datetime
from typing import Any

from app.core.llm import project_ref, read_usage_log, spending_status
from app.core.workspace import Workspace


def summarize(records: list[dict[str, Any]], by: str) -> dict[str, dict[str, float]]:
    rows: dict[str, dict[str, float]] = defaultdict(
        lambda: {"calls": 0, "cached": 0, "input": 0, "output": 0, "reasoning": 0, "cost": 0.0}
    )
    for record in records:
        row = rows[str(record.get(by))]
        row["calls"] += 1
        row["cached"] += 1 if record.get("cached") else 0
        row["input"] += record.get("input_tokens", 0)
        row["output"] += record.get("output_tokens", 0)
        row["reasoning"] += record.get("reasoning_tokens", 0)
        row["cost"] += record.get("cost_usd") or 0.0
    return dict(rows)


def _moment(text: str) -> datetime | None:
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None


def phase_at(moment: datetime | None, first_approvals: dict[str, datetime]) -> str:
    """The phase a project was in at a moment, from when each artefact was first approved
    (for cost lines written before step 40, which don't name their phase)."""
    from app.core.phases import ARTEFACTS

    for artefact in ARTEFACTS:
        approved = first_approvals.get(artefact)
        if approved is None or moment is None or moment < approved:
            return artefact
    return "maintenance"


def by_phase(ws: Workspace, records: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Cost, model time and calls per phase (step 40), from the usage log: a line's own
    phase, or for older lines the phase the project was in then."""
    from app.core.phases import PHASES

    if records is None:
        ref = project_ref(ws.root)
        records = [r for r in read_usage_log() if ref.owns(r)]
    approvals = {a: m for a, t in ws.first_approvals().items() if (m := _moment(t)) is not None}
    rows = {phase: {"cost_usd": 0.0, "seconds": 0.0, "calls": 0} for phase in PHASES}
    inferred = 0
    for record in records:
        phase = record.get("phase")
        if phase not in rows:
            phase = phase_at(_moment(record.get("time", "")), approvals)
            inferred += 1
        row = rows[phase]
        row["cost_usd"] += record.get("cost_usd") or 0.0
        row["seconds"] += record.get("seconds") or 0.0
        row["calls"] += 1
    for row in rows.values():
        row["cost_usd"] = round(row["cost_usd"], 6)
        row["seconds"] = round(row["seconds"], 1)
    return {"phases": rows, "inferred": inferred}


def format_phases(found: dict[str, Any]) -> str:
    header = f"{'phase':<14} {'calls':>6} {'model time':>11} {'cost $':>10}"
    lines = [header, "-" * len(header)]
    for phase, row in found["phases"].items():
        minutes, seconds = divmod(int(row["seconds"]), 60)
        lines.append(f"{phase:<14} {row['calls']:>6} {f'{minutes}:{seconds:02d}':>11} "
                     f"{row['cost_usd']:>10.4f}")  # fmt: skip
    if found["inferred"]:
        lines.append(f"({found['inferred']} older call(s) placed by when each phase's "
                     "artefact was first approved)")  # fmt: skip
    return "\n".join(lines)


def format_table(title: str, rows: dict[str, dict[str, float]]) -> str:
    header = (
        f"{title:<24} {'calls':>6} {'cached':>6} {'input':>9} "
        f"{'output':>9} {'reason.':>9} {'cost $':>10}"
    )
    lines = [header, "-" * len(header)]
    for name, row in sorted(rows.items(), key=lambda item: -item[1]["cost"]):
        lines.append(
            f"{name[:24]:<24} {row['calls']:>6.0f} {row['cached']:>6.0f} {row['input']:>9.0f} "
            f"{row['output']:>9.0f} {row['reasoning']:>9.0f} {row['cost']:>10.6f}"
        )
    total = sum(row["cost"] for row in rows.values())
    lines.append(f"{'total':<24} {'':>6} {'':>6} {'':>9} {'':>9} {'':>9} {total:>10.6f}")
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--project", help="only this project")
    args = parser.parse_args(argv)

    records = read_usage_log()
    ref = None
    if args.project:
        if args.project in Workspace.list():
            ref = project_ref(Workspace.base_dir() / args.project)
            records = [r for r in records if ref.owns(r)]
        else:
            records = [r for r in records if r.get("project") == args.project]
    if not records:
        print("No usage recorded yet.")
        return 0

    print(format_table("by agent", summarize(records, "agent")))
    print()
    print(format_table("by model", summarize(records, "model")))
    if ref is not None:
        print()
        print(format_phases(by_phase(Workspace.open(args.project), records)))
        print()
        print(spending_status(ref).message)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
