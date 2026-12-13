"""Step 42: the fix log, what was tried per problem, by whom, and what still failed.

One line per attempt in `.proposals/fix-log.jsonl` (runtime data, next to the proposals).
A problem is named by a key:

    test:tests/test_library.py::test_uc04_late_fee     a failing test
    structure:<the structure check's message>          a difference from the design
    lint:<the finding's key>                           a linter or type checker error
    crash:import                                       the code can't be loaded

An agent that works on the same problem again gets the log's short form ("tried: X,
still failing: Y"), so it doesn't repeat itself; the developer sees it in *Waiting for
you*. The short form only appears where the log has something for the problem, so a
first attempt's prompt stays as it was (and its recorded answer valid).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from app import config
from app.core.workspace import PROPOSALS_DIR

if TYPE_CHECKING:
    from app.core.workspace import Workspace

LOG = "fix-log.jsonl"
MAX_SHOWN = 6  # attempts per problem in a prompt (the latest ones)
MAX_TEXT = 300  # characters of "tried" and "still"

Outcome = Literal["failed", "proposed", "escalated", "asked", "solved"]
OPEN: tuple[Outcome, ...] = ("failed", "escalated", "asked")


def test_key(test: str) -> str:
    return f"test:{test.removeprefix('test:')}"


def _path(ws: Workspace) -> Path:
    return ws.root / PROPOSALS_DIR / LOG


def _cut(text: str) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= MAX_TEXT else text[: MAX_TEXT - 1] + "…"


def record(
    ws: Workspace,
    problem: str,
    agent: str,
    level: int,
    tried: str,
    still: str,
    outcome: Outcome,
) -> dict[str, Any]:
    """One attempt: what the agent tried (on which level of the ladder) and what still fails."""
    entry = {
        "time": datetime.now(UTC).isoformat(timespec="seconds"),
        "problem": problem,
        "agent": agent,
        "level": level,
        "tried": _cut(tried),
        "still": _cut(still),
        "outcome": outcome,
    }
    path = _path(ws)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def entries(ws: Workspace, problem: str | None = None) -> list[dict[str, Any]]:
    try:
        lines = _path(ws).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    found = []
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue  # a line cut by a crash
        if problem is None or entry.get("problem") == problem:
            found.append(entry)
    return found


def since_solved(ws: Workspace, problem: str) -> list[dict[str, Any]]:
    """The attempts since the problem was last solved: a test that failed, was fixed, and
    fails again later is a new problem with the same name."""
    attempts = entries(ws, problem)
    last = max((i for i, e in enumerate(attempts) if e["outcome"] == "solved"), default=-1)
    return attempts[last + 1 :]


def solved(ws: Workspace, problem: str, agent: str, how: str) -> None:
    if since_solved(ws, problem):
        record(ws, problem, agent, 0, how, "", "solved")


def is_open(ws: Workspace, problem: str) -> bool:
    attempts = since_solved(ws, problem)
    return bool(attempts) and attempts[-1]["outcome"] in OPEN


def line(entry: dict[str, Any]) -> str:
    still = f"; still failing: {entry['still']}" if entry["still"] else ""
    return f"{entry['agent']} (level {entry['level']}): {entry['tried']}{still}"


def short(ws: Workspace, problems: list[str]) -> str:
    """The log's short form for a prompt, or "" if nothing was tried yet."""
    lines = []
    for problem in problems:
        attempts = since_solved(ws, problem)[-MAX_SHOWN:]
        lines += [f"- {problem.split(':', 1)[1]}: {line(e)}" for e in attempts]
    if not lines:
        return ""
    return "TRIED BEFORE (the fix log; don't repeat what didn't work):\n" + "\n".join(lines)


def open_problems(ws: Workspace) -> list[dict[str, Any]]:
    """Every problem whose last attempt left it open, with its attempts since it was last
    solved, the latest first."""
    keys: list[str] = []
    for entry in entries(ws):
        if entry["problem"] not in keys:
            keys.append(entry["problem"])
    found = []
    for problem in keys:
        if is_open(ws, problem):
            attempts = since_solved(ws, problem)
            found.append({"problem": problem, "attempts": attempts, "time": attempts[-1]["time"]})
    return sorted(found, key=lambda p: p["time"], reverse=True)


def note_rounds(
    ws: Workspace, agent: str, kind: str, left: list[str], rounds: int, last_level: int
) -> None:
    """An agent's own rounds ended (the Developer's, the Test Engineer's): what is still
    left goes into the log; what was left before and is gone now is solved. `kind` names
    the check ("structure", "import", "lint", "check")."""
    keys = {f"{kind}:{text}" for text in left}
    for problem in open_problems(ws):
        if problem["problem"].startswith(f"{kind}:") and problem["problem"] not in keys:
            solved(ws, problem["problem"], agent, "gone after its rounds")
    more = ", each with more reasoning" if config.cascade() else ", the last on the thinking tier"
    tried = f"{rounds} round(s)" + (more if last_level >= 2 else "")
    for text in left:
        record(ws, f"{kind}:{text}", agent, last_level, tried, text, "failed")


def keys_of(kind: str, texts: list[str]) -> list[str]:
    return [f"{kind}:{text}" for text in texts]
