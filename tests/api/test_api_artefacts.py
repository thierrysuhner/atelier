"""Seeing, editing, proposals (R5), approving (R1), and the design view (steps 7 to 10)."""

import json

import pytest

from app.core.workspace import DESIGN_FILE, REQUIREMENTS_FILE, Workspace
from app.tools import plantuml
from tests.api.conftest import wait


@pytest.fixture
def ws(monkeypatch):
    """The example project in the code phase: design approved, code written (a draft)."""
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    from tests.test_test_engineer import project

    return project("library", phase="code")


@pytest.fixture
def drawn(monkeypatch):
    """Diagrams "drawn" without Java: the SVG names its PlantUML source's first line."""

    def render_many(sources):
        return [plantuml.RenderResult(svg=f"<svg>{s.splitlines()[1]}</svg>") for s in sources]

    monkeypatch.setattr(plantuml, "render_many", render_many)


def test_every_artefact_has_its_state_files_and_approval(client, ws):
    artefacts = {a["artefact"]: a for a in client.get("/api/projects/library/artefacts").json()}
    assert list(artefacts) == ["requirements", "design", "code", "tests", "deployment"]
    assert artefacts["design"]["status"] == "approved"
    code = artefacts["code"]
    assert code["status"] == "draft" and any(f.startswith("src/") for f in code["files"])
    assert code["approval"]["next_phase"] == "tests"
    assert artefacts["tests"]["files"] == [] and "Test Engineer" in artefacts["tests"]["created_by"]
    assert artefacts["requirements"]["approval"]["next_phase"] is None  # past it


def test_a_file_is_shown_and_saved_as_the_developers_edit(client, ws):
    path = next(f for f in ws.files_of("code") if f.endswith(".py"))
    shown = client.get("/api/projects/library/files", params={"path": path}).json()
    assert shown["artefact"] == "code" and "class" in shown["text"]
    saved = client.put(
        "/api/projects/library/artefacts/code/files",
        json={"path": path, "text": shown["text"] + "\n# edited\n"},
    )
    assert saved.json()["notices"] == [{"kind": "success", "text": f"Saved {path}."}]
    assert Workspace.open("library").read_file(path).endswith("# edited\n")
    assert Workspace.open("library").history(limit=1)[0]["author"] == "developer"
    wrong = client.put(
        "/api/projects/library/artefacts/tests/files", json={"path": path, "text": "x"}
    )
    assert "doesn't belong to the tests" in wrong.json()["notices"][0]["text"]


def test_a_file_is_deleted_as_the_developers_edit(client, ws):
    """Step 51 (N3): before, only a shell could remove a file (the deploy check wanted
    deploy/config.example gone). The files the environment reads stay."""
    path = next(f for f in ws.files_of("code") if f.endswith(".py"))
    listed = client.get("/api/projects/library/artefacts/code").json()
    assert path in listed["deletable"]
    design = client.get("/api/projects/library/artefacts/design").json()
    assert DESIGN_FILE in design["files"] and DESIGN_FILE not in design["deletable"]
    deleted = client.delete("/api/projects/library/artefacts/code/files", params={"path": path})
    assert deleted.json()["notices"] == [{"kind": "success", "text": f"Deleted {path}."}]
    after = Workspace.open("library")
    assert path not in after.files_of("code")
    assert after.history(limit=1)[0]["author"] == "developer"
    kept = client.delete(
        "/api/projects/library/artefacts/design/files", params={"path": DESIGN_FILE}
    )
    assert "the environment needs it" in kept.json()["notices"][0]["text"]
    gone = client.delete("/api/projects/library/artefacts/code/files", params={"path": path})
    assert gone.status_code >= 400 or gone.json()["notices"][0]["kind"] == "error"


def test_a_file_not_committed_yet_is_deleted_too(client, ws):
    """Review of PR #13: git rm refused a new file, or one changed in the developer's own
    editor, and the notice was git's error."""
    path = next(f for f in ws.files_of("code") if f.endswith(".py"))
    (ws.root / path).write_text("# changed in my own editor\n")
    new = "src/old_helper.py"
    (ws.root / new).write_text("def helper():\n    return 1\n")
    for name in (path, new):
        answer = client.delete("/api/projects/library/artefacts/code/files", params={"path": name})
        assert answer.json()["notices"] == [{"kind": "success", "text": f"Deleted {name}."}]
    after = Workspace.open("library")
    assert path not in after.files_of("code") and new not in after.files_of("code")
    assert after._git("status", "--porcelain").stdout == ""


