"""Step 6: the Requirements Analyst's flow, with a fake model (no API, no cost)."""

import asyncio
import json

import pytest

from app import config
from app.agents import requirements as analyst
from app.core.ids import AgentOutputError
from app.core.llm import LLMError
from app.core.phases import PhaseController
from app.core.requirements_check import blocking_problem, check
from app.core.schemas import RequirementsDoc
from app.core.workspace import Workspace
from tests import factories
from tests.test_llm import managed
from tests.test_llm_openrouter import ScriptedProvider, answer

MODEL = config.MODEL


def result(message="ok", questions=(), draft=None, answered=()) -> str:
    return json.dumps(
        {
            "message": message,
            "questions": list(questions),
            "draft": draft,
            "answered_questions": [{"id": i, "answer": a} for i, a in answered],
        }
    )


def question(n: int, text: str = "Web or command line?", answers=None, several=False) -> dict:
    return {
        "id": f"Q-NEW-{n}",
        "question": text,
        "why": "Decides the interface.",
        "suggested_answers": answers or ["Web", "Command line"],
        "several": several,
    }


def requirement(rid: str, title: str, criteria: list[str] | None = None, source="description"):
    criteria = criteria if criteria is not None else [f"{rid}-AC-NEW-1"]
    return {
        "id": rid,
        "title": title,
        "type": "functional",
        "priority": "must",
        "description": f"The system shall {title.lower()}.",
        "acceptance_criteria": [{"id": c, "text": "Given x, when y, then z."} for c in criteria],
        "source": source,
    }


def draft(*reqs, new_questions=(), deletions=()) -> dict:
    return {
        "requirements": list(reqs),
        "new_open_questions": list(new_questions),
        "deletions": list(deletions),
    }


