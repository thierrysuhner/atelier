"""Review of PR #25: a finding sent to Fix waits for its fix, and comes back if the fix
came to nothing (the proposal discarded, the change plan discarded or stopped)."""

import json
from types import SimpleNamespace

import pytest

from app.agents import requirements_reviewer, reviewer
from app.core import change as plans
from app.core import fixing
from app.core.workspace import ACCEPTED_LOG, PROPOSALS_DIR, Workspace


@pytest.fixture
def ws(monkeypatch) -> Workspace:
    ws = Workspace.create("fixing")
    open_ids: list[str] = []
    monkeypatch.setattr(
        Workspace, "list_proposals", lambda self: [SimpleNamespace(id=i) for i in open_ids]
    )
    ws.open_ids = open_ids  # the proposals still waiting
    return ws


def _finding(id_, type_="untestable_criterion", elements=("REQ-002-AC1",)):
    return {"id": id_, "severity": "medium", "type": type_, "elements": list(elements),
            "explanation": "x", "suggested_fix": "y"}  # fmt: skip


def _review(ws, *findings):
    path = ws.root / PROPOSALS_DIR / requirements_reviewer.REVIEW_FILE
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({"fingerprint": "f", "summary": "s", "findings": list(findings)}))


def _shown(ws):
    requirements_reviewer.settle_fixes(ws)
    return [f["id"] for f in requirements_reviewer.last_review(ws)["findings"]]


def _accepted(ws, proposal_id):
    with open(ws.root / PROPOSALS_DIR / ACCEPTED_LOG, "a", encoding="utf-8") as log:
        log.write(json.dumps({"proposal": proposal_id, "commit": "abc1234"}) + "\n")


def _fixing(ws, finding_id, **by):
    found = [f for f in requirements_reviewer.last_review(ws)["findings"] if f["id"] == finding_id]
    fixing.remember(ws, "requirements", found, **by)
    requirements_reviewer.drop_findings(ws, [finding_id])


def test_a_finding_waits_for_its_proposal_and_comes_back_if_it_is_discarded(ws):
    _review(ws, _finding("R-1"), _finding("R-2", "missing_rule", ["REQ-003"]))
    ws.open_ids.append("p-1")
    _fixing(ws, "R-2", proposals=["p-1"])
    assert _shown(ws) == ["R-1"]  # the fix is a proposal: out of the list
    ws.open_ids.clear()  # discarded
    assert _shown(ws) == ["R-1", "R-2"]
    assert not (ws.root / PROPOSALS_DIR / fixing.FILE).exists()


def test_a_finding_is_gone_once_its_proposal_is_accepted(ws):
    _review(ws, _finding("R-1"))
    ws.open_ids.append("p-1")
    _fixing(ws, "R-1", proposals=["p-1"])
    ws.open_ids.clear()
    _accepted(ws, "p-1")
    assert _shown(ws) == []
    assert not (ws.root / PROPOSALS_DIR / fixing.FILE).exists()


def _change(ws, request="Fix R-1", status="planned"):
    change = {"id": plans.next_number(ws), "request": request, "kind": "changed_requirement",
              "summary": "Fix", "status": status, "steps": []}  # fmt: skip
    return plans.save(ws, change)


def _logged(ws, change, stopped=False):
    entry = plans.summary_entry(
        ws, {**change, "status": "stopped" if stopped else "done"}, None, None
    )
    plans.write_changelog(ws, entry)
    plans.clear(ws)


@pytest.mark.parametrize(("how", "back"), [("done", False), ("stopped", True), ("discarded", True)])
def test_a_finding_follows_its_change_plan(ws, how, back):
    _review(ws, _finding("R-1"))
    change = _change(ws)
    _fixing(ws, "R-1", change=change)
    assert _shown(ws) == []  # planned: out of the list
    if how == "discarded":
        plans.clear(ws)
    else:
        _logged(ws, change, stopped=how == "stopped")
    assert _shown(ws) == (["R-1"] if back else [])


def test_another_change_with_the_same_number_isnt_the_fix(ws):
    """A discarded plan's number is given again: the request tells them apart."""
    _review(ws, _finding("R-1"))
    change = _change(ws)
    _fixing(ws, "R-1", change=change)
    plans.clear(ws)
    _change(ws, request="Something else")
    assert _shown(ws) == ["R-1"]