def test_a_broken_design_is_not_saved_and_ids_are_kept(client, ws):
    broken = client.put(
        "/api/projects/library/artefacts/design/files",
        json={"path": DESIGN_FILE, "text": "{not json"},
    )
    assert broken.json()["notices"][0]["kind"] == "error"
    assert "syntax error" in broken.json()["notices"][0]["text"]
    generated = client.put(
        "/api/projects/library/artefacts/requirements/files",
        json={"path": "requirements/requirements.md", "text": "x"},
    )
    assert generated.status_code == 400  # generated from requirements.yaml
    doc = ws.read_requirements()
    doc.requirements[0].title = "Renamed by hand"
    text = (
        Workspace.open("library")
        .read_file(REQUIREMENTS_FILE)
        .replace(ws.read_requirements().requirements[0].title, "Renamed by hand", 1)
    )
    saved = client.put(
        "/api/projects/library/artefacts/requirements/files",
        json={"path": REQUIREMENTS_FILE, "text": text},
    )
    assert saved.json()["notices"][0]["kind"] == "success", saved.json()
    assert Workspace.open("library").read_requirements().requirements[0].title == "Renamed by hand"


def test_a_code_proposal_shows_its_diff_and_is_accepted_or_discarded(client, ws):
    path = next(f for f in ws.files_of("code") if f.endswith(".py"))
    proposal = ws.start_proposal("Developer: add a comment")
    (proposal.path / path).write_text(ws.read_file(path) + "\n# from the agent\n")
    listed = client.get("/api/projects/library/artefacts/code").json()["proposals"]
    assert [p["label"] for p in listed] == ["Developer: add a comment"]
    shown = client.get(f"/api/projects/library/proposals/{proposal.id}").json()
    assert "+# from the agent" in shown["diff"] and shown["artefacts"] == ["code"]
    assert shown["code_differences"] == []  # it adds no differences from the design
    side = client.get(f"/api/projects/library/proposals/{proposal.id}/file", params={"path": path})
    assert side.json()["proposed"].endswith("# from the agent\n") and not side.json()["added"]
    assert not side.json()["current"].endswith("# from the agent\n")
    other = client.get(
        f"/api/projects/library/proposals/{proposal.id}/file", params={"path": ".env"}
    )
    assert other.status_code == 404
    accepted = client.post(f"/api/projects/library/proposals/{proposal.id}/accept")
    assert accepted.json()["notices"][0]["text"] == "Accepted: Developer: add a comment."
    assert accepted.json()["job"] is None  # no tests yet: nothing to run again
    assert Workspace.open("library").read_file(path).endswith("# from the agent\n")
    gone = client.post(f"/api/projects/library/proposals/{proposal.id}/discard")
    assert gone.status_code == 404 and "doesn't exist anymore" in gone.json()["detail"]["message"]


