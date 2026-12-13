"""Step 42: the problems on the escalation ladder, for *Waiting for you*.

A failing test that went through the Bug Fixer's ladder and still fails shows its level
and what was tried (the fix log). The Developer's and the Test Engineer's leftovers are
shown in their tabs as before; their log only helps the agents' next runs.
"""

from __future__ import annotations

from typing import Any

from app.core import escalation, fix_log
from app.core.test_results import failing, last_run
from app.core.workspace import Workspace


def problems(ws: Workspace) -> list[dict[str, Any]]:
    still = {f"test:{t.get('file')}::{t['name']}" for t in failing(last_run(ws))}
    shown = []
    for problem in fix_log.open_problems(ws):
        key = problem["problem"]
        if key not in still:
            continue  # fixed, renamed, or the run is older than the attempt
        level = escalation.reached(ws, key)
        shown.append({
            "problem": key,
            "test": key.split("::")[-1],
            "level": level,
            "top": escalation.TOP,
            "level_text": escalation.LEVELS[level],
            "attempts": [{**e, "text": fix_log.line(e)} for e in problem["attempts"]],
        })  # fmt: skip
    return shown
