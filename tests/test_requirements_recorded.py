"""Step 6: the Requirements Analyst's behaviour with the real model, replayed from
recorded answers in tests/llm_cache/ (free, same result every time).

To re-record after changing the analyst's instructions (costs a few cents):
    LLM_CACHE_MODE=record pytest tests/test_requirements_recorded.py
"""

import asyncio

from app.agents import requirements as analyst
from app.core.requirements_check import blocking_problem
from app.core.workspace import Workspace


def step(ws, **kwargs):
    return asyncio.run(analyst.run_analyst(ws, lambda text: None, **kwargs))


def test_vague_description_to_questions_to_draft_to_change_request():
    ws = Workspace.create("todo-recorded", description="I want a to-do app.")

    # A vague description leads to clarifying questions, not guesses.
    step(ws)
    questions = analyst.open_questions_to_answer(ws.read_requirements())
    assert len(questions) >= 3
    assert all(q.why and len(q.suggested_answers) >= 2 for q in questions)

    # Answer with the first suggestion each, skip the last one, then ask for the draft.
    skipped = questions[-1]
    answers = {q.id: q.suggested_answers[0] for q in questions}
    answers[skipped.id] = None
    analyst.record_answers(ws, answers)
    step(ws, force_draft=True)
    doc = ws.read_requirements()
    assert len(doc.requirements) >= 3
    assert all(r.acceptance_criteria for r in doc.requirements)
    assert blocking_problem(doc) is None
    assert all(r.id.startswith("REQ-") and "NEW" not in r.id for r in doc.requirements)

    # A precise change request becomes a proposal with new IDs, not a direct save.
    # (Which ID is "adding a task" differs between drafts, so it's looked up; a vague
    # request makes the analyst ask instead, which is also correct behaviour.)
    target = next(
        (r for r in doc.requirements if "add" in r.title.lower() or "create" in r.title.lower()),
        doc.requirements[0],
    )
    before, ids_before = ws.head(), [r.id for r in doc.requirements]
    step(
        ws,
        developer_message=(
            f"Split {target.id} ('{target.title}') into two requirements: one for adding a "
            "task with a title, and one for rejecting a task whose title is empty. A title "
            "of only spaces counts as empty; this rule only applies when adding; the user "
            "sees the message 'Title is required'. Keep everything else unchanged."
        ),
    )
    assert ws.head() == before
    proposals = ws.list_proposals()
    assert len(proposals) == 1
    ws.accept_proposal(proposals[0].id)
    ids_after = [r.id for r in ws.read_requirements().requirements]
    # A split may keep the old requirement (narrowed) and add one, or replace it by two.
    new_ids = set(ids_after) - set(ids_before)
    assert len(new_ids) >= 1
    assert set(ids_before) - {target.id} <= set(ids_after)  # nothing else was lost
    highest_before = max(int(i.split("-")[1]) for i in ids_before)
    assert all(int(i.split("-")[1]) > highest_before for i in new_ids)  # never reused

    # Answering the skipped question later in the chat closes it (in a proposal).
    step(
        ws,
        developer_message=(
            f"About {skipped.id} ('{skipped.question}'): {skipped.suggested_answers[0]}. "
            "Update the requirements if needed."
        ),
    )
    proposals = ws.list_proposals()
    assert len(proposals) == 1
    ws.accept_proposal(proposals[0].id)
    closed = next(q for q in ws.read_requirements().open_questions if q.id == skipped.id)
    assert closed.status == "answered" and closed.answer
