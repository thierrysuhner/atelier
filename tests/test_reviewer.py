"""Step 10: the Design Reviewer and the Architect <-> Reviewer loop (fake model)."""

import asyncio
import json

import pytest

from app.agents import architect, reviewer
from app.core.chat import read_events
from app.core.design_diff import design_diff
from app.core.diagram_check import check
from app.core.phases import PhaseController
from app.core.schemas import Attribute
from app.core.workspace import DESIGN_FILE
from app.tools.example import create
from tests.test_architect import (  # noqa: F401 (fixture)
    _remember_prompts,
    prompts,
    result,
)
from tests.test_llm import managed
from tests.test_llm_openrouter import ScriptedProvider, answer
from tests.test_requirements_agent import MODEL


@pytest.fixture
def library(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    return create("library")  # approved requirements, design (draft) + decisions


def finding(type="unclear_responsibility", severity="medium", elements=("class:Loan",)):
    return {
        "id": "F-9",
        "type": type,
        "severity": severity,
        "elements": list(elements),
        "explanation": "Loan holds data but nothing owns its rules.",
        "suggested_fix": "Move the fee rule to Loan.",
    }


def review_answer(*findings, summary="The design mostly fits the requirements.") -> str:
    return json.dumps({"summary": summary, "findings": list(findings)})


def scripted(answers, tmp_path):
    fake = ScriptedProvider({MODEL: [answer(a) for a in answers]})
    return fake, managed(fake, tmp_path)


def do_review(ws, answers, tmp_path, design=None):
    fake, provider = scripted(answers, tmp_path)
    found = asyncio.run(
        reviewer.review(
            ws, design or ws.read_design(), ws.read_decisions(), lambda t: None, provider=provider
        )
    )
    return found, fake


# ---------------------------------------------------------------- the review


def test_a_must_requirement_without_use_case_is_always_reported(library, tmp_path):
    """Plan test: a model with a must requirement removed from all use cases ->
    uncovered_requirement with that ID (even if the model overlooked it)."""
    design = library.read_design()
    design.use_cases[2].requirement_ids = []  # REQ-003 (must) no longer covered
    found, fake = do_review(library, [review_answer()], tmp_path, design)
    uncovered = [f for f in found.findings if f.type == "uncovered_requirement"]
    assert uncovered[0].elements == ["REQ-003"] and uncovered[0].severity == "high"
    prompt = prompts(fake)[0]
    assert "PROBLEM: REQ-003 (must) is covered by no use case." in prompt  # in its input
    assert "REQ-003 is not covered by any use case." in prompt  # coverage


def test_findings_are_numbered_most_severe_first(library, tmp_path):
    found, _ = do_review(
        library,
        [review_answer(finding(severity="low"), finding("missing_class", "high", ["REQ-004"]))],
        tmp_path,
    )
    assert [(f.id, f.severity) for f in found.findings] == [("F-1", "high"), ("F-2", "low")]
    assert any(
        "Reviewed the design: 2 finding(s), 1 high" in e["action"]
        for e in read_events(library.root)
    )


def test_findings_must_name_existing_elements(library, tmp_path):
    """Unknown names are dropped (not sent back: that tripled the review time), and a
    finding that names nothing that exists is dropped."""
    found, fake = do_review(
        library,
        [
            review_answer(
                finding(elements=["class:Ghost", "class:Loan", "Book.on_loan"]),
                finding(elements=["class:Ghost"]),
            )
        ],
        tmp_path,
    )
    assert fake.models[MODEL].calls == 1
    assert [f.elements for f in found.findings] == [["class:Loan", "Book.on_loan"]]


def test_projects_with_sign_in_or_roles_get_the_access_checklist(library):
    # Karla's large project (K5): the login lived in one module-level variable and nobody
    # could create the first admin; 27 requirements and 3 review rounds missed both.
    def review_input():
        return reviewer.build_input(
            library, library.read_requirements(), library.read_design(), library.read_decisions()
        )

    assert "ACCESS CHECKLIST" not in review_input()  # the library has no sign-in
    negated = (
        "Single local user, no login.",
        "It runs without a user account.",
        "It offers no\n      registration, sign-in, or user accounts.",  # the flow's to-do list
    )
    for text in negated:
        assert not reviewer.has_access_control(text, "")
    assert reviewer.has_access_control("No guest may delete; the admin logs in.", "")
    assert reviewer.has_access_control("Nobody registers, but the admin has a password.", "")
    # Found in the 2026-12-10 run: the API keys of a REST API were stored as plain text,
    # and the review (without this checklist) didn't mention it.
    assert reviewer.has_access_control("Each client sends its API key in a header.", "")
    assert "stored only as a hash" in reviewer.ACCESS_CHECKLIST
    requirements = library.read_requirements()
    requirements.requirements[0].description += " Only the admin, who logs in, may do this."
    library.write_requirements(requirements, author="environment")
    text = review_input()
    assert "ACCESS CHECKLIST" in text and "how does the first admin come to exist" in text
    assert "never in one variable the whole program shares" in text
    assert text.index("ACCESS CHECKLIST") < text.index("YOUR TASK")


def test_the_reviewer_sees_the_contract_and_where_it_no_longer_fits(library):
    # Karla's medium project (K2): a fix changed the design, the contract stayed old, and
    # the re-review found nothing.
    from tests.test_api_contract import ENDPOINTS, with_contract

    design = with_contract([e for e in ENDPOINTS if e["id"] != "API-05"])
    text = reviewer.build_input(
        library, library.read_requirements(), design, library.read_decisions()
    )
    assert '"path": "/loans"' in text  # the contract is part of the design it reviews
    assert (
        "warning: SC-02: Member calls LibraryController.return_book, but no endpoint leads "
        "to it: the contract may be out of date"
    ) in text


def test_the_reviewer_only_reads(library):
    tools = reviewer._tools(library.read_design(), library.read_requirements())
    assert {t.name for t in tools} == {"check_design", "coverage"}
    assert "design" not in reviewer.ReviewResult.model_fields


def test_ignored_findings_stay_ignored_and_dont_touch_the_design(library, tmp_path):
    PhaseController(library).approve("design")
    found, _ = do_review(library, [review_answer(finding())], tmp_path)
    reviewer.save_current_review(library, library.read_design(), found)
    reviewer.ignore_finding(library, "F-1", "Loan is fine as a record.")
    assert reviewer.current_review(library)["findings"] == []
    assert reviewer.ignored_findings(library)[0]["reason"] == "Loan is fine as a record."
    assert library.load_state().artefacts["design"] == "approved"  # not a design change
    assert library.hand_edits() == []
    again, fake = do_review(library, [review_answer(finding())], tmp_path)
    assert again.findings == []  # the same finding isn't reported again
    assert "(reason: Loan is fine as a record.)" in prompts(fake)[0]


# ---------------------------------------------------------------- the loop


def change(ws, **edits) -> dict:
    data = {
        "design": ws.read_design().model_dump(by_alias=True, mode="json", exclude_none=True),
        "decisions": [d.model_dump(mode="json") for d in ws.read_decisions().decisions],
        "renames": [],
        "deletions": [],
    }
    for key, value in edits.items():
        data[key] = value
    return data


def with_isbn(ws, also=None) -> dict:
    data = change(ws)
    data["design"]["classes"][4]["attributes"].append({"name": "isbn", "type": "str"})
    if also:
        also(data)
    return data


def run_change(ws, answers, tmp_path, **kwargs):
    fake, provider = scripted(answers, tmp_path)
    reply = asyncio.run(
        architect.run_architect(
            ws,
            lambda t: None,
            developer_message=kwargs.pop("message", "Books need an ISBN"),
            provider=provider,
            use_mcp=False,
            **kwargs,
        )
    )
    return reply, fake


def test_every_change_is_reviewed_and_the_findings_kept_with_the_proposal(library, tmp_path):
    reply, _ = run_change(
        library,
        [
            result("Added.", draft=with_isbn(library)),
            review_answer(finding(elements=["class:Book"])),
        ],
        tmp_path,
    )
    proposal = library.list_proposals()[0]
    review = reviewer.proposal_review(library, proposal.id)
    assert review["request"] == "Books need an ISBN" and review["rounds"] == 0
    assert [f["id"] for f in review["findings"]] == ["F-1"]
    assert "The Design Reviewer checked it: 1 finding(s) (0 high)" in reply.text


def test_after_accepting_a_proposal_its_open_findings_stay_in_the_design_tab(library, tmp_path):
    """Found in the physio-practice test: after Accept the remaining findings were gone."""
    from app.services import artefacts, design

    earlier = [
        finding("missing_class", "high", ["class:Book"]),
        finding(),
        finding(elements=["class:Gone"]),
    ]
    reviewer.save_current_review(
        library,
        library.read_design(),
        reviewer.ReviewResult(
            summary="Earlier review.", findings=[reviewer.ReviewFinding(**f) for f in earlier]
        ),
    )

    def loan_note(data):  # the change touches Loan too, so a medium finding there counts
        data["design"]["classes"][6]["attributes"].append({"name": "note", "type": "str"})

    run_change(
        library,
        [
            result("Added.", draft=with_isbn(library, also=loan_note)),
            review_answer(finding(), finding(severity="low", elements=["class:Book"])),
        ],
        tmp_path,
    )
    proposal = library.list_proposals()[0]
    notices, _ = artefacts.accept(library, "design", proposal)
    assert notices[0].kind == "success"
    state = design.review_state(library)
    # Review of PR #10: merged with the design's earlier findings, not overwritten; the one
    # about Loan is the proposal's, and one about an element that doesn't exist is dropped.
    assert [(f["id"], f["severity"], f["elements"]) for f in state["findings"]] == [
        ("F-1", "high", ["class:Book"]), ("F-2", "medium", ["class:Loan"])
    ]  # fmt: skip
    assert not state["outdated"]
    # Re-review of PR #10: the proposal's review didn't find the earlier one again, so the
    # change may have fixed it; the review is current, so the finding says so itself.
    book, loan = state["findings"]
    assert book["explanation"].endswith(reviewer.EARLIER_NOTE)
    assert not loan["explanation"].endswith(reviewer.EARLIER_NOTE)


def test_serious_findings_go_back_to_the_architect(library, tmp_path):
    def contract(data):
        data["design"]["classes"][4]["methods"] = [
            {"name": "describe", "returns": "str", "description": "Title and author."}
        ]

    reply, fake = run_change(
        library,
        [
            result("Added.", draft=with_isbn(library)),
            review_answer(finding("missing_class", "high", ["class:Book"])),
            result("Added, with describe().", draft=with_isbn(library, contract)),
            review_answer(),
        ],
        tmp_path,
    )
    assert (
        "THE DESIGN REVIEWER FOUND:\n- F-1 [high, missing_class] (class:Book)" in prompts(fake)[2]
    )
    assert "unless a fix would undo what the developer asked for" in prompts(fake)[2]
    proposal = library.list_proposals()[0]
    assert reviewer.proposal_review(library, proposal.id)["rounds"] == 1
    assert "after 1 round(s) of fixes: no findings" in reply.text
    actions = [e["action"] for e in read_events(library.root)]
    assert any("Fixing 1 finding(s) of the Design Reviewer (round 1)" in a for a in actions)


def test_at_most_two_automatic_rounds(library, tmp_path):
    high = review_answer(finding(severity="high"))
    draft = result("Added.", draft=with_isbn(library))
    reply, fake = run_change(library, [draft, high, draft, high, draft, high], tmp_path)
    assert fake.models[MODEL].calls == 6  # 3 answers of the Architect, 3 reviews
    proposal = library.list_proposals()[0]
    review = reviewer.proposal_review(library, proposal.id)
    assert review["rounds"] == 2 and review["findings"][0]["severity"] == "high"
    assert "after 2 round(s) of fixes: 1 finding(s) (1 high)" in reply.text


def test_deleting_a_use_case_is_reported_then_fix_resolves_it(library, tmp_path):
    """Plan: deleting a use case by comment makes the Reviewer report an uncovered
    requirement; Fix resolves it (check() passes)."""
    without = change(library, deletions=["UC-04", "SC-02"])
    without["design"]["use_cases"] = [
        u for u in without["design"]["use_cases"] if u["id"] != "UC-04"
    ]
    without["design"]["scenarios"] = [
        s for s in without["design"]["scenarios"] if s["use_case_id"] != "UC-04"
    ]
    for cls in without["design"]["classes"]:
        cls["use_case_ids"] = [u for u in cls["use_case_ids"] if u != "UC-04"]
    keep = "Kept the deletion: the developer asked for it."
    run_change(
        library,
        [
            result("Removed UC-04.", draft=without),
            review_answer(),
            result(keep, draft=without),
            review_answer(),
            result(keep, draft=without),
            review_answer(),
        ],  # fmt: skip
        tmp_path,
        message="Remove the use case Return book",
    )
    proposal = library.list_proposals()[0]
    findings = reviewer.proposal_review(library, proposal.id)["findings"]
    uncovered = [f for f in findings if f["type"] == "uncovered_requirement"]
    assert any(f["elements"] == ["REQ-004"] for f in uncovered)

    # Fix: REQ-004 moves to the use case Borrow book; the new proposal replaces the old.
    fixed = json.loads(json.dumps(without))
    fixed["design"]["use_cases"][2]["requirement_ids"].append("REQ-004")
    fake, provider = scripted(
        [result("Return book is back.", draft=fixed), review_answer()], tmp_path
    )
    job = architect.fix_job(library, [uncovered[0]["id"]], proposal.id)
    import app.core.llm as llm

    original = llm._default_provider
    llm._default_provider = provider
    try:
        asyncio.run(job(lambda t: None))
    finally:
        llm._default_provider = original
    prompt = prompts(fake)[0]
    assert "THE DEVELOPER ASKED YOU TO FIX THESE FINDINGS" in prompt and "REQ-004" in prompt
    assert "YOUR PREVIOUS PROPOSAL FOR THIS REQUEST" in prompt
    assert "Remove the use case Return book" in prompt  # the original request
    proposals = library.list_proposals()
    assert len(proposals) == 1 and proposals[0].id != proposal.id  # replaced
    new = library.proposal_result(proposals[0].id, DESIGN_FILE)
    assert [p for p in check(new, library.read_requirements()) if p.blocking] == []


def test_first_drafts_and_questions_are_not_reviewed(tmp_path, monkeypatch):
    from tests.test_architect import approved_project, draft

    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    ws = approved_project("fresh", language_in_requirements=True)
    reply, fake = run_change(ws, [result("Design.", draft=draft())], tmp_path, message=None)
    assert fake.models[MODEL].calls == 1 and ws.read_design() is not None


def test_a_fix_that_undoes_the_whole_change_removes_the_old_proposal(library, tmp_path):
    run_change(
        library,
        [
            result("Added.", draft=with_isbn(library)),
            review_answer(finding(elements=["class:Book"])),
        ],
        tmp_path,
    )
    proposal = library.list_proposals()[0]
    fake, provider = scripted([result("Without it.", draft=change(library))], tmp_path)
    import app.core.llm as llm

    original, llm._default_provider = llm._default_provider, provider
    try:
        reply = asyncio.run(architect.fix_job(library, ["F-1"], proposal.id)(lambda t: None))
    finally:
        llm._default_provider = original
    assert "nothing is left to change" in reply.text and library.list_proposals() == []


def test_a_review_that_cant_finish_still_shows_the_design_check(library, tmp_path, monkeypatch):
    from agents.exceptions import MaxTurnsExceeded

    async def out_of_steps(*args, **kwargs):
        raise MaxTurnsExceeded("Max turns (8) exceeded")

    monkeypatch.setattr(reviewer, "run_agent", out_of_steps)
    design = library.read_design()
    design.use_cases[2].requirement_ids = []
    found = asyncio.run(reviewer.review(library, design, library.read_decisions(), lambda t: None))
    assert "couldn't finish" in found.summary
    assert any(f.elements == ["REQ-003"] for f in found.findings)  # from the design check


def test_the_reviewers_tools_switch_off_after_three_calls(library):
    tools = reviewer._tools(library.read_design(), library.read_requirements())
    from agents.tool_context import ToolContext

    context = ToolContext(context=None, tool_name="t", tool_call_id="1", tool_arguments="{}")
    for _ in range(reviewer.MAX_TOOL_CALLS):
        asyncio.run(tools[0].on_invoke_tool(context, "{}"))
    assert not any(t.is_enabled() for t in tools)


def test_the_review_of_a_change_reports_no_new_low_findings(library, tmp_path):
    """Karla's KS8: each "Fix all" round brought two new low findings, so it never ended.
    High ones anywhere, medium ones in what the change touched, no new low ones."""
    reply, _ = run_change(
        library,
        [
            result("Added.", draft=with_isbn(library)),
            review_answer(  # a high one would go back to the Architect: tested above
                finding(elements=["class:Book"]),
                finding(elements=["class:Member"]),
                finding(severity="low", elements=["class:Book"]),
            ),
        ],
        tmp_path,
    )
    review = reviewer.proposal_review(library, library.list_proposals()[0].id)
    assert [(f["severity"], f["elements"]) for f in review["findings"]] == [
        ("medium", ["class:Book"])
    ]
    high = reviewer.ReviewFinding(**finding("missing_class", "high", ["REQ-004"]))
    assert reviewer.in_scope_of_change(high, {"Book"})
    assert any(
        "2 low or outside the change left out" in e["action"] for e in read_events(library.root)
    )
    changed = design_diff(library.read_design(), library.read_design())
    assert reviewer.touched_elements(changed) == set()


def test_medium_findings_go_to_the_developer_not_back_to_the_architect(library, tmp_path):
    _, fake = run_change(
        library,
        [
            result("Added.", draft=with_isbn(library)),
            review_answer(finding(elements=["class:Book"])),
        ],
        tmp_path,
    )
    assert fake.models[MODEL].calls == 2  # no automatic round
    review = reviewer.proposal_review(library, library.list_proposals()[0].id)
    assert review["rounds"] == 0 and review["findings"][0]["severity"] == "medium"


# ---------------------------------------------------------------- found in the step 10 check


def test_a_failing_review_keeps_the_architects_change(library, tmp_path, monkeypatch):
    from app.core.llm import LLMError

    async def broken(*args, **kwargs):
        raise LLMError("Can't reach the provider.")

    monkeypatch.setattr(reviewer, "review", broken)
    reply, _ = run_change(library, [result("Added.", draft=with_isbn(library))], tmp_path)
    proposal = library.list_proposals()[0]  # not lost
    review = reviewer.proposal_review(library, proposal.id)
    assert "couldn't run (Can't reach the provider.)" in review["summary"]
    assert any("Couldn't review" in e["action"] for e in read_events(library.root))


def test_a_failing_review_is_not_called_checked(library, tmp_path, monkeypatch):
    """F4 (2026-12-10 run): "The Design Reviewer checked it …: no findings" although only
    our design check had run."""
    from app.core.llm import LLMError

    async def broken(*args, **kwargs):
        raise LLMError("Can't reach the provider.")

    monkeypatch.setattr(reviewer, "review", broken)
    reply, _ = run_change(library, [result("Added.", draft=with_isbn(library))], tmp_path)
    assert "checked it" not in reply.text
    assert "couldn't finish its review; only our design check ran: no findings." in reply.text


def test_a_review_that_could_not_finish_is_not_called_checked(library, tmp_path, monkeypatch):
    async def unfinished(*args, **kwargs):
        return reviewer.ReviewResult(
            summary=f"The Design Reviewer couldn't finish a real review; {reviewer.CHECK_ONLY}",
            findings=[],
        )

    monkeypatch.setattr(reviewer, "review", unfinished)
    reply, _ = run_change(library, [result("Added.", draft=with_isbn(library))], tmp_path)
    assert "checked it" not in reply.text and "only our design check ran" in reply.text
    assert reviewer.is_check_only(reviewer.check_only(library.read_design(), None, "x"))
    assert not reviewer.is_check_only(reviewer.ReviewResult(summary="Fine.", findings=[]))


def test_fix_that_only_asks_back_keeps_the_finding(library, tmp_path):
    found = reviewer.ReviewResult(summary="x", findings=[reviewer.ReviewFinding(**finding())])
    reviewer.save_current_review(library, library.read_design(), found)
    question = {"id": "Q-NEW-1", "question": "Which rule?", "why": "x",
                "suggested_answers": ["a", "b"]}  # fmt: skip
    fake, provider = scripted([result("Which fee rule?", [question])], tmp_path)
    import app.core.llm as llm

    original, llm._default_provider = llm._default_provider, provider
    try:
        asyncio.run(architect.fix_job(library, ["F-9"])(lambda t: None))
    finally:
        llm._default_provider = original
    assert [f["id"] for f in reviewer.current_review(library)["findings"]] == ["F-9"]


def fix_with(library, answers, tmp_path):
    found = reviewer.ReviewResult(summary="x", findings=[reviewer.ReviewFinding(**finding())])
    reviewer.save_current_review(library, library.read_design(), found)
    fake, provider = scripted(answers, tmp_path)
    import app.core.llm as llm

    original, llm._default_provider = llm._default_provider, provider
    try:
        reply = asyncio.run(architect.fix_job(library, ["F-9"])(lambda t: None))
    finally:
        llm._default_provider = original
    return reply, fake


def test_fix_that_only_says_fixed_is_asked_for_the_design(library, tmp_path):
    """Found in the large end-to-end test: "The four review findings are fixed." without a
    design, twice, so nothing was proposed (CLAIMED only knows "I fixed ...")."""
    reply, fake = fix_with(
        library,
        [
            result("The review findings are fixed."),  # no draft
            result("Added.", draft=with_isbn(library)),
            review_answer(),
        ],
        tmp_path,
    )
    assert "IMPORTANT: return the complete design" in prompts(fake)[1]
    assert library.list_proposals()
    assert reviewer.current_review(library)["findings"] == []


def test_fix_without_a_design_fails_instead_of_saying_fixed(library, tmp_path):
    """The other answer seen there: a note about its work ("Design check passes. Now
    validating ...") became the chat reply. Now the job fails with Retry (R8)."""
    from app.core.llm import LLMError

    with pytest.raises(LLMError, match="didn't write a design"):
        fix_with(library, [result("Design check passes. Now validating.")] * 3, tmp_path)
    assert not library.list_proposals()
    assert [f["id"] for f in reviewer.current_review(library)["findings"]] == ["F-9"]


def test_a_question_after_a_fix_was_sent_back_reaches_the_developer(library, tmp_path):
    """Review of PR #5: once sent back for its design, the Architect's question was sent
    back too, and the job failed with "didn't write a design"."""
    question = {"id": "Q-NEW-1", "question": "F-9 conflicts with REQ-011; which wins?",
                "why": "x", "suggested_answers": ["F-9", "REQ-011"]}  # fmt: skip
    reply, fake = fix_with(
        library,
        [result("The findings are fixed."), result("One thing first.", [question])],
        tmp_path,
    )
    assert "IMPORTANT: return the complete design" in prompts(fake)[1]
    assert "F-9 conflicts with REQ-011; which wins?" in reply.text
    assert fake.models[MODEL].calls == 2 and not library.list_proposals()
    assert [f["id"] for f in reviewer.current_review(library)["findings"]] == ["F-9"]


def test_the_reviewer_sees_what_the_change_did_and_findings_name_elements(library, tmp_path):
    _, fake = run_change(
        library,
        [
            result("Added.", draft=with_isbn(library)),
            review_answer(finding(elements=[]), finding(elements=["class:Book"])),
        ],
        tmp_path,
    )
    review_prompt = prompts(fake)[1]
    assert "WHAT THE CHANGE DID:\n- attribute Book.isbn added" in review_prompt
    findings = reviewer.proposal_review(library, library.list_proposals()[0].id)["findings"]
    assert [f["elements"] for f in findings] == [["class:Book"]]  # the unnamed one dropped


def test_a_fix_round_without_a_design_keeps_the_reviewed_proposal(library, tmp_path):
    """Found in the browser check: round 1 answered without a design, the reviewed
    proposal of round 0 was lost, and the chat got an empty message."""
    reply, _ = run_change(
        library,
        [
            result("Added.", draft=with_isbn(library)),
            review_answer(finding(severity="high")),
            # The fix round: no design, no message. Asked again (step 44) until the
            # attempts are used up; then the reviewed proposal is kept.
            *[result("")] * 3,
        ],
        tmp_path,
    )
    proposal = library.list_proposals()[0]  # kept
    review = reviewer.proposal_review(library, proposal.id)
    assert review["findings"][0]["severity"] == "high"  # the finding is still shown
    proposed = library.proposal_result(proposal.id, DESIGN_FILE)
    changes = [c.text() for c in design_diff(library.read_design(), proposed)]
    assert "attribute Book.isbn added" in changes
    assert reply.text.strip()


def test_an_empty_answer_is_never_an_empty_chat_message(library, tmp_path):
    reply, _ = run_change(library, [result("")] * 3, tmp_path, message="Hmm?")  # asked again
    assert reply.text == "I couldn't answer that. Please try again or rephrase it."


def test_changes_are_made_as_asked_and_the_reviewer_reports_consequences(library, tmp_path):
    _, fake = run_change(
        library,
        [result("Added.", draft=with_isbn(library)), review_answer()],
        tmp_path,
    )
    assert "Make a requested change as asked, even if the design check objects" in prompts(fake)[0]


def test_an_empty_review_is_sent_back_and_never_called_no_problems(library, tmp_path):
    """Found in the browser check: the summary was "x" with no findings."""
    found, fake = do_review(
        library,
        [
            review_answer(summary="x"),
            review_answer(finding(), summary="The Loan class needs a clearer job."),
        ],
        tmp_path,
    )
    assert "actually review the design" in prompts(fake)[1]
    assert found.summary == "The Loan class needs a clearer job." and found.findings
    empty, _ = do_review(library, [review_answer(summary="x")] * 3, tmp_path)
    assert "couldn't finish a real review" in empty.summary


def test_a_review_that_only_announces_more_checks_is_sent_back(library, tmp_path):
    """Found in the physio-practice test: this summary with no findings was saved as a clean
    review."""
    unfinished = "I'll check coverage as well before finalizing findings."
    found, fake = do_review(
        library,
        [
            review_answer(summary=unfinished),
            review_answer(finding(), summary="The Loan class needs a clearer job."),
        ],
        tmp_path,
    )
    assert "announced more checks" in prompts(fake)[1]
    assert found.summary == "The Loan class needs a clearer job." and found.findings
    empty, _ = do_review(library, [review_answer(summary=unfinished)] * 3, tmp_path)
    assert "couldn't finish a real review" in empty.summary


def test_a_plain_summary_is_not_taken_for_an_announcement():
    assert not reviewer._announces_more("The design covers all requirements; no problems left.")
    assert not reviewer._announces_more("Billing will need a clearer owner (see F-1).")
    assert reviewer._announces_more("Let me look at the scenarios first.")
    assert reviewer._announces_more("I’ll check coverage as well.")  # a typographic apostrophe


def test_a_review_with_findings_is_kept_whatever_its_summary_says(library, tmp_path):
    """Review of PR #10: these summaries came with real findings."""
    found, fake = do_review(
        library,
        [review_answer(finding(), summary="The design mostly holds; let me point out the gaps.")],
        tmp_path,
    )
    assert len(prompts(fake)) == 1 and found.findings
    assert found.summary == "The design mostly holds; let me point out the gaps."


def test_a_change_described_but_not_delivered_is_asked_for(library, tmp_path):
    """Found in the step 10 check: "I removed the use case ..." with no design."""
    reply, fake = run_change(
        library,
        [
            result("I removed the ISBN field and its uses."),  # no draft
            result("Added.", draft=with_isbn(library)),
            review_answer(),
        ],
        tmp_path,
    )
    assert "IMPORTANT: return the complete design" in prompts(fake)[1]
    assert library.list_proposals()


def test_a_plain_answer_to_a_question_is_not_asked_again(library, tmp_path):
    reply, fake = run_change(
        library, [result("UC-03 is about borrowing a book.")], tmp_path, message="What is UC-03?"
    )
    assert fake.models[MODEL].calls == 1 and reply.text == "UC-03 is about borrowing a book."


def test_after_the_design_phase_fix_says_so(library, tmp_path):
    """Found in the step 10 check: in the code phase, Fix answered "The design phase
    hasn't started"."""
    controller = PhaseController(library)
    controller.approve("design")
    controller.start("code")
    found = reviewer.ReviewResult(
        summary="The design mostly fits the requirements.",
        findings=[reviewer.ReviewFinding(**finding())],
    )
    reviewer.save_current_review(library, library.read_design(), found)
    reply = asyncio.run(architect.fix_job(library, ["F-9"])(lambda t: None))
    assert "The design phase is over (the project is in the code phase now)" in reply.text


def test_a_proposal_knows_when_other_changes_were_accepted_since(library):
    from app.core.schemas import Attribute

    first, second = library.read_design(), library.read_design()
    first.classes[4].attributes.append(Attribute(name="isbn", type="str"))
    second.classes[5].attributes.append(Attribute(name="phone", type="str"))
    one = library.propose_structured([first, library.read_decisions()], "a")
    two = library.propose_structured([second, library.read_decisions()], "b")
    assert library.proposal_is_current(two.id)
    library.accept_proposal(one.id)
    assert not library.proposal_is_current(two.id)


def test_the_design_is_approved_only_after_a_review(library, monkeypatch):
    """P3 is part of the standard flow (2026-12-11): found in the ski-app run, the design was
    approved and the code written before anyone ran the review."""
    from app.services import artefacts

    monkeypatch.setenv("DESIGN_REVIEW_REQUIRED", "1")
    controller = PhaseController(library)
    ok, reason = controller.can_approve("design")
    assert not ok and "hasn't reviewed this version" in reason and "P3" in reason
    assert artefacts.run_first(library, "design") == "review"  # the card offers the review

    high = reviewer.ReviewResult(summary="One gap.", findings=[finding(severity="high")])
    reviewer.save_current_review(library, library.read_design(), high)
    ok, reason = controller.can_approve("design")
    assert not ok and "1 high finding(s)" in reason
    assert artefacts.run_first(library, "design") is None  # reviewed: fix or ignore instead

    reviewer.ignore_finding(library, "F-9", "Loan is fine as a record.")
    assert controller.can_approve("design") == (True, "")


def test_a_broken_design_file_blocks_approval_without_an_error(library, monkeypatch):
    """Review of PR #16: the approve card asked review_problem, which read the broken file
    without catching its error, so the card answered 500 instead of the reason."""
    from app.core.workspace import DESIGN_FILE
    from app.services import artefacts

    monkeypatch.setenv("DESIGN_REVIEW_REQUIRED", "1")
    (library.root / DESIGN_FILE).write_text("{ not json", encoding="utf-8")
    ok, reason = PhaseController(library).can_approve("design")
    assert not ok and reason
    assert artefacts.run_first(library, "design") is None


def test_a_later_change_of_the_design_has_its_own_review(library, monkeypatch):
    """A change plan's proposals are reviewed one by one, and a whole change approves in a
    preview without the review file: the rule is for the design phase only."""
    from app.core.diagram_check import review_problem

    monkeypatch.setenv("DESIGN_REVIEW_REQUIRED", "1")
    assert review_problem(library) is not None
    state = library.load_state()
    state.phase = "maintenance"
    library.save_state(state)
    assert review_problem(library) is None


def test_a_fix_whose_review_found_nothing_counts_as_reviewed(library, monkeypatch):
    """Review of PR #16: a fix whose own review found nothing left review.json with the old
    fingerprint, so the fixed design couldn't be approved without another review."""
    monkeypatch.setenv("DESIGN_REVIEW_REQUIRED", "1")
    high = reviewer.ReviewResult(summary="One gap.", findings=[finding(severity="high")])
    reviewer.save_current_review(library, library.read_design(), high)
    reviewer.drop_finding(library, "F-9")  # the finding is being fixed
    design = library.read_design()
    design.classes[0].attributes.append(Attribute(name="note", type="str"))
    library.write_design(design, "environment", "The fix, accepted")

    reviewer.carry_over_proposal_review(
        library, {"summary": "No findings.", "findings": []}, reviewed_current=True
    )
    assert PhaseController(library).can_approve("design") == (True, "")

    # A review of a proposal on top of an older design still doesn't count.
    design.classes[0].attributes.append(Attribute(name="other", type="str"))
    library.write_design(design, "environment", "Another change")
    reviewer.carry_over_proposal_review(
        library, {"summary": "No findings.", "findings": []}, reviewed_current=False
    )
    ok, reason = PhaseController(library).can_approve("design")
    assert not ok and "hasn't reviewed this version" in reason


def test_a_review_of_an_earlier_design_does_not_count(library, monkeypatch):
    monkeypatch.setenv("DESIGN_REVIEW_REQUIRED", "1")
    reviewer.save_current_review(
        library, library.read_design(), reviewer.ReviewResult(summary="Fine.", findings=[])
    )
    design = library.read_design()
    design.classes[0].attributes.append(Attribute(name="note", type="str"))
    library.write_design(design, "developer", "A change after the review")
    ok, reason = PhaseController(library).can_approve("design")
    assert not ok and "hasn't reviewed this version" in reason
