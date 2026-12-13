"""P1 through the API: questions, answers, the draft, the table, approving, starting the
design (R1, R2, R3). The Requirements Analyst runs for real with a scripted model."""

import json

import pytest

from app.core import llm
from app.core.chat import ChatLog
from app.core.workspace import Workspace
from tests.api.conftest import wait
from tests.api.test_api_projects import create
from tests.test_llm import managed
from tests.test_llm_openrouter import ScriptedProvider, answer
from tests.test_requirements_agent import MODEL, draft, question, requirement, result


@pytest.fixture
def model(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    fake = ScriptedProvider({MODEL: []})
    monkeypatch.setattr(llm, "_default_provider", managed(fake, tmp_path))
    return fake


def queue(fake, *answers):
    fake.get_model(MODEL).script.extend(answer(a) for a in answers)


def test_from_description_to_questions_to_draft_to_approval(client, model, monkeypatch):
    create(client)
    state = client.get("/api/projects/demo/requirements").json()
    assert state["questions"] == [] and state["rounds_done"] == 0

    queue(model, result("Unclear.", [question(1), question(2, "Who uses it?")]))
    assert client.post("/api/projects/demo/requirements/start").status_code == 202
    assert wait(client, "demo")["status"] == "done"
    state = client.get("/api/projects/demo/requirements").json()
    assert [q["question"] for q in state["questions"]] == ["Web or command line?", "Who uses it?"]
    assert state["round"] == 1
    chat = ChatLog(Workspace.open("demo").root).messages()
    assert chat[0].role == "system" and "Requirements Analyst" in chat[0].text  # announced (R7)

    queue(
        model,
        result(
            "Here is the draft.",
            draft=draft(requirement("REQ-NEW-1", "Add a task"), requirement("REQ-NEW-2", "Delete")),
        ),
    )
    first, second = (q["id"] for q in state["questions"])
    sent = client.post(
        "/api/projects/demo/requirements/answers",
        json={"answers": {first: "Web", "Q-999": "not asked"}},  # second untouched: skipped
    )
    assert sent.status_code == 202
    wait(client, "demo")
    doc = Workspace.open("demo").read_requirements()
    answered = {q.id: q.answer for q in doc.open_questions}
    assert answered[first] == "Web" and answered.get(second) is None
    state = client.get("/api/projects/demo/requirements").json()
    assert [r["title"] for r in state["rows"]] == ["Add a task", "Delete"]

    rows = state["rows"]
    rows[1]["title"] = "Delete a task"
    saved = client.put("/api/projects/demo/requirements/table", json={"rows": rows})
    assert saved.json()["notices"] == [{"kind": "success", "text": "Saved the table."}]
    rows[0]["title"] = " "
    refused = client.put("/api/projects/demo/requirements/table", json={"rows": rows})
    assert refused.json()["notices"][0]["kind"] == "error"
    assert "empty cell" in refused.json()["notices"][0]["text"]
    rows[0]["title"] = "Add a task"
    added = {"id": "", "title": "Export", "type": "functional", "priority": "could",
             "description": "The system shall export the tasks."}  # fmt: skip
    refused = client.put("/api/projects/demo/requirements/table", json={"rows": [*rows, added]})
    assert refused.json()["notices"][0]["text"].startswith(  # it was "Saved", and gone (W13)
        "Not saved: the table changes existing requirements only ((no ID))."
    )

    artefact = client.get("/api/projects/demo/artefacts/requirements").json()
    assert artefact["status"] == "draft"
    approval = artefact["approval"]
    assert approval["can_approve"], approval["approve_reason"]
    assert approval["next_phase"] == "design" and not approval["can_start"]  # approve first
    approved = client.post("/api/projects/demo/artefacts/requirements/approve")
    assert approved.json()["notices"][0]["text"] == "Approved the requirements."

    from app.agents import architect

    started_with = []
    monkeypatch.setattr(
        architect,
        "architect_job",
        lambda ws, text, **kw: started_with.append(text) or (lambda progress: "ok"),
    )
    started = client.post("/api/projects/demo/phases/design/start")
    assert started.status_code == 200 and started.json()["job"]["label"] == "Designing"
    assert started_with and "Architect" in started_with[0]  # its agent starts right away
    wait(client, "demo")
    assert client.get("/api/projects/demo").json()["phases"]["current"] == "design"


def test_enough_questions_writes_the_draft_now(client, model):
    create(client)
    queue(model, result("Unclear.", [question(1)]))
    client.post("/api/projects/demo/requirements/start")
    wait(client, "demo")
    queue(model, result("Draft.", draft=draft(requirement("REQ-NEW-1", "Add a task"))))
    assert client.post("/api/projects/demo/requirements/draft").status_code == 202
    wait(client, "demo")
    assert client.get("/api/projects/demo/requirements").json()["has_requirements"]


def test_the_next_phase_cannot_start_before_approval(client):
    create(client)
    refused = client.post("/api/projects/demo/phases/design/start")
    assert refused.json()["notices"][0]["kind"] == "error"
    assert client.post("/api/projects/demo/phases/nowhere/start").status_code == 404


def test_conflicts_before_approval(client, model):
    """Step 36: Z3's conflict in the quality check, and the analyst's review on request."""
    create(client)
    assert client.post("/api/projects/demo/requirements/review").status_code == 409
    ws = Workspace.open("demo")
    from tests.test_contradictions import doc

    ws.write_requirements(
        doc(("REQ-001", "A member may borrow at most 3 books.", ["Then the loan is saved."]),
            ("REQ-002", "A member may borrow up to 5 books.", ["Then the loan is saved."])),
        author="developer", message="Requirements",
    )  # fmt: skip
    state = client.get("/api/projects/demo/requirements").json()
    (problem,) = [p for p in state["problems"] if p["message"].startswith("These can't all")]
    assert problem["element"] == "REQ-001, REQ-002" and not problem["blocking"]
    assert state["can_review"] and state["review"] is None

    queue(model, '{"summary": "The loan limits clash.", "findings": [{"kind": "conflict", '
                 '"ids": ["REQ-001", "REQ-002"], "reason": "3 or 5 books?"}]}')  # fmt: skip
    started = client.post("/api/projects/demo/requirements/review")
    assert started.status_code == 202 and started.json()["job"]["label"] == "Looking for conflicts"
    wait(client, "demo")
    review = client.get("/api/projects/demo/requirements").json()["review"]
    assert review["current"] and review["findings"][0]["ids"] == ["REQ-001", "REQ-002"]
    assert "Conflict (REQ-001, REQ-002): 3 or 5 books?" in ChatLog(ws.root).messages()[-1].text


def _clashing(ws: Workspace) -> None:
    from tests.test_contradictions import doc

    ws.write_requirements(
        doc(("REQ-001", "A member may borrow at most 3 books.", ["Then the loan is saved."]),
            ("REQ-002", "A member may borrow up to 5 books.", ["Then the loan is saved."])),
        author="developer", message="Requirements",
    )  # fmt: skip


def test_conflicts_are_resolved_by_a_button(client, jobs):
    """At the developer's request (2026-12-11): not only by asking in the chat."""
    create(client)
    resolve = "/api/projects/demo/requirements/conflicts/resolve"
    assert client.post(resolve, json={}).status_code == 409  # nothing found
    _clashing(Workspace.open("demo"))
    (conflict,) = client.get("/api/projects/demo/requirements").json()["conflicts"]
    assert conflict["source"] == "check" and conflict["key"].startswith("conflict:REQ-001")
    assert client.post(resolve, json={"keys": ["conflict:REQ-8,REQ-9"]}).status_code == 404
    assert client.post(resolve, json={"keys": []}).status_code == 400  # review of PR #16
    started = client.post(resolve, json={"keys": [conflict["key"]]})
    assert started.status_code == 202 and started.json()["job"]["label"] == "Resolving conflicts"
    wait(client, "demo")
    agent, _, kwargs = jobs.started[-1]
    assert agent == "Requirements Analyst"
    assert "Resolve these conflicts" in kwargs["developer_message"]
    assert "3" in kwargs["developer_message"] and "5" in kwargs["developer_message"]


def test_an_accepted_change_of_the_requirements_is_looked_at(client, model, monkeypatch):
    """At the developer's request (2026-12-11): the conflicts are looked for by themselves."""
    monkeypatch.setenv("REQUIREMENTS_AUTO_REVIEW", "1")
    create(client)
    ws = Workspace.open("demo")
    _clashing(ws)
    changed = ws.read_requirements()
    changed.requirements[1].description = "A member may borrow up to 3 books."
    proposal = ws.propose_structured(changed, "Same limit")
    queue(model, '{"summary": "They say the same twice.", "findings": [{"kind": "overlap", '
                 '"ids": ["REQ-001", "REQ-002"], "reason": "The limit twice."}]}')  # fmt: skip
    accepted = client.post(f"/api/projects/demo/proposals/{proposal.id}/accept")
    assert accepted.json()["job"]["label"] == "Looking for conflicts"
    wait(client, "demo")
    conflicts = client.get("/api/projects/demo/requirements").json()["conflicts"]
    assert [c["key"] for c in conflicts] == ["overlap:REQ-001,REQ-002"]
    assert "Overlap (REQ-001, REQ-002)" in ChatLog(ws.root).messages()[-1].text


def test_the_requirements_reviewer_comments_and_the_developer_fixes_or_ignores(client, model, jobs):
    """Step 62 (Karla's idea): a review like one of a pull request, with Fix and Ignore."""
    create(client)
    base = "/api/projects/demo/requirements/findings"
    assert client.post(f"{base}/review").status_code == 409  # nothing to review yet
    _clashing(Workspace.open("demo"))
    assert client.get("/api/projects/demo/requirements").json()["findings_review"] is None

    def comment(fid, elements, why):
        return {
            "id": fid,
            "type": "untestable_criterion",
            "severity": "medium",
            "elements": elements,
            "explanation": why,
            "suggested_fix": "Name the message.",
        }

    findings = [
        comment("R-7", ["REQ-001-AC1"], "Which loan is saved?"),
        comment("R-8", ["REQ-002-AC1"], "Saved where?"),
    ]
    queue(model, json.dumps({"summary": "Two criteria are vague.", "findings": findings}))
    # The reviewer runs for real on the scripted model; the analyst's job is a fake.
    started = client.post(f"{base}/review")
    assert (
        started.status_code == 202
        and started.json()["job"]["label"] == "Reviewing the requirements"
    )
    wait(client, "demo")
    review = client.get("/api/projects/demo/requirements").json()["findings_review"]
    assert [f["id"] for f in review["findings"]] == ["R-1", "R-2"] and not review["outdated"]
    assert review["can_fix"] and review["fix_reason"] == ""
    assert (
        "R-1 [medium, untestable criterion]"
        in ChatLog(Workspace.open("demo").root).messages()[-1].text
    )

    assert client.post(f"{base}/fix", json={"finding_ids": ["R-9"]}).status_code == 404
    assert client.post(f"{base}/fix", json={"finding_ids": []}).status_code == 422
    started = client.post(f"{base}/fix", json={"finding_ids": ["R-1"]})
    assert started.status_code == 202 and started.json()["job"]["label"] == "Fixing a finding"
    wait(client, "demo")
    agent, _, kwargs = jobs.started[-1]
    assert agent == "Requirements Analyst"
    assert "Which loan is saved?" in kwargs["developer_message"]
    assert "Saved where?" not in kwargs["developer_message"]

    ignored = client.post(f"{base}/ignore", json={"finding_id": "R-2", "reason": "Fine as is."})
    assert ignored.json()["notices"][0]["text"].startswith("Ignored R-2")
    assert client.post(f"{base}/ignore", json={"finding_id": "R-2"}).status_code == 404
    review = client.get("/api/projects/demo/requirements").json()["findings_review"]
    assert [f["id"] for f in review["findings"]] == ["R-1"]


def test_after_the_design_phase_a_requirements_finding_becomes_a_change_plan(client, model, jobs):
    create(client)
    ws = Workspace.open("demo")
    _clashing(ws)
    gap = {
        "id": "R-1",
        "type": "missing_rule",
        "severity": "high",
        "elements": ["REQ-001"],
        "explanation": "Nothing says who may cancel.",
        "suggested_fix": "Add a rule.",
    }
    queue(model, json.dumps({"summary": "One rule is missing.", "findings": [gap]}))
    client.post("/api/projects/demo/requirements/findings/review")
    wait(client, "demo")
    state = ws.load_state()
    state.phase = "code"
    ws.save_state(state)
    review = client.get("/api/projects/demo/requirements").json()["findings_review"]
    assert "change plan" in review["fix_reason"]
    started = client.post(
        "/api/projects/demo/requirements/findings/fix", json={"finding_ids": ["R-1"]}
    )
    assert started.json()["job"]["label"] == "Planning the fix"
    wait(client, "demo")
    agent, _, kwargs = jobs.started[-1]
    assert agent == "Consistency Keeper" and "who may cancel" in kwargs["message"]
