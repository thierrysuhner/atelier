"""Step 31, the system level: one small project from its description to a running
deployment and one maintenance change, through the API as the UI drives it, with the real
model's answers replayed from tests/llm_cache/ and real Docker.

Recorded once with the real model (a few cents; it takes 10–20 minutes):
    LLM_CACHE_MODE=record pytest -m e2e -s
It replays as long as every prompt stays the same: a change to an agent's input or
instructions shows up here as a missing recorded answer (re-record then).
"""

from __future__ import annotations

import pytest

from app.core.jobs import JobRunner
from app.core.workspace import Workspace
from tests.test_sandbox import needs_docker

# The real linter and type checker (step 38), as in the app: the demo path in the browser
# replays these answers, and what the checker finds is part of what the Developer is told.
pytestmark = [pytest.mark.e2e, needs_docker, pytest.mark.real_quality_check]

NAME = "todo-flow"
DESCRIPTION = (
    "A small to-do list for one person, as web pages: add a task with a title, mark a task "
    "as done, and see the open tasks. Python with Flask, the tasks in SQLite."
)
CHANGE = "Change request: a task can also have a due date, and the open tasks are sorted by it."
MAX_ROUNDS = 4


class Flow:
    """The developer's clicks, through the API."""

    def __init__(self, client, log=print):
        self.client = client
        self.log = log

    def url(self, path: str) -> str:
        return f"/api/projects/{NAME}{path}"

    def get(self, path: str):
        answer = self.client.get(self.url(path))
        assert answer.status_code == 200, f"GET {path}: {answer.text[:500]}"
        return answer.json()

    def post(self, path: str, body=None, expect_job: bool = False):
        answer = self.client.post(self.url(path), json=body if body is not None else {})
        assert answer.status_code in (200, 201, 202), f"POST {path}: {answer.text[:800]}"
        data = answer.json()
        errors = [n["text"] for n in data.get("notices", []) if n["kind"] == "error"]
        assert not errors, f"POST {path}: {errors}"
        if data.get("job"):
            self.wait(path)
        elif expect_job:
            raise AssertionError(f"POST {path} started no job: {data}")
        return data

    def wait(self, what: str) -> None:
        JobRunner.for_workspace(Workspace.open(NAME).root).wait(1800)
        job = self.get("/job")
        assert job is None or job["status"] != "failed", f"{what}: {job and job.get('error')}"
        self.log(f"  {what}: {(job or {}).get('status')}")

    def approve(self, artefact: str) -> None:
        self.post(f"/artefacts/{artefact}/approve")
        self.log(f"approved {artefact}")

    def answers(self, questions: list[dict]) -> dict[str, str]:
        """The first suggestion, or a plain answer: the same every time (replay)."""
        return {
            q["id"]: (q.get("suggested_answers") or ["Keep it as simple as possible."])[0]
            for q in questions
        }


def p1_requirements(flow: Flow) -> None:
    flow.post("/requirements/start", expect_job=True)
    for _ in range(MAX_ROUNDS):
        state = flow.get("/requirements")
        if state["questions"]:
            flow.log(f"P1: {len(state['questions'])} questions")
            flow.post("/requirements/answers", {"answers": flow.answers(state["questions"])})
        elif state["has_requirements"]:
            break
        else:
            flow.post("/requirements/draft")
    state = flow.get("/requirements")
    flow.log(f"P1: {len(state['rows'])} requirements")
    flow.approve("requirements")


def p2_design(flow: Flow) -> None:
    flow.post("/phases/design/start")
    for _ in range(MAX_ROUNDS):
        architect = flow.get("/design")["architect"]
        if architect["questions"]:
            flow.log(f"P2: {len(architect['questions'])} questions")
            flow.post("/design/answers", {"answers": flow.answers(architect["questions"])})
        elif Workspace.open(NAME).read_design() is not None:
            break
        else:
            flow.post("/design/draft")
    design = Workspace.open(NAME).read_design()
    flow.log(f"P2: {len(design.classes)} classes, {len(design.scenarios)} scenarios")
    flow.approve("design")


