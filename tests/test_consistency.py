"""Step 17: change plans, the Consistency Keeper (scripted model), and carrying a change
through every artefact (fake agents that make real proposals)."""

import asyncio
import json

import pytest

from app.agents import architect, consistency, devops, test_engineer
from app.agents import orchestrator as o
from app.core import change as plans
from app.core.deploy_check import save_smoke
from app.core.phases import PhaseController
from app.core.test_results import ACCEPTED_FILE, accept_failures, save_run
from app.core.workspace import PROPOSALS_DIR, Workspace, WorkspaceError, serialize
from tests.change_driver import drive
from tests.test_architect import _remember_prompts, prompts  # noqa: F401 (fixture)
from tests.test_developer import calls
from tests.test_devops import GOOD
from tests.test_drift import add_method, maintenance_project
from tests.test_llm import managed
from tests.test_llm_openrouter import ScriptedProvider, answer
from tests.test_requirements_agent import MODEL
from tests.test_test_engineer import TESTS, failed, passed

LATE_FEE = "Late returns cost more now: the late fee is 1.00 per day instead of 0.50."


@pytest.fixture
def ws(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    return maintenance_project()


def step(artefact, action="update", instruction=None, affects=()):
    return {"artefact": artefact, "action": action,
            "instruction": instruction or f"Change the {artefact} for the new late fee.",
            "affects": list(affects)}  # fmt: skip


def keeper(kind="changed_requirement", steps=None, message="Here is the plan.", summary="Fee"):
    return json.dumps({"message": message, "kind": kind, "summary": summary,
                       "steps": steps if steps is not None else []})  # fmt: skip


def plan(ws, answers, tmp_path, message=LATE_FEE):
    fake = ScriptedProvider({MODEL: [answer(a) if isinstance(a, str) else a for a in answers]})
    reply = asyncio.run(
        consistency.plan_change(ws, lambda t: None, message, provider=managed(fake, tmp_path))
    )
    return reply, fake


FULL = [
    step("requirements", affects=["REQ-004-AC2"]),
    step("design", affects=["method:LoanService.return_book"]),
    step("code"),
    step("tests"),
]


# ---------------------------------------------------------------- the plan


def test_a_plan_is_saved_in_order_and_complete(ws, tmp_path):
    reply, fake = plan(ws, [keeper(steps=list(reversed(FULL)))], tmp_path)
    change = plans.load(ws)
    assert [s["artefact"] for s in change["steps"]] == [
        "requirements", "design", "code", "tests", "deployment"
    ]  # fmt: skip
    assert change["steps"][-1]["action"] == "keep"  # left out, but stale after the change
    assert change["status"] == "planned" and change["id"] == "C-001"
    assert "Will update: requirements (REQ-004-AC2) → design" in reply.text
    assert "no change, only approved again: deployment" in reply.text
    # Found in the 2026-12-09 run: it pointed "above the tabs" (step 47).
    assert "Check the plan in the Maintenance tab" in reply.text
    prompt = prompts(fake)[0]
    assert "REQ-004-AC2" in prompt and "LoanService.return_book" in prompt
    assert "test_uc04" in prompt and LATE_FEE in prompt


def test_a_message_that_says_nothing_isnt_shown_above_the_plan(ws, tmp_path):
    """Found in the 2026-12-11 run: the reply began with "continue"."""
    reply, _ = plan(ws, [keeper(steps=FULL, message="continue")], tmp_path)
    assert reply.text.startswith("**Change C-001** (")


def test_a_plan_starts_at_the_highest_artefact_it_updates(ws):
    steps = plans.complete_steps(ws, "design_change", [step("code"), step("requirements", "keep")])
    assert [(s["artefact"], s["action"]) for s in steps] == [
        ("code", "update"), ("tests", "keep"), ("deployment", "keep")
    ]  # fmt: skip


def test_a_plan_that_updates_nothing_is_sent_back(ws, tmp_path):
    reply, fake = plan(ws, [keeper(steps=[step("design", "keep")]), keeper(steps=FULL)], tmp_path)
    assert len(prompts(fake)) == 2 and "updates nothing" in prompts(fake)[1]
    assert plans.load(ws) is not None


def test_a_bug_shown_in_a_system_test_is_also_shown_in_a_test_the_bug_fixer_runs(ws, tmp_path):
    """Found in the comparison on Claude (2026-12-11): the plan asked to show the bug in a
    system test, and the code step's Bug Fixer, who runs only the unit and web tests, had
    nothing to fix from. A plan that doesn't name a system test stays as it was."""
    system = step("tests", instruction="Make test_system_uc07_below_minimum assert a list.",
                  affects=["test:tests/system/test_system_all.py::test_system_uc07"])  # fmt: skip
    plan(ws, [keeper("bug_report", [system, step("code")])], tmp_path,
         message="GET /books/overdue answers an object, not a list.")  # fmt: skip
    change = plans.load(ws)
    assert change["steps"][0]["instruction"].endswith(consistency.SYSTEM_ONLY_NOTE)
    assert "outside tests/system" in consistency.SYSTEM_ONLY_NOTE
    # Run again from the change's panel: the note is there once, not the "didn't fail" one.
    consistency.retry_step(ws, 0, "", bug_not_shown=True, system_only=True)
    again = plans.load(ws)
    text = consistency._instruction(again, again["steps"][0])
    assert text.count(consistency.SYSTEM_ONLY_NOTE) == 1
    assert "didn't fail on the current code" not in text
    consistency.retry_step(ws, 0, "", bug_not_shown=True)
    again = plans.load(ws)
    assert "didn't fail on the current code" in consistency._instruction(again, again["steps"][0])


def test_a_bug_report_whose_test_isnt_a_system_test_has_no_note(ws, tmp_path):
    plan(ws, [keeper("bug_report", [step("tests"), step("code")])], tmp_path,
         message="A returned book still shows as on loan.")  # fmt: skip
    assert consistency.SYSTEM_ONLY_NOTE not in plans.load(ws)["steps"][0]["instruction"]
    # Found in the review of PR #17: system tests named in passing are no system test.
    in_passing = step(
        "tests",
        instruction="Add test_uc07_list_is_array; the failing system tests should then pass.",
        affects=["test:tests/test_api.py"],
    )
    assert not consistency._shown_in_system_tests(in_passing)


def test_a_bug_report_needs_a_failing_test_before_the_fix(ws, tmp_path):
    reply, fake = plan(
        ws,
        [keeper("bug_report", [step("code")]),
         keeper("bug_report", [step("code"), step("tests")])],
        tmp_path, message="A returned book still shows as on loan.",
    )  # fmt: skip
    assert "tests step (a test that shows the bug)" in prompts(fake)[1]
    assert [s["artefact"] for s in plans.load(ws)["steps"]] == ["tests", "code", "deployment"]


def test_a_question_makes_no_plan(ws, tmp_path):
    reply, _ = plan(ws, [keeper(None, [], message="REQ-004 sets the fee.")], tmp_path,
                    message="Which requirement sets the fee?")  # fmt: skip
    assert reply.text == "REQ-004 sets the fee." and plans.load(ws) is None


def test_only_one_change_at_a_time(ws, tmp_path):
    plan(ws, [keeper(steps=FULL)], tmp_path)
    reply, fake = plan(ws, [], tmp_path, message="Also rename Book.")
    assert "C-001" in reply.text and "isn't finished" in reply.text and fake.models == {}
    assert "in the Maintenance tab" in reply.text


def test_plans_start_with_the_code_phase(monkeypatch, tmp_path):
    """Before the design is approved, requirements and design change in their tabs."""
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    from app.tools.example import create

    ws = create("early")  # requirements approved, design phase
    reply, fake = plan(ws, [], tmp_path)
    assert "start with the code phase" in reply.text and fake.models == {}


# ------------------------------------------- before deployment (the check after step 21)


@pytest.fixture
def in_tests_phase(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    from tests.test_test_engineer import project

    return project("testing")  # code approved, tests phase, no tests yet


def test_a_plan_before_deployment_leaves_out_what_does_not_exist(in_tests_phase, tmp_path):
    ws = in_tests_phase
    full = [*FULL, step("deployment")]
    reply, _ = plan(ws, [keeper(steps=full, summary="Fee")], tmp_path)
    change = plans.load(ws)
    assert [s["artefact"] for s in change["steps"]] == ["requirements", "design", "code"]
    assert plans.approve_at_end(change) == ["requirements", "design", "code"]
    assert change["phase"] == "tests"


def test_a_plan_before_deployment_approves_every_earlier_artefact_again(in_tests_phase, tmp_path):
    """Found in the review of the larger showcase: code edited by hand (a draft) was left
    out of a design change, so it ended unapproved and the Test Engineer couldn't work."""
    from tests.test_test_engineer import code_files

    ws = in_tests_phase
    path, text = next(iter(code_files().items()))
    ws.write_files({path: text + "\n# edited by hand\n"}, author="developer", message="Edit")
    ws = Workspace(ws.root)
    assert ws.refresh_status().artefacts["code"] == "draft"
    plan(ws, [keeper(kind="design_change", steps=[step("design")], summary="Rename")], tmp_path)
    change = plans.load(Workspace(ws.root))
    assert [(s["artefact"], s["action"]) for s in change["steps"]] == [
        ("design", "update"), ("code", "keep")
    ]  # fmt: skip
    assert plans.approve_at_end(change) == ["design", "code"]
    assert plans.left_as_draft(change) == []


def test_a_bug_report_needs_tests_that_can_show_the_bug(in_tests_phase, tmp_path):
    """Found in the review of the larger showcase: with no tests yet, the tests step was
    left out, and the fix waited for a failing test that no step would write."""
    ws = in_tests_phase
    reply, _ = plan(ws, [keeper("bug_report", [step("tests"), step("code")])], tmp_path,
                    message="A returned book still shows as on loan.")  # fmt: skip
    assert "no tests yet" in reply.text and plans.load(ws) is None


def test_a_bug_in_draft_code_goes_to_the_developer(monkeypatch, tmp_path):
    """Found in the physio-practice test: a request in the Code tab became a bug report with
    no tests, and the answer sent the developer back to the Code tab."""
    from app.agents import developer
    from app.core.chat import Reply
    from tests.test_test_engineer import project

    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    ws = project("library", phase="code")
    assert ws.refresh_status().artefacts["code"] == "draft"
    asked = []

    async def fake_developer(ws, progress, *, developer_message=None, provider=None, **kw):
        asked.append(developer_message)
        return Reply(developer.AGENT_NAME, "Records are now kept in the database.")

    monkeypatch.setattr(developer, "run_developer", fake_developer)
    message = "The code keeps loans in a list; REQ-004 needs them stored."
    reply, _ = plan(ws, [keeper("bug_report", [step("tests"), step("code")])], tmp_path,
                    message=message)  # fmt: skip
    assert asked == [message] and plans.load(ws) is None
    assert reply.agent == developer.AGENT_NAME
    assert "Records are now kept in the database." in reply.text
    assert "tell the Developer in the Code tab" not in reply.text


def test_the_draft_code_shortcut_only_takes_a_bug_report_on_existing_draft_code(
    monkeypatch, tmp_path
):
    """Review of PR #10: with no code yet, the Developer would write all of it from the bug
    message, so the plan's own answer stands."""
    from app.agents import developer
    from app.tools.example import create

    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    ws = create("no-code")  # requirements approved, design phase
    controller = PhaseController(ws)
    controller.approve("design")
    controller.start("code")
    ws = Workspace(ws.root)
    assert ws.refresh_status().artefacts["code"] == "none"

    async def never(*args, **kwargs):
        raise AssertionError("the Developer was called")

    monkeypatch.setattr(developer, "run_developer", never)
    reply, _ = plan(ws, [keeper("bug_report", [step("tests"), step("code")])], tmp_path,
                    message="A returned book still shows as on loan.")  # fmt: skip
    assert "no tests yet" in reply.text


def test_a_design_change_while_testing_goes_through_and_the_phase_goes_on(
    in_tests_phase, tmp_path, fake_agents
):
    """The situation found in the check after step 21: a design problem shows up in P5."""
    ws = in_tests_phase
    ws.write_files({"tests/test_library.py": TESTS.read_text()}, author="environment",
                   message="Tests")  # fmt: skip
    ws = Workspace(ws.root)
    assert ws.refresh_status().artefacts["tests"] == "draft"
    steps = [step("design"), step("code"), step("tests")]
    plan(ws, [keeper(kind="design_change", steps=steps, summary="Inject repos")], tmp_path)
    change = plans.load(Workspace(ws.root))
    assert [s["artefact"] for s in change["steps"]] == ["design", "code", "tests"]
    assert plans.approve_at_end(change) == ["design", "code"]  # the tests were a draft
    actions = []
    assert drive(ws, log=actions.append) == "done"
    fresh = Workspace(ws.root)
    state = fresh.load_state()
    assert state.phase == "tests"
    assert [state.artefacts[a] for a in ("requirements", "design", "code", "tests")] == [
        "approved", "approved", "approved", "draft"
    ]  # fmt: skip
    assert state.artefacts["deployment"] == "none"
    assert not any("deployment" in a for a in actions)
    log = (fresh.root / plans.CHANGELOG).read_text()
    assert "**Still a draft:** tests" in log
    finished = [a for a in actions if "is complete" in a]
    assert finished and "go on with the tests phase" in finished[0]


def test_code_changed_by_hand_takes_the_drift_into_the_plan(ws, tmp_path):
    add_method(ws)
    plan(ws, [keeper("code_change", [step("design")])], tmp_path, message="Take my code in.")
    change = plans.load(Workspace(ws.root))
    assert [i["kind"] for i in change["from_code"]] == ["method_extra"]


def test_code_changed_by_hand_without_drift_makes_no_plan(ws, tmp_path):
    reply, _ = plan(ws, [keeper("code_change", [step("design")])], tmp_path, message="Sync.")
    assert "match" in reply.text and plans.load(ws) is None


# ---------------------------------------------------------------- carrying it out


def _propose(ws: Workspace, artefact: str) -> None:
    """What an agent's proposal would change, in the artefact's own files."""
    proposal = ws.start_proposal(f"{artefact}: fake change")
    root = proposal.path
    if artefact == "requirements":
        doc = ws.read_requirements()
        doc.requirements[3].acceptance_criteria[1].text = (
            doc.requirements[3]
            .acceptance_criteria[1]
            .text.replace("1.50 (0.50 per day)", "3.00 (1.00 per day)")
        )
        for path, text in serialize(doc).items():
            (root / path).write_text(text, encoding="utf-8")
    elif artefact == "design":
        design = ws.read_design()
        service = next(c for c in design.classes if c.name == "LoanService")
        service.methods[1].description = "Charges 1.00 per day late."
        (root / "design/design.json").write_text(serialize(design)["design/design.json"])
    else:
        path = {"code": "src/loan_service.py", "tests": "tests/test_library.py",
                "deployment": "RUNNING.md"}[artefact]  # fmt: skip
        (root / path).write_text((root / path).read_text() + "\n# changed\n", encoding="utf-8")


@pytest.fixture
def fake_agents(monkeypatch):
    """Each step's agent makes a real proposal; tests and smoke test "pass" (no Docker)."""
    ran = []

    async def run(ws, change, step_, progress):
        ran.append(step_["artefact"])
        _propose(ws, step_["artefact"])
        from app.core.chat import Reply

        return Reply("Agent", f"Proposed a {step_['artefact']} change.")

    monkeypatch.setattr(consistency, "_run_agent_for", run)
    monkeypatch.setattr(test_engineer, "run_and_save", lambda ws: save_run(ws, passed()))
    monkeypatch.setattr(devops, "run_and_save", lambda ws: save_smoke(ws, GOOD))
    return ran


def test_a_change_goes_through_every_artefact_and_ends_with_a_summary(ws, tmp_path, fake_agents):
    plan(ws, [keeper(steps=FULL, summary="Late fee 1.00 per day")], tmp_path)
    actions = []
    assert drive(ws, log=actions.append) == "done"
    assert fake_agents == ["requirements", "design", "code", "tests"]
    # Each agent worked only from approved inputs (R1, R9), and approvals came in order.
    approvals = [a.split("Approve the ")[1].split(":")[0] for a in actions
                 if a.startswith("next: approve ")]  # fmt: skip
    assert approvals == ["requirements", "design", "code", "tests", "deployment"]
    fresh = Workspace(ws.root)
    assert all(s == "approved" for s in fresh.load_state().artefacts.values())
    assert plans.load(fresh) is None
    log = (fresh.root / plans.CHANGELOG).read_text()
    assert log.startswith("# Changelog\n\n## C-001 — Late fee 1.00 per day")
    # What the commits really changed, not the plan's list (found in the check after step 21).
    assert "| requirements | updated: REQ-004-AC2 changed |" in log
    assert "| design | updated: method LoanService.return_book changed" in log
    assert "| code | updated: src/loan_service.py changed |" in log
    assert "| deployment | not affected, approved again |" in log
    assert "**Tests:** 1 passed, 0 failed." in log and "**Smoke test:** It builds" in log
    assert fresh.history()[0]["message"].startswith("Change summary: C-001")
    assert plans.next_number(fresh) == "C-002"


def test_a_step_waits_for_the_approval_of_its_inputs(ws, tmp_path, fake_agents):
    plan(ws, [keeper(steps=FULL)], tmp_path)
    change = plans.load(ws)
    change["status"] = "running"
    plans.save(ws, change)
    assert plans.next_action(ws, change).kind == "run"
    asyncio.run(consistency.run_step(ws, lambda t: None, 0))
    action = plans.next_action(ws, plans.load(ws))
    assert action.kind == "wait" and "Requirements tab" in action.text
    ws.accept_proposal(plans.load(ws)["steps"][0]["proposals"][0])
    action = plans.next_action(Workspace(ws.root), plans.load(ws))
    assert (action.kind, action.artefact) == ("approve", "requirements")
    # The step can't be run out of turn, not even directly.
    reply = asyncio.run(consistency.run_step(Workspace(ws.root), lambda t: None, 1))
    assert "can't run now" in reply.text and fake_agents == ["requirements"]


def test_discarding_a_step_stops_the_change_and_it_can_be_resumed(ws, tmp_path, fake_agents):
    plan(ws, [keeper(steps=FULL)], tmp_path)
    change = plans.load(ws)
    change["status"] = "running"
    plans.save(ws, change)
    asyncio.run(consistency.run_step(ws, lambda t: None, 0))
    ws.discard_proposal(plans.load(ws)["steps"][0]["proposals"][0])
    action = plans.next_action(ws, plans.load(ws))
    assert action.kind == "stopped" and plans.load(ws)["status"] == "stopped"
    consistency.retry_step(ws, 0, "Use exactly 1.00 per day.")
    assert plans.next_action(ws, plans.load(ws)).kind == "run"
    assert "The developer adds: Use exactly 1.00 per day." in consistency._instruction(
        plans.load(ws), plans.load(ws)["steps"][0]
    )


def test_ending_a_stopped_change_says_what_stays_stale(ws, tmp_path, fake_agents):
    plan(ws, [keeper(steps=FULL)], tmp_path)
    change = plans.load(ws)
    change["status"] = "running"
    plans.save(ws, change)
    asyncio.run(consistency.run_step(ws, lambda t: None, 0))
    ws.accept_proposal(plans.load(ws)["steps"][0]["proposals"][0])
    reply = consistency.end_change(Workspace(ws.root))
    assert "Not updated and not approved: requirements, design, code, tests, deployment" in (
        reply.text
    )
    log = (ws.root / plans.CHANGELOG).read_text()
    assert ", stopped*" in log and "| design | not updated (stale) |" in log


def test_a_step_that_changes_nothing_waits_for_the_developer(ws, tmp_path, monkeypatch):
    plan(ws, [keeper(steps=FULL)], tmp_path)
    change = plans.load(ws)
    change["status"] = "running"
    plans.save(ws, change)

    async def asks(ws, change, step_, progress):
        from app.core.chat import Reply

        return Reply("Requirements Analyst", "Before I change anything: per day or per week?")

    monkeypatch.setattr(consistency, "_run_agent_for", asks)
    asyncio.run(consistency.run_step(ws, lambda t: None, 0))
    first = plans.load(ws)["steps"][0]
    assert first["status"] == "no_change" and "per week" in first["reply"]
    # The developer decides (R2: the question isn't lost by going on silently).
    action = plans.next_action(ws, plans.load(ws))
    assert (action.kind, action.step) == ("decide", 0)
    consistency.skip_step(ws, 0)
    action = plans.next_action(ws, plans.load(ws))
    assert (action.kind, action.artefact) == ("run", "design")


def test_a_bug_fix_waits_until_a_test_shows_the_bug(ws, tmp_path, fake_agents, monkeypatch):
    plan(ws, [keeper("bug_report", [step("tests"), step("code")])], tmp_path,
         message="A returned book still shows as on loan.")  # fmt: skip
    change = plans.load(ws)
    change["status"] = "running"
    plans.save(ws, change)
    asyncio.run(consistency.run_step(ws, lambda t: None, 0))
    ws.accept_proposal(plans.load(ws)["steps"][0]["proposals"][0])
    fresh = Workspace(ws.root)
    action = plans.next_action(fresh, plans.load(fresh))
    assert action.kind == "run_tests"  # the new test must be seen failing first
    save_run(fresh, passed())
    action = plans.next_action(fresh, plans.load(fresh))
    assert (action.kind, action.step) == ("rerun_test", 0)  # with a button for it
    assert "nothing shows the bug" in action.text
    save_run(fresh, failed())
    action = plans.next_action(fresh, plans.load(fresh))
    assert (action.kind, action.artefact) == ("run", "code")  # tests aren't approved first


# ---------------------------------------------------------------- history


def test_restore_brings_back_a_version_as_a_new_commit(ws):
    before = ws.head()
    original = ws.read_file("src/catalog.py")
    ws.write_file("src/catalog.py", original + "\n# later\n", author="developer")
    assert ws.restore(before) is not None
    fresh = Workspace(ws.root)
    assert fresh.read_file("src/catalog.py") == original
    assert fresh.history()[0]["message"].startswith(f"Restore version {before[:7]}")
    assert fresh.load_state().artefacts["code"] == "draft"  # approve again (R1)
    assert fresh.load_state().artefacts["tests"] == "stale"  # built from it (R9)
    assert fresh.restore(fresh.head()) is None


def test_restore_removes_files_added_later(ws):
    before = ws.head()
    ws.write_file("src/extra.py", "x = 1\n", author="developer")
    ws.restore(before)
    assert not (ws.root / "src" / "extra.py").exists()


def test_restore_keeps_the_changelog_and_makes_each_restored_artefact_a_draft(ws):
    """Found in the step 17 browser check: CHANGELOG.md was deleted, the design "stale"."""
    before = ws.head()
    doc = ws.read_requirements()
    doc.requirements[0].title += " (changed)"
    ws.write_requirements(doc, author="developer")
    design = ws.read_design()
    design.use_cases[0].name += " (changed)"
    ws.write_design(design, author="developer")
    plans.write_changelog(ws, "## C-001 — Something\n")
    ws.restore(before)
    fresh = Workspace(ws.root)
    assert (fresh.root / plans.CHANGELOG).exists()
    assert fresh.load_state().artefacts["requirements"] == "draft"
    assert fresh.load_state().artefacts["design"] == "draft"  # restored itself, not only stale


def test_restoring_an_unknown_version_is_refused(ws):
    with pytest.raises(WorkspaceError, match="no version"):
        ws.restore("0" * 40)


def test_the_history_marks_approvals(ws):
    tags = ws.tags_by_commit()
    assert "approved deployment" in tags[ws.head()]


def test_approving_twice_without_a_change_is_listed_once(ws):
    """Found in the step 21 check: "approved code, approved code, ..." in the History."""
    ws.approve("deployment", "Approve the deployment again")
    labels = ws.tags_by_commit()[ws.head()]
    assert labels.count("approved deployment") == 1


def test_accepting_a_proposal_is_logged_with_its_commit(ws):
    proposal = ws.start_proposal("x")
    (proposal.path / "RUNNING.md").write_text("changed\n")
    commit = ws.accept_proposal(proposal.id)
    assert plans.accepted_proposals(ws) == {proposal.id: commit}


# ---------------------------------------------------------------- routing and agents


@pytest.mark.parametrize(
    "name", ["requirements_analyst", "architect_change", "developer_change", "test_engineer",
             "devops_change"],
)  # fmt: skip
def test_after_deployment_changes_go_to_the_keeper(ws, name):
    route = o._changes_after_deployment(ws, o.Route(name, why="It fits."))
    assert route.name == "consistency_keeper"


def test_a_bug_report_without_a_failing_test_gets_its_test_first(ws, monkeypatch):
    """The step 39 check: the Explorer's finding went to the Bug Fixer, who had nothing to
    fix. Without a failing test, a bug report becomes a change plan (its test first)."""
    route = o._bug_without_a_failing_test(ws, o.Route("bug_fixer", why="A bug."))
    assert route.name == "test_engineer" and route.why.endswith("A bug.")
    assert o._changes_after_deployment(ws, route).name == "consistency_keeper"
    monkeypatch.setattr(o, "_failing_now", lambda ws: [{"name": "test_x"}])
    assert o._bug_without_a_failing_test(ws, o.Route("bug_fixer")).name == "bug_fixer"


def test_a_test_that_never_ended_is_the_failing_test_of_a_bug_report(ws):
    """Found in the 2026-12-10 run: "the run never ends" went to the Test Engineer for a
    test that shows the bug, although the test the run stopped at shows it."""
    from app.core import test_results
    from app.languages.javascript import JavaScriptAdapter
    from app.tools import sandbox

    stopped = {**sandbox._nothing_ran(), "timed_out": True, "exit_code": None}
    run = sandbox._test_summary(
        JavaScriptAdapter(), stopped, 240, {"tests/a.test.js": "test_two", "tests/b.test.js": None}
    )
    test_results.save_run(ws, run)
    route = o._bug_without_a_failing_test(ws, o.Route("bug_fixer", why="It hangs."))
    assert route.name == "bug_fixer"
    assert "FAILING TESTS: test_two" in o.build_input(ws, "it never ends", {"tab": "tests"})


@pytest.mark.parametrize("name", ["architect_explain", "developer_explain", "run_tests"])
def test_after_deployment_questions_stay_with_their_specialist(ws, name):
    assert o._changes_after_deployment(ws, o.Route(name)).name == name


@pytest.mark.parametrize(
    ("phase", "name", "keeper"),
    [
        ("design", "requirements_analyst", False),  # the design phase changes directly
        ("design", "architect_change", False),
        ("code", "architect_change", True),  # an earlier artefact: a change plan
        ("code", "requirements_analyst", True),
        ("code", "developer_change", False),  # the current phase's own artefact
        ("tests", "developer_change", True),
        ("tests", "architect_alternative", True),
        ("tests", "test_engineer", False),
        ("deployment", "test_engineer", True),
        ("deployment", "devops_change", False),
    ],
)
def test_before_deployment_only_changes_to_earlier_artefacts_go_to_the_keeper(
    monkeypatch, phase, name, keeper
):
    """Since the check after step 21: a design problem found while testing goes back to
    the design, and what was built from it follows."""
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    from app.core.workspace import Workspace
    from tests.test_devops import deployment_project

    ws = deployment_project(f"routing-{phase}")
    state = ws.load_state()
    state.phase = phase
    ws.save_state(state)
    route = o._changes_after_deployment(Workspace(ws.root), o.Route(name, why="It fits."))
    assert (route.name == "consistency_keeper") is keeper


def test_the_fallback_in_maintenance(ws):
    assert o.fallback_route(ws, "Fees should be 1.00").name == "consistency_keeper"
    assert o.fallback_route(ws, "Why is Loan a class?").name == "architect_explain"


def test_the_architect_works_on_a_change_after_the_design_phase(ws, tmp_path):
    from tests.test_architect import result, run

    design = ws.read_design().model_dump(by_alias=True, mode="json", exclude_none=True)
    design["classes"][0]["methods"][0]["description"] = "Changed for the change."
    draft = {"design": design, "decisions": [d.model_dump(mode="json") for d in
             ws.read_decisions().decisions], "renames": [], "deletions": []}  # fmt: skip
    reply, _ = run(ws, [result("Done.", draft=draft)], tmp_path, developer_message="x",
                   for_change=True)  # fmt: skip
    assert ws.list_proposals(), reply.text
    plain, _ = run(Workspace(ws.root), [], tmp_path, developer_message="x")
    assert "design phase is over" in plain.text  # without a change plan, still refused


def test_a_change_step_answered_without_a_design_is_asked_again(ws, tmp_path):
    """Found in the check after the larger showcase: "UC-07 Remove a book is added with …"
    came back without a design, and the step ended with no change."""
    from tests.test_architect import result, run

    design = ws.read_design().model_dump(by_alias=True, mode="json", exclude_none=True)
    design["classes"][0]["methods"][0]["description"] = "Changed for the change."
    draft = {"design": design, "decisions": [d.model_dump(mode="json") for d in
             ws.read_decisions().decisions], "renames": [], "deletions": []}  # fmt: skip
    described = result("UC-07 Remove a book is added with Cli.handleRemove.")
    reply, _ = run(ws, [described, result("Done.", draft=draft)], tmp_path,
                   developer_message="x", for_change=True)  # fmt: skip
    assert ws.list_proposals(), reply.text
    # The second time, "no change needed" is accepted.
    for proposal in ws.list_proposals():
        ws.discard_proposal(proposal.id)
    none = result("The design needs no change: REQ-008 only changed its wording.")
    reply, _ = run(Workspace(ws.root), [none, none], tmp_path, developer_message="x",
                   for_change=True)  # fmt: skip
    assert not ws.list_proposals() and "needs no change" in reply.text


def test_the_impact_tool_reports_unknown_ids(ws):
    out = consistency.impact_text(ws, ["REQ-004-AC2", "REQ-999"])
    assert "tests:" in out and "Not in the trace graph: REQ-999" in out


_ = (architect, calls, PhaseController)  # imported for fixtures and helpers


def test_a_kept_artefact_that_fails_becomes_an_update_for_its_agent(
    ws, tmp_path, fake_agents, monkeypatch
):
    """Seen live: a plan kept the tests although add_book got a parameter (9 failed)."""
    plan(ws, [keeper("design_change", [step("design"), step("code"), step("tests", "keep")])],
         tmp_path)  # fmt: skip
    monkeypatch.setattr(test_engineer, "run_and_save", lambda w: save_run(w, failed()))
    result = drive(ws, log=lambda line: None, stop_at=("adjust",))
    assert result.kind == "adjust" and result.artefact == "tests"
    assert "test_uc04_late_fee fails: assert 1.2 == 1.5" in result.problem
    change = plans.load(Workspace(ws.root))
    plans.adjust_step(ws, change, result.step, result.problem)
    tests = plans.load(ws)["steps"][result.step]
    assert (tests["action"], tests["status"]) == ("update", "pending")
    assert "test_uc04_late_fee fails" in tests["instruction"]
    assert plans.next_action(Workspace(ws.root), plans.load(ws)).kind == "run"


def test_a_step_run_again_keeps_its_earlier_commits(ws):
    """Found in the check after the larger showcase: after "Let the Test Engineer fix it",
    the change log listed only the second tests commit, not the one with the new tests."""
    first = ws.start_proposal("Tests: the new tests")
    (first.path / "tests").mkdir(exist_ok=True)
    (first.path / "tests" / "test_new.py").write_text("def test_new():\n    pass\n")
    c1 = ws.accept_proposal(first.id)
    second = ws.start_proposal("Tests: the missing scenario")
    (second.path / "tests" / "test_scenario.py").write_text("def test_sc():\n    pass\n")
    tests = {"artefact": "tests", "action": "update", "status": "proposed",
             "proposals": [second.id], "commits": [c1]}  # fmt: skip
    plans.save(ws, {"id": "C-001", "status": "running", "kind": "changed_requirement",
                    "request": "r", "summary": "s", "steps": [tests]})  # fmt: skip
    c2 = ws.accept_proposal(second.id)
    refreshed = plans.refresh(Workspace(ws.root), plans.load(ws))
    assert refreshed["steps"][0]["commits"] == [c1, c2]


def test_code_that_differs_from_the_changed_design_is_offered_to_the_developer(ws, tmp_path):
    add_method(ws)
    plan(ws, [keeper("code_change", [step("design"), step("code", "keep")])], tmp_path)
    change = plans.load(Workspace(ws.root))
    change["status"] = "running"
    change["steps"][0]["status"] = "done"  # as if the design took the method in
    plans.save(ws, change)
    design = ws.read_design()
    catalog = next(c for c in design.classes if c.name == "Catalog")
    added = {"name": "count_books", "params": [], "contract": None}
    catalog.methods.append(catalog.methods[0].model_copy(update=added))
    ws.write_design(design, author="environment")
    PhaseController(Workspace(ws.root)).approve("design")
    action = plans.next_action(Workspace(ws.root), plans.load(ws))
    assert action.kind == "adjust" and action.artefact == "code"
    assert "count_books: the trace tag needs one of" in action.problem


def test_an_answer_that_only_announces_the_plan_is_sent_back(ws, tmp_path):
    """Seen live: "Let me find what it reaches." and no plan."""
    reply, fake = plan(
        ws,
        [keeper(None, [], message="This is a design change. Let me find what it reaches."),
         keeper("design_change", [step("design")])],
        tmp_path,
    )  # fmt: skip
    assert len(prompts(fake)) == 2 and "only announced the work" in prompts(fake)[1]
    assert plans.load(ws) is not None


def test_a_bug_report_that_also_changes_the_design_is_sent_back(ws, tmp_path):
    """Step 17 check: its failing test would need approved code, which the design change
    makes stale, so the plan could never go on."""
    reply, fake = plan(
        ws,
        [keeper("bug_report", [step("design"), step("tests"), step("code")]),
         keeper("design_change", [step("design"), step("code"), step("tests")])],
        tmp_path, message="Returning should also clear the fee.",
    )  # fmt: skip
    assert "changes only the tests and the code" in prompts(fake)[1]
    assert plans.load(ws)["kind"] == "design_change"


def test_a_deployment_file_in_another_step_is_sent_back(ws, tmp_path):
    """F6 (2026-12-10 run): "the ENTRYPOINT is wrong" became a bug report with
    deploy/Dockerfile in the code step (the Bug Fixer's), and the deployment was kept."""
    wrong = keeper("bug_report", [step("tests"), step("code", affects=["deploy/Dockerfile"])])
    right = keeper("deployment_change", [step("deployment", affects=["deploy/Dockerfile"])])
    asked = "Change request for the deployment only: fix the ENTRYPOINT."
    reply, fake = plan(ws, [wrong, right], tmp_path, message=asked)
    assert (
        "deploy/Dockerfile belong(s) to the deployment step (DevOps), not to the code step"
        in (prompts(fake)[1])
    )
    change = plans.load(ws)
    assert change["kind"] == "deployment_change"
    assert [s["artefact"] for s in change["steps"]] == ["deployment"]
    assert plans.KINDS["deployment_change"] == "deployment change"


def test_a_deployment_change_updates_only_the_deployment():
    def result(*steps):
        return consistency.KeeperResult(message="m", kind="deployment_change", summary="s",
                                        steps=list(steps))  # fmt: skip

    def update(artefact, affects=()):
        instruction = "Change the start command now."
        return consistency.PlanStep(artefact=artefact, action="update", instruction=instruction,
                                    affects=list(affects))  # fmt: skip

    assert consistency._problems(result(update("deployment", ["Dockerfile"]))) == []
    assert (
        "updates only the deployment step"
        in consistency._problems(result(update("code"), update("deployment")))[0]
    )
    assert (
        consistency._problems(
            consistency.KeeperResult(
                message="m",
                kind="design_change",
                summary="s",
                steps=[update("code", ["src/main.py"]), update("deployment", ["compose.yaml"])],
            )  # fmt: skip
        )
        == []
    )


def test_code_changed_by_hand_uses_the_drift_as_it_is_when_the_step_runs(ws, tmp_path, monkeypatch):
    add_method(ws)
    plan(ws, [keeper("code_change", [step("design")])], tmp_path, message="Take my code in.")
    change = plans.load(Workspace(ws.root))
    change["status"] = "running"
    plans.save(ws, change)
    (ws.root / "src" / "member.py").unlink()  # edited more after the plan was written
    seen = []

    async def architect_run(ws_, progress, **kwargs):
        seen.append(kwargs["from_code"])
        from app.core.chat import Reply

        return Reply("Architect", "ok")

    monkeypatch.setattr(architect, "run_architect", architect_run)
    asyncio.run(consistency.run_step(Workspace(ws.root), lambda t: None, 0))
    kinds = {i["kind"] for i in seen[0]}
    assert {"method_extra", "class_missing"} <= kinds


def test_tests_that_still_fail_after_their_agent_tried_go_to_the_bug_fixer(
    ws, tmp_path, fake_agents, monkeypatch
):
    plan(ws, [keeper("design_change", [step("design"), step("code"), step("tests", "keep")])],
         tmp_path)  # fmt: skip
    monkeypatch.setattr(test_engineer, "run_and_save", lambda w: save_run(w, failed()))
    first = drive(ws, log=lambda line: None, stop_at=("adjust",))
    assert first.kind == "adjust"
    again = drive(ws, log=lambda line: None, stop_at=("bug_fix",))  # its agent tried once
    assert again.kind == "bug_fix" and "let the Bug Fixer" in again.text


def test_a_bug_fixers_proposal_is_accepted_in_the_tests_tab(ws, tmp_path, fake_agents):
    """Found in the step 17 browser check: the panel said "Code tab", where it isn't."""
    plan(ws, [keeper("bug_report", [step("tests"), step("code")])], tmp_path,
         message="A returned book still shows as on loan.")  # fmt: skip
    change = plans.load(ws)
    change["status"] = "running"
    change["steps"][0]["status"] = "done"
    ws.start_proposal("Fix test_x")
    proposal = ws.list_proposals()[0]
    (ws.root / ".proposals" / f"{proposal.id}.task.json").write_text("{}")
    change["steps"][1].update(status="proposed", proposals=[proposal.id])
    plans.save(ws, change)
    action = plans.next_action(ws, plans.load(ws))
    assert action.kind == "wait" and "Tests tab, under the failing test" in action.text


def test_the_change_log_does_not_make_test_runs_or_smoke_tests_outdated(ws):
    """Found in the step 17 browser check: after Finish, the Tests tab said the code or
    the tests had changed since the run."""
    from app.core.deploy_check import last_smoke, smoke_is_current
    from app.core.test_results import last_run, run_is_current

    save_run(ws, passed())
    save_smoke(ws, GOOD)
    plans.write_changelog(ws, "## C-001 — Something\n")
    fresh = Workspace(ws.root)
    assert run_is_current(fresh, last_run(fresh))
    assert smoke_is_current(fresh, last_smoke(fresh))


def test_a_missing_test_is_named_once(ws, monkeypatch):
    """Found in a step 20 showcase: "- no test for SC-10 has no test." """
    monkeypatch.setattr("app.core.test_results.open_failures", lambda ws: [])
    monkeypatch.setattr("app.core.test_results.open_gaps", lambda ws: ["SC-10 has no test."])
    assert plans.problem_of(ws, "tests") == "- SC-10 has no test."


def test_an_ended_change_does_not_claim_a_kept_step_was_approved(ws, tmp_path, fake_agents):
    """Found in the check after step 21: "deployment | not affected, approved again" above
    "Not finished: … deployment still need … approval"."""
    plan(ws, [keeper(steps=FULL, summary="Late fee 1.00 per day")], tmp_path)
    drive(ws, log=lambda line: None, stop_at=("run_smoke",))
    consistency.end_change(Workspace(ws.root))
    log = (ws.root / plans.CHANGELOG).read_text()
    assert "| deployment | not affected, not approved again (stale) |" in log
    assert "approved again |" not in log.replace("not approved again", "")


def test_the_code_of_a_bug_report_is_named_as_the_bug_fixers_work():
    """Found in the check after step 21: "the Developer updates code" while the Bug Fixer
    worked on a bug report's code step."""
    assert plans.agent_of({"kind": "bug_report"}, "code") == "Bug Fixer"
    assert plans.agent_of({"kind": "bug_report"}, "tests") == "Test Engineer"
    assert plans.agent_of({"kind": "design_change"}, "code") == "Developer"


def test_a_bug_report_whose_fix_needs_the_design_can_change_the_design_first():
    """Found in the check after step 21: the Bug Fixer said twice "the design can't meet the
    requirement", and the change had to be ended and asked for again."""
    change = {
        "id": "C-003", "kind": "bug_report", "status": "running", "phase": "maintenance",
        "approve_at_end": ["tests", "code", "deployment"],
        "steps": [
            {"artefact": "tests", "action": "update", "instruction": "Show the bug.",
             "affects": [], "status": "done", "proposals": [], "reply": "", "commits": ["abc"]},
            {"artefact": "code", "action": "update", "instruction": "Fix it.", "affects": [],
             "status": "no_change", "proposals": [], "reply": "No patch.",
             "design_gap": "HistoryService has no access to the votes."},
            {"artefact": "deployment", "action": "keep", "instruction": "", "affects": [],
             "status": "pending", "proposals": [], "reply": ""},
        ],
    }  # fmt: skip
    changed = plans.design_first(change, 1)
    assert changed["kind"] == "design_change" and changed["escalated_from"] == "bug_report"
    assert [s["artefact"] for s in changed["steps"]] == ["design", "code", "tests", "deployment"]
    design, code = changed["steps"][0], changed["steps"][1]
    assert "HistoryService has no access to the votes." in design["instruction"]
    assert design["status"] == code["status"] == "pending"
    assert changed["steps"][2]["status"] == "done"  # the test that shows the bug stays
    assert plans.agent_of(changed, "code") == "Developer"
    assert set(plans.approve_at_end(changed)) == {"design", "code", "tests", "deployment"}


def test_the_panel_offers_the_design_first_only_after_a_design_gap(ws):
    change = {
        "id": "C-001", "kind": "bug_report", "status": "running",
        "steps": [{"artefact": "code", "action": "update", "instruction": "Fix it.",
                   "affects": [], "status": "no_change", "proposals": [], "reply": "No.",
                   "design_gap": "It needs a new attribute."}],
    }  # fmt: skip
    assert plans.next_action(ws, change).kind == "design_first"
    change["steps"][0]["design_gap"] = None
    assert plans.next_action(ws, change).kind == "decide"


def test_a_skipped_bug_test_is_named_as_skipped_not_passing(ws):
    """Found in the check after step 21: the new tests were skipped (no PostgreSQL server),
    and the message said "The new test passes on the current code"."""
    run = passed()
    run["tests"].append({"name": "test_uc08_fresh_database", "file": "tests/test_w.py",
                         "status": "skipped", "message": "no PostgreSQL server",
                         "duration": 0.0})  # fmt: skip
    save_run(ws, run)
    action = plans._bug_shown(Workspace(ws.root))
    assert action.kind == "blocked"
    assert "1 test(s) were skipped (e.g. test_uc08_fresh_database: no PostgreSQL server)" in (
        action.text
    )


def test_a_bug_test_step_run_again_changes_its_test_instead_of_adding_one():
    change = {"id": "C-003", "kind": "bug_report", "summary": "Worker"}
    first = {"artefact": "tests", "instruction": "Show the bug.", "note": None}
    assert "Change or replace that test" not in consistency._instruction(change, first)
    again = {**first, "commits": ["abc"], "bug_not_shown": True, "note": "Use an empty database."}
    text = consistency._instruction(change, again)
    assert "Use an empty database." in text and "Change or replace that test" in text


def test_only_a_test_that_did_not_show_the_bug_is_replaced(ws):
    """Found in the review of the larger showcase: an adjust after the fix (e.g. a coverage
    gap) also said "change or replace that test", the one that now proves the fix."""
    change = {"id": "C-003", "kind": "bug_report", "status": "running", "summary": "Loans",
              "steps": [{"artefact": "tests", "action": "update", "instruction": "Show it.",
                         "affects": [], "status": "done", "proposals": [], "reply": "",
                         "commits": ["abc"]}]}  # fmt: skip
    plans.save(ws, change)
    consistency.retry_step(ws, 0, "Return it twice.", bug_not_shown=True)
    step_ = plans.load(ws)["steps"][0]
    assert "Change or replace that test" in consistency._instruction(change, step_)
    plans.adjust_step(ws, plans.load(ws), 0, "- SC-10 has no test.")
    step_ = plans.load(ws)["steps"][0]
    assert step_["commits"] == ["abc"]
    assert "Change or replace that test" not in consistency._instruction(change, step_)


def test_a_design_gap_found_for_failing_tests_changes_the_design_first(ws):
    """Found in the review of the larger showcase: "Let the Bug Fixer fix it" found a design
    gap and said "ask for it in the chat", where no second change can start."""
    change = {
        "id": "C-004", "kind": "changed_requirement", "status": "running",
        "phase": "maintenance", "summary": "Fee",
        "steps": [
            {"artefact": "code", "action": "update", "instruction": "Fee.", "affects": [],
             "status": "done", "proposals": [], "reply": "", "commits": ["abc"]},
            {"artefact": "tests", "action": "update", "instruction": "Fee.", "affects": [],
             "status": "done", "proposals": [], "reply": "", "adjusted": True},
        ],
    }  # fmt: skip
    plans.save(ws, change)
    asked = plans.Action("bug_fix", "Tests fail.", step=1, artefact="tests", problem="- x")
    assert plans._design_gap(ws, change, asked) is asked  # nothing found yet
    gap = ws.root / ".proposals" / plans.DESIGN_GAP
    gap.parent.mkdir(exist_ok=True)
    gap.write_text("Loan has no fee rate.", encoding="utf-8")
    action = plans._design_gap(ws, change, asked)
    assert (action.kind, action.step) == ("design_first", 0)
    consistency.change_design_first(ws, action.step)
    changed = plans.load(ws)
    assert changed["kind"] == "design_change"
    assert [(s["artefact"], s["status"]) for s in changed["steps"]] == [
        ("design", "pending"), ("code", "pending"), ("tests", "done")
    ]  # fmt: skip
    assert "Loan has no fee rate." in changed["steps"][0]["instruction"]
    assert not gap.exists()


def test_only_a_skipped_test_of_the_change_is_named(ws, tmp_path, fake_agents):
    """Found in the review of the larger showcase: tests that are always skipped (no
    PostgreSQL server) were named, although the new test simply passed."""
    plan(ws, [keeper("bug_report", [step("tests"), step("code")])], tmp_path,
         message="A returned book still shows as on loan.")  # fmt: skip
    change = plans.load(ws)
    change["status"] = "running"
    plans.save(ws, change)
    asyncio.run(consistency.run_step(ws, lambda t: None, 0))
    ws.accept_proposal(plans.load(ws)["steps"][0]["proposals"][0])
    fresh = Workspace(ws.root)
    (written,) = plans._test_files_of(fresh, plans.refresh(fresh, plans.load(fresh)))
    run = passed()
    run["tests"].append({"name": "test_on_postgres", "file": "tests/test_pg.py",
                         "status": "skipped", "message": "no PostgreSQL server",
                         "duration": 0.0})  # fmt: skip
    save_run(fresh, run)
    action = plans.next_action(fresh, plans.load(fresh))
    assert action.kind == "rerun_test" and "The new test passes" in action.text
    run["tests"][-1]["file"] = written
    save_run(fresh, run)
    action = plans.next_action(fresh, plans.load(fresh))
    assert "1 test(s) were skipped (e.g. test_on_postgres" in action.text


def test_an_accepted_proposal_never_looks_discarded_while_it_is_accepted(ws, monkeypatch):
    """Found by the end-to-end demo path (step 31): the change panel asked for the change
    while Accept ran, saw the proposal gone but not yet logged, and stopped the change as
    if the developer had discarded it."""
    proposal = ws.start_proposal("Design change")
    (proposal.path / "notes.md").write_text("x\n")
    change = {"steps": [{"artefact": "design", "status": "proposed", "proposals": [proposal.id]}],
              "status": "running"}  # fmt: skip
    seen = []
    remove = Workspace._remove_proposal

    def checked_remove(self, found):
        seen.append(plans.refresh(Workspace(ws.root), json.loads(json.dumps(change))))
        remove(self, found)
        seen.append(plans.refresh(Workspace(ws.root), json.loads(json.dumps(change))))

    monkeypatch.setattr(Workspace, "_remove_proposal", checked_remove)
    monkeypatch.setattr(plans, "save", lambda ws, change: None)
    ws.accept_proposal(proposal.id)
    assert [c["steps"][0]["status"] for c in seen] == ["proposed", "done"]


def test_a_bug_shown_by_a_system_test_runs_the_system_tests(ws):
    """Step 50 (K9), found on the larger showcase: the test that showed the bug was a
    system test, only the unit tests ran, and the change said nothing shows the bug."""
    from app.core import system_tests
    from tests.test_system_tests import SYSTEM_FILE, system_run, system_text

    ws.write_files({SYSTEM_FILE: system_text()}, author="environment", message="Bug test")
    fresh = Workspace(ws.root)
    change = {"id": "C-001", "kind": "bug_report", "status": "running",
              "steps": [{**step("tests"), "commits": [fresh.head()]}, step("code")]}  # fmt: skip
    action = plans._bug_shown(fresh, change)
    assert (action.kind, action.artefact) == ("run_system_tests", "tests")
    save_run(fresh, passed())  # the unit tests alone don't decide it
    system_tests.save_run(fresh, system_run())
    action = plans._bug_shown(fresh, change)
    assert (action.kind, action.step) == ("rerun_test", 0)
    assert action.text.startswith("The new system test passes against the current deployment")
    system_tests.save_run(fresh, system_run({"test_system_uc02_register_member": "failed"}))
    # Found in the comparison on Claude (2026-12-11): shown by the system test alone, the
    # code step started, and the Bug Fixer, who runs only the unit tests, found none failing.
    action = plans._bug_shown(fresh, change)
    assert (action.kind, action.step, action.reason) == ("rerun_test", 0, plans.SYSTEM_ONLY)
    assert action.text.startswith("The new system test fails against the deployment, but no "
                                  "unit or web test does")  # fmt: skip
    failing = passed()
    failing["failed"] = 1
    failing["tests"].append({"name": "test_uc02_register", "file": "tests/test_web.py",
                             "status": "failed", "message": "500", "duration": 0.0})  # fmt: skip
    save_run(fresh, failing)
    # Review of PR #17: a failure the developer accepted isn't one the Bug Fixer can use.
    accept_failures(fresh, ["tests/test_web.py::test_uc02_register"], "Known, not this bug.")
    action = plans._bug_shown(fresh, change)
    assert (action.kind, action.reason) == ("rerun_test", plans.SYSTEM_ONLY)
    (fresh.root / PROPOSALS_DIR / ACCEPTED_FILE).unlink()
    # Review of PR #17: an older failure in a file the change didn't write isn't the bug.
    action = plans._bug_shown(fresh, change)
    assert (action.kind, action.reason) == ("rerun_test", plans.SYSTEM_ONLY)
    fresh.write_files({"tests/test_web.py": "def test_uc02_register():\n    assert False\n"},
                      author="environment", message="A web test that shows it")  # fmt: skip
    fresh = Workspace(fresh.root)
    change["steps"][0]["commits"].append(fresh.head())
    save_run(fresh, failing)
    system_tests.save_run(fresh, system_run({"test_system_uc02_register_member": "failed"}))
    assert plans._bug_shown(fresh, change) is None  # its own test, which the Bug Fixer can run


def test_only_a_failure_of_the_changes_own_tests_shows_the_bug(ws):
    """Review of PR #17: any failing test counted, so with an older failure elsewhere the
    code step started although the new test passed, and the Bug Fixer took the old one."""
    ws.write_files({"tests/test_new.py": "def test_uc04_new():\n    assert True\n"},
                   author="environment", message="Bug test")  # fmt: skip
    fresh = Workspace(ws.root)
    change = {"id": "C-001", "kind": "bug_report", "status": "running",
              "steps": [{**step("tests"), "commits": [fresh.head()]}, step("code")]}  # fmt: skip
    run = passed()
    run["failed"] = 1
    run["tests"] += [
        {"name": "test_uc02_old", "file": "tests/test_old.py", "status": "failed",
         "message": "fails since last week", "duration": 0.0},
        {"name": "test_uc04_new", "file": "tests/test_new.py", "status": "passed",
         "message": None, "duration": 0.0},
    ]  # fmt: skip
    save_run(fresh, run)
    action = plans._bug_shown(fresh, change)
    assert action.kind == "rerun_test" and action.text.startswith("The new test passes")
    run["tests"][-1]["status"] = "failed"
    run["failed"] = 2
    save_run(fresh, run)
    assert plans._bug_shown(fresh, change) is None


def test_after_deployment_a_fix_of_the_tests_alone_stays_with_the_test_engineer(ws):
    """Step 50 (K8): found on the medium and the large showcase, "fix the failing system
    tests" became a change plan, and the Keeper answered that code and design match."""
    alone = o.Route("test_engineer", why="The tests are wrong.", only_tests=True)
    assert o._changes_after_deployment(ws, alone) == alone
    report = o.Route("test_engineer", why="A bug.")  # the program behaves wrongly
    assert o._changes_after_deployment(ws, report).name == "consistency_keeper"
