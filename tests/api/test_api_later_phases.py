"""P4 to P7 through the API: code, tests, deployment, drift, the change plan, history, and
the trace view. Agents are fake jobs; the rules around them are real."""

import pytest

from app.core import change as plans
from app.core.chat import ChatLog
from app.core.test_results import save_run
from app.core.workspace import Workspace
from tests.api.conftest import wait
from tests.test_consistency import FULL
from tests.test_drift import add_method, maintenance_project
from tests.test_test_engineer import failed, passed


@pytest.fixture
def ws(monkeypatch):
    """The example with everything approved, in the maintenance phase."""
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    return maintenance_project()


# ---------------------------------------------------------------- P4 code


def test_the_code_view_shows_the_structure_check_and_the_trace_tags(client, ws):
    state = client.get("/api/projects/library/code").json()
    assert state["has_code"] and state["structure"]["supported"]
    assert state["structure"]["open"] == []
    elements = client.get("/api/projects/library/code/elements",
                          params={"path": "src/loan_service.py"}).json()  # fmt: skip
    borrow = next(e for e in elements if e["id"] == "method:LoanService.borrow")
    assert borrow["line"] > 0 and borrow["tags"]
    assert client.post("/api/projects/library/code/fix").status_code == 409  # nothing open
    assert client.post("/api/projects/library/code/write").status_code == 409  # code exists


def test_differences_can_be_fixed_or_accepted_with_a_note(client, ws, jobs):
    add_method(ws)  # a method the design doesn't have
    state = client.get("/api/projects/library/code").json()["structure"]
    assert state["open"] and not state["only_syntax"]
    started = client.post("/api/projects/library/code/fix")
    assert started.status_code == 202 and started.json()["job"]["label"] == "Fixing the code"
    wait(client, "library")
    assert "count_books" in jobs.started[0][2]["developer_message"]
    accepted = client.post("/api/projects/library/code/accept", json={"note": "On purpose."})
    assert accepted.status_code == 200
    state = client.get("/api/projects/library/code").json()["structure"]
    assert state["open"] == [] and state["note"] == "On purpose."


def _plant_quality_error(ws, monkeypatch):
    """A check that found an undefined name in the code as it is now (step 38)."""
    from app.core import code_quality
    from app.languages.quality import Finding

    found = Finding("ruff", "src/loan_service.py", 12, "F821", "Undefined name `boook`", "error")
    report = code_quality.Report(True, [found])
    monkeypatch.setattr(code_quality, "run_tools", lambda folder, design: report)
    code_quality.remember(ws, ws.root, ws.read_design(), report)
    return found


def test_the_code_view_shows_the_lint_check_and_its_errors_can_be_fixed(client, ws, jobs,
                                                                        monkeypatch):  # fmt: skip
    state = client.get("/api/projects/library/code").json()["quality"]
    assert state["supported"] and not state["current"]  # not checked yet
    assert client.post("/api/projects/library/code/quality/fix").status_code == 409
    found = _plant_quality_error(ws, monkeypatch)
    state = client.get("/api/projects/library/code").json()["quality"]
    assert state["current"] and state["open"] == 1
    assert [e["text"] for e in state["errors"]] == [found.text()]
    started = client.post("/api/projects/library/code/quality/fix")
    assert started.status_code == 202
    wait(client, "library")
    assert found.text() in jobs.started[0][2]["developer_message"]
    assert jobs.started[0][2]["fix_quality"] is True


def test_lint_errors_are_accepted_only_with_a_reason(client, ws, monkeypatch):
    _plant_quality_error(ws, monkeypatch)
    refused = client.post("/api/projects/library/code/quality/accept", json={"note": " "})
    assert refused.status_code == 409 and "why" in refused.json()["detail"]["message"]
    accepted = client.post("/api/projects/library/code/quality/accept",
                           json={"note": "Generated on purpose."})  # fmt: skip
    assert accepted.status_code == 200
    state = client.get("/api/projects/library/code").json()["quality"]
    assert state["open"] == 0 and state["accepted_note"] == "Generated on purpose."
    assert state["errors"][0]["accepted"]


def test_check_now_runs_the_tools_and_says_when_they_couldnt(client, ws):
    started = client.post("/api/projects/library/code/quality")
    assert started.status_code == 202
    assert wait(client, "library")["status"] == "done"
    chat = ChatLog(Workspace.open("library").root).messages()
    assert "Not run in tests." in chat[-1].text  # no Docker in these tests


# ---------------------------------------------------------------- P5 tests