@pytest.fixture
def ws(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    return Workspace.create("todo", description="I want a to-do app.")


def run(ws, answers, tmp_path, **kwargs):
    fake = ScriptedProvider({MODEL: [answer(a) for a in answers]})
    reply = asyncio.run(
        analyst.run_analyst(ws, lambda text: None, provider=managed(fake, tmp_path), **kwargs)
    )
    return reply, fake


# ---------------------------------------------------------------- clarification


def test_questions_are_saved_with_real_ids_and_listed_in_the_reply(ws, tmp_path):
    reply, _ = run(
        ws, [result("Some things are unclear.", [question(1), question(2, "Users?")])], tmp_path
    )
    doc = ws.read_requirements()
    assert [(q.id, q.round, q.status) for q in doc.open_questions] == [
        ("Q-001", 1, "open"),
        ("Q-002", 1, "open"),
    ]
    assert doc.open_questions[0].suggested_answers == ["Web", "Command line"]
    assert "round 1 of at most 3" in reply.text and "- Users?" in reply.text
    assert [q.id for q in analyst.open_questions_to_answer(doc)] == ["Q-001", "Q-002"]


def test_a_question_with_independent_answers_is_ticked_and_has_no_other(ws, tmp_path):
    """Karla's KS7: devices were offered as exclusive options, and round 3 had both
    "Other (describe)" and the form's own answer."""
    devices = ["Desktop browsers", "Phones", "Other (describe)", "something else"]
    run(ws, [result("?", [question(1, "Which devices?", devices, several=True)])], tmp_path)
    saved = ws.read_requirements().open_questions[0]
    assert (saved.suggested_answers, saved.several) == (["Desktop browsers", "Phones"], True)
    assert analyst.suggestions(["Otherwise empty", "Other: say which"]) == ["Otherwise empty"]
    # Review of PR #13: an answer that starts with "Other" is still an answer.
    kept = ["Other players can see the score", "Something else happens: the game ends"]
    dropped = ["Other", "Other, please specify", "Something else?", "Anything else …"]
    assert analyst.suggestions(kept + dropped) == kept


def test_answers_that_exclude_each_other_are_picked_whatever_the_model_said(ws, tmp_path):
    """N9 (the showcase run after step 51): "Desktop browsers only" and "Desktop and mobile
    browsers" could both be ticked."""
    devices = ["Desktop browsers only.", "Desktop and mobile browsers."]
    features = ["A turn indicator.", "A winner message.", "Commonly known, not only here."]
    asked = [question(1, "Which devices?", devices, several=True),
             question(2, "Which feedback?", features[:2], several=True),
             question(3, "Which feedback?", features, several=True)]  # fmt: skip
    run(ws, [result("?", asked)], tmp_path)
    saved = ws.read_requirements().open_questions
    assert [q.several for q in saved] == [False, True, False]
    assert analyst.several(analyst.AnalystQuestion(
        id="Q-NEW-1", question="?", why="", suggested_answers=[], several=False
    ), ["Desktop", "Phone"]) is False  # fmt: skip


def test_answers_and_skips_are_recorded(ws, tmp_path):
    run(ws, [result("?", [question(1), question(2, "Users?")])], tmp_path)
    analyst.record_answers(ws, {"Q-001": "Web", "Q-002": None})
    doc = ws.read_requirements()
    assert [(q.status, q.answer) for q in doc.open_questions] == [
        ("answered", "Web"),
        ("skipped", None),
    ]
    prompt = analyst.build_input(ws, doc)
    assert "answer: Web" in prompt and "skipped by the developer (don't decide it)" in prompt


def test_first_draft_is_saved_directly_with_real_ids(ws, tmp_path):
    run(ws, [result("?", [question(1)])], tmp_path)
    analyst.record_answers(ws, {"Q-001": "Web"})
    reply, _ = run(
        ws,
        [
            result(
                "Draft: REQ-NEW-1 covers adding tasks.",
                draft=draft(
                    requirement("REQ-NEW-1", "Add a task", source="Q-001"),
                    new_questions=[question(1, "Due dates?")],
                ),
            )
        ],
        tmp_path,
    )
    doc = ws.read_requirements()
    assert [r.id for r in doc.requirements] == ["REQ-001"]
    assert doc.requirements[0].acceptance_criteria[0].id == "REQ-001-AC1"
    assert doc.requirements[0].source == "Q-001"
    assert [q.id for q in doc.open_questions] == ["Q-001", "Q-002"]  # old one kept, new one added
    assert "REQ-001 covers adding tasks" in reply.text  # placeholder replaced in the chat
    assert ws.load_state().artefacts["requirements"] == "draft"
    assert ws.list_proposals() == []  # the first draft isn't a proposal (R5)


def test_after_three_rounds_a_draft_is_forced(ws, tmp_path):
    for n in range(3):
        run(ws, [result("?", [question(1, f"Question {n}")])], tmp_path)
        doc = ws.read_requirements()
        analyst.record_answers(ws, {q.id: "yes" for q in analyst.open_questions_to_answer(doc)})
    assert analyst.rounds_done(ws.read_requirements()) == 3
    assert "Write the requirements draft now" in analyst.build_input(ws, ws.read_requirements())
    # The agent still only asks: it's asked once more, then a clear error.
    with pytest.raises(LLMError, match="didn't write a draft"):
        run(ws, [result("?", [question(1)]), result("?", [question(1)])], tmp_path)
    reply, fake = run(
        ws,
        [
            result("?", [question(1)]),
            result("ok", draft=draft(requirement("REQ-NEW-1", "Add a task"))),
        ],
        tmp_path,
    )
    assert fake.models[MODEL].calls == 2 and len(ws.read_requirements().requirements) == 1


def test_a_forced_draft_sent_back_must_come_back_as_a_draft(ws, tmp_path, monkeypatch):
    """Review of PR #12: the second answer, after one that couldn't be saved, answered with
    questions only, and a clarification round was saved although a draft was required."""
    handle = analyst._handle_clarification
    calls = []

    def first_cannot_be_saved(*args):
        calls.append(args)
        if len(calls) == 1:
            raise AgentOutputError("These existing elements are missing: Q-001.")
        return handle(*args)

    monkeypatch.setattr(analyst, "_handle_clarification", first_cannot_be_saved)
    first = result("ok", draft=draft(requirement("REQ-NEW-1", "Add a task")))
    with pytest.raises(LLMError, match="didn't write a draft"):
        run(ws, [first, result("?", [question(1)])], tmp_path, force_draft=True)
    assert len(calls) == 1  # the questions weren't saved as another round


def test_enough_button_forces_the_draft_early(ws, tmp_path):
    run(ws, [result("?", [question(1)])], tmp_path)
    assert "Write the requirements draft now" in analyst.build_input(
        ws, ws.read_requirements(), force_draft=True
    )


# ---------------------------------------------------------------- editing


@pytest.fixture
def with_draft(ws, tmp_path):
    run(
        ws,
        [
            result(
                "ok",
                draft=draft(
                    requirement("REQ-NEW-1", "Add a task"),
                    requirement("REQ-NEW-2", "Delete a task"),
                    requirement("REQ-NEW-3", "Edit a task"),
                ),
            )
        ],
        tmp_path,
    )
    return ws


def test_change_request_becomes_a_proposal_not_a_direct_save(with_draft, tmp_path):
    ws = with_draft
    before = ws.head()
    reply, _ = run(
        ws,
        [
            result(
                "Split REQ-003 into REQ-NEW-1 and REQ-NEW-2.",
                draft=draft(
                    requirement("REQ-001", "Add a task", ["REQ-001-AC1"]),
                    requirement("REQ-002", "Delete a task", ["REQ-002-AC1"]),
                    requirement("REQ-NEW-1", "Edit the title"),
                    requirement("REQ-NEW-2", "Edit the due date"),
                    deletions=["REQ-003"],
                ),
            )
        ],
        tmp_path,
        developer_message="Split REQ-003",
    )
    assert ws.head() == before  # nothing saved yet
    proposal = ws.list_proposals()[0]
    proposed = RequirementsDoc.model_validate(
        __import__("yaml").safe_load((proposal.path / "requirements/requirements.yaml").read_text())
    )
    assert [r.id for r in proposed.requirements] == ["REQ-001", "REQ-002", "REQ-004", "REQ-005"]
    assert "REQ-004 and REQ-005" in reply.text and "Proposed changes" in reply.text


def test_answering_an_open_question_in_the_chat_closes_it(ws, tmp_path):
    """Found in the step 6 check: questions left open in the draft could never be
    closed, because the agent had no way to say which one an answer belongs to."""
    run(
        ws,
        [
            result(
                "Draft.",
                draft=draft(
                    requirement("REQ-NEW-1", "Add a task"), new_questions=[question(1, "Due?")]
                ),
            )
        ],
        tmp_path,
    )
    run(
        ws,
        [
            result(
                "Added due dates (Q-001).",
                draft=draft(
                    requirement("REQ-001", "Add a task", ["REQ-001-AC1"]),
                    requirement("REQ-NEW-1", "Set a due date"),
                ),
                answered=[("Q-001", "Yes, optional due dates"), ("Q-999", "unknown ID")],
            )
        ],
        tmp_path,
        developer_message="Q-001: yes, optional due dates",
    )
    ws.accept_proposal(ws.list_proposals()[0].id)
    doc = ws.read_requirements()
    assert [(q.id, q.status, q.answer) for q in doc.open_questions] == [
        ("Q-001", "answered", "Yes, optional due dates")
    ]  # an unknown question ID is ignored
    assert [r.id for r in doc.requirements] == ["REQ-001", "REQ-002"]


def test_an_answer_brings_at_most_one_new_open_question(ws, tmp_path):
    """Found in the 2026-12-10 run: every answer in the chat brought new open questions
    (Q-007 to Q-011 after two answers), so the requirements never came to an end."""
    first = draft(requirement("REQ-NEW-1", "Add a task"), new_questions=[question(1, "Due?")])
    run(ws, [result("Draft.", draft=first)], tmp_path)
    more = [question(1, "Reminders?"), question(2, "Time zones?"), question(3, "Repeat?")]
    reply, _ = run(
        ws,
        [
            result(
                "Added due dates.",
                draft=draft(
                    requirement("REQ-001", "Add a task", ["REQ-001-AC1"]), new_questions=more
                ),
                answered=[("Q-001", "Yes, optional due dates")],
            )
        ],  # fmt: skip
        tmp_path,
        developer_message="Q-001: yes, optional due dates",
    )
    ws.accept_proposal(ws.list_proposals()[0].id)
    open_now = [q.question for q in ws.read_requirements().open_questions if q.status == "open"]
    assert open_now == ["Reminders?"]
    assert "tell me if one matters:\n- Time zones?\n- Repeat?" in reply.text


def test_the_questions_left_out_are_named_when_nothing_changes(ws, tmp_path, monkeypatch):
    """Review of PR #14: the answer "nothing in the requirements changed" left out the new
    questions that weren't added, so they were lost."""
    first = draft(requirement("REQ-NEW-1", "Add a task"), new_questions=[question(1, "Due?")])
    run(ws, [result("Draft.", draft=first)], tmp_path)
    monkeypatch.setattr(type(ws), "diff_artefact", lambda self, model: "")
    more = [question(1, "Reminders?"), question(2, "Time zones?")]
    reply, _ = run(
        ws,
        [
            result(
                "Nothing new.",
                draft=draft(
                    requirement("REQ-001", "Add a task", ["REQ-001-AC1"]), new_questions=more
                ),
                answered=[("Q-001", "Yes")],
            )
        ],  # fmt: skip
        tmp_path,
        developer_message="Q-001: yes",
    )
    assert "(Nothing in the requirements changed.)" in reply.text
    assert "tell me if one matters:\n- Time zones?" in reply.text


def test_answers_in_the_chat_are_kept_when_the_analyst_asks_another_round(ws, tmp_path):
    """Seen in a real run (2026-11-24): the round-1 answers were given in the chat, the
    analyst asked a second round, and the answers were lost, so it later called them
    unanswered and left those topics out of the draft."""
    run(ws, [result("?", [question(1), question(2, "Users?")])], tmp_path)
    reply, _ = run(
        ws,
        [
            result(
                "Thanks. One more thing.",
                [question(1, "Due dates?")],
                answered=[("Q-001", "Web"), ("Q-002", "Up to 5 people"), ("Q-999", "unknown")],
            )
        ],
        tmp_path,
        developer_message="1) Web 2) Up to 5 people",
    )
    doc = ws.read_requirements()
    assert [(q.id, q.round, q.status, q.answer) for q in doc.open_questions] == [
        ("Q-001", 1, "answered", "Web"),
        ("Q-002", 1, "answered", "Up to 5 people"),
        ("Q-003", 2, "open", None),
    ]
    assert "round 2 of at most 3" in reply.text
    prompt = analyst.build_input(ws, doc)
    assert "answer: Web" in prompt and "answer: Up to 5 people" in prompt


def test_the_analyst_sees_the_recent_chat(with_draft, tmp_path):
    """Found in the step 6 check: the analyst asked "which one do you mean?", and the
    reply reached it without its own question, so it couldn't make sense of it."""
    from app.core.chat import ChatLog, open_exchange

    chat = ChatLog(with_draft.root)
    chat.append("developer", "Make the task one optional")
    chat.append(
        "system", "Sending this to the analyst.", context={"routed_to": "Requirements Analyst"}
    )
    chat.append("assistant", "Which one: REQ-002 or REQ-003?", agent="Requirements Analyst")
    chat.append("developer", "The second")
    _, fake = run(with_draft, [result("ok")], tmp_path, developer_message="The second")
    prompt = analyst.build_input(
        with_draft,
        with_draft.read_requirements(),
        "The second",
        chat=open_exchange(with_draft.root, "Requirements Analyst", "The second"),
    )
    assert "RECENT CHAT (oldest first):\nDeveloper: Make the task one optional\n" in prompt
    assert "Requirements Analyst: Which one: REQ-002 or REQ-003?" in prompt
    assert "Sending this" not in prompt  # system lines left out
    assert prompt.count("The second") == 1  # the current message only once
    assert "RECENT CHAT" not in analyst.build_input(with_draft, with_draft.read_requirements())


def test_proposal_label_is_one_line(with_draft, tmp_path):
    run(
        with_draft,
        [
            result(
                "Renamed.\n\nAlso kept the rest.",
                draft=draft(
                    requirement("REQ-001", "Add a new task", ["REQ-001-AC1"]),
                    requirement("REQ-002", "Delete a task", ["REQ-002-AC1"]),
                    requirement("REQ-003", "Edit a task", ["REQ-003-AC1"]),
                ),
            )
        ],
        tmp_path,
        developer_message="Rename REQ-001",
    )
    assert "\n" not in with_draft.list_proposals()[0].label


def test_question_about_requirements_changes_nothing(with_draft, tmp_path):
    reply, _ = run(
        with_draft,
        [result("Because it is about access.")],
        tmp_path,
        developer_message="Why is REQ-002 there?",
    )
    assert reply.text == "Because it is about access." and with_draft.list_proposals() == []


def _dropped() -> str:
    return result(
        "Changed.",
        draft=draft(
            requirement("REQ-001", "Add a task", ["REQ-001-AC1"]),
            requirement("REQ-002", "Delete a task", ["REQ-002-AC1"]),
        ),
    )


def test_silently_dropping_a_requirement_is_rejected(with_draft, tmp_path):
    """Sent back once with the problem, then the job ends with it (step 48)."""
    with pytest.raises(LLMError, match="answer can't be saved: .*REQ-003"):
        run(with_draft, [_dropped(), _dropped()], tmp_path, developer_message="Rename REQ-001")
    assert with_draft.list_proposals() == []


def test_an_answer_that_cannot_be_saved_goes_back_with_the_problem(with_draft, tmp_path):
    """Karla's large project: asked to remove a duplicate criterion, it dropped one without
    listing it as deleted, and the job ended; she had to retry (step 48)."""
    fixed = result(
        "Removed REQ-003.",
        draft=draft(
            requirement("REQ-001", "Add a task", ["REQ-001-AC1"]),
            requirement("REQ-002", "Delete a task", ["REQ-002-AC1"]),
            deletions=["REQ-003"],
        ),
    )
    reply, fake = run(with_draft, [_dropped(), fixed], tmp_path,
                      developer_message="Remove REQ-003")  # fmt: skip
    told = json.dumps(fake.models[MODEL].inputs[-1])
    assert "IMPORTANT: your last answer couldn't be saved: These existing elements" in told
    assert "REQ-003" in told and "I've proposed this change" in reply.text
    assert len(with_draft.list_proposals()) == 1


def test_answer_with_duplicate_ids_is_asked_for_again(with_draft, tmp_path):
    duplicate = result(
        "Changed.",
        draft=draft(
            requirement("REQ-001", "Add a task", ["REQ-001-AC1"]),
            requirement("REQ-002", "Delete a task", ["REQ-001-AC1"]),  # wrong: REQ-001's ID
            requirement("REQ-003", "Edit a task", ["REQ-003-AC1"]),
        ),
    )
    good = result(
        "Changed.",
        draft=draft(
            requirement("REQ-001", "Add a new task", ["REQ-001-AC1"]),
            requirement("REQ-002", "Delete a task", ["REQ-002-AC1"]),
            requirement("REQ-003", "Edit a task", ["REQ-003-AC1"]),
        ),
    )
    _, fake = run(with_draft, [duplicate, good], tmp_path, developer_message="Rename REQ-001")
    assert fake.models[MODEL].calls == 2 and len(with_draft.list_proposals()) == 1


# ---------------------------------------------------------------- approval + quality


def test_approval_needs_requirements_with_criteria(ws, tmp_path):
    controller = PhaseController(ws)
    run(ws, [result("?", [question(1)])], tmp_path)  # only questions so far
    ok, reason = controller.can_approve("requirements")
    assert not ok and reason == "There are no requirements yet."

    doc = factories.requirements(2)
    doc.requirements[1].acceptance_criteria = []
    ws.write_requirements(doc, author="environment")
    ok, reason = controller.can_approve("requirements")
    assert not ok and "REQ-002 has no acceptance criteria" in reason


def test_broken_requirements_file_blocks_approval_with_a_reason(ws):
    ws.write_requirements(factories.requirements(1), author="environment")
    (ws.root / "requirements/requirements.yaml").write_text("requirements: [broken")
    ok, reason = PhaseController(ws).can_approve("requirements")
    assert not ok and "can't be read" in reason


def test_quality_check():
    doc = factories.requirements(3)
    doc.requirements[0].title = "Responsive app"
    doc.requirements[0].description = "The app must be fast and user-friendly."
    doc.requirements[0].acceptance_criteria[0].text = "Given a list, when it opens, then it shows."
    doc.requirements[1].description = "Each task has a priority: low, medium, or high."
    doc.requirements[2].title = "Requirement 2."  # (almost) the same title as REQ-002
    kinds = {(p.kind, p.element) for p in check(doc)}
    assert ("vague", "REQ-001") in kinds
    assert ("vague", "REQ-002") not in kinds  # "high"/"low" as values aren't vague
    assert ("duplicate", "REQ-002, REQ-003") in kinds
    assert blocking_problem(doc) is None  # warnings only


def test_agent_input_is_deterministic(ws, tmp_path):
    run(ws, [result("?", [question(1)])], tmp_path)
    first = analyst.build_input(ws, ws.read_requirements(), "Hello")
    second = analyst.build_input(ws, ws.read_requirements(), "Hello")
    assert first == second and str(ws.root) not in first


@pytest.mark.parametrize(
    ("title", "clean"),
    [
        ("REQ-013 (must) Renew a loan once", "Renew a loan once"),
        ("REQ-NEW-1: Add a book", "Add a book"),
        ("REQ-002 — Register members", "Register members"),
        ("Renew a loan once", "Renew a loan once"),
        ("Requirements export", "Requirements export"),
        ("REQ-004", "REQ-004"),  # nothing else left: keep it
    ],
)
def test_a_title_loses_its_own_id_and_priority(title, clean):
    """Seen in a step 20 showcase: "REQ-013 (must) Renew a loan once", copied from a plan."""
    from app.agents.requirements import _clean_title

    assert _clean_title(title) == clean
