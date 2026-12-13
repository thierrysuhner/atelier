"""Step 8: the Architect's flow, with a fake model (no API, no cost)."""

import asyncio
import json

import pytest
from agents.items import ModelResponse
from agents.usage import Usage
from openai.types.responses import ResponseFunctionToolCall

from app.agents import architect
from app.core.chat import ChatLog, read_events, states_no_change
from app.core.llm import LLMError
from app.core.phases import PhaseController
from app.core.schemas import DesignModel, OpenQuestion
from app.core.workspace import Workspace
from app.tools.example import create, example_design, example_requirements
from tests.test_llm import managed
from tests.test_llm_openrouter import Scripted, ScriptedProvider, answer
from tests.test_requirements_agent import MODEL


def approved_project(name: str, language_in_requirements: bool) -> Workspace:
    """Approved library requirements, design phase started, no design yet."""
    ws = Workspace.create(name, description="SECRET INITIAL DESCRIPTION")
    requirements = example_requirements()
    if language_in_requirements:  # otherwise a design in Python counts as a guess (R2)
        requirements.requirements[0].description += " The system is written in Python."
    ws.write_requirements(requirements, author="environment")
    controller = PhaseController(ws)
    controller.approve("requirements")
    controller.start("design")
    return ws


@pytest.fixture
def ws(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    return approved_project("lib", language_in_requirements=True)


@pytest.fixture
def ws_without_language(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    return approved_project("lib2", language_in_requirements=False)


def placeholder_design() -> dict:
    """The example design as an agent writes it: placeholder IDs for new elements."""
    data = example_design().model_dump(by_alias=True, mode="json", exclude_none=True)
    text = json.dumps(data)
    for n in range(1, 6):
        text = text.replace(f'"UC-0{n}"', f'"UC-NEW-{n}"')
    for n in range(1, 3):
        text = text.replace(f'"SC-0{n}"', f'"SC-NEW-{n}"').replace(f'"ACT-0{n}"', f'"ACT-NEW-{n}"')
    return json.loads(text)


def decision(n=1, affected=("UC-NEW-3", "class:Loan")) -> dict:
    return {
        "id": f"D-NEW-{n}",
        "topic": "Separate Loan class",
        "choice": "Loan is its own class",
        "alternatives": ["Fields on Book"],
        "rationale": "A book is lent many times.",
        "affected": list(affected),
    }


def draft(design=None, decisions=None, renames=(), deletions=()) -> dict:
    return {
        "design": design if design is not None else placeholder_design(),
        "decisions": decisions if decisions is not None else [decision()],
        "renames": list(renames),
        "deletions": list(deletions),
    }


def result(message="ok", questions=(), draft=None) -> str:
    return json.dumps({"message": message, "questions": list(questions), "draft": draft})


def stack_question(n=1, text="Which programming language?") -> dict:
    return {"id": f"Q-NEW-{n}", "question": text, "why": "Decides the code.",
            "suggested_answers": ["Python", "TypeScript"]}  # fmt: skip


def run(ws, answers, tmp_path, **kwargs):
    """Run the Architect with scripted answers. The Design Reviewer (step 10) is off
    unless a test turns it on (with_review=True) and scripts its answers too."""
    kwargs.setdefault("with_review", False)
    fake = ScriptedProvider({MODEL: [answer(a) if isinstance(a, str) else a for a in answers]})
    reply = asyncio.run(
        architect.run_architect(
            ws, lambda text: None, provider=managed(fake, tmp_path), use_mcp=False, **kwargs
        )
    )
    return reply, fake


def prompts(fake) -> list[str]:
    return fake.models[MODEL].prompts


@pytest.fixture(autouse=True)
def _remember_prompts(monkeypatch):
    """Let the scripted model remember the input of every call (to inspect it)."""
    original = Scripted.get_response

    async def remembering(self, system_instructions, input, *args, **kwargs):
        if isinstance(input, str):
            text = input
        else:  # the conversation so far: the user message, tool calls, tool results
            text = "\n".join(
                str(item.get("content") or item.get("output") or "")
                for item in input
                if isinstance(item, dict)
            )
        self.__dict__.setdefault("prompts", []).append(text)
        return await original(self, system_instructions, input, *args, **kwargs)

    monkeypatch.setattr(Scripted, "get_response", remembering)


# ---------------------------------------------------------------- before the design


def test_needs_approved_requirements(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    ws = Workspace.create("lib")
    ws.write_requirements(example_requirements(), author="environment")
    reply, fake = run(ws, [], tmp_path)
    assert "approve the requirements first" in reply.text
    assert fake.models == {}  # no model call at all


def test_unclear_stack_leads_to_questions(ws, tmp_path):
    reply, _ = run(ws, [result("Some choices are open.", [stack_question()])], tmp_path)
    questions = architect.read_questions(ws).questions
    assert [(q.id, q.round, q.status) for q in questions] == [("Q-001", 1, "open")]
    assert "round 1 of at most 2" in reply.text and "- Which programming language?" in reply.text
    assert [q.id for q in architect.open_questions_to_answer(ws)] == ["Q-001"]
    assert ws.read_design() is None


def test_only_languages_that_run_here_are_suggested(ws, tmp_path):
    """Found in the ski-app run (2026-12-11): "Flutter (Dart)" was suggested and chosen, and
    the tests failed only in P5, because nothing here runs Dart."""
    offered = [
        "Kotlin with native Android",
        "Flutter (Dart)",
        "React Native (TypeScript)",
        "Python",
    ]
    question = {**stack_question(), "suggested_answers": offered}
    run(ws, [result("Some choices are open.", [question])], tmp_path)
    saved = architect.read_questions(ws).questions[0].suggested_answers
    assert saved == ["React Native (TypeScript)", "Python"]


def test_answers_to_other_questions_keep_their_words():
    """Review of PR #16: the language filter dropped ordinary words from other questions."""
    from app.languages import runnable_answers

    offered = ["Swift delivery within a day", "Pickup only"]
    assert runnable_answers(offered, "How fast must an order be delivered?") == offered
    assert runnable_answers(["Swift", "Python"], "Which programming language?") == ["Python"]


def test_question_ids_continue_after_the_requirements_questions(ws, tmp_path):
    doc = ws.read_requirements()
    doc.open_questions = [
        OpenQuestion(id="Q-004", question="x", why="y", status="answered", answer="z")
    ]
    ws.write_requirements(doc, author="environment")
    PhaseController(ws).approve("requirements")
    run(ws, [result("?", [stack_question(1), stack_question(2, "Web or CLI?")])], tmp_path)
    assert [q.id for q in architect.read_questions(ws).questions] == ["Q-005", "Q-006"]


def test_answers_are_used_and_a_draft_is_forced_after_two_rounds(ws, tmp_path):
    run(ws, [result("?", [stack_question()])], tmp_path)
    architect.record_answers(ws, {"Q-001": "Python"})
    run(ws, [result("?", [stack_question(1, "Storage?")])], tmp_path)
    architect.record_answers(ws, {"Q-002": None})
    _, fake = run(ws, [result("Done.", draft=draft())], tmp_path)
    prompt = prompts(fake)[0]
    assert "answer: Python" in prompt and "skipped by the developer" in prompt
    assert "Write the design now" in prompt
    assert ws.read_design() is not None


def test_the_input_holds_only_approved_upstream_artefacts(ws, tmp_path):
    """R4: no initial description and no requirements chat; only the chat with the
    Architect itself (so a reply to its own question makes sense)."""
    chat = ChatLog(ws.root)
    chat.append("developer", "requirements talk: make it pink")
    chat.append("system", "To the analyst.", context={"routed_to": "Requirements Analyst"})
    chat.append("assistant", "Noted for the requirements.", agent="Requirements Analyst")
    # A requirements message that got no answer, then a reply from a button job: these
    # must not be paired (found in the step 8 check).
    chat.append("developer", "unanswered requirements talk: SECRET-PAIRING")
    chat.append("system", "The Architect reads the approved requirements and starts the design.")
    chat.append("assistant", "Some questions first.", agent="Architect")
    chat.append("developer", "Use a web interface")
    chat.append("system", "To the Architect.", context={"routed_to": "Architect"})
    chat.append("assistant", "Which framework: Flask or FastAPI?", agent="Architect")
    chat.append("developer", "Flask")
    _, fake = run(ws, [result("ok", draft=draft())], tmp_path, developer_message="Flask")
    prompt = prompts(fake)[0]
    assert "SECRET INITIAL DESCRIPTION" not in prompt and "make it pink" not in prompt
    assert "SECRET-PAIRING" not in prompt
    assert "Architect: Which framework: Flask or FastAPI?" in prompt
    assert "REQ-003-AC3" in prompt and "Loan limit reached" in prompt
    assert prompt.count("Flask") >= 2  # the earlier exchange, and the message itself


# ---------------------------------------------------------------- first draft


def test_first_draft_is_saved_with_real_ids_and_decisions(ws, tmp_path):
    reply, _ = run(
        ws, [result("The design: UC-NEW-3 is borrowing, see D-NEW-1.", draft=draft())], tmp_path
    )
    design, decisions = ws.read_design(), ws.read_decisions()
    assert [u.id for u in design.use_cases] == ["UC-01", "UC-02", "UC-03", "UC-04", "UC-05"]
    assert design.scenarios[0].use_case_id == "UC-03"
    assert decisions.decisions[0].id == "D-001"
    assert decisions.decisions[0].affected == ["UC-03", "class:Loan"]  # placeholder mapped
    assert "UC-03 is borrowing, see D-001" in reply.text  # in the chat too
    assert (
        "5 use cases, 8 classes, 2 scenarios, 2 activities, 3 components, 1 decisions" in reply.text
    )
    assert ws.load_state().artefacts["design"] == "draft" and ws.list_proposals() == []
    assert "Design decisions" in ws.read_file("design/decisions.md")
    # Trace links: use case -> requirement, class -> use case, method -> criterion.
    graph = ws.trace()
    assert ("UC-03", "REQ-003", "covers") in graph.edges
    assert ("method:LoanService.borrow", "REQ-003-AC3", "specifies") in graph.edges
    assert PhaseController(ws).can_approve("design") == (True, "")


def test_our_check_asks_again_with_the_problems(ws, tmp_path):
    broken = placeholder_design()
    broken["scenarios"][0]["messages"][1]["call"] = "lend"
    reply, fake = run(
        ws, [result("v1", draft=draft(broken)), result("v2", draft=draft())], tmp_path
    )
    second = prompts(fake)[1]
    assert "PROBLEMS IN IT:\n- SC-NEW-1 step 2 calls LoanService.lend" in second
    assert '"call": "lend"' in second  # its own last answer, to fix
    assert ws.read_design().scenarios[0].messages[1].call == "borrow"
    assert "couldn't fix" not in reply.text


def test_problems_left_after_three_answers_are_shown_not_hidden(ws, tmp_path):
    broken = placeholder_design()
    broken["use_cases"][2]["requirement_ids"] = []
    reply, fake = run(ws, [result("v", draft=draft(broken))] * 3, tmp_path)
    assert fake.models[MODEL].calls == 3
    assert "I couldn't fix these problems" in reply.text and "REQ-003 (must)" in reply.text
    assert ws.read_design() is not None  # saved as a draft (R8: shown, not hidden)
    ok, reason = PhaseController(ws).can_approve("design")
    assert not ok and "UC-03 covers no requirement" in reason
    assert any("Our check found" in e["action"] for e in read_events(ws.root))


def test_with_the_cascade_an_answer_our_check_sent_back_is_followed_by_more_reasoning(
    ws, tmp_path, monkeypatch
):
    """Step 44: the thinking tier starts on medium; after our check found problems, the next
    answer reasons on high, and the feed says why."""
    monkeypatch.setenv("LLM_CASCADE", "on")
    efforts: list[str] = []
    make = architect.make_agent

    def spy(name, instructions, tier, **options):
        agent = make(name, instructions, tier, **options)
        efforts.append(agent.model_settings.reasoning.effort)
        return agent

    monkeypatch.setattr(architect, "make_agent", spy)
    broken = placeholder_design()
    broken["scenarios"][0]["messages"][1]["call"] = "lend"
    run(ws, [result("v1", draft=draft(broken)), result("v2", draft=draft())], tmp_path)
    assert efforts == ["medium", "high"]
    (raised,) = [e for e in read_events(ws.root) if "more reasoning" in e.get("action", "")]
    assert raised["action"] == "Round 2 with more reasoning (medium → high)"
    assert raised["why"] == "Our check found 1 problem(s)"


def test_a_worse_last_answer_does_not_replace_a_better_one(ws, tmp_path):
    """Seen in a step 20 showcase: the third try came back nearly empty (37 problems
    after 1), and the empty design was saved."""
    one_problem = placeholder_design()
    one_problem["use_cases"][2]["requirement_ids"] = []
    empty = placeholder_design() | {"use_cases": [], "classes": [], "scenarios": []}
    empty |= {"activities": [], "components": [], "deployment_nodes": []}
    answers = [result("v1", draft=draft(one_problem))] * 2 + [
        result("placeholder", draft=draft(empty))
    ]
    reply, _ = run(ws, answers, tmp_path)
    assert len(ws.read_design().classes) == len(one_problem["classes"])
    assert reply.text.startswith("v1") and "REQ-003 (must) is covered by no use case" in reply.text
    assert any("fewer problems" in e["action"] for e in read_events(ws.root))


def test_not_supported_language_is_pointed_out(ws, tmp_path):
    run(ws, [result("?", [stack_question()])], tmp_path)
    architect.record_answers(ws, {"Q-001": "Java"})
    design = placeholder_design()
    design["tech_stack"]["language"] = "java"
    reply, _ = run(ws, [result("ok", draft=draft(design))], tmp_path)
    assert "java isn't fully supported yet" in reply.text


# ---------------------------------------------------------------- changes


@pytest.fixture
def designed(ws, tmp_path):
    run(ws, [result("ok", draft=draft())], tmp_path)
    return ws


def current_draft(ws, **changes) -> dict:
    data = {
        "design": ws.read_design().model_dump(by_alias=True, mode="json", exclude_none=True),
        "decisions": [d.model_dump(mode="json") for d in ws.read_decisions().decisions],
        "renames": [],
        "deletions": [],
    }
    data.update(changes)
    return data


def test_change_request_becomes_one_proposal_with_design_and_decisions(designed, tmp_path):
    ws = designed
    before = ws.head()
    new = current_draft(ws)
    new["design"]["classes"][4]["attributes"].append({"name": "isbn", "type": "str"})
    new["decisions"].append(decision(1, affected=["class:Book"]))
    reply, _ = run(ws, [result("Added the ISBN (D-NEW-1).", draft=new)], tmp_path,
                   developer_message="Books need an ISBN")  # fmt: skip
    assert ws.head() == before
    proposal = ws.list_proposals()[0]
    assert ws.proposal_files(proposal.id) == [
        "design/decisions.md",
        "design/decisions.yaml",
        "design/design.json",
    ]
    assert "Added the ISBN (D-002)" in reply.text and "Proposed" in reply.text
    ws.accept_proposal(proposal.id)
    assert ws.read_design().classes[4].attributes[-1].name == "isbn"


def test_decisions_left_out_of_an_answer_are_kept(designed, tmp_path):
    ws = designed
    before = [d.id for d in ws.read_decisions().decisions]
    only_new = {**decision(1, affected=["class:Book"]), "topic": "ISBN format"}
    new = current_draft(ws, decisions=[only_new])  # the existing ones are left out
    new["design"]["classes"][4]["attributes"].append({"name": "isbn", "type": "str"})
    run(ws, [result("Added the ISBN.", draft=new)], tmp_path,
        developer_message="Books need an ISBN")  # fmt: skip
    ws.accept_proposal(ws.list_proposals()[0].id)
    after = [d.id for d in ws.read_decisions().decisions]
    assert after[: len(before)] == before and len(after) == len(before) + 1


def test_a_decision_deleted_on_purpose_stays_deleted(designed, tmp_path):
    ws = designed
    removed = ws.read_decisions().decisions[0].id
    new = current_draft(ws, decisions=[decision(1)], deletions=[removed])
    run(ws, [result("Replaced the decision.", draft=new)], tmp_path,
        developer_message="Replace it")  # fmt: skip
    ws.accept_proposal(ws.list_proposals()[0].id)
    assert removed not in [d.id for d in ws.read_decisions().decisions]


def test_a_decision_returned_under_a_new_id_is_not_doubled(designed, tmp_path):
    ws = designed
    existing = ws.read_decisions().decisions[0]
    same = {**existing.model_dump(mode="json"), "id": "D-NEW-1", "choice": "A better choice"}
    new = current_draft(ws, decisions=[same])
    run(ws, [result("Updated it.", draft=new)], tmp_path, developer_message="Update it")
    ws.accept_proposal(ws.list_proposals()[0].id)
    decisions = ws.read_decisions().decisions
    assert [d.id for d in decisions] == [existing.id] and decisions[0].choice == "A better choice"


def test_fixing_one_finding_does_not_undo_the_rest_of_the_request():
    ws = create("fix-scope")
    requirements, design = ws.read_requirements(), ws.read_design()
    design.scenarios = [s for s in design.scenarios if s.use_case_id != "UC-04"]
    design.use_cases = [u for u in design.use_cases if u.id != "UC-04"]
    draft = architect.DesignDraft(design=design, decisions=[], renames=[], deletions=[])
    other = [{"id": "F-2", "elements": ["class:Member"]}]
    gap = [{"id": "F-1", "elements": ["REQ-004"]}]
    assert architect._our_problems(draft, requirements, True, reviewed=True) == []
    assert architect._our_problems(draft, requirements, True, reviewed=True, fix=other) == []
    must_go = architect._our_problems(draft, requirements, True, reviewed=True, fix=gap)
    assert must_go and all("REQ-004" in p for p in must_go)


def test_an_empty_answer_to_a_change_is_sent_back(designed, tmp_path):
    ws = designed
    new = current_draft(ws)
    new["design"]["classes"][4]["attributes"].append({"name": "isbn", "type": "str"})
    reply, fake = run(ws, [result("placeholder"), result("Added the ISBN.", draft=new)], tmp_path,
                      developer_message="Books need an ISBN")  # fmt: skip
    assert "placeholder" not in reply.text and len(ws.list_proposals()) == 1
    assert "your answer was empty" in prompts(fake)[-1]


def test_an_answer_that_stays_empty_never_reaches_the_chat(designed, tmp_path):
    reply, _ = run(designed, [result("placeholder")] * 3, tmp_path,
                   developer_message="Books need an ISBN")  # fmt: skip
    assert reply.text == "I couldn't answer that. Please try again or rephrase it."


def test_a_short_real_answer_is_not_sent_back(designed, tmp_path):
    reply, _ = run(designed, [result("That is already the case.")], tmp_path,
                   developer_message="Do books have titles?")  # fmt: skip
    assert reply.text == "That is already the case."


def test_a_change_step_without_design_or_reason_is_asked_again_then_says_so(designed, tmp_path):
    """Found in the 2026-12-09 run: a change step's "Working on it." twice counted as "no
    change" (step 48)."""
    reply, fake = run(designed, [result("Working on it.")] * 3, tmp_path,
                      developer_message="Books need an ISBN", for_change=True)  # fmt: skip
    assert len(prompts(fake)) == 3 and not designed.list_proposals()
    assert "Your last answer was 'Working on it.'" in prompts(fake)[-1]
    assert reply.text.startswith("I returned no design for this step")
    assert not states_no_change(reply.text)


def test_a_change_step_that_says_why_nothing_changes_is_taken(designed, tmp_path):
    why = "The design already covers it: Book has an isbn attribute since D-002."
    reply, fake = run(designed, [result("Working on it."), result(why)], tmp_path,
                      developer_message="Books need an ISBN", for_change=True)  # fmt: skip
    assert reply.text == why and len(prompts(fake)) == 2 and states_no_change(reply.text)


@pytest.mark.parametrize(
    ("text", "says_why"),
    [
        ("Working on it.", False),
        ("I will look at the design now.", False),
        ("Should the fee change too? Nothing to change otherwise.", False),
        ("The design already covers it: UC-04 handles the late fee.", True),
        ("No design change is needed: REQ-004-AC3 only rounds the fee.", True),
        ("Nothing in the deployment needs to change for this.", True),
        ("The tests stay valid, because only the wording changed.", True),
        ("The code doesn't need any change: it already caps the fee.", True),
        # Review of PR #12: a negation before it is no reason.
        ("UC-07 is not already covered by the design, so I will add it.", False),
        ("The design does not already have an endpoint for removing books.", False),
        ("The current contract no longer stays valid after this change.", False),
        ("The design isn’t already there for this; I will add UC-07.", False),
        ("The design cannot already cover this: the controller lacks the method.", False),
        ("Not all of it changes: the tests stay valid for UC-03.", True),
    ],
)
def test_what_counts_as_saying_why_nothing_changes(text, says_why):
    assert states_no_change(text) == says_why


def test_an_alternative_without_a_design_is_asked_again(designed, tmp_path):
    ws = designed
    new = current_draft(ws)
    new["design"]["classes"][4]["attributes"].append({"name": "isbn", "type": "str"})
    new["decisions"].append({**decision(1), "topic": "Alternative with an ISBN"})
    reply, _ = run(ws, [result("placeholder"), result("Here it is.", draft=new)], tmp_path,
                   developer_message="Show an alternative", alternative=True)  # fmt: skip
    assert "placeholder" not in reply.text and len(ws.list_proposals()) == 1


@pytest.mark.parametrize(
    "promise",
    [
        "I'll remove the use case as asked.",
        "I will add the class now.",
        "I removed the method.",
        # Re-recording step 44: a fix round's answer, with no design.
        "Design updated: UC-01 now covers REQ-012. I dropped the parameter-list renames.",
        # F2 (2026-12-10 run).
        "I recorded the decisions in the design.",
        "The decisions are recorded now.",
        "I applied the requested change.",
    ],
)
def test_an_answer_that_only_announces_a_change_is_sent_back(designed, tmp_path, promise):
    ws = designed
    new = current_draft(ws)
    new["design"]["classes"][4]["attributes"].append({"name": "isbn", "type": "str"})
    run(ws, [result(promise), result("Added the ISBN.", draft=new)], tmp_path,
        developer_message="Books need an ISBN")  # fmt: skip
    assert len(ws.list_proposals()) == 1


def test_a_claimed_change_in_the_last_answer_is_not_shown_as_done(designed, tmp_path):
    """F2 (2026-12-10 run): two empty answers, then "I recorded the decisions in the design"
    without a design, which the chat showed as if the change were made."""
    answers = [result("placeholder"), result("placeholder"),
               result("I recorded the decisions in the design.")]  # fmt: skip
    reply, _ = run(designed, answers, tmp_path, developer_message="Record the decisions")
    assert not designed.list_proposals()
    assert "but it had no design, so nothing changed" in reply.text
    assert any("claimed a change" in e["action"] for e in read_events(designed.root))


@pytest.mark.parametrize(
    "text",
    [
        "Decisions need care: what do you mean by the storage decision?",
        "The design keeps the endpoints; nothing to change.",
        "I see three options for the storage.",
    ],
)
def test_a_real_answer_is_no_claimed_change(text):
    assert not architect.CLAIMED.search(text)


def test_a_claim_and_a_reason_together_are_mixed_not_guessed():
    """Two reviews of PR #14 moved the line between "a reason that mentions a change" and
    "a claim with a remark that the rest stays", and each time one side went wrong. An
    answer with both is mixed: the Architect is asked which it means."""
    assert architect._claims("I recorded the decisions in the design.")
    assert not architect._mixed("I recorded the decisions in the design.")
    for both in (
        "No change is needed: the endpoints added in C-001 already cover this request.",
        "No change is needed. The endpoints added in C-001 already cover this request.",
        "No change needed: I added these endpoints in C-001.",
        "I added UC-07 for returns; the rest of the design stays unchanged.",
        "I added UC-07 for returns and nothing else needs to change.",
        "The Book class already has a title, so I added an author field to it.",
    ):
        assert architect._mixed(both) and not architect._claims(both), both
    reason = "No change is needed: the design already covers it."
    assert not architect._mixed(reason) and not architect._claims(reason)
    assert not states_no_change(architect.MIXED_REPLY)  # a whole change stops on it


def test_a_mixed_answer_is_asked_which_it_means(designed, tmp_path):
    """Asked once: a design makes it a change, a plain reason makes it none."""
    ws = designed
    mixed = "I added an isbn to Book and nothing else needs to change."
    new = current_draft(ws)
    new["design"]["classes"][4]["attributes"].append({"name": "isbn", "type": "str"})
    reply, fake = run(ws, [result(mixed), result("Added the ISBN.", draft=new)], tmp_path,
                      developer_message="Books need an ISBN")  # fmt: skip
    assert architect.MIXED_PROMPT in prompts(fake)[-1] and len(ws.list_proposals()) == 1
    why = "No change is needed: Book has an isbn attribute since D-002."
    reply, fake = run(ws, [result(mixed), result(why)], tmp_path,
                      developer_message="Books need an ISBN")  # fmt: skip
    assert reply.text == why and len(prompts(fake)) == 2


def test_a_change_step_that_stays_mixed_stops_instead_of_going_on_green(designed, tmp_path):
    """Re-review of PR #14: "I added UC-07 and nothing else needs to change" without a
    design went on as a green "No change"; a correct reason with "endpoints added" in it
    was asked again and then stopped with an error. Now: asked which, then a clear stop."""
    mixed = "I added an isbn to Book and nothing else needs to change."
    reply, fake = run(designed, [result(mixed)] * 3, tmp_path,
                      developer_message="Books need an ISBN", for_change=True)  # fmt: skip
    assert reply.text == architect.MIXED_REPLY and not designed.list_proposals()
    assert sum(architect.MIXED_PROMPT in p for p in prompts(fake)) == 1
    assert not states_no_change(reply.text)
    why = "No change is needed: the endpoints added in C-001 already cover this request."
    reply, _ = run(designed, [result(why), result("No change is needed: C-001 covers it.")],
                   tmp_path, developer_message="Books need an ISBN", for_change=True)  # fmt: skip
    assert states_no_change(reply.text)  # the plain reason: the whole change goes on


def test_an_empty_question_does_not_hide_a_claimed_change(designed, tmp_path):
    """Re-recording step 44: "Design updated: …" without a design, with an empty question."""
    ws = designed
    new = current_draft(ws)
    new["design"]["classes"][4]["attributes"].append({"name": "isbn", "type": "str"})
    empty = {"id": "Q-999", "question": "", "suggested_answers": [], "why": ""}
    claimed = json.dumps({"draft": None, "message": "Design updated: Book has an ISBN.",
                          "questions": [empty]})  # fmt: skip
    run(ws, [claimed, result("Added the ISBN.", draft=new)], tmp_path,
        developer_message="Books need an ISBN")  # fmt: skip
    assert len(ws.list_proposals()) == 1


def test_an_answer_to_a_fix_round_without_a_design_is_asked_again(designed, tmp_path):
    """Re-recording step 44: after our check sent a change back, "Applied the change …"
    came without a design; it is asked again instead of ending as "no change"."""
    ws = designed
    broken = current_draft(ws)
    broken["design"]["scenarios"][0]["messages"][1]["call"] = "lend"
    good = current_draft(ws)
    good["design"]["classes"][4]["attributes"].append({"name": "isbn", "type": "str"})
    run(ws, [result("Added it.", draft=broken), result("Applied the change throughout."),
             result("Added the ISBN.", draft=good)], tmp_path,
        developer_message="Books need an ISBN")  # fmt: skip
    assert len(ws.list_proposals()) == 1


def test_a_scenario_call_with_its_parameter_list_is_taken_as_the_name(ws, tmp_path):
    design = placeholder_design()
    design["scenarios"][0]["messages"][1]["call"] = "borrow(member_id, book_id)"
    run(ws, [result("v1", draft=draft(design))], tmp_path)
    assert ws.read_design().scenarios[0].messages[1].call == "borrow"


def test_renames_with_parameter_lists_are_names_only():
    from app.core.ids import Rename, plain_renames

    renames = [
        Rename(kind="method", old="TaskService.add_task(title)",
               new="TaskService.add_task(title, due_date)"),
        Rename(kind="method", old="Loans.lend(book)", new="Loans.borrow(book)"),
    ]  # fmt: skip
    assert plain_renames(renames) == [Rename(kind="method", old="Loans.lend", new="Loans.borrow")]


def test_a_real_answer_about_a_change_is_not_sent_back(designed, tmp_path):
    reply, _ = run(designed, [result("The design already keeps the ISBN out on purpose.")],
                   tmp_path, developer_message="Does it need an ISBN?")  # fmt: skip
    assert "already keeps" in reply.text


@pytest.mark.parametrize(
    ("description", "framework", "database", "ignored"),
    [
        ("A web app in Python with Flask and SQLite.", "FastAPI", "SQLite", ["Flask"]),
        ("A web app in Python with Flask and SQLite.", "Flask", "PostgreSQL", ["SQLite"]),
        ("A web app in Python with Flask and SQLite.", "flask 3", "sqlite", []),
        ("An app for our small library.", "FastAPI", "SQLite", []),
    ],
)
def test_a_technology_the_description_names_is_used(description, framework, database, ignored):
    design = example_design()
    design.tech_stack.framework, design.tech_stack.database = framework, database
    requirements = example_requirements()
    requirements.initial_description = description
    found = architect.ignored_technology(design, requirements)
    assert [m.split("asks for ")[1].split(",")[0] for m in found] == ignored


def test_the_first_design_must_use_what_the_description_names(ws, tmp_path):
    doc = ws.read_requirements()
    doc.initial_description = "A library app in Python with SQLite."
    ws.write_requirements(doc, author="environment")
    PhaseController(ws).approve("requirements")
    PhaseController(ws).start("design") if ws.load_state().phase != "design" else None
    design = placeholder_design()
    design["tech_stack"]["database"] = "PostgreSQL"
    fixed = placeholder_design()
    fixed["tech_stack"]["database"] = "SQLite"
    _, fake = run(ws, [result("Done.", draft=draft(design)), result("Done.", draft=draft(fixed))],
                  tmp_path)  # fmt: skip
    assert "asks for SQLite" in prompts(fake)[-1]
    assert ws.read_design().tech_stack.database == "SQLite"


def test_declared_rename_moves_the_trace_links(designed, tmp_path):
    ws = designed
    new = current_draft(ws, renames=[{"kind": "class", "old": "Catalog", "new": "BookCatalog"}])
    text = json.dumps(new["design"]).replace('"Catalog"', '"BookCatalog"')
    new["design"] = json.loads(text)
    run(ws, [result("Renamed.", draft=new)], tmp_path, developer_message="Rename Catalog")
    ws.accept_proposal(ws.list_proposals()[0].id)
    graph = ws.trace()
    assert "class:BookCatalog" in graph.nodes and "class:Catalog" not in graph.nodes
    assert ("method:BookCatalog.search", "REQ-005-AC1", "specifies") in graph.edges


def test_silently_dropping_an_element_is_refused(designed, tmp_path):
    ws = designed
    new = current_draft(ws)
    new["design"]["use_cases"].pop()  # UC-05 gone, not listed in deletions
    with pytest.raises(LLMError, match="UC-05"):
        run(ws, [result("Smaller.", draft=new)] * 3, tmp_path, developer_message="Simplify")
    assert ws.list_proposals() == []


def test_a_question_changes_nothing(designed, tmp_path):
    reply, _ = run(designed, [result("Because loans have their own history.")], tmp_path,
                   developer_message="Why is Loan a class?")  # fmt: skip
    assert reply.text == "Because loans have their own history." and designed.list_proposals() == []


# ---------------------------------------------------------------- tools


def test_check_design_tool(ws):
    session = architect._Session(ws, ws.read_requirements(), lambda text: None)
    good = DesignModel.model_validate(placeholder_design())
    assert session.check_design(good).startswith("- warning: 'Member' is both")
    broken = placeholder_design()
    broken["classes"][1]["methods"][1]["contract"]["acceptance_criteria"] = ["REQ-005-AC1"]
    answer_text = session.check_design(DesignModel.model_validate(broken))
    # REQ-005 is only "should", but UC-05 covers it: its criteria must reach the code.
    assert "- PROBLEM: REQ-005-AC2 is in no method contract" in answer_text
    assert session.diagram_source("class").startswith("@startuml")
    assert "SC-NEW-1" in session.diagram_source("SC-NEW-1")
    assert any("Checked the design" in e["action"] for e in read_events(ws.root))


def tool_call(name: str, arguments: dict) -> ModelResponse:
    call = ResponseFunctionToolCall(
        type="function_call", id="fc_1", call_id="call_1", name=name,
        arguments=json.dumps(arguments), status="completed",
    )  # fmt: skip
    usage = Usage(requests=1, input_tokens=30, output_tokens=10, total_tokens=40)
    return ModelResponse(output=[call], usage=usage, response_id=None)


def test_the_agent_can_call_check_design(ws, tmp_path):
    broken = placeholder_design()
    broken["scenarios"][0]["messages"][1]["call"] = "lend"
    _, fake = run(
        ws,
        [
            tool_call("check_design", {"design": broken}),
            result("ok", draft=draft()),
        ],
        tmp_path,
    )
    assert "SC-NEW-1 step 2 calls LoanService.lend" in prompts(fake)[1]  # tool output seen
    assert ws.read_design() is not None


def test_check_design_shows_the_design_format_to_the_model(ws):
    """Found in a real run: with the design as a JSON string, the model didn't know the
    format inside the tool and guessed it 8 times."""
    session = architect._Session(ws, ws.read_requirements(), lambda text: None)
    tool = next(t for t in session.tools() if t.name == "check_design")
    schema = json.dumps(tool.params_json_schema)
    assert "acceptance_criteria" in schema and "deployment_nodes" in schema


def test_a_broken_tool_call_is_reported_to_the_model_not_a_crash(ws, tmp_path):
    _, fake = run(
        ws,
        [tool_call("check_design", {"design": {"actors": 3}}), result("ok", draft=draft())],
        tmp_path,
    )
    assert "error" in prompts(fake)[1].lower()  # the model sees what was wrong
    assert ws.read_design() is not None


def test_a_first_draft_without_decisions_is_sent_back(ws, tmp_path):
    """Seen in a real run: a design with no decisions at all (the plan asks for a
    filled decisions.md)."""
    reply, fake = run(
        ws, [result("v1", draft=draft(decisions=[])), result("v2", draft=draft())], tmp_path
    )
    assert architect.NO_DECISIONS in prompts(fake)[1]
    assert len(ws.read_decisions().decisions) == 1


def test_a_missing_decision_is_not_called_blocking(ws, tmp_path):
    """F1 (2026-12-10 run): "listed in the Design tab, and the design can't be approved",
    but a missing decision is in neither: only the design check's problems are."""
    reply, _ = run(ws, [result("v", draft=draft(decisions=[]))] * 3, tmp_path)
    assert "can't be approved" not in reply.text
    assert f"they don't stop the approval, so check them yourself:\n- {architect.NO_DECISIONS}" in (
        reply.text
    )


def test_a_placeholder_in_a_decision_text_gets_the_real_id(ws, tmp_path):
    """F3 (2026-12-10 run): "D-NEW-3" stayed in another decision's rationale."""
    second = {**decision(2), "topic": "Loans in memory", "rationale": "Follows from D-NEW-1."}
    first = {**decision(1), "rationale": "A book is lent many times; see D-NEW-2 and UC-NEW-3."}
    run(ws, [result("v", draft=draft(decisions=[first, second]))], tmp_path)
    saved = ws.read_decisions().decisions
    assert saved[0].rationale == "A book is lent many times; see D-002 and UC-03."
    assert saved[1].rationale == "Follows from D-001."


def test_ids_the_agent_numbered_itself_are_replaced_once(ws, tmp_path):
    """Review of PR #14: D-002 and D-003 became D-001 and D-002, and replacing one after
    the other ({D-002: D-001, D-003: D-002}) gave both decisions the ID D-001."""
    first = {**decision(), "id": "D-002"}
    second = {**decision(), "id": "D-003", "topic": "Loans in memory",
              "rationale": "Follows from D-002; not like D-0021."}  # fmt: skip
    run(ws, [result("v", draft=draft(decisions=[first, second]))], tmp_path)
    saved = ws.read_decisions().decisions
    assert [d.id for d in saved] == ["D-001", "D-002"]
    assert saved[1].rationale == "Follows from D-001; not like D-0021."


def test_a_guessed_language_is_sent_back_to_ask_first(ws_without_language, tmp_path):
    ws = ws_without_language
    """R2, seen in real runs: with no language in the requirements, the model sometimes
    picked one itself instead of asking."""
    reply, fake = run(
        ws, [result("Design.", draft=draft()), result("?", [stack_question()])], tmp_path
    )
    assert "don't say which language to use" in prompts(fake)[1]
    assert ws.read_design() is None and architect.open_questions_to_answer(ws)


def test_a_language_from_the_requirements_or_an_answer_is_fine(ws, ws_without_language, tmp_path):
    run(ws, [result("Design.", draft=draft())], tmp_path)
    assert ws.read_design() is not None  # the requirements name Python: no guess
    other = ws_without_language
    run(other, [result("?", [stack_question()])], tmp_path)
    architect.record_answers(other, {"Q-001": "Python"})
    run(other, [result("Design.", draft=draft())], tmp_path)
    assert other.read_design() is not None  # it asked first


# ---------------------------------------------------------------- found in the step 8 check


def test_works_only_in_the_design_phase(tmp_path, monkeypatch):
    """R1: approved requirements alone aren't enough; the developer starts the phase."""
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    ws = Workspace.create("early")
    ws.write_requirements(example_requirements(), author="environment")
    PhaseController(ws).approve("requirements")  # but "Start design" not clicked
    reply, fake = run(ws, [], tmp_path)
    assert 'Click "Start design"' in reply.text and fake.models == {}


def test_language_names_with_versions(ws_without_language, tmp_path):
    from app.languages import is_supported, limitation

    assert is_supported("Python 3.12") and is_supported("python3") and is_supported("Python")
    assert limitation("Python 3") is None and "Java 21 isn't" in limitation("Java 21")
    ws = ws_without_language
    doc = ws.read_requirements()
    doc.requirements[0].description += " Written in Python."
    ws.write_requirements(doc, author="environment")
    PhaseController(ws).approve("requirements")
    design = placeholder_design()
    design["tech_stack"]["language"] = "Python 3.12"
    run(ws, [result("Design.", draft=draft(design))], tmp_path)
    assert ws.read_design() is not None  # named in the requirements: not a guess


def test_running_out_of_steps_is_retried(ws, tmp_path, monkeypatch):
    original = architect._ask
    answers = iter([None, "real"])

    async def flaky(*args, **kwargs):
        return None if next(answers) is None else await original(*args, **kwargs)

    monkeypatch.setattr(architect, "_ask", flaky)
    run(ws, [result("Design.", draft=draft())], tmp_path)
    assert ws.read_design() is not None
    assert any("Ran out of steps" in e["action"] for e in read_events(ws.root))


def test_tools_switch_off_after_ten_calls_even_if_never_clean(ws):
    session = architect._Session(ws, ws.read_requirements(), lambda text: None)
    broken = placeholder_design()
    broken["use_cases"][0]["requirement_ids"] = []
    model = DesignModel.model_validate(broken)
    for _ in range(4):
        session.check_design(model)  # never clean
    for _ in range(5):
        session.diagram_source("class")
    assert session.tools_enabled()
    session.diagram_source("class")  # the 10th call
    assert not session.tools_enabled()


@pytest.mark.parametrize(
    ("text", "plain"),
    [
        (
            "so treat this as **covered_by_decision = false** here",
            "so treat this as not covered by a recorded decision here",
        ),
        (
            "plainly (covered_by_decision = false), the reason",
            "plainly (not covered by a recorded decision), the reason",
        ),
        ("`covered_by_decision=true`", "covered by a recorded decision"),
        ("D-005 covers it.", "D-005 covers it."),
    ],
)
def test_an_explanation_says_it_in_words_not_with_our_field_name(text, plain):
    """Found in the check after step 21: "treat this as **covered_by_decision = false**"."""
    assert architect._plain(text) == plain


def test_a_proposal_without_a_summary_is_named_after_the_request(designed, tmp_path):
    """Found in the check after step 21: a proposal titled only "Design change:"."""
    new = current_draft(designed)
    new["design"]["classes"][4]["attributes"].append({"name": "isbn", "type": "str"})
    run(designed, [result("", draft=new)], tmp_path, developer_message="Books need an ISBN")
    (proposal,) = designed.list_proposals()
    assert proposal.label == "Design change: Books need an ISBN"