def test_results_are_grouped_by_use_case_and_failures_can_be_explained(client, ws, jobs):
    save_run(Workspace.open("library"), failed())
    state = client.get("/api/projects/library/tests").json()
    run = state["run"]
    assert run["current"] and run["failing"] and not run["ok"]
    groups = {g["id"]: g for g in run["groups"]}
    assert any(t["status"] == "failed" for g in groups.values() for t in g["tests"])
    failure = run["failures"][0]
    assert failure["name"] == "test_uc04_late_fee"
    assert state["can_inject"] is False  # only when everything passes
    assert client.post("/api/projects/library/tests/inject-bug").status_code == 409
    refused = client.post("/api/projects/library/tests/explain", json={"test": "x::y"})
    assert refused.status_code == 409
    started = client.post("/api/projects/library/tests/explain", json={"test": failure["key"]})
    assert started.status_code == 202
    wait(client, "library")
    assert jobs.started[-1][0] == "Bug Fixer" and jobs.started[-1][2]["test"] == failure["key"]


def test_all_failing_tests_can_be_fixed_at_once(client, ws, jobs):
    """At the developer's request (2026-12-11): one button, not one test at a time."""
    save_run(Workspace.open("library"), passed(("test_uc01_add_book", "test_uc04_late_fee")))
    refused = client.post("/api/projects/library/tests/fix-all")
    assert (
        refused.status_code == 409 and "No test is failing" in refused.json()["detail"]["message"]
    )
    save_run(Workspace.open("library"), failed())
    assert client.post("/api/projects/library/tests/fix-all").status_code == 202
    wait(client, "library")
    assert jobs.started[-1][0] == "Bug Fixer (all)"


def test_failures_are_accepted_with_a_reason_and_gaps_taken_back(client, ws):
    save_run(Workspace.open("library"), failed())
    empty = client.post("/api/projects/library/tests/accept", json={"reason": " "})
    assert empty.json()["notices"][0]["kind"] == "error"
    accepted = client.post("/api/projects/library/tests/accept", json={"reason": "Known issue"})
    assert accepted.json()["notices"][0]["kind"] == "success"
    state = client.get("/api/projects/library/tests").json()
    assert state["accepted"]["reason"] == "Known issue" and state["accept"]["failures"] == []
    taken = client.delete("/api/projects/library/tests/accepted-gaps/REQ-001-AC1")
    assert taken.status_code == 200


def test_tests_a_language_cant_read_get_one_note_not_a_gap_each(client, ws):
    """Found in the 2026-12-11 night check: a Go project showed "… has no test." for all
    44 criteria, though its tests exist; nothing can be said about them."""
    design = ws.read_design()
    design.tech_stack.language = "go"
    ws.write_design(design, author="developer")
    note = "Which test verifies which requirement can't be read for go, so coverage isn't checked."
    assert client.get("/api/projects/library/tests").json()["warnings"] == [note]
    coverage = client.get("/api/projects/library/trace").json()["coverage"]  # the same there
    assert coverage[-1] == note and not any(c.endswith("has no test.") for c in coverage)


def test_the_bug_demo_needs_passing_tests(client, ws, jobs):
    save_run(Workspace.open("library"), passed())
    assert client.get("/api/projects/library/tests").json()["can_inject"]
    started = client.post("/api/projects/library/tests/inject-bug")
    assert started.status_code == 202 and started.json()["job"]["label"] == "Choosing a bug"
    wait(client, "library")
    assert client.post("/api/projects/library/tests/run").status_code == 202
    wait(client, "library")
    assert jobs.agents == ["Bug injector", "Test run"]


# ---------------------------------------------------------------- P6 deployment


def test_the_deployment_shows_its_check_and_smoke_test(client, ws, jobs):
    state = client.get("/api/projects/library/deployment").json()
    assert state["has_deployment"] and state["problems"] == []
    assert state["smoke"]["ok"] and state["smoke"]["current"]
    assert "./run.sh" in state["run_it"] and not state["can_fix"]
    assert client.post("/api/projects/library/deployment/fix").status_code == 409
    assert client.post("/api/projects/library/deployment/smoke").status_code == 202
    wait(client, "library")
    assert jobs.agents == ["Smoke test"]


# ---------------------------------------------------------------- P7 drift


def test_without_a_deployment_in_p7_it_can_be_written_again(client, ws):
    """Found in the 2026-12-11 night check: after a version from before the deployment was
    restored, P7 offered neither the DevOps agent nor a reason."""
    ws._git("rm", "-q", "--", *ws.files_of("deployment"))
    ws._commit_all("No deployment", author="developer")
    state = client.get("/api/projects/library/deployment").json()
    assert not state["has_deployment"] and state["can_write"] and state["blocked"] is None