def p4_code(flow: Flow) -> None:
    flow.post("/phases/code/start")
    state = flow.get("/code")
    if not state.get("has_code"):
        flow.post("/code/write", expect_job=True)
    flow.approve("code")


def p5_tests(flow: Flow) -> None:
    flow.post("/phases/tests/start")
    state = flow.get("/tests")
    if not state["has_tests"]:
        flow.post("/tests/write", expect_job=True)
        state = flow.get("/tests")
    if not (state.get("run") or {}).get("current"):
        flow.post("/tests/run", expect_job=True)
        state = flow.get("/tests")
    flow.log(f"P5: {state['run']['summary']}")
    accept = state.get("accept") or {}
    if accept.get("failures") or accept.get("gaps"):
        flow.post("/tests/accept", {"reason": "Recorded flow: looked at, kept for the report."})
    flow.approve("tests")


def p6_deployment(flow: Flow) -> None:
    flow.post("/phases/deployment/start")
    state = flow.get("/deployment")
    if not state["has_deployment"]:
        flow.post("/deployment/write", expect_job=True)
    for _ in range(2):
        smoke = flow.get("/deployment").get("smoke")
        if smoke and smoke["current"] and smoke["ok"]:
            break
        if smoke and smoke["current"] and not smoke["ok"]:
            flow.post("/deployment/fix", expect_job=True)
        flow.post("/deployment/smoke", expect_job=True)
    smoke = flow.get("/deployment")["smoke"]
    flow.log(f"P6: {smoke['message']}")
    assert smoke["ok"], smoke
    flow.approve("deployment")


def p7_change(flow: Flow) -> None:
    flow.post("/phases/maintenance/start")
    flow.client.post(flow.url("/chat"), json={"text": CHANGE, "view": "maintenance"})
    flow.wait("the change request")
    state = flow.get("/change")
    assert state is not None, "no change plan"
    flow.log(f"P7: {state['kind']}: {state['summary']}")
    steps = [{"action": s["action"], "instruction": s["instruction"]} for s in state["steps"]]
    flow.post("/change/approve-plan", {"steps": steps})
    for _ in range(40):
        state = flow.get("/change")
        if state is None:
            return
        action = state["next"]
        flow.log(f"  next: {action['kind']} {action['text'][:120]}")
        kind = action["kind"]
        if kind == "run":
            flow.post("/change/run-step", expect_job=True)
        elif kind == "wait":
            ws = Workspace.open(NAME)
            for proposal in ws.list_proposals():
                flow.post(f"/proposals/{proposal.id}/accept")
        elif kind == "approve":
            flow.post("/change/approve")
        elif kind == "run_tests":
            flow.post("/change/run-tests", expect_job=True)
        elif kind == "run_smoke":
            flow.post("/change/run-smoke", expect_job=True)
        elif kind == "bug_fix":
            flow.post("/change/bug-fix", expect_job=True)
            for proposal in Workspace.open(NAME).list_proposals():
                flow.post(f"/tests/proposals/{proposal.id}/accept")
        elif kind == "adjust":
            flow.post("/change/adjust")
        elif kind == "finish":
            flow.post("/change/finish")
            return
        else:
            raise AssertionError(f"The change stopped: {action}")
    raise AssertionError("The change didn't finish in 40 actions.")


def test_a_project_from_its_description_to_a_deployment_and_a_change(client):
    flow = Flow(client)
    created = client.post("/api/projects", json={"name": NAME, "description": DESCRIPTION})
    assert created.status_code == 201, created.text
    p1_requirements(flow)
    p2_design(flow)
    p4_code(flow)
    p5_tests(flow)
    p6_deployment(flow)
    p7_change(flow)
    ws = Workspace.open(NAME)
    state = ws.refresh_status()
    assert set(state.artefacts.values()) == {"approved"}, state.artefacts
    assert "C-001" in (ws.root / "CHANGELOG.md").read_text()
    assert "due" in ws.read_requirements().model_dump_json().lower()
