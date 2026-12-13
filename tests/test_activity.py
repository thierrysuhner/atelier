"""Step 40: what the agents did and what our code did. Each tool call of a run is in the
activity feed under the run's id (arguments and results cut, secrets masked); what our code
logs during a run (a check and its verdict) is shown under the run, marked as ours; cost and
model time per phase come from the usage log."""

import asyncio
import json
from datetime import datetime

from agents import function_tool

from app.core import llm
from app.core.chat import activity_feed, read_events
from app.core.llm import log_event, make_agent, run_agent
from app.core.workspace import Workspace
from app.tools import usage
from tests.test_developer import calls
from tests.test_llm import managed
from tests.test_llm_openrouter import ScriptedProvider, answer

LIGHT = llm.config.MODELS["light"]


def lines(root) -> list[dict]:
    return [json.loads(line) for line in (root / "events.jsonl").read_text().splitlines()]


def checked_run(ws: Workspace, tmp_path, monkeypatch, arguments: dict | None = None):
    """An agent that calls one tool; the tool runs our check, which logs its verdict."""
    monkeypatch.setenv("LLM_CACHE_MODE", "off")

    @function_tool
    def check_structure(path: str) -> str:
        """Check the code."""
        log_event(ws.root, "Tester", "Structure check: 2 difference(s) → shown to the Tester")
        return "2 difference(s):\n- class Loan: missing\n- method Loan.close: missing"

    fake = ScriptedProvider({LIGHT: [
        calls(("check_structure", arguments or {"path": "src/loan.py"})),
        answer("Checked."),
    ]})  # fmt: skip
    agent = make_agent("Tester", "Check.", "light", tools=[check_structure])
    return asyncio.run(run_agent(agent, "go", ws.root, action="Write the code", why="P4",
                                 provider=managed(fake, tmp_path)))  # fmt: skip


def test_a_run_logs_its_tool_calls_and_our_checks_under_its_id(tmp_path, monkeypatch):
    ws = Workspace.create("feed")
    checked_run(ws, tmp_path, monkeypatch)
    start, check, tool, end = lines(ws.root)
    run = start["run"]
    assert (start["kind"], start["status"], start["action"]) == ("run", "running", "Write the code")
    assert start["phase"] == "requirements"
    assert (check["run"], check["kind"]) == (run, "code")
    assert check["action"] == "Structure check: 2 difference(s) → shown to the Tester"
    assert (tool["run"], tool["kind"], tool["tool"]) == (run, "tool", "check_structure")
    assert tool["arguments"] == '{"path": "src/loan.py"}'
    assert tool["result"].startswith("2 difference(s): - class Loan: missing")
    assert (end["run"], end["status"], end["kind"]) == (run, "done", "run")
    assert end["seconds"] >= 0 and "cost_usd" in end
    # The usage log knows the phase each call was made in.
    assert {r["phase"] for r in llm.read_usage_log()} == {"requirements"}


def test_the_feed_shows_each_run_with_its_steps_and_a_running_one(tmp_path, monkeypatch):
    ws = Workspace.create("feed")
    checked_run(ws, tmp_path, monkeypatch)
    log_event(ws.root, "Developer", "Linter and type checker: 0 error(s)")  # outside a run
    still_going = [
        {"run": "r2", "kind": "run", "agent": "Developer", "action": "Fix", "status": "running"},
        {"run": "r2", "kind": "tool", "agent": "Developer", "tool": "read_file", "result": "x"},
    ]
    with (ws.root / "events.jsonl").open("a") as file:  # a run that hasn't ended yet
        file.writelines(json.dumps({"time": "t", **line}) + "\n" for line in still_going)
    running, ours, done = activity_feed(ws.root)
    assert (running["status"], [s["tool"] for s in running["steps"]]) == ("running", ["read_file"])
    assert (ours["kind"], ours["steps"]) == ("code", [])
    assert done["status"] == "done" and done["action"] == "Write the code"
    assert [s["kind"] for s in done["steps"]] == ["code", "tool"]
    # What the orchestrator reads (and its recorded prompts) stays as it was: no tool calls,
    # no runs still going.
    assert [e["action"] for e in read_events(ws.root)] == [
        "Linter and type checker: 0 error(s)", "Write the code",
        "Structure check: 2 difference(s) → shown to the Tester",
    ]  # fmt: skip


