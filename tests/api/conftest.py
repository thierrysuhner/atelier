"""Fixtures for the API tests.

- `client`: the API as the browser on this computer sees it (Host 127.0.0.1).
- `jobs`: replaces an agent job with a quick fake one and records which jobs ran.
- Every finished test waits for its project's job, so no thread outlives the test.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.api.main import create_app
from app.core.chat import Reply
from app.core.jobs import JobRunner


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(create_app(), base_url="http://127.0.0.1:8000") as test_client:
        yield test_client
    for runner in list(JobRunner._registry.values()):
        runner.wait(30)


class Jobs:
    """Records the fake jobs that were started: (agent, announcement, keyword arguments)."""

    def __init__(self) -> None:
        self.started: list[tuple[str, str, dict]] = []

    def fake(self, agent: str, text: str = "Done."):
        def make(ws, announcement="", *args, **kwargs):
            self.started.append((agent, announcement, kwargs))

            def run(progress):
                return Reply(agent, text)

            return run

        return make

    @property
    def agents(self) -> list[str]:
        return [agent for agent, _, _ in self.started]


@pytest.fixture
def jobs(monkeypatch) -> Jobs:
    """Every agent job is a fake one: the API tests check the API, not the agents."""
    from app.agents import (
        architect,
        bug_fixer,
        consistency,
        developer,
        devops,
        requirements,
        reviewer,
        test_engineer,
    )

    recorder = Jobs()
    monkeypatch.setattr(requirements, "analyst_job", recorder.fake("Requirements Analyst"))
    monkeypatch.setattr(architect, "architect_job", recorder.fake("Architect"))
    monkeypatch.setattr(architect, "fix_job", recorder.fake("Architect fix"))
    monkeypatch.setattr(reviewer, "review_job", recorder.fake("Design Reviewer"))
    monkeypatch.setattr(developer, "developer_job", recorder.fake("Developer"))
    monkeypatch.setattr(test_engineer, "test_engineer_job", recorder.fake("Test Engineer"))
    monkeypatch.setattr(test_engineer, "test_run_job", recorder.fake("Test run"))
    monkeypatch.setattr(bug_fixer, "fix_job", recorder.fake("Bug Fixer"))
    monkeypatch.setattr(bug_fixer, "bug_job", recorder.fake("Bug injector"))
    monkeypatch.setattr(bug_fixer, "fix_all_job", recorder.fake("Bug Fixer (all)"))
    keeper = recorder.fake("Consistency Keeper")

    def plan_job(ws, announcement, message):
        return keeper(ws, announcement, message=message)

    monkeypatch.setattr(consistency, "plan_job", plan_job)
    monkeypatch.setattr(devops, "devops_job", recorder.fake("DevOps"))
    monkeypatch.setattr(devops, "smoke_job", recorder.fake("Smoke test"))

    def step_job(ws, index):
        recorder.started.append(("Change step", str(index), {}))
        return lambda progress: Reply("Consistency Keeper", "Step done.")

    monkeypatch.setattr(consistency, "step_job", step_job)
    return recorder


def wait(client: TestClient, name: str) -> dict | None:
    """Waits for the project's job and returns it as the API shows it."""
    from app.core.workspace import Workspace

    JobRunner.for_workspace(Workspace.open(name).root).wait(30)
    return client.get(f"/api/projects/{name}/job").json()