def test_without_code_or_tests_in_p7_they_can_be_written_again(client, ws):
    """The same as the deployment, for the Code and the Tests tab (2026-12-11 night check)."""
    ws._git("rm", "-q", "--", *ws.files_of("tests"))
    ws._commit_all("No tests", author="developer")
    tests = client.get("/api/projects/library/tests").json()
    assert not tests["has_tests"] and tests["can_write"] and tests["blocked"] is None
    ws._git("rm", "-q", "--", *ws.files_of("code"))
    ws._commit_all("No code", author="developer")
    code = client.get("/api/projects/library/code").json()
    assert not code["has_code"] and code["can_write"] and code["blocked"] is None
    tests = client.get("/api/projects/library/tests").json()
    assert tests["blocked"] == "The Test Engineer works from the approved code. Approve it first."


def test_nothing_is_written_again_in_p7_while_a_change_runs(client, ws):
    """Review of PR #15: in P7 a missing artefact could be written from its tab while a
    change ran, whose steps change the same files."""
    for artefact in ("deployment", "tests", "code"):
        ws._git("rm", "-q", "--", *ws.files_of(artefact))
    ws._commit_all("Nothing after the design", author="developer")
    steps = plans.complete_steps(ws, "changed_requirement", FULL)
    change = plans.new_change(ws, "Fee", "changed_requirement", "Fee", steps)
    change["status"] = "running"
    plans.save(ws, change)
    for tab in ("code", "tests", "deployment"):
        state = client.get(f"/api/projects/library/{tab}").json()
        assert not state["can_write"] and "in progress" in state["blocked"], tab
        refused = client.post(f"/api/projects/library/{tab}/write")
        assert refused.status_code == 409 and "in progress" in refused.json()["detail"]["message"]


def test_a_hand_edit_is_drift_with_its_fix_directions(client, ws, jobs):
    add_method(ws)
    state = client.get("/api/projects/library/drift").json()
    assert state["drift"] and state["hand_edits"]
    item = state["items"][0]
    directions = {d["direction"] for d in item["directions"]}
    assert directions == {"design", "code"}
    started = client.post("/api/projects/library/drift/fix",
                          json={"direction": "code", "keys": [item["key"]]})  # fmt: skip
    assert started.status_code == 202
    assert "appears in the Code tab" in started.json()["notices"][0]["text"]
    wait(client, "library")
    assert jobs.started[-1][0] == "Developer" and jobs.started[-1][2]["fix_only"]
    wrong = client.post("/api/projects/library/drift/fix", json={"direction": "deployment"})
    assert wrong.status_code == 409


def test_drift_cannot_be_fixed_here_while_a_change_runs(client, ws):
    add_method(ws)
    steps = plans.complete_steps(ws, "changed_requirement", FULL)
    change = plans.new_change(ws, "Fee", "changed_requirement", "Fee", steps)
    change["status"] = "running"
    plans.save(ws, change)
    state = client.get("/api/projects/library/drift").json()
    assert any("in progress" in note for note in state["notes"])
    assert all(d["blocked"] for i in state["items"] for d in i["directions"])
    refused = client.post("/api/projects/library/drift/fix", json={"direction": "code"})
    assert refused.status_code == 409 and "in progress" in refused.json()["detail"]["message"]


def _change(ws, status: str) -> None:
    steps = plans.complete_steps(ws, "changed_requirement", FULL)
    change = plans.new_change(ws, "Fee", "changed_requirement", "Fee", steps)
    change["status"] = status
    plans.save(ws, change)


@pytest.mark.parametrize("status", ["planned", "running", "stopped"])
def test_the_code_tab_cannot_start_the_developer_while_a_change_is_open(
    client, ws, jobs, monkeypatch, status
):
    """Found while using the new UI: "Update the code from the design" ran the Developer
    next to the change's code step; the step's proposal then couldn't be applied."""
    real = Workspace.refresh_status

    def stale_code(self):
        state = real(self)
        state.artefacts["code"] = "stale"
        return state

    monkeypatch.setattr(Workspace, "refresh_status", stale_code)
    add_method(ws)
    state = client.get("/api/projects/library/code").json()
    assert state["stale"]["can_update"] and state["structure"]["fix_refusal"] is None
    _change(ws, status)
    state = client.get("/api/projects/library/code").json()
    assert not state["stale"]["can_update"]
    assert state["stale"]["text"].startswith("Change C-001 is in progress")
    assert state["structure"]["fix_refusal"] == state["stale"]["text"]
    for action in ("update", "fix"):
        refused = client.post(f"/api/projects/library/code/{action}")
        assert refused.status_code == 409
        assert "P7 Maintenance" in refused.json()["detail"]["message"]
    assert jobs.started == []


