"""P5: running the tests, results by use case, explaining and fixing failures, accepting
failures and gaps, and the injected-bug demo (step 14)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.agents import bug_fixer, test_engineer
from app.api.deps import (
    ApiError,
    answer,
    answer_with,
    busy,
    project,
    proposal,
    refuse_while_busy,
    submit,
)
from app.services import escalation
from app.services import testing as service

router = APIRouter(tags=["P5 tests"])


class Explain(BaseModel):
    test: str = Field(description="file::name of a failing test")


class Acceptance(BaseModel):
    reason: str


@router.get("/projects/{name}/tests")
def state(name: str) -> dict[str, Any] | None:
    return service.state(project(name))


@router.post("/projects/{name}/tests/write", status_code=202)
def write(name: str) -> dict[str, Any]:
    ws = project(name)
    current = service.state(ws)
    if not current or not current["can_write"]:
        raise ApiError(409, (current or {}).get("blocked") or "The tests can't be written now.")
    return answer(job=submit(ws, service.write_job(ws)))


@router.post("/projects/{name}/tests/run", status_code=202)
def run(name: str) -> dict[str, Any]:
    ws = project(name)
    if not ws.files_of("tests"):
        raise ApiError(409, "There are no tests to run yet.")
    return answer(job=submit(ws, service.run_job(ws)))


@router.post("/projects/{name}/tests/explain", status_code=202)
def explain(name: str, body: Explain) -> dict[str, Any]:
    """ "Explain & propose fix": the Bug Fixer looks at one failing test."""
    ws = project(name)
    current = service.state(ws) or {}
    if current.get("fix_refusal"):
        raise ApiError(409, current["fix_refusal"])
    failing = {f["key"] for f in (current.get("run") or {}).get("failures", [])}
    if body.test not in failing:
        raise ApiError(409, f"{body.test} isn't failing in the current run.")
    return answer(job=submit(ws, service.explain_fix_job(ws, body.test)))


@router.post("/projects/{name}/tests/fix-all", status_code=202)
def fix_all(name: str) -> dict[str, Any]:
    """Every failing test, one after the other; each fix that passes is applied."""
    ws = project(name)
    current = service.state(ws) or {}
    if current.get("fix_refusal"):
        raise ApiError(409, current["fix_refusal"])
    if not (current.get("run") or {}).get("failures"):
        raise ApiError(409, "No test is failing in the current run.")
    return answer(job=submit(ws, service.fix_all_job(ws)))


@router.post("/projects/{name}/tests/accept")
def accept(name: str, body: Acceptance) -> dict[str, Any]:
    """Accept the current failures and coverage gaps, with a reason."""
    ws = project(name)
    refuse_while_busy(ws)
    if not (service.state(ws) or {}).get("accept"):
        raise ApiError(409, "Run the tests first: only a current run's failures can be accepted.")
    return answer(service.accept(ws, body.reason))


@router.delete("/projects/{name}/tests/accepted-gaps/{element}")
def take_back(name: str, element: str) -> dict[str, Any]:
    """Take back an accepted gap: it needs a test again."""
    ws = project(name)
    refuse_while_busy(ws)
    return answer(service.take_back_gap(ws, element))


@router.post("/projects/{name}/tests/inject-bug", status_code=202)
def inject_bug(name: str) -> dict[str, Any]:
    """Shows that the tests catch bugs (C7). It needs all tests to pass first."""
    ws = project(name)
    current = service.state(ws) or {}
    if current.get("fix_refusal"):
        raise ApiError(409, current["fix_refusal"])
    if not current.get("can_inject"):
        raise ApiError(409, "All tests must pass in a current run first (and no bug injected).")
    return answer(job=submit(ws, service.inject_bug_job(ws)))


@router.post("/projects/{name}/tests/undo-bug")
def undo_bug(name: str) -> dict[str, Any]:
    ws = project(name)
    refuse_while_busy(ws)
    notices, job = service.undo_bug(ws)
    return answer_with(ws, notices, job)


# ---------------------------------------------------------------- mutation testing (step 35)


@router.post("/projects/{name}/tests/mutation/run", status_code=202)
def mutation_run(name: str) -> dict[str, Any]:
    """Runs the mutants (no AI): how many small changes to the code the tests notice."""
    ws = project(name)
    if not ws.files_of("tests"):
        raise ApiError(409, "There are no tests to measure yet.")
    current = (service.state(ws) or {}).get("mutation") or {}
    if not current.get("can_run"):
        raise ApiError(409, current.get("refusal") or current.get("note") or "Not available.")
    return answer(job=submit(ws, service.mutation_job(ws)))


def _current_run(name: str, flag: str):
    ws = project(name)
    current = ((service.state(ws) or {}).get("mutation") or {}).get("run") or {}
    if not current.get("current"):
        raise ApiError(409, "Run the mutants again: the code or the tests changed since.")
    if not current.get(flag):
        raise ApiError(409, "That can't be done now.")
    return ws


def _current_mutant(name: str, mutant_id: str, flag: str):
    ws = _current_run(name, flag)
    found = service.mutation.find(ws, mutant_id)
    if found is None:
        raise ApiError(404, f"{mutant_id} isn't in the current mutation run.")
    return ws, found


@router.post("/projects/{name}/tests/mutation/write-tests", status_code=202)
def mutation_write_tests(name: str) -> dict[str, Any]:
    """The Test Engineer writes tests for all surviving mutants at once (one proposal)."""
    ws = _current_run(name, "can_write_test")
    survived = [
        m for m in service.mutation.mutants_of(service.mutation.last_run(ws))
        if m.status == "survived"
    ]  # fmt: skip
    if not survived:
        raise ApiError(409, "No mutant survived: the tests notice every change.")
    return answer(job=submit(ws, service.mutants_test_job(ws, survived)))


@router.post("/projects/{name}/tests/mutation/{mutant_id}/write-test", status_code=202)
def mutation_write_test(name: str, mutant_id: str) -> dict[str, Any]:
    """The Test Engineer writes a test that catches a surviving mutant (a proposal)."""
    ws, found = _current_mutant(name, mutant_id, "can_write_test")
    if found.status != "survived":
        raise ApiError(409, f"{mutant_id} didn't survive: the tests already catch it.")
    return answer(job=submit(ws, service.mutant_test_job(ws, found)))


@router.post("/projects/{name}/tests/mutation/{mutant_id}/inject", status_code=202)
def mutation_inject(name: str, mutant_id: str) -> dict[str, Any]:
    """Proposes a caught mutant as the injected bug (the demo of step 14, without a model)."""
    ws, found = _current_mutant(name, mutant_id, "can_inject")
    if found.status not in service.mutation.CAUGHT:
        raise ApiError(409, f"{mutant_id} wasn't caught by the tests.")
    return answer(job=submit(ws, service.inject_mutant_job(ws, mutant_id)))


@router.post("/projects/{name}/tests/proposals/{proposal_id}/accept")
def accept_task(name: str, proposal_id: str) -> dict[str, Any]:
    """Accept the Bug Fixer's fix or a proposed bug; the tests run again."""
    ws = project(name)
    refuse_while_busy(ws)
    found = proposal(ws, proposal_id)
    if not bug_fixer.proposal_task(ws, found.id):
        raise ApiError(404, "This isn't a fix or a proposed bug.")
    notices, job = service.accept_task(ws, found)
    return answer_with(ws, notices, job)