def test_a_finding_back_after_a_new_review_isnt_doubled_and_keeps_a_free_id(ws):
    _review(ws, _finding("R-1"))
    ws.open_ids.append("p-1")
    _fixing(ws, "R-1", proposals=["p-1"])
    ws.open_ids.clear()
    # a new review meanwhile: the same finding again (as R-1), and another one as R-1
    _review(ws, _finding("R-1"))
    assert _shown(ws) == ["R-1"]
    ws.open_ids.append("p-2")
    _fixing(ws, "R-1", proposals=["p-2"])
    _review(ws, _finding("R-1", "missing_rule", ["REQ-009"]))
    ws.open_ids.clear()
    requirements_reviewer.settle_fixes(ws)
    found = requirements_reviewer.last_review(ws)["findings"]
    assert [(f["id"], f["type"]) for f in found] == [
        ("R-1", "missing_rule"),
        ("R-2", "untestable_criterion"),
    ]


def test_an_ignored_finding_doesnt_come_back(ws):
    _review(ws, _finding("R-1"), _finding("R-2", "missing_rule", ["REQ-003"]))
    ws.open_ids.append("p-1")
    _fixing(ws, "R-1", proposals=["p-1"])
    # a later review found it again, and it was ignored there
    _review(ws, _finding("R-3"), _finding("R-2", "missing_rule", ["REQ-003"]))
    requirements_reviewer.ignore_finding(ws, "R-3", "fine as it is")
    ws.open_ids.clear()
    assert _shown(ws) == ["R-2"]


def test_the_design_reviewer_brings_a_finding_back_too(ws):
    findings = [{"id": "F-9", "severity": "high", "type": "missing_relation",
                 "elements": ["class:Loan"], "explanation": "x", "suggested_fix": "y"}]  # fmt: skip
    path = ws.root / PROPOSALS_DIR / "review.json"
    path.write_text(json.dumps({"fingerprint": "f", "summary": "s", "findings": findings}))
    ws.open_ids.append("p-1")
    fixing.remember(ws, "design", findings, proposals=["p-1"])
    reviewer.drop_finding(ws, "F-9")
    reviewer.settle_fixes(ws)
    assert reviewer.current_review(ws)["findings"] == []
    ws.open_ids.clear()
    reviewer.settle_fixes(ws)
    assert [f["id"] for f in reviewer.current_review(ws)["findings"]] == ["F-9"]


def test_both_fix_jobs_remember_the_findings_they_send_to_a_proposal(ws, monkeypatch):
    import asyncio

    from app.agents import architect
    from app.agents import requirements as analyst
    from app.core.chat import Reply

    # the Design Reviewer's "Fix": the Architect proposes the fix
    findings = [{"id": "F-9", "severity": "high", "type": "missing_relation",
                 "elements": ["class:Loan"], "explanation": "x", "suggested_fix": "y"}]  # fmt: skip
    (ws.root / PROPOSALS_DIR / "review.json").write_text(
        json.dumps({"fingerprint": "f", "summary": "s", "findings": findings})
    )

    async def run_architect(ws_, progress, **kwargs):
        ws.open_ids.append("design-1")
        return Reply("Architect", "Proposed.")

    monkeypatch.setattr(architect, "run_architect", run_architect)
    asyncio.run(architect.fix_job(ws, ["F-9"])(lambda t: None))
    assert reviewer.current_review(ws)["findings"] == []
    ws.open_ids.remove("design-1")  # discarded
    reviewer.settle_fixes(ws)
    assert [f["id"] for f in reviewer.current_review(ws)["findings"]] == ["F-9"]

    # the Requirements Reviewer's "Fix": the analyst proposes it
    _review(ws, _finding("R-1"))

    def analyst_job(ws_, announcement, developer_message=None, **kwargs):
        def run(progress):
            ws.open_ids.append("requirements-1")
            return Reply("Requirements Analyst", "Proposed.")

        return run

    monkeypatch.setattr(analyst, "analyst_job", analyst_job)
    asyncio.run(requirements_reviewer.fix_job(ws, ["R-1"], after_design=False)(lambda t: None))
    assert _shown(ws) == []
    ws.open_ids.remove("requirements-1")
    assert _shown(ws) == ["R-1"]
