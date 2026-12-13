"""Step 42: the fix log and the escalation ladder (the Bug Fixer's levels are tested in
test_bug_fixer.py, the Developer's last round in test_developer.py)."""

import asyncio

import pytest

from app.agents import consistency
from app.agents import escalation as ladder
from app.core import change as plans
from app.core import escalation, fix_log
from app.core.chat import Reply
from app.core.test_results import save_run
from app.core.workspace import PROPOSALS_DIR, Workspace
from app.services import escalation as service
from tests.test_consistency import _propose
from tests.test_drift import maintenance_project
from tests.test_test_engineer import failed, passed

TEST = fix_log.test_key("tests/test_library.py::test_uc04_late_fee")


@pytest.fixture
def ws(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    return maintenance_project()


def test_the_log_is_written_and_read_back_in_short_form(ws):
    assert fix_log.short(ws, [TEST]) == ""  # nothing tried: a prompt stays as it was
    fix_log.record(ws, TEST, "Bug Fixer", 1, "a code_bug patch to src/loan_service.py: the "
                   "test still fails", "assert 1.2 == 1.5", "failed")  # fmt: skip
    fix_log.record(ws, TEST, "Bug Fixer", 2, "no patch", "assert 1.2 == 1.5", "failed")
    text = fix_log.short(ws, [TEST])
    assert text.startswith("TRIED BEFORE")
    assert ("- tests/test_library.py::test_uc04_late_fee: Bug Fixer (level 1): a code_bug "
            "patch to src/loan_service.py: the test still fails; still failing: assert 1.2 == "
            "1.5") in text  # fmt: skip
    assert fix_log.is_open(ws, TEST) and escalation.reached(ws, TEST) == 2
    fix_log.solved(ws, TEST, "Tests", "the test passes now")
    assert fix_log.short(ws, [TEST]) == "" and not fix_log.is_open(ws, TEST)
    # The same test failing later is a new problem: the old attempts don't count.
    fix_log.record(ws, TEST, "Bug Fixer", 1, "no patch", "", "failed")
    assert escalation.reached(ws, TEST) == 1 and len(fix_log.entries(ws, TEST)) == 4


def test_long_texts_are_cut_and_a_broken_line_is_skipped(ws):
    fix_log.record(ws, TEST, "Bug Fixer", 1, "x" * 1000, "y\n" * 5, "failed")
    with (ws.root / PROPOSALS_DIR / fix_log.LOG).open("a") as log:
        log.write('{"problem": "test:cut')
    (entry,) = fix_log.entries(ws)
    assert len(entry["tried"]) == fix_log.MAX_TEXT and entry["still"] == "y y y y y"


def test_the_ladder_has_four_levels_in_order():
    assert list(escalation.LEVELS) == [1, 2, 3, 4]
    assert [escalation.tier(level) for level in (1, 2, 3)] == ["working", "thinking", "thinking"]
    # An agent's own rounds: the last one is level 2, on the thinking tier.
    assert [escalation.round_tier(n, 3) for n in (1, 2, 3)] == ["working", "working", "thinking"]
    assert escalation.round_level(1, 1) == 1  # a single round can't climb
    assert escalation.describe(4) == "level 4 of 4: you decide, with what was tried"


def test_rounds_note_whats_left_and_solve_whats_gone(ws, monkeypatch):
    monkeypatch.setenv("LLM_CASCADE", "off")  # step 42's text; with the cascade: test_cascade
    fix_log.note_rounds(ws, "Developer", "structure", ["Class Book is missing."], 3, 2)
    assert fix_log.is_open(ws, "structure:Class Book is missing.")
    assert "the last on the thinking tier" in fix_log.short(
        ws, ["structure:Class Book is missing."]
    )
    fix_log.note_rounds(ws, "Developer", "structure", [], 1, 1)
    assert not fix_log.is_open(ws, "structure:Class Book is missing.")


def test_without_attempts_nothing_is_written(ws):
    fix_log.note_rounds(ws, "Developer", "structure", [], 1, 1)
    assert not (ws.root / PROPOSALS_DIR / fix_log.LOG).exists()


def test_up_to_the_design_without_a_change_starts_a_plan(ws):
    fix_log.record(ws, TEST, "Bug Fixer", 2, "no patch", "assert", "failed")
    change = escalation.up_plan(ws, "design", TEST, "The design has no cap.")
    assert change["status"] == "running" and change["kind"] == "design_change"
    assert [s["artefact"] for s in change["steps"]][:2] == ["design", "code"]
    assert "test_uc04_late_fee still fails" in change["steps"][0]["instruction"]
    assert "TRIED BEFORE" in change["steps"][0]["instruction"]
    assert change["steps"][1]["instruction"].endswith("so that test_uc04_late_fee passes.")
    assert plans.next_action(ws, plans.load(ws)).kind == "run"  # the design step is next


def test_up_to_the_requirements_changes_them_first(ws):
    change = escalation.up_plan(ws, "requirements", TEST, "AC2 and AC3 contradict.")
    assert change["kind"] == "changed_requirement"
    assert [s["artefact"] for s in change["steps"]][:3] == ["requirements", "design", "code"]


def test_in_a_running_change_the_design_comes_first(ws):
    plans.new_change(ws, "A bug.", "bug_report", "Fee", plans.complete_steps(ws, "bug_report", [
        {"artefact": "tests", "action": "update", "instruction": "Show it."},
        {"artefact": "code", "action": "update", "instruction": "Fix it."},
    ]))  # fmt: skip
    assert escalation.up_plan(ws, "design", TEST, "No cap.") is None  # still waits for approval
    change = plans.load(ws)
    change["status"] = "running"
    plans.save(ws, change)
    assert escalation.up_plan(ws, "requirements", TEST, "?") is None  # only the design fits
    change = escalation.up_plan(ws, "design", TEST, "No cap.")
    assert change["kind"] == "design_change" and change["escalated_from"] == "bug_report"
    design = next(s for s in change["steps"] if s["artefact"] == "design")
    assert design["action"] == "update" and "No cap." in design["instruction"]


def test_a_bug_report_step_the_bug_fixer_cant_fix_goes_up_on_its_own(ws, monkeypatch):
    """The plan's code step (the Bug Fixer, levels 1 and 2) found a design gap: once the
    step is noted, the ladder changes the design first and the Architect proposes."""
    plans.new_change(ws, "A bug.", "bug_report", "Fee", plans.complete_steps(ws, "bug_report", [
        {"artefact": "code", "action": "update", "instruction": "Fix the fee."},
    ]))  # fmt: skip
    change = plans.load(ws)
    change["status"] = "running"
    plans.save(ws, change)
    save_run(ws, failed())
    ran = []

    async def run(ws, change, step, progress):
        ran.append(step["artefact"])
        if step["artefact"] == "code":  # what bug_fixer.fix(escalate=False) leaves behind
            fix_log.record(ws, TEST, "Bug Fixer", 1, "found that the design can't meet it",
                           "assert 1.2 == 1.5", "escalated")  # fmt: skip
            (ws.root / PROPOSALS_DIR / plans.DESIGN_GAP).write_text("No cap in the design.")
            ladder.wait_above(ws, TEST, "No cap in the design.", "design_gap")
            return Reply("Bug Fixer", "I made no patch: this needs a design change.")
        _propose(ws, step["artefact"])
        return Reply("Architect", "Proposed a design change.")

    monkeypatch.setattr(consistency, "_run_agent_for", run)
    index = next(i for i, s in enumerate(change["steps"]) if s["artefact"] == "code")
    reply = asyncio.run(consistency.run_step(ws, lambda t: None, index))
    assert ran == ["code", "design"]  # the Architect, without a click
    assert "Level 3 of the ladder" in reply.text and "Proposed a design change." in reply.text
    change = plans.load(ws)
    design = next(s for s in change["steps"] if s["artefact"] == "design")
    code = next(s for s in change["steps"] if s["artefact"] == "code")
    assert design["status"] == "proposed" and code["status"] == "pending"
    assert not (ws.root / PROPOSALS_DIR / plans.DESIGN_GAP).exists()  # no button as well
    assert [e["level"] for e in fix_log.entries(ws, TEST)] == [1, 3]


def test_a_test_the_bug_fixer_found_wrong_goes_to_the_developer(ws):
    """Found in the 2026-12-10 run: a test that looped went up to the Architect, although
    the Bug Fixer had found the test wrong. A design change doesn't fix a test."""
    fix_log.record(ws, TEST, "Bug Fixer", 2, "a test_bug patch: it breaks other tests", "",
                   "failed")  # fmt: skip
    ladder.wait_above(ws, TEST, "The test's loop never ends.", "failed", "test_bug")
    text = asyncio.run(ladder.climb(ws, lambda t: None))
    assert text.startswith("**Level 4 of the ladder:** test_uc04_late_fee still fails.")
    assert "correct it in the Tests tab, or ask the Test Engineer to" in text
    assert plans.load(ws) is None  # no change of the design or the requirements
    assert [e["level"] for e in fix_log.entries(ws, TEST)] == [2, 4]


def test_waiting_for_you_shows_only_tests_that_still_fail(ws):
    fix_log.record(ws, TEST, "Bug Fixer", 2, "no patch", "assert", "failed")
    fix_log.record(ws, "structure:Class Book is missing.", "Developer", 2, "3 rounds", "", "failed")
    assert service.problems(ws) == []  # no run says it fails
    save_run(ws, failed())
    (shown,) = service.problems(Workspace(ws.root))
    assert shown["test"] == "test_uc04_late_fee" and shown["level"] == 2 and shown["top"] == 4
    assert shown["level_text"] == "one round on the thinking tier"
    save_run(ws, passed(("test_uc01_add_book", "test_uc04_late_fee")))
    assert service.problems(ws) == [] and not fix_log.is_open(ws, TEST)


def test_the_api_lists_the_ladder(ws, monkeypatch):
    from fastapi.testclient import TestClient

    from app.api.main import create_app

    monkeypatch.setenv("WORKSPACES_DIR", str(ws.root.parent))
    fix_log.record(ws, TEST, "Bug Fixer", 1, "no patch", "assert", "failed")
    save_run(ws, failed())
    client = TestClient(create_app(), base_url="http://127.0.0.1:8000")
    (shown,) = client.get(f"/api/projects/{ws.name}/fix-log").json()
    assert shown["attempts"][0]["text"] == "Bug Fixer (level 1): no patch; still failing: assert"