# ---------------------------------------------------------------- system tests (step 28)


class SystemWrite(BaseModel):
    message: str | None = None
    fix: bool = False  # fix the failing system tests of the current run
    browser: bool = False  # browser tests (step 39) instead of system tests


@router.get("/projects/{name}/fix-log")
def fix_log(name: str) -> list[dict[str, Any]]:
    """Step 42: failing tests on the escalation ladder, with what was tried."""
    return escalation.problems(project(name))


@router.get("/projects/{name}/system-tests")
def system_state(name: str) -> dict[str, Any] | None:
    ws = project(name)
    return service.system_state(ws, busy(ws))


@router.post("/projects/{name}/system-tests/write", status_code=202)
def system_write(name: str, body: SystemWrite | None = None) -> dict[str, Any]:
    """The Test Engineer writes system tests (from P5 on, from the routes)."""
    ws = project(name)
    refuse_while_busy(ws)
    current = service.system_state(ws) or {}
    if body and body.browser:
        if not current.get("can_write_browser"):
            refusal = test_engineer.browser_refusal(ws) or current.get("in_change")
            raise ApiError(409, refusal or "Browser tests can't be written now.")
        return answer(job=submit(ws, service.system_write_job(ws, body.message, browser=True)))
    if not current.get("can_write"):
        raise ApiError(409, current.get("blocked") or "System tests can't be written now.")
    if body and body.fix:
        if not current.get("fixable"):
            raise ApiError(409, "No system test fails in a current run.")
        return answer(job=submit(ws, service.system_fix_job(ws)))
    return answer(job=submit(ws, service.system_write_job(ws, body.message if body else None)))


@router.post("/projects/{name}/system-tests/run", status_code=202)
def system_run(name: str) -> dict[str, Any]:
    """Starts the deployment and runs tests/system against it (no AI)."""
    ws = project(name)
    current = service.system_state(ws) or {}
    if not current.get("count"):
        raise ApiError(409, "There are no system tests yet.")
    if not current.get("can_run"):
        raise ApiError(409, "System tests run against the deployment: write it first (P6).")
    return answer(job=submit(ws, service.system_run_job(ws)))


@router.post("/projects/{name}/system-tests/accept")
def system_accept(name: str, body: Acceptance) -> dict[str, Any]:
    ws = project(name)
    refuse_while_busy(ws)
    if not (service.system_state(ws) or {}).get("open"):
        raise ApiError(409, "Run the system tests first: only a current run can be accepted.")
    return answer(service.system_accept(ws, body.reason))