def test_arguments_are_cut_and_secrets_masked(tmp_path, monkeypatch):
    ws = Workspace.create("feed")
    checked_run(ws, tmp_path, monkeypatch,
                {"path": "api_key=sk-live-123 password: hunter2 " + "x" * 400})  # fmt: skip
    tool = next(e for e in lines(ws.root) if e.get("kind") == "tool")
    assert len(tool["arguments"]) == llm.SHORT and tool["arguments"].endswith("…")
    assert "sk-live" not in tool["arguments"] and "hunter2" not in tool["arguments"]
    assert tool["arguments"].startswith('{"path": "api_key=••• password: ••• xxx')
    assert llm.short('{"token": "abc"} Authorization: Bearer eyJ') == (
        '{"token": •••} Authorization: •••'
    )


def test_an_mcp_answer_is_shown_as_its_text():
    answer = '{"type": "text", "text": "Successfully wrote to /project/src/loan.py"}'
    assert llm.short(answer) == "Successfully wrote to /project/src/loan.py"
    assert llm.short([{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]) == "a b"
    assert llm.short({"path": "x"}) == '{"path": "x"}'


def test_a_run_inside_a_run_is_one_of_its_steps(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    ws = Workspace.create("feed")
    fake = ScriptedProvider({LIGHT: [calls(("review", {})), answer("inner"), answer("outer")]})
    provider = managed(fake, tmp_path)

    @function_tool
    async def review() -> str:
        """Ask the reviewer."""
        inner = make_agent("Reviewer", "Review.", "light")
        result = await run_agent(inner, "go", ws.root, action="Review", provider=provider)
        return str(result.final_output)

    agent = make_agent("Architect", "Design.", "light", tools=[review])
    asyncio.run(run_agent(agent, "go", ws.root, action="Design", provider=provider))
    (outer,) = activity_feed(ws.root)
    inner = outer["steps"][0]
    assert (inner["agent"], inner["kind"], inner["status"]) == ("Reviewer", "run", "done")
    assert outer["steps"][1]["tool"] == "review"


def test_older_lines_are_still_shown(tmp_path):
    (tmp_path / "events.jsonl").write_text(
        json.dumps({"agent": "Architect", "action": "Write", "status": "done", "tokens": 3})
        + "\n" + json.dumps({"agent": "Architect", "action": "Checked", "status": "done"}) + "\n"
    )  # fmt: skip
    assert [(e["action"], e["kind"]) for e in activity_feed(tmp_path)] == [
        ("Checked", "code"), ("Write", "run"),
    ]  # fmt: skip


# ---------------------------------------------------------------- cost per phase


def test_cost_and_model_time_per_phase(tmp_path):
    ws = Workspace.create("phases")
    ws.write_files({"requirements/requirements.yaml": "x: 1\n"}, author="environment",
                   message="Requirements")  # fmt: skip
    ws.approve("requirements", "Approve the requirements")
    approved = datetime.fromisoformat(ws.first_approvals()["requirements"])
    before = approved.replace(year=approved.year - 1).isoformat()
    after = approved.replace(year=approved.year + 1).isoformat()
    records = [
        {"time": before, "cost_usd": 0.25, "seconds": 3.0},  # older: placed by the approval
        {"time": after, "cost_usd": 0.5, "seconds": 7.5},
        {"time": before, "cost_usd": 1.0, "seconds": 2.0, "phase": "code"},  # its own phase
    ]
    found = usage.by_phase(ws, records)
    phases = found["phases"]
    assert phases["requirements"] == {"cost_usd": 0.25, "seconds": 3.0, "calls": 1}
    assert phases["design"] == {"cost_usd": 0.5, "seconds": 7.5, "calls": 1}
    assert phases["code"]["cost_usd"] == 1.0 and phases["maintenance"]["calls"] == 0
    assert found["inferred"] == 2
    table = usage.format_phases(found)
    assert "design" in table and "0:07" in table and "2 older call(s)" in table


def test_the_phase_of_a_moment():
    moments = {"requirements": datetime(2026, 1, 1), "design": datetime(2026, 2, 1)}
    assert usage.phase_at(datetime(2025, 12, 1), moments) == "requirements"
    assert usage.phase_at(datetime(2026, 1, 15), moments) == "design"
    assert usage.phase_at(datetime(2026, 3, 1), moments) == "code"
    every = dict.fromkeys(("requirements", "design", "code", "tests", "deployment"),
                          datetime(2026, 1, 1))  # fmt: skip
    assert usage.phase_at(datetime(2026, 3, 1), every) == "maintenance"