def test_an_accepted_deployment_runs_the_smoke_test_again(client, jobs, monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    from tests.test_drift import maintenance_project

    ws = maintenance_project()
    proposal = ws.start_proposal("DevOps: a comment")
    file = proposal.path / "deploy" / "Dockerfile"
    file.write_text(file.read_text() + "\n# from the agent\n")
    accepted = client.post(f"/api/projects/library/proposals/{proposal.id}/accept").json()
    assert accepted["job"]["label"] == "Running the smoke test"
    wait(client, "library")
    assert jobs.agents == ["Smoke test"]


def test_the_design_view_has_diagrams_elements_and_a_highlight(client, ws, drawn):
    view = client.get("/api/projects/library/design").json()
    assert view["architect"]["has_design"] and view["review"] is None
    design = view["view"]
    kinds = {k["kind"]: k for k in design["kinds"]}
    assert list(kinds) == ["use_case", "class", "sequence", "activity", "component",
                           "deployment"]  # fmt: skip
    assert kinds["class"]["diagrams"][0]["svg"].startswith("<svg>")
    ids = [e["id"] for e in kinds["class"]["elements"]]
    assert "class:LoanService" in ids and "method:LoanService.borrow" in ids
    lit = client.get("/api/projects/library/design", params={"highlight": "class:LoanService"})
    assert lit.json()["view"]["highlight"] == "class:LoanService"
    gone = client.get("/api/projects/library/design", params={"highlight": "class:Nothing"})
    assert gone.json()["view"]["highlight"] is None  # an element that doesn't exist anymore
    assert design["model"]["classes"]


def test_without_a_renderer_the_source_is_shown(client, ws, monkeypatch):
    def unavailable(sources):
        raise plantuml.RendererUnavailable("Java isn't installed.")

    monkeypatch.setattr(plantuml, "render_many", unavailable)
    design = client.get("/api/projects/library/design").json()["view"]
    assert "Java isn't installed." in design["renderer_note"]
    diagram = design["kinds"][1]["diagrams"][0]
    assert diagram["svg"] is None and diagram["puml"].startswith("@startuml")


def test_a_design_proposal_shows_what_changes_per_diagram(client, ws, drawn):
    design = ws.read_design()
    loan = next(c for c in design.classes if c.name == "LoanService")
    loan.methods.append(loan.methods[0].model_copy(update={"name": "remind"}))
    proposal = ws.propose_structured(design, "Design change: reminders")
    shown = client.get(f"/api/projects/library/proposals/{proposal.id}").json()["design"]
    changed = {d["title"]: d for d in shown["diagrams"]}
    class_diagram = next(d for title, d in changed.items() if "lass" in title)
    assert any("remind" in c for c in class_diagram["changes"])
    assert class_diagram["current"]["svg"] and class_diagram["proposed"]["svg"]
    assert "remind" in json.dumps(shown)


def test_findings_fixed_after_the_design_phase_become_a_change_plan(client, ws, jobs):
    """At the developer's request (2026-12-11): a fix of the design review in the code phase
    or later changes the design, and everything built from it follows (a change plan)."""
    from app.agents import reviewer
    from app.core import change as plans

    assert ws.load_state().phase != "design"
    review = {"summary": "One gap.", "fingerprint": reviewer.design_fingerprint(ws.read_design()),
              "findings": [{"id": "F-1", "severity": "high", "type": "missing_class",
                            "elements": ["UC-01"], "explanation": "No Reminder class.",
                            "suggested_fix": "Add it."}]}  # fmt: skip
    reviewer._write(reviewer._folder(ws) / "review.json", review)
    state = client.get("/api/projects/library/design").json()["review"]
    assert state["can_fix"] and "change plan" in state["fix_reason"]
    started = client.post("/api/projects/library/design/findings/fix",
                          json={"finding_ids": ["F-1"]})  # fmt: skip
    assert started.status_code == 202
    agent, _, kwargs = jobs.started[-1]
    assert agent == "Consistency Keeper"
    assert (
        "F-1 (high, missing class; UC-01): No Reminder class. Suggested fix: Add it."
        in (kwargs["message"])
    )
    plans.save(ws, {"id": "C-1", "summary": "Other", "status": "running", "steps": []})
    state = client.get("/api/projects/library/design").json()["review"]
    assert not state["can_fix"] and "C-1 isn't finished yet" in state["fix_reason"]
    ignored = client.post("/api/projects/library/design/findings/ignore",
                          json={"finding_id": "F-1", "reason": "later"})  # fmt: skip
    assert "Ignored F-1" in ignored.json()["notices"][0]["text"]
    unknown = client.post("/api/projects/library/design/findings/ignore",
                          json={"finding_id": "F-9"})  # fmt: skip
    assert unknown.status_code == 404


def test_a_proposal_removed_while_it_is_read_is_a_404(client, monkeypatch):
    """Found by the end-to-end tests (step 31): the UI asked about a proposal while Accept
    removed it, and got a 500."""
    from tests.api.test_api_projects import create

    create(client)
    ws = Workspace.open("demo")
    proposal = ws.start_proposal("Something")

    def vanished(self, proposal_id):
        raise FileNotFoundError(2, "No such file", str(ws.root / ".proposals" / proposal_id))

    monkeypatch.setattr(Workspace, "proposal_files", vanished)
    answer = client.get(f"/api/projects/demo/proposals/{proposal.id}")
    assert answer.status_code == 404
    assert "doesn't exist anymore" in answer.json()["detail"]["message"]


def test_the_page_s_refresh_during_a_job_leaves_the_agent_s_folder_alone(client, monkeypatch):
    """Found in the review of PR #3: each GET /artefacts committed in the folder the running
    agent writes in."""
    from app.core.jobs import JobRunner
    from app.core.workspace import Workspace
    from tests.test_drift import maintenance_project

    ws = Workspace(maintenance_project("library").root)
    proposal = ws.start_proposal("The agent's work")
    (proposal.path / "src" / "book.py").write_text("# half wri")
    head = ws.head(proposal.path)
    monkeypatch.setattr(JobRunner, "busy", property(lambda self: True))
    monkeypatch.setattr(
        "app.core.phases.PhaseController.can_approve",
        lambda self, artefact: (_ for _ in ()).throw(AssertionError("asked while busy")),
    )
    shown = client.get("/api/projects/library/artefacts").json()
    assert all(not a["approval"]["can_approve"] and a["busy"] for a in shown)
    assert ws.head(proposal.path) == head


def test_the_architect_writes_the_api_contract_on_request(client, ws, monkeypatch, tmp_path):
    """Step 37: the API tab's state, the button's job, and the proposal it leaves."""
    from app.core import llm
    from tests.test_api_contract import ENDPOINTS, contract_answer, placeholders
    from tests.test_llm import managed
    from tests.test_llm_openrouter import ScriptedProvider, answer
    from tests.test_requirements_agent import MODEL

    api = client.get("/api/projects/library/design").json()["view"]["api"]
    assert api["offers_http"] and api["endpoints"] == [] and "no API contract" in api["note"]
    fake = ScriptedProvider({MODEL: [answer(contract_answer(placeholders(ENDPOINTS)))]})
    monkeypatch.setattr(llm, "_default_provider", managed(fake, tmp_path))
    started = client.post("/api/projects/library/design/api-contract")
    assert (
        started.status_code == 202 and started.json()["job"]["label"] == "Writing the API contract"
    )
    wait(client, "library")
    (proposal,) = Workspace(ws.root).list_proposals()
    client.post(f"/api/projects/library/proposals/{proposal.id}/accept")
    api = client.get("/api/projects/library/design").json()["view"]["api"]
    assert [e["id"] for e in api["endpoints"]] == [e["id"] for e in ENDPOINTS]  # API-01 … 06
    assert api["openapi"] == "design/openapi.yaml" and api["note"] is None


def test_a_command_line_design_has_no_api_contract(client, ws):
    design = ws.read_design()
    design.tech_stack.interface = "cli"
    ws.write_design(design, author="environment")
    assert not client.get("/api/projects/library/design").json()["view"]["api"]["offers_http"]
    assert client.post("/api/projects/library/design/api-contract").status_code == 409


def test_a_tests_proposal_that_loosens_a_test_carries_the_warning(client, monkeypatch):
    """Step 50 (K3): the page shows it above the diff, before Accept."""
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    from app.core import test_weakening
    from tests.test_test_engineer import TESTS, project

    ws = project("library")
    ws.write_files({"tests/test_library.py": TESTS.read_text()}, author="environment",
                   message="Tests")  # fmt: skip
    proposal = ws.start_proposal("Tests: fix the borrow test")
    looser = TESTS.read_text().replace("    assert repository.find_book(book.id).on_loan\n", "")
    (proposal.path / "tests" / "test_library.py").write_text(looser)
    listed = client.get("/api/projects/library/artefacts/tests").json()["proposals"]
    assert [p["weakened"] for p in listed] == [1]  # "Waiting for you" offers no Accept
    shown = client.get(f"/api/projects/library/proposals/{proposal.id}").json()
    assert shown["weakened"] == {
        "heading": test_weakening.HEADING,
        "tests": ["tests/test_library.py::test_uc03_borrow_for_fourteen_days checks less: "
                  "2 assertion(s) before, 1 now."],
    }  # fmt: skip
    proposal = Workspace(ws.root).start_proposal("Tests: one more")
    (proposal.path / "tests" / "test_more.py").write_text("def test_x():\n    assert 1\n")
    assert client.get(f"/api/projects/library/proposals/{proposal.id}").json()["weakened"] is None


def test_a_file_that_may_not_exist_yet_answers_without_an_error(client, ws):
    """Found in the 2026-12-10 run: CHANGELOG.md answered 404 before the first change, which
    showed in the browser's console on every visit of the Maintenance tab."""
    path = "CHANGELOG.md"
    assert client.get("/api/projects/library/files", params={"path": path}).status_code == 404
    optional = client.get("/api/projects/library/files", params={"path": path, "optional": True})
    assert optional.status_code == 200 and optional.json()["text"] is None
    outside = client.get("/api/projects/library/files", params={"path": "../x", "optional": True})
    assert outside.status_code in (400, 403, 404)
