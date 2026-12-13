"""Step 41: a whole change prepared at once (each step on the previous step's proposed
result, in a preview), reviewed on one page, accepted and approved with one click, or
rejected from one step on (then step by step)."""

import asyncio
from contextlib import contextmanager

import pytest

from app.agents import consistency, devops, test_engineer
from app.agents import whole_change as driver
from app.core import change as plans
from app.core import whole_change as whole
from app.core.chat import Reply
from app.core.deploy_check import save_smoke
from app.core.test_results import save_run
from app.core.workspace import Workspace
from app.services import change as change_service
from app.services import whole_change as service
from tests.test_consistency import (  # noqa: F401 (fake_agents: a fixture)
    FULL,
    LATE_FEE,
    _propose,
    fake_agents,
    keeper,
    plan,
)
from tests.test_devops import GOOD
from tests.test_drift import maintenance_project
from tests.test_test_engineer import failed, passed


@pytest.fixture
def ws(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    return maintenance_project()


@pytest.fixture
def seen(request, monkeypatch):
    """The fake agents (tests.test_consistency), and what each one found as its input."""
    request.getfixturevalue("fake_agents")
    found = {}
    run = consistency._run_agent_for

    async def looking(ws, change, step, progress):
        criterion = ws.read_requirements().requirements[3].acceptance_criteria[1].text
        found[step["artefact"]] = (ws.root, criterion)
        return await run(ws, change, step, progress)

    monkeypatch.setattr(consistency, "_run_agent_for", looking)
    return found


def planned(ws, tmp_path, steps=FULL) -> dict:
    plan(ws, [keeper(steps=steps, summary="Late fee 1.00 per day")], tmp_path)
    change = plans.load(ws)
    change["status"] = "running"
    return plans.save(ws, change)


def prepare(ws) -> Reply:
    return asyncio.run(driver.prepare(Workspace(ws.root), lambda text: None))


def tags(ws) -> list[str]:
    return sorted(ws._git("tag", "--list", "approved/*").stdout.split())


def test_the_plan_runs_on_proposed_inputs(ws, tmp_path, seen):
    planned(ws, tmp_path)
    before, head = tags(ws), ws.head()
    reply = prepare(ws)
    assert "is prepared" in reply.text, reply.text
    assert list(seen) == ["requirements", "design", "code", "tests"]
    # The design step got the requirements as step 1 proposed them, not as approved.
    preview_root, criterion = seen["design"]
    assert preview_root == whole.preview_root(ws) and "3.00 (1.00 per day)" in criterion
    assert "1.50 (0.50 per day)" in seen["requirements"][1]
    # The project itself is unchanged: no commit, no approval, everything approved as before.
    fresh = Workspace(ws.root)
    assert (fresh.head(), tags(fresh)) == (head, before)
    assert "1.50" in fresh.read_requirements().requirements[3].acceptance_criteria[1].text
    assert set(fresh.load_state().artefacts.values()) == {"approved"}
    # One proposal branch, without the preview's approvals.
    record = whole.load(fresh)
    assert record["status"] == "ready" and record["base"] == head
    log = fresh._git("log", "--format=%s", f"{head}..change/C-001").stdout.splitlines()
    assert [line.split(": ")[0] for line in reversed(log)] == [
        f"Change C-001, step {n}" for n in (1, 2, 3, 4)
    ]
    assert whole.approvals(record) == ["requirements", "design", "code", "tests", "deployment"]


def test_accept_all_approves_every_artefact_one_commit_each_in_order(ws, tmp_path, seen):
    planned(ws, tmp_path)
    head, before = ws.head(), tags(ws)
    prepare(ws)
    notices = service.accept_all(Workspace(ws.root))
    assert notices[0].text == (
        "Accepted the whole change and approved the requirements, the design, the code, "
        "the tests, the deployment."
    ), notices
    fresh = Workspace(ws.root)
    subjects = fresh._git("log", "--format=%s", f"{head}..HEAD").stdout.splitlines()[::-1]
    assert [s.split(":")[0] for s in subjects] == [
        "Change C-001, step 1", "Change C-001, step 2", "Change C-001, step 3",
        "Change C-001, step 4", "Change summary",
    ]  # fmt: skip
    # Each artefact approved once more, each at the commit of its own step, in phase order.
    new = sorted(set(tags(fresh)) - set(before))
    assert [t.split("/")[1] for t in new] == sorted(
        ["requirements", "design", "code", "tests", "deployment"]
    )
    order = fresh._git("log", "--format=%H", f"{head}..HEAD").stdout.split()[::-1]
    at = {t.split("/")[1]: fresh._git("rev-list", "-n1", t).stdout.strip() for t in new}
    assert [order.index(at[a]) for a in ("requirements", "design", "code", "tests")] == [
        0, 1, 2, 3,
    ]  # fmt: skip
    assert set(fresh.load_state().artefacts.values()) == {"approved"}
    assert "3.00 (1.00 per day)" in (
        fresh.read_requirements().requirements[3].acceptance_criteria[1].text
    )
    # Finished: the summary is written, the plan, preview and branch are gone.
    assert plans.load(fresh) is None and whole.load(fresh) is None
    assert "## C-001 — Late fee 1.00 per day" in (fresh.root / plans.CHANGELOG).read_text()
    assert not whole.preview_root(fresh).exists()
    assert fresh._git("branch", "--list", "change/*").stdout.strip() == ""


def test_a_failing_check_stops_it_with_the_step_named(ws, tmp_path, seen, monkeypatch):
    monkeypatch.setattr(test_engineer, "run_and_save",
                        lambda ws: save_run(ws, failed("test_uc04_late_fee")))  # fmt: skip
    planned(ws, tmp_path)
    reply = prepare(ws)
    assert "stopped at step 4 (the tests)" in reply.text, reply.text
    record = whole.load(Workspace(ws.root))
    assert record["status"] == "stopped"
    assert (record["stopped"]["step"], record["stopped"]["artefact"]) == (3, "tests")
    assert "test_uc04_late_fee fails" in record["stopped"]["reason"]
    assert record["checks"]["3"][-1]["name"] == "Tests" and not record["checks"]["3"][-1]["ok"]
    # What was prepared until then is there, the rest not reached.
    page = service.review(Workspace(ws.root))
    assert [s["status"] for s in page["steps"]] == [*["changed"] * 4, "not reached"]
    assert page["stopped"]["step"] == 3
    # Keeping it: the project goes on step by step where the run stopped.
    service.reject(Workspace(ws.root), None, "")
    fresh = Workspace(ws.root)
    action = plans.next_action(fresh, plans.load(fresh))
    assert (action.kind, action.artefact) == ("adjust", "tests")
    assert fresh.load_state().artefacts["code"] == "approved"


def test_a_tests_step_that_weakens_tests_stops_the_run(ws, tmp_path, seen, monkeypatch):
    """Review of PR #13: a proposal that loosens tests is accepted only by the developer
    (K3, "Accept anyway"); the whole change accepted it in its preview."""
    removed = "tests/test_library.py::test_uc04_late_fee is removed (or renamed)."
    monkeypatch.setattr(
        driver.test_weakening,
        "weakened",
        lambda current, proposed, files, design: (
            [removed] if any(f.startswith("tests/") for f in files) else []
        ),
    )
    planned(ws, tmp_path)
    reply = prepare(ws)
    assert "stopped at step 4 (the tests)" in reply.text, reply.text
    record = whole.load(Workspace(ws.root))
    assert removed in record["stopped"]["reason"]
    assert record["checks"]["3"][-1] == {
        "name": "Tests kept",
        "ok": False,
        "text": "1 existing test(s) weakened",
    }
    # Going on step by step, its proposal waits in the Tests tab ("Accept anyway"). Found in
    # the 2026-12-11 run: it was removed with the preview, and the step failed.
    proposals = plans.load(whole.preview(Workspace(ws.root)))["steps"][3]["proposals"]
    service.reject(Workspace(ws.root), None, "")
    fresh = Workspace(ws.root)
    assert [p.id for p in fresh.list_proposals()] == proposals
    assert fresh.proposal_changes(proposals[0]) and fresh.proposal_is_current(proposals[0])
    action = plans.next_action(fresh, plans.load(fresh))
    assert (action.kind, action.step) == ("wait", 3)
    assert action.text == "Accept or discard the proposed change in the Tests tab."


def test_a_step_that_changes_nothing_goes_on_and_shows_its_answer(ws, tmp_path, monkeypatch):
    async def run(ws, change, step, progress):
        if step["artefact"] == "design":
            return Reply("Architect", "The design already covers it: nothing to change.")
        _propose(ws, step["artefact"])
        return Reply("Agent", "Proposed.")

    monkeypatch.setattr(consistency, "_run_agent_for", run)
    monkeypatch.setattr(test_engineer, "run_and_save", lambda ws: save_run(ws, passed()))
    monkeypatch.setattr(devops, "run_and_save", lambda ws: save_smoke(ws, GOOD))
    planned(ws, tmp_path)
    assert "is prepared" in prepare(ws).text
    page = service.review(Workspace(ws.root))
    design = page["steps"][1]
    assert design["status"] == "no change" and "nothing to change" in design["reply"]
    assert design["checks"][0] == {
        "name": "No change",
        "ok": True,
        "text": "The Architect changed nothing; its answer is below.",
    }  # fmt: skip
    service.accept_all(Workspace(ws.root))
    assert set(Workspace(ws.root).load_state().artefacts.values()) == {"approved"}


def test_a_step_that_changes_nothing_without_saying_why_stops_the_run(ws, tmp_path, monkeypatch):
    """Found in the 2026-12-09 run: the Architect's "Working on it." went on as "No change"
    with a green check, and the Developer couldn't build what the design lacked (step 48)."""

    async def run(ws, change, step, progress):
        if step["artefact"] == "design":
            return Reply("Architect", "Working on it.")
        _propose(ws, step["artefact"])
        return Reply("Agent", "Proposed.")

    monkeypatch.setattr(consistency, "_run_agent_for", run)
    planned(ws, tmp_path)
    assert "stopped at step 2 (the design)" in prepare(ws).text
    page = service.review(Workspace(ws.root))
    design = page["steps"][1]
    assert design["checks"][-1] == {
        "name": "No change",
        "ok": False,
        "text": "The Architect changed nothing and didn't say why; its answer is below.",
    }  # fmt: skip
    assert whole.load(Workspace(ws.root))["status"] == "stopped"


def test_rejecting_a_step_falls_back_to_step_by_step(ws, tmp_path, seen):
    planned(ws, tmp_path)
    head = ws.head()
    prepare(ws)
    notices, again = service.reject(Workspace(ws.root), 2, "Round the fee to whole francs.")
    assert "from step 3 (the code)" in notices[0].text
    # N7: it runs again at once with the note (it waited for a click that nothing asked for).
    assert notices[0].text.endswith("It runs again now, with your note.")
    assert again is not None and again.label.endswith("step 3")
    fresh = Workspace(ws.root)
    # The steps before it are accepted and approved, one commit each.
    assert len(fresh._git("log", "--format=%H", f"{head}..HEAD").stdout.split()) == 2
    state = fresh.load_state().artefacts
    assert (state["requirements"], state["design"]) == ("approved", "approved")
    change = plans.load(fresh)
    assert [s["status"] for s in change["steps"]] == ["done", "done", *["pending"] * 3]
    assert change["steps"][2]["note"] == "Round the fee to whole francs."
    action = plans.next_action(fresh, change)
    assert (action.kind, action.step) == ("run", 2)
    assert whole.load(fresh) is None and not whole.preview_root(fresh).exists()


def test_a_rejected_kept_step_is_updated_with_the_note(ws, tmp_path, seen):
    planned(ws, tmp_path)
    prepare(ws)
    change = plans.load(whole.preview(Workspace(ws.root)))
    assert change["steps"][4]["action"] == "keep"
    notices, again = service.reject(Workspace(ws.root), 4, "Mention the fee in RUNNING.md.")
    # It ran nothing, the note was lost, and the panel said "finish the change".
    assert again is not None and again.label.endswith("step 5"), notices[0].text
    step = plans.load(Workspace(ws.root))["steps"][4]
    assert (step["action"], step["status"]) == ("update", "pending")
    assert step["note"] == "Mention the fee in RUNNING.md."
    action = plans.next_action(Workspace(ws.root), plans.load(Workspace(ws.root)))
    assert (action.kind, action.step) == ("run", 4)


def test_the_ids_that_come_over_count_as_given_out(ws, tmp_path, seen):
    planned(ws, tmp_path)
    prepare(ws)
    state = ws.load_state()
    state.id_counters = {}  # as if the preview had added every element
    ws.save_state(state)
    service.accept_all(Workspace(ws.root))
    fresh = Workspace(ws.root)
    counters = fresh.load_state().id_counters
    assert counters["REQ"] == len(fresh.read_requirements().requirements)
    assert counters["UC"] == len(fresh.read_design().use_cases)


def test_nothing_is_accepted_if_the_project_changed_meanwhile(ws, tmp_path, seen):
    planned(ws, tmp_path)
    prepare(ws)
    ws._git("commit", "-q", "--allow-empty", "-m", "Something else")
    head = ws.head()
    notices = service.accept_all(Workspace(ws.root))
    assert notices[0].kind == "error" and "prepare it again" in notices[0].text
    assert Workspace(ws.root).head() == head


def test_a_waiting_proposal_or_edit_blocks_the_preparation(ws, tmp_path, seen):
    planned(ws, tmp_path)
    left = ws.start_proposal("Left behind by a stopped job")  # empty: shown nowhere
    assert whole.refusal(Workspace(ws.root)) is None
    (left.path / "tests" / "test_new.py").write_text("def test_x():\n    assert True\n")
    assert "waiting in a tab" in whole.refusal(Workspace(ws.root))
    ws.discard_proposal(left.id)
    (ws.root / "src" / "loan_service.py").write_text("# edited by hand\n")
    notices, job = service.prepare(Workspace(ws.root), None)
    assert job is None and "edits outside the environment" in notices[0].text


def test_the_review_page_shows_every_artefact_with_checks_and_trace_links(ws, tmp_path, seen,
                                                                          monkeypatch):  # fmt: skip
    monkeypatch.setattr("app.services.whole_change.render", lambda s: ([None] * len(s), "none"))
    planned(ws, tmp_path)
    prepare(ws)
    page = service.review(Workspace(ws.root))
    assert page["status"] == "ready" and page["change"]["id"] == "C-001"
    steps = {s["artefact"]: s for s in page["steps"]}
    assert set(steps) == {"requirements", "design", "code", "tests", "deployment"}
    assert steps["deployment"]["status"] == "kept" and steps["deployment"]["approved"]
    assert steps["requirements"]["changes"] == ["REQ-004-AC2 changed"]
    assert steps["design"]["changes"][0].startswith("method LoanService.return_book changed")
    assert [f["path"] for f in steps["code"]["files"]] == ["src/loan_service.py"]
    code = steps["code"]["files"][0]
    assert code["after"] == code["before"] + "\n# changed\n"
    # The checks of each step, as they ran in the preview.
    assert [c["name"] for c in steps["design"]["checks"]] == ["Design check"]
    assert steps["code"]["checks"][0]["name"] == "Structure check"
    assert steps["tests"]["checks"][0]["text"].startswith("1 passed")
    # Why something later changed: the trace links back to an earlier step's change.
    reasons = [r for s in page["steps"] for r in s["because"]]
    assert any("REQ-004-AC2" in r["because"] for r in reasons), reasons
    assert page["approvals"] == ["the requirements", "the design", "the code", "the tests",
                                 "the deployment"]  # fmt: skip


def test_prepare_is_offered_for_a_plan_and_approves_it_in_the_same_click(ws, tmp_path, seen):
    plan(ws, [keeper(steps=FULL)], tmp_path)
    view = change_service.state(Workspace(ws.root), busy=False)
    assert view["status"] == "planned" and view["can_prepare"]
    notices, job = service.prepare(Workspace(ws.root), None)
    assert job is not None and plans.load(Workspace(ws.root))["status"] == "running"
    assert "Approved the plan" in notices[0].text
    asyncio.run(job.function(lambda text: None))
    view = change_service.state(Workspace(ws.root), busy=False)
    assert view["whole"]["status"] == "ready" and not view["can_prepare"]


def test_an_interrupted_preparation_is_shown_as_stopped(ws, tmp_path, seen):
    planned(ws, tmp_path)
    record, _ = whole.start(Workspace(ws.root), plans.load(ws))
    view = change_service.state(Workspace(ws.root), busy=False)
    assert view["whole"]["status"] == "stopped"
    assert "interrupted" in view["whole"]["stopped"]["reason"]


def test_the_smoke_test_runs_in_the_preview(ws, tmp_path, seen, monkeypatch):
    ran = []

    def smoke(w):
        ran.append(w.root)
        return save_smoke(w, GOOD)

    monkeypatch.setattr(devops, "run_and_save", smoke)
    planned(ws, tmp_path)  # the deployment is kept: its smoke test runs again
    reply = prepare(ws)
    assert "is prepared" in reply.text, reply.text
    assert ran and all(root == whole.preview_root(ws) for root in ran)


# ---------------------------------------------------------------- for the browser tests


@contextmanager
def placeholder_agents():
    """The fake agents of tests.test_consistency without pytest: for tests/e2e_seed.py."""
    from tests.test_consistency import _propose
    from tests.test_test_engineer import passed

    async def run(ws, change, step, progress):
        _propose(ws, step["artefact"])
        return Reply("Agent", f"Proposed a {step['artefact']} change.")

    saved = (consistency._run_agent_for, test_engineer.run_and_save, devops.run_and_save)
    consistency._run_agent_for = run
    test_engineer.run_and_save = lambda ws: save_run(ws, passed())
    devops.run_and_save = lambda ws: save_smoke(ws, GOOD)
    try:
        yield
    finally:
        consistency._run_agent_for, test_engineer.run_and_save, devops.run_and_save = saved


def prepared_change(ws: Workspace) -> Workspace:
    """The library with the late-fee change prepared at once (step 41's review page)."""
    steps = plans.complete_steps(ws, "changed_requirement", [dict(s) for s in FULL])
    change = plans.new_change(ws, LATE_FEE, "changed_requirement", "Late fee 1.00 per day", steps)
    change["status"] = "running"
    plans.save(ws, change)
    with placeholder_agents():
        reply = prepare(ws)
    assert "is prepared" in reply.text, reply.text
    return Workspace(ws.root)


def test_the_api_prepares_reviews_and_accepts_a_whole_change(ws, tmp_path, seen):
    from fastapi.testclient import TestClient

    from app.api.main import create_app
    from app.core.jobs import JobRunner

    plan(ws, [keeper(steps=FULL)], tmp_path)
    url = f"/api/projects/{ws.name}/change"
    with TestClient(create_app(), base_url="http://127.0.0.1:8000") as client:
        assert client.get(url).json()["can_prepare"]
        started = client.post(f"{url}/prepare", json={})
        assert started.status_code == 202 and started.json()["job"], started.text
        JobRunner.for_workspace(ws.root).wait(60)
        page = client.get(f"{url}/review").json()
        assert page["status"] == "ready" and len(page["steps"]) == 5
        assert client.get(url).json()["next"]["kind"] == "review"
        answer = client.post(f"{url}/accept-all").json()
        assert answer["notices"][0]["text"].startswith("Accepted the whole change")
        assert client.get(f"{url}/review").json() is None and client.get(url).json() is None


def test_docker_may_use_the_preview_and_its_proposals(ws, tmp_path, seen):
    from app.tools import sandbox

    planned(ws, tmp_path)
    _, view = whole.start(Workspace(ws.root), plans.load(ws))
    proposal = view.start_proposal("code")
    assert sandbox.project_folder(view.root) == view.root.resolve()
    assert sandbox.project_folder(proposal.path) == proposal.path.resolve()
    with pytest.raises(sandbox.SandboxError):
        sandbox.project_folder(view.root / "src")
    other = view.root.parent / "elsewhere"
    view._git("clone", "-q", str(view.root), str(other))
    with pytest.raises(sandbox.SandboxError):
        sandbox.project_folder(other)


def test_the_structure_check_line_says_when_a_language_has_none(ws):
    """Found in the 2026-12-11 night check: a Go change said "matches the design", though
    the structure of Go code can't be read."""
    from app.agents.whole_change import check_line

    assert check_line(ws, "code") == ("Structure check", True, "matches the design")
    design = ws.read_design()
    design.tech_stack.language = "go"
    ws.write_design(design, author="developer")
    assert check_line(Workspace(ws.root), "code") == (
        "Structure check",
        True,
        "not available for go",
    )


def test_a_bug_report_shows_its_failing_test_first_and_the_run_after_the_fix(ws, monkeypatch):
    """Found in the 2026-12-11 night check: in a bug report (tests, then code) the run after
    the fix replaced the one that showed the bug, and the code step showed no run."""
    from app.agents import whole_change as agent

    monkeypatch.setattr(agent.whole, "save", lambda ws, record: None)
    monkeypatch.setattr(agent.whole, "preview", lambda ws: None)
    from itertools import cycle

    from app.languages.base import TestInfo

    change = {"kind": "bug_report", "steps": [{"artefact": "tests"}, {"artefact": "code"}]}
    record: dict = {"checks": {}, "order": [{"commit": "a1", "step": 0, "artefact": "tests"}]}
    old = TestInfo("test_old", "tests/t.py", 1, source="assert a")
    new = TestInfo("test_x", "tests/t.py", 5, source="assert b")
    both = cycle([[old], [old, new]])  # the tests before the change, then now
    monkeypatch.setattr(agent, "read_tests", lambda root, design: next(both))
    monkeypatch.setattr(agent, "run_is_current", lambda ws, run: True)
    shows = {"ok": False, "tests": [{"name": "test_x", "file": "tests/t.py", "status": "failed"}]}
    monkeypatch.setattr(agent, "last_run", lambda ws: shows)
    monkeypatch.setattr(agent, "check_line", lambda ws, a: ("Tests", False, "1 failed."))
    agent._note(ws, record, change, "tests")
    assert record["checks"]["0"] == [
        {"name": "The new tests fail first", "ok": True, "text": "1 failed."}
    ]
    record["order"].append({"commit": "b2", "step": 1, "artefact": "code"})
    monkeypatch.setattr(agent, "check_line", lambda ws, a: ("Tests", True, "2 passed."))
    agent._note(ws, record, change, "tests")
    assert record["checks"]["1"] == [{"name": "Tests", "ok": True, "text": "2 passed."}]
    assert record["checks"]["0"][0]["name"] == "The new tests fail first"  # still there
    monkeypatch.setattr(agent, "last_run", lambda ws: {"ok": True, "tests": []})
    agent._note(ws, {**record, "order": record["order"][:1]}, change, "tests")
    assert not record["checks"]["0"][-1]["ok"]  # no new test fails: it shows nothing
    # Review of PR #15: an old test that fails shows nothing of this bug, nor an older run.
    only_old = {
        "ok": False,
        "tests": [{"name": "test_old", "file": "tests/t.py", "status": "failed"}],
    }
    monkeypatch.setattr(agent, "last_run", lambda ws: only_old)
    agent._note(ws, {**record, "order": record["order"][:1]}, change, "tests")
    assert not record["checks"]["0"][-1]["ok"]
    monkeypatch.setattr(agent, "last_run", lambda ws: shows)
    monkeypatch.setattr(agent, "run_is_current", lambda ws, run: False)
    agent._note(ws, {**record, "order": record["order"][:1]}, change, "tests")
    assert "The run is older than the tests" in record["checks"]["0"][-1]["text"]