def test_the_deployment_tab_cannot_start_devops_while_a_change_is_open(
    client, ws, jobs, monkeypatch
):
    from app.services import deployment

    monkeypatch.setattr(
        deployment, "check", lambda design, root: [type("P", (), {"message": "x"})()]
    )
    assert client.get("/api/projects/library/deployment").json()["fix_refusal"] is None
    _change(ws, "running")
    state = client.get("/api/projects/library/deployment").json()
    assert state["can_fix"] and "in progress" in state["fix_refusal"]
    refused = client.post("/api/projects/library/deployment/fix")
    assert refused.status_code == 409 and "in progress" in refused.json()["detail"]["message"]
    assert jobs.started == []


def test_the_refusal_names_the_steps_the_change_has(ws):
    """Found in the 2026-12-11 run: asked to fix a test during a change of the design and
    the code, the Bug Fixer said the change's steps "update the tests"."""
    plans.save(ws, {"id": "C-003", "status": "running",
                    "steps": [{"artefact": "design"}, {"artefact": "code"}]})  # fmt: skip
    assert plans.tab_refusal(ws, "tests").startswith(
        "Change C-003 is in progress: its steps in P7 Maintenance update the design and the code "
    )
    plans.save(ws, {"id": "C-004", "status": "stopped", "steps": []})
    assert "update the tests (two agents" in plans.tab_refusal(ws, "tests")


def test_an_ended_change_no_longer_blocks_the_tabs(client, ws):
    _change(ws, "done")
    assert plans.tab_refusal(ws, "code") is None


# ---------------------------------------------------------------- P7 change plan


def test_a_plan_is_approved_with_changes_run_and_ended(client, ws, jobs):
    steps = plans.complete_steps(ws, "changed_requirement", FULL)
    plans.new_change(ws, "The late fee is 1.00 per day.", "changed_requirement", "Fee", steps)
    state = client.get("/api/projects/library/change").json()
    assert state["status"] == "planned" and state["next"]["kind"] == "approve_plan"
    edited = [{"action": s["action"], "instruction": s["instruction"]} for s in state["steps"]]
    edited[0]["instruction"] = "Change REQ-004-AC2: 1.00 per day."
    none = [{**s, "action": "keep"} for s in edited]
    refused = client.post("/api/projects/library/change/approve-plan", json={"steps": none})
    assert "at least one" in refused.json()["notices"][0]["text"]
    approved = client.post("/api/projects/library/change/approve-plan", json={"steps": edited})
    assert approved.json()["notices"][0]["kind"] == "success"
    assert plans.load(ws)["steps"][0]["instruction"] == "Change REQ-004-AC2: 1.00 per day."
    state = client.get("/api/projects/library/change").json()
    assert state["next"]["kind"] == "run" and state["next"]["step"] == 0
    assert client.post("/api/projects/library/change/finish").status_code == 409  # not yet
    assert client.post("/api/projects/library/change/run-step").status_code == 202
    wait(client, "library")
    assert jobs.started[-1] == ("Change step", "0", {})
    ended = client.post("/api/projects/library/change/end")
    assert "CHANGELOG.md" in ended.json()["notices"][0]["text"]
    assert client.get("/api/projects/library/change").json() is None


def test_run_this_step_again_runs_it_with_the_note(client, ws, jobs):
    """Found in the 2026-12-10 run: "Run this step again" only reset the step; a second
    click on "Run this step" ran it."""
    steps = plans.complete_steps(ws, "changed_requirement", FULL)
    plans.new_change(ws, "The late fee is 1.00 per day.", "changed_requirement", "Fee", steps)
    change = plans.load(ws)
    change["status"] = "running"
    change["steps"][0]["status"] = "no_change"
    plans.save(ws, change)
    assert client.get("/api/projects/library/change").json()["next"]["kind"] == "decide"
    again = client.post("/api/projects/library/change/retry", json={"note": "Use 1.00."})
    assert again.status_code == 200 and again.json()["job"] is not None
    wait(client, "library")
    assert jobs.started[-1] == ("Change step", "0", {})
    assert plans.load(ws)["steps"][0]["note"] == "Use 1.00."


