"""Step 35: mutation testing through the API. The run itself is replaced (no Docker); the
rules around it are real."""

from dataclasses import asdict

import pytest

from app.agents import bug_fixer
from app.core import mutation
from app.core.chat import ChatLog
from app.core.test_results import fingerprint, save_run
from app.core.workspace import Workspace
from tests.api.conftest import wait
from tests.test_test_engineer import TESTS, passed, project


@pytest.fixture
def ws(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    ws = project()
    ws.write_files({"tests/test_library.py": TESTS.read_text()}, author="environment",
                   message="Tests")  # fmt: skip
    save_run(Workspace(ws.root), passed())
    return Workspace(ws.root)


def fake_run(ws: Workspace, progress=lambda t: None) -> dict:
    mutants = mutation.make_mutants(ws.root, ws.read_design(), limit=4)
    for mutant, status in zip(mutants, ("killed", "survived", "timeout", "no_tests"), strict=True):
        mutant.status = status
    return mutation.save(ws, {"time": "now", "fingerprint": fingerprint(ws),
                              "mutants": [asdict(m) for m in mutants]})  # fmt: skip


def test_a_run_shows_scores_and_its_mutants(client, ws, jobs, monkeypatch):
    monkeypatch.setattr(mutation, "run", fake_run)
    before = client.get("/api/projects/library/tests").json()["mutation"]
    assert before["available"] and before["can_run"] and before["run"] is None
    started = client.post("/api/projects/library/tests/mutation/run")
    assert started.status_code == 202 and started.json()["job"]["label"] == "Running the mutants"
    wait(client, "library")
    said = ChatLog(ws.root).messages()[-1]
    assert said.agent == "Mutation testing" and "caught 2 of 4 mutants" in said.text
    state = client.get("/api/projects/library/tests").json()
    run = state["mutation"]["run"]
    assert run["current"] and run["summary"]["total"] == 4 and run["summary"]["caught"] == 2
    assert [m["status"] for m in run["mutants"]] == ["killed", "survived", "timeout", "no_tests"]
    assert run["mutants"][1]["change"] and run["criteria"]
    assert any("mutation score" in w for w in state["warnings"])  # a warning, not a block


def test_a_test_is_written_only_for_a_surviving_mutant_of_a_current_run(client, ws, jobs):
    fake_run(ws)
    assert client.post("/api/projects/library/tests/mutation/M-01/write-test").status_code == 409
    assert client.post("/api/projects/library/tests/mutation/M-77/write-test").status_code == 404
    started = client.post("/api/projects/library/tests/mutation/M-02/write-test")
    assert started.status_code == 202
    wait(client, "library")
    agent, announcement, kwargs = jobs.started[-1]
    assert agent == "Test Engineer" and "M-02" in announcement
    assert kwargs["mutant"].id == "M-02" and "Don't change" in kwargs["developer_message"]
    # Once the code changes, the run is outdated.
    service = ws.root / "src" / "loan_service.py"
    service.write_text(service.read_text() + "\n")
    outdated = client.post("/api/projects/library/tests/mutation/M-02/write-test")
    assert outdated.status_code == 409 and "again" in outdated.json()["detail"]["message"]


def test_tests_are_written_for_all_surviving_mutants_at_once(client, ws, jobs):
    fake_run(ws)
    started = client.post("/api/projects/library/tests/mutation/write-tests")
    assert started.status_code == 202
    assert started.json()["job"]["label"] == "Writing tests for 1 mutants"
    wait(client, "library")
    agent, announcement, kwargs = jobs.started[-1]
    assert agent == "Test Engineer" and "surviving mutants (M-02)" in announcement
    assert [m.id for m in kwargs["mutants"]] == ["M-02"]
    assert "- M-02:" in kwargs["developer_message"]
    # Nothing survived: nothing to write.
    result = mutation.last_run(ws)
    for mutant in result["mutants"]:
        mutant["status"] = "killed"
    mutation.save(ws, result)
    none = client.post("/api/projects/library/tests/mutation/write-tests")
    assert none.status_code == 409 and "No mutant survived" in none.json()["detail"]["message"]
    # Once the code changes, the run is outdated.
    service = ws.root / "src" / "loan_service.py"
    service.write_text(service.read_text() + "\n")
    outdated = client.post("/api/projects/library/tests/mutation/write-tests")
    assert outdated.status_code == 409 and "again" in outdated.json()["detail"]["message"]


def test_only_a_caught_mutant_is_injected(client, ws, jobs, monkeypatch):
    monkeypatch.setattr(bug_fixer, "mutant_bug_job", jobs.fake("Mutant injector"))
    fake_run(ws)
    assert client.post("/api/projects/library/tests/mutation/M-02/inject").status_code == 409
    assert client.post("/api/projects/library/tests/mutation/M-03/inject").status_code == 202
    wait(client, "library")
    assert jobs.agents == ["Mutant injector"]


def test_a_project_without_tests_has_nothing_to_measure(client, monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    project()
    assert client.post("/api/projects/library/tests/mutation/run").status_code == 409
