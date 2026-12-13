"""Step 62: the Requirements Reviewer, a review like one of a pull request (fake model)."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from app.agents import requirements_reviewer as reviewer
from app.core.phases import PhaseController
from app.core.workspace import Workspace
from tests.test_contradictions import doc
from tests.test_llm import managed
from tests.test_llm_openrouter import ScriptedProvider, answer
from tests.test_requirements_agent import MODEL

ROOMS = doc(
    ("REQ-001", "A student books a room for a start and an end time.", ["Then it is saved."]),
    ("REQ-002", "A booking lasts at most 2 hours.",
     ["Given a booking of 3 hours, when it is saved, then an error message is shown."]),
    ("REQ-003", "A student cancels a booking.", ["Then the booking is gone."]),
)  # fmt: skip


@pytest.fixture
def rooms(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    ws = Workspace.create("rooms", description="Students book study rooms.")
    ws.write_requirements(ROOMS, author="developer", message="Requirements")
    return ws


def finding(type="untestable_criterion", severity="medium", elements=("REQ-002-AC1",), why=""):
    return {
        "id": "R-9",
        "type": type,
        "severity": severity,
        "elements": list(elements),
        "explanation": why or "It doesn't say which error message.",
        "suggested_fix": "Then 'A booking lasts at most 2 hours.' is shown.",
    }


def reviewed(ws, *answers):
    fake = ScriptedProvider(
        {MODEL: [answer(json.dumps({"summary": "Mostly clear and testable.", "findings": a}))
                 for a in answers]}
    )  # fmt: skip
    reply = asyncio.run(reviewer.review(ws, lambda text: None, provider=managed(fake, ws.root)))
    return reply, fake


def prompt_of(fake, call=0) -> str:
    return json.dumps(fake.models[MODEL].inputs[call], ensure_ascii=False)


def test_findings_name_real_requirements_and_come_most_severe_first(rooms):
    reply, fake = reviewed(
        rooms,
        [
            finding(severity="low"),
            finding("missing_rule", "high", ["REQ-003", "REQ-099"], "Anyone may cancel."),
            finding("other", "high", ["REQ-098"]),  # names nothing that exists
        ],
        [
            finding(severity="low"),
            finding("missing_rule", "high", ["REQ-003"], "Anyone may cancel."),
        ],
    )
    assert "REQ-098, REQ-099 don\x27t exist" in prompt_of(fake, 1)  # sent back once
    found = reviewer.last_review(rooms)["findings"]
    assert [(f["id"], f["type"], f["elements"]) for f in found] == [
        ("R-1", "missing_rule", ["REQ-003"]),
        ("R-2", "untestable_criterion", ["REQ-002-AC1"]),
    ]
    assert "R-1 [high, missing rule] (REQ-003): Anyone may cancel." in reply.text


def test_the_reviewer_reads_the_description_and_what_is_known_already(rooms):
    _, fake = reviewed(rooms, [])
    prompt = prompt_of(fake)
    assert "Students book study rooms." in prompt
    assert "REQ-002-AC1" in prompt and "FOUND BY THE QUALITY CHECK" in prompt
    assert "CONFLICTS AND OVERLAPS ALREADY KNOWN" in prompt
    # The same input gives the same prompt, so recorded answers can be replayed.
    assert reviewer.build_input(rooms, ROOMS) == reviewer.build_input(rooms, ROOMS)


def test_at_most_ten_findings(rooms):
    many = [finding(elements=[f"REQ-00{n % 3 + 1}"], why=f"Gap {n}.") for n in range(14)]
    reviewed(rooms, many)
    assert len(reviewer.last_review(rooms)["findings"]) == reviewer.MAX_FINDINGS


def test_ignored_findings_stay_ignored_and_the_review_never_blocks(rooms):
    reviewed(rooms, [finding()])
    reviewer.ignore_finding(rooms, "R-1", "Our UI shows the check's text anyway.")
    assert reviewer.last_review(rooms)["findings"] == []
    PhaseController(rooms).approve("requirements")  # findings are comments, not a gate
    assert rooms.load_state().artefacts["requirements"] == "approved"
    _, fake = reviewed(rooms, [finding()])
    assert reviewer.last_review(rooms)["findings"] == []  # not reported again
    assert "(reason: Our UI shows the check's text anyway.)" in prompt_of(fake)


def test_a_fix_goes_to_the_analyst_and_drops_the_findings_once_there_is_a_proposal(
    rooms, monkeypatch
):
    from app.agents import requirements as analyst
    from app.core.chat import Reply

    reviewed(rooms, [finding(), finding("missing_rule", "high", ["REQ-003"])])
    asked: list[str] = []
    proposals: list[list[str]] = [[], []]  # the analyst only asks back: no proposal

    def analyst_job(ws, announcement, developer_message=None, **kwargs):
        asked.append(developer_message)
        return lambda progress: Reply("Requirements Analyst", "Which message?")

    monkeypatch.setattr(analyst, "analyst_job", analyst_job)
    monkeypatch.setattr(
        Workspace, "list_proposals", lambda self: [SimpleNamespace(id=i) for i in proposals.pop(0)]
    )
    asyncio.run(reviewer.fix_job(rooms, ["R-2"], after_design=False)(lambda t: None))
    assert "Fix these findings of the Requirements Reviewer" in asked[0]
    assert "R-2 [medium, untestable criterion] (REQ-002-AC1)" in asked[0]
    assert "R-1" not in asked[0]
    assert len(reviewer.last_review(rooms)["findings"]) == 2  # nothing fixed yet

    proposals.extend([[], ["requirements-1"]])  # now it proposes the change
    asyncio.run(reviewer.fix_job(rooms, ["R-2"], after_design=False)(lambda t: None))
    assert [f["id"] for f in reviewer.last_review(rooms)["findings"]] == ["R-1"]


def test_the_review_shows_as_outdated_after_the_requirements_change(rooms):
    from app.services import requirements as service

    reviewed(rooms, [finding()])
    assert service.state(rooms)["findings_review"]["outdated"] is False
    changed = ROOMS.model_copy(deep=True)
    changed.requirements[1].acceptance_criteria[0].text = "Then 'At most 2 hours.' is shown."
    rooms.write_requirements(changed, author="developer", message="Edit")
    review = service.state(rooms)["findings_review"]
    assert review["outdated"] is True and review["findings"]  # still there, to fix or ignore


def test_the_design_reviewer_also_looks_for_too_much_design_and_missing_relations():
    from app.agents import reviewer as design_reviewer

    for kind in ("unneeded_element", "missing_relation"):
        assert kind in design_reviewer.INSTRUCTIONS
        design_reviewer.ReviewFinding(
            id="F-1", type=kind, severity="medium", elements=["class:IClock"],
            explanation="No component provides or calls it.", suggested_fix="Remove it.",
        )  # fmt: skip