def test_history_and_restore(client, ws):
    history = client.get("/api/projects/library/history").json()
    assert history and {"commit", "message", "tags"} <= set(history[0])
    unknown = client.post("/api/projects/library/history/restore", json={"commit": "0" * 40})
    assert unknown.status_code == 404
    restored = client.post("/api/projects/library/history/restore",
                           json={"commit": history[1]["commit"]})  # fmt: skip
    assert restored.json()["notices"][0]["kind"] in ("success", "info")


# ---------------------------------------------------------------- trace (C5)


def test_from_a_requirement_to_the_code_and_back(client, ws):
    overview = client.get("/api/projects/library/trace").json()
    assert [r["id"] for r in overview["requirements"]][:1] == ["REQ-001"]
    assert any(f["path"] == "src/loan_service.py" and "LoanService" in f["classes"]
               for f in overview["files"])  # fmt: skip
    chain = client.get("/api/projects/library/trace/requirements/REQ-004").json()
    assert chain["criteria"] and chain["use_cases"]
    assert any(m["file"] for m in chain["methods"])
    assert chain["deployment"] and chain["deployment"][0]["service"]
    assert chain["use_cases"][0]["diagram"] == "use_case"
    back = client.get("/api/projects/library/trace/files",
                      params={"path": "src/loan_service.py"}).json()  # fmt: skip
    assert any(r["id"] == "REQ-004" for r in back["requirements"])
    missing = client.get("/api/projects/library/trace/requirements/REQ-999")
    assert missing.status_code == 404


# ---------------------------------------------------------------- trace graph (step 25)


def test_the_graph_has_every_element_with_where_it_is(client, ws):
    graph = client.get("/api/projects/library/trace/graph").json()
    nodes = {n["id"]: n for n in graph["nodes"]}
    trace = Workspace.open("library").trace()
    kinds = {n["kind"] for n in graph["nodes"]}
    assert {"requirement", "criterion", "use_case", "class", "method", "file", "test"} <= kinds
    # One node per code file (the trace links a class and a method to file:path:line).
    assert "file:src/loan_service.py" in nodes
    assert not any(n["id"].count(":") > 1 and n["kind"] == "file" for n in graph["nodes"])
    borrow = nodes["method:LoanService.borrow"]
    assert borrow["file"] == "src/loan_service.py" and borrow["line"] > 0
    designed = {n for n in trace.nodes if trace.kind(n) != "file"}
    assert designed <= set(nodes)  # the same elements as the trace graph
    ids = set(nodes)
    assert all(e["source"] in ids and e["target"] in ids for e in graph["edges"])
    assert [n["kind"] for n in graph["nodes"]][0] == "requirement"  # left to right


def test_the_graph_focuses_on_one_requirement(client, ws):
    whole = client.get("/api/projects/library/trace/graph").json()
    focused = client.get("/api/projects/library/trace/graph", params={"focus": "REQ-004"}).json()
    ids = {n["id"] for n in focused["nodes"]}
    assert "REQ-004" in ids and "REQ-001" not in ids
    assert len(focused["nodes"]) < len(whole["nodes"])
    assert any(n["kind"] == "test" for n in focused["nodes"])  # what shows that it works
    only = client.get(
        "/api/projects/library/trace/graph", params=[("kinds", "requirement"), ("kinds", "test")]
    ).json()
    assert {n["kind"] for n in only["nodes"]} == {"requirement", "test"}
    missing = client.get("/api/projects/library/trace/graph", params={"focus": "REQ-999"})
    assert missing.status_code == 404


def test_what_a_change_would_reach(client, ws):
    reached = client.get(
        "/api/projects/library/trace/impact", params={"node": "method:LoanService.return_book"}
    ).json()
    assert "file:src/loan_service.py" in reached["reached"]["code"]
    assert any("test_uc04" in t for t in reached["reached"]["tests"])
    by_file = client.get(
        "/api/projects/library/trace/impact", params={"node": "file:src/loan_service.py"}
    ).json()
    assert by_file["reached"]["tests"]
    gone = client.get("/api/projects/library/trace/impact", params={"node": "class:Nothing"})
    assert gone.status_code == 404


def test_a_stale_element_says_why_in_the_graph(client, ws):
    doc = Workspace.open("library").read_requirements()
    doc.requirements[3].acceptance_criteria[0].text += " Changed."
    Workspace.open("library").write_requirements(doc, author="developer")
    graph = client.get("/api/projects/library/trace/graph").json()
    stale = [n for n in graph["nodes"] if n["stale"]]
    assert stale and any(
        "changed since the requirements were approved" in n["stale"] for n in stale
    )
