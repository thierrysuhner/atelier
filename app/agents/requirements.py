"""P1 — the Requirements Analyst (step 6).

Turns the developer's (possibly vague) description into structured requirements.
It asks clarifying questions instead of guessing (R2); every question and answer
is kept as an open question in requirements.yaml, so requirements can name the
answer they came from.

Flow:
    clarify:  description -> questions (round 1) -> answers -> more questions or the
              first draft (max MAX_ROUNDS rounds; "Enough" forces the draft).
              The first draft is saved directly as a draft (R5).
    edit:     once requirements exist, a chat message ("split REQ-003") becomes a
              proposal with a diff, which the developer accepts or discards (R5).
"""

from __future__ import annotations

import re
from typing import Any

import yaml
from pydantic import BaseModel, Field, ValidationError, model_validator

from app.core.chat import ChatLog, Reply, discussion, not_an_answer, open_exchange, title
from app.core.ids import AgentOutputError
from app.core.jobs import Progress
from app.core.llm import LLMError, log_event, make_agent, run_agent
from app.core.phases import register_check
from app.core.requirements_check import blocking_problem
from app.core.schemas import ID_PATTERNS, OpenQuestion, Requirement, RequirementsDoc
from app.core.workspace import Workspace, WorkspaceError

AGENT_NAME = "Requirements Analyst"
MAX_ROUNDS = 3

# ---------------------------------------------------------------- output format


class NewQuestion(BaseModel):
    id: str = Field(
        description="Q-NEW-1, Q-NEW-2, ... (always this format for new questions)",
        json_schema_extra={"pattern": f"^{ID_PATTERNS['Q']}$"},
    )
    question: str
    why: str = Field(description="why the answer matters for the requirements")
    suggested_answers: list[str] = Field(description="2 to 4 short, likely answers")


class AnalystQuestion(NewQuestion):
    """The analyst's question (step 51, KS7); the Architect's keep `NewQuestion` as it was."""

    several: bool = Field(
        description="true only when every combination of the answers can hold together; "
        "false: pick one"
    )


class AnsweredQuestion(BaseModel):
    id: str = Field(
        description="ID of an existing open or skipped question, e.g. Q-003",
        json_schema_extra={"pattern": f"^{ID_PATTERNS['Q']}$"},
    )
    answer: str = Field(description="the developer's answer, in their words")


class RequirementsDraft(BaseModel):
    requirements: list[Requirement] = Field(
        description="ALL requirements (also the unchanged ones, with their IDs)"
    )
    new_open_questions: list[AnalystQuestion] = Field(
        description="things you could not decide from what the developer said"
    )
    deletions: list[str] = Field(description="IDs of requirements removed on purpose")

    @model_validator(mode="after")
    def _unique_ids(self) -> RequirementsDraft:
        # Checked here (not only when the document is built), so an answer with
        # duplicate IDs is rejected by the answer check and asked for again.
        RequirementsDoc(project="check", initial_description="", requirements=self.requirements)
        ids = [q.id for q in self.new_open_questions]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate IDs in new_open_questions")
        return self


class AnalystResult(BaseModel):
    message: str = Field(description="one to three sentences to the developer")
    questions: list[AnalystQuestion] = Field(
        description="clarifying questions; empty when you write a draft"
    )
    draft: RequirementsDraft | None = Field(
        description="the requirements, or null while you still need answers"
    )
    # Here, not in the draft: answers given in the chat must also be kept when the reply
    # is another round of questions (seen in a real run: round-1 answers were lost).
    answered_questions: list[AnsweredQuestion] = Field(
        description="existing open or skipped questions that the developer's message answers"
    )


INSTRUCTIONS = f"""\
You are the Requirements Analyst in a software engineering environment. A developer
describes software they want; you turn it into precise, testable requirements. The
developer reviews everything you produce.

Never guess. If something important is missing or ambiguous, ask.

When you ask (field "questions", "draft" = null):
- Ask 3 to 6 questions per round about what is missing or ambiguous: who uses it,
  the main tasks, which data is stored, rules and limits, the interface (web page,
  command line, ...), whether data must be kept between sessions, and non-functional
  needs (how fast, how many users, security) as concrete numbers.
- Don't ask what the description or earlier answers already say.
- Ask another round only if the answers raised something that really changes the
  requirements. Otherwise write the draft: fewer rounds are better.
- Don't ask about programming languages or frameworks; that is decided later in design.
  But if the developer names a language, framework, or database, write it down as a
  non-functional requirement (e.g. "The system is written in Python with Flask."):
  the Architect sees only the requirements, not the description.
- Each question: a short "why" and 2 to 4 short suggested answers, each a full answer
  on its own. Never "Other" or "Something else": the developer can always type their
  own answer. "several": true only when every combination of the answers can hold
  together (which features the page shows), so the developer ticks any of them.
  false when two answers are choices for the same thing ("desktop only" and "desktop
  and mobile"; a button "always there" and one "only after the game"), or when an
  answer says "only"; then the developer picks one. When in doubt, false: they can
  still type a combination.
- IDs: Q-NEW-1, Q-NEW-2, ...

When you write the requirements (field "draft"):
- Only what the developer described or answered. Never invent features. Things
  that are still unclear go to "new_open_questions" (IDs Q-NEW-1, ...).
- A skipped question means: don't decide it; leave that aspect out. Skipped and
  unanswered questions stay listed automatically, so never repeat them in
  "new_open_questions"; only add questions about new, different topics.
- After the developer answered a question, add a new open question only if their
  answer itself raises it, and at most one: the requirements must come to an end.
- Each requirement: a short title; type "functional" or "non-functional"; priority
  "must", "should", or "could"; a one-sentence description ("The system shall ...");
  1 to 4 acceptance criteria in Given/When/Then form that a test can check.
  Non-functional requirements need concrete numbers.
- "source": the question IDs the requirement is based on (e.g. "Q-002"), or
  "description".
- IDs: new requirements REQ-NEW-1, REQ-NEW-2, ...; their criteria
  REQ-NEW-1-AC-NEW-1, ...; existing requirements and criteria keep their IDs exactly.
- "deletions": only IDs of requirements the developer asked to remove.
- Never ask the developer about IDs; the environment assigns them.

Always (with questions or with a draft): "answered_questions": when the developer's
message answers one of the questions listed as "not answered yet" or "skipped", list
its ID and the answer, and change the requirements accordingly. Otherwise leave it empty.

When requirements already exist and the developer asks for a change: change only what
was asked, keep everything else and all IDs unchanged, and return the complete list.
If the developer only asks a question, answer it in "message" and return no draft.
The recent chat is included, so a reply to something you asked earlier makes sense.

At most {MAX_ROUNDS} rounds of questions; after that, write the draft.
"""


# ---------------------------------------------------------------- input


def _qa_section(doc: RequirementsDoc | None) -> str:
    if doc is None or not doc.open_questions:
        return "(none yet)"
    lines = []
    for q in doc.open_questions:
        if q.status == "answered":
            outcome = f"answer: {q.answer}"
        elif q.status == "skipped":
            outcome = "skipped by the developer (don't decide it)"
        else:
            outcome = "not answered yet"
        lines.append(f"- {q.id} (round {q.round}): {q.question}\n  {outcome}")
    return "\n".join(lines)


def _requirements_yaml(doc: RequirementsDoc) -> str:
    data = [r.model_dump(by_alias=True, mode="json") for r in doc.requirements]
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True)


def rounds_done(doc: RequirementsDoc | None) -> int:
    return max((q.round for q in doc.open_questions), default=0) if doc else 0


def build_input(
    ws: Workspace,
    doc: RequirementsDoc | None,
    developer_message: str | None = None,
    force_draft: bool = False,
    chat: list[tuple[str, str]] | None = None,
) -> str:
    """The agent's input. Deterministic (no dates, no paths), so answers can be replayed."""
    parts = [
        f"PROJECT: {ws.name}",
        f"DESCRIPTION FROM THE DEVELOPER:\n{ws.description() or '(none)'}",
        f"QUESTIONS ASKED SO FAR:\n{_qa_section(doc)}",
    ]
    if doc is not None and doc.requirements:
        parts.append(f"CURRENT REQUIREMENTS:\n{_requirements_yaml(doc)}")
        # The ski-app run (2026-12-11): asked to "solve the conflicts found", the analyst
        # looked for others of its own. Only when there are any (the recorded inputs stay).
        from app.agents.requirements_review import finding_text, known_conflicts

        found = known_conflicts(ws, doc)
        if found:
            listed = "\n".join(f"- {finding_text(f)}" for f in found)
            parts.append(
                "CONFLICTS AND OVERLAPS FOUND SO FAR (by the automatic check and the last "
                'review; "the conflicts" in the developer\'s message are these: resolve or '
                f"explain exactly these, don't look for others):\n{listed}"
            )
    if chat:
        lines = "\n".join(f"{speaker}: {text}" for speaker, text in chat)
        parts.append(f"RECENT CHAT (oldest first):\n{lines}")
    if developer_message:
        parts.append(f"MESSAGE FROM THE DEVELOPER:\n{developer_message}")
    if doc is not None and doc.requirements:
        task = "Requirements exist. Handle the developer's message (change or question)."
    elif force_draft or rounds_done(doc) >= MAX_ROUNDS:
        task = (
            "Write the requirements draft now (field 'draft'); ask no more questions. "
            "Put anything still unclear into new_open_questions."
        )
    else:
        task = (
            f"This is clarification round {rounds_done(doc) + 1} of at most {MAX_ROUNDS}. "
            "Ask questions, or write the draft if nothing important is unclear."
        )
    parts.append(f"YOUR TASK:\n{task}")
    return "\n\n".join(parts)


# ---------------------------------------------------------------- run


# "Other (describe)" next to the form's own answer field (KS7: round 3 offered both). Only
# the placeholder: "Other players can see the score" is an answer (review of PR #13).
_OTHER = re.compile(
    r"^\W*(?:other|something else|anything else|else)\s*(?:$|[:(,.?!…/\-–—])", re.IGNORECASE
)


def suggestions(answers: list[str]) -> list[str]:
    """The suggested answers without an "Other" one: the form always has a field for that."""
    return [a for a in answers if a.strip() and not _OTHER.match(a)]


# An answer that says "only" excludes the others (N9: "Desktop browsers only" and "Desktop
# and mobile browsers" could both be ticked).
_ONLY = re.compile(r"\bonly\b", re.IGNORECASE)


def several(question: AnalystQuestion, answers: list[str]) -> bool:
    """Checkboxes only when the answers can all hold: never next to an "only" answer."""
    return question.several and not any(_ONLY.search(a) for a in answers)


def _as_open_questions(questions: list[AnalystQuestion], round_number: int) -> list[OpenQuestion]:
    found = []
    for q in questions:
        answers = suggestions(q.suggested_answers)
        found.append(
            OpenQuestion(
                id=q.id,
                question=q.question,
                why=q.why,
                suggested_answers=answers,
                several=several(q, answers),
                round=round_number,
            )
        )
    return found


def _empty_doc(ws: Workspace) -> RequirementsDoc:
    return RequirementsDoc(project=ws.name, initial_description=ws.description(), requirements=[])


def _format_questions(questions: list[NewQuestion]) -> str:
    return "\n".join(f"- {q.question}" for q in questions)


async def _ask_agent(ws: Workspace, prompt: str, why: str, provider=None) -> AnalystResult:
    agent = make_agent(AGENT_NAME, INSTRUCTIONS, "thinking", output_type=AnalystResult)
    result = await run_agent(
        agent, prompt, ws.root, action="Work on the requirements", why=why, provider=provider
    )
    return result.final_output


async def run_analyst(
    ws: Workspace,
    progress: Progress,
    *,
    developer_message: str | None = None,
    force_draft: bool = False,
    provider=None,
) -> Reply:
    """One step of the analyst (a background job). Returns the reply for the chat.
    `provider` is only set by tests (a fake model)."""
    doc = ws.read_requirements()
    editing = doc is not None and bool(doc.requirements)
    must_draft = not editing and (force_draft or rounds_done(doc) >= MAX_ROUNDS)

    progress("The Requirements Analyst is reading the description and the answers …")
    # Only its own open question: a reply like "the second one" needs it (step 6 check).
    chat = open_exchange(ws.root, AGENT_NAME, developer_message) if developer_message else None
    prompt = build_input(ws, doc, developer_message, force_draft=must_draft, chat=chat)
    result = await _ask_agent(ws, prompt, "Clarify and write the requirements (P1)", provider)
    if must_draft and result.draft is None:
        progress("Asking the analyst again: a draft is needed now …")
        prompt += "\n\nIMPORTANT: return the field 'draft' now. Do not return only questions."
        result = await _ask_agent(ws, prompt, "A draft was requested", provider)
        if result.draft is None:
            raise LLMError("The Requirements Analyst didn't write a draft. Please try again.")

    for sent_back in (False, True):
        try:
            if editing:
                return _handle_edit(ws, doc, result)
            return _handle_clarification(ws, doc, result)
        except (AgentOutputError, ValidationError) as error:
            # Karla's large project: asked to remove a duplicate criterion, it dropped it
            # without listing it as deleted, and the job ended (step 48). Sent back once.
            problem = " ".join(str(error).split())[:500]
            if sent_back:
                raise LLMError(
                    f"The Requirements Analyst's answer can't be saved: {problem.rstrip('.')}. "
                    "Please try again."
                ) from error
            log_event(ws.root, AGENT_NAME, "Sent back: its answer can't be saved", problem)
            progress("Asking the analyst again: its answer can't be saved …")
            prompt += f"\n\nIMPORTANT: your last answer couldn't be saved: {problem} Fix that."
            result = await _ask_agent(ws, prompt, "Its answer couldn't be saved", provider)
            if must_draft and result.draft is None:
                # Review of PR #12: the second answer must be a draft too, not questions
                # (a round past MAX_ROUNDS).
                raise LLMError(
                    "The Requirements Analyst didn't write a draft. Please try again."
                ) from error
    raise AssertionError("unreachable")


class RequirementsAnswer(BaseModel):
    answer: str = Field(description="the answer to the developer's question")


EXPLAIN_INSTRUCTIONS = """\
You are the Requirements Analyst. The developer asks a question about the requirements.
Answer it from the description, the current requirements, the questions asked so far,
and the recent chat. Name requirements by their IDs. If the reason for something (for
example a priority) isn't recorded, say so plainly; never invent one. You change
nothing here: if the developer may want a change, say they can ask for it. Answer in
the language of the question.
"""


async def explain(
    ws: Workspace, progress: Progress, message: str, *, tab: str | None = None, provider=None
) -> Reply:
    """Questions about the requirements (step 11 check): read-only, with the discussion
    about the same tab, so follow-up questions work."""
    doc = ws.read_requirements()
    if doc is None or not doc.requirements:
        return Reply(AGENT_NAME, "There are no requirements yet to explain.")
    prompt = build_input(ws, doc, message, chat=discussion(ws.root, tab, message))
    prompt = prompt.rsplit("\n\nYOUR TASK:", 1)[0] + "\n\nYOUR TASK:\nAnswer; change nothing."
    progress("The Requirements Analyst is reading the requirements …")
    agent = make_agent(AGENT_NAME, EXPLAIN_INSTRUCTIONS, "working", output_type=RequirementsAnswer)
    known = {r.id for r in doc.requirements}
    answer, invented = "", []
    for _ in range(3):
        run = await run_agent(
            agent,
            prompt,
            ws.root,
            action="Answer a question about the requirements",
            why="The developer asked about the requirements (P1)",
            provider=provider,
        )
        answer = run.final_output.answer.strip()
        if not_an_answer(answer):
            prompt += "\n\nIMPORTANT: write the actual answer in 'answer'."
            continue
        invented = sorted(set(re.findall(r"\bREQ-\d+\b", answer)) - known)
        if not invented:
            return Reply(AGENT_NAME, answer)
        prompt += f"\n\nIMPORTANT: {', '.join(invented)} don't exist. Cite only real IDs."
    if not_an_answer(answer):
        raise LLMError("The Requirements Analyst didn't give an answer. Please ask again.")
    return Reply(AGENT_NAME, f"{answer}\n\n(Note: {', '.join(invented)} don't exist.)")


def _candidate(
    ws: Workspace, doc: RequirementsDoc | None, result: AnalystResult, round_number: int
) -> RequirementsDoc:
    """The full document the agent's draft would produce (old questions are always kept)."""
    assert result.draft is not None
    base = doc or _empty_doc(ws)
    try:
        return _build(base, result.draft, result.answered_questions, round_number)
    except ValidationError as error:
        problem = error.errors()[0]["msg"]
        raise LLMError(
            f"The Requirements Analyst's answer can't be used ({problem}). Please try again."
        ) from error


def _with_answers(
    questions: list[OpenQuestion], answered: list[AnsweredQuestion]
) -> list[OpenQuestion]:
    """The questions with the answers the developer gave in the chat."""
    answers = {a.id: a.answer.strip() for a in answered if a.answer.strip()}
    return [
        q.model_copy(update={"status": "answered", "answer": answers[q.id]})
        if q.id in answers and q.status != "answered"  # never overwrite a given answer
        else q
        for q in questions
    ]


# "REQ-013 (must) Renew a loan once": seen in a step 20 showcase, copied from a change plan.
_ID_IN_TITLE = re.compile(r"^\s*REQ-[\w-]+\s*(\((must|should|could|won't)\))?\s*[-—–:]?\s*", re.I)


def _clean_title(title: str) -> str:
    """A title without its own ID and priority in front (both are shown next to it)."""
    return _ID_IN_TITLE.sub("", title, count=1).strip() or title


def _build(
    base: RequirementsDoc,
    draft: RequirementsDraft,
    answered: list[AnsweredQuestion],
    round_number: int,
) -> RequirementsDoc:
    kept = _with_answers(base.open_questions, answered)
    return RequirementsDoc(
        project=base.project,
        initial_description=base.initial_description,
        requirements=[
            r.model_copy(update={"title": _clean_title(r.title)}) for r in draft.requirements
        ],
        open_questions=[*kept, *_as_open_questions(draft.new_open_questions, round_number)],
    )


def _real_ids(text: str, candidate: RequirementsDoc, saved: RequirementsDoc) -> str:
    """Replace placeholder IDs (REQ-NEW-1, ...) in the agent's message with the real IDs
    they got, so the chat matches the saved document. Order is preserved when saving."""
    mapping: dict[str, str] = {}
    for old, new in zip(candidate.requirements, saved.requirements, strict=False):
        mapping[old.id] = new.id
        for old_c, new_c in zip(old.acceptance_criteria, new.acceptance_criteria, strict=False):
            mapping[old_c.id] = new_c.id
    for old, new in zip(candidate.open_questions, saved.open_questions, strict=False):
        mapping[old.id] = new.id
    for placeholder in sorted((k for k in mapping if "NEW" in k), key=len, reverse=True):
        text = text.replace(placeholder, mapping[placeholder])
    return text


def _handle_clarification(
    ws: Workspace, doc: RequirementsDoc | None, result: AnalystResult
) -> Reply:
    if result.draft is not None and result.draft.requirements:
        candidate = _candidate(ws, doc, result, rounds_done(doc) or 1)
        saved = ws.apply_agent_output(candidate, deletions=result.draft.deletions)
        ws.write_requirements(
            saved, author="environment", message="First draft of the requirements"
        )
        count = len(saved.requirements)
        return Reply(
            AGENT_NAME,
            f"{_real_ids(result.message, candidate, saved)}\n\n"
            f"I wrote a first draft with {count} requirements. Review it "
            "in the Requirements tab: edit it there or tell me what to change here.",
        )
    if result.questions:
        base = doc or _empty_doc(ws)
        round_number = rounds_done(doc) + 1
        candidate = base.model_copy(
            update={
                "open_questions": [
                    *_with_answers(base.open_questions, result.answered_questions),
                    *_as_open_questions(result.questions, round_number),
                ]
            }
        )
        saved = ws.apply_agent_output(candidate)
        ws.write_requirements(
            saved, author="environment", message=f"Clarifying questions, round {round_number}"
        )
        return Reply(
            AGENT_NAME,
            f"{result.message}\n\nPlease answer my questions in the Requirements tab "
            f"(round {round_number} of at most {MAX_ROUNDS}):\n"
            f"{_format_questions(result.questions)}",
        )
    return Reply(AGENT_NAME, result.message)


MAX_NEW_AFTER_ANSWER = 1


def _fewer_new_questions(result: AnalystResult) -> tuple[AnalystResult, list[str]]:
    """Found in the 2026-12-10 run: every answer in the chat brought new open questions
    (Q-007 to Q-011 after two answers), so the requirements never came to an end. After an
    answer, one new question is kept; the others are only named in the reply."""
    draft = result.draft
    if draft is None or not result.answered_questions:
        return result, []
    extra = draft.new_open_questions[MAX_NEW_AFTER_ANSWER:]
    if not extra:
        return result, []
    kept = draft.model_copy(
        update={"new_open_questions": draft.new_open_questions[:MAX_NEW_AFTER_ANSWER]}
    )
    return result.model_copy(update={"draft": kept}), [q.question for q in extra]


def _handle_edit(ws: Workspace, doc: RequirementsDoc, result: AnalystResult) -> Reply:
    result, left_out = _fewer_new_questions(result)
    if left_out:
        log_event(
            ws.root, AGENT_NAME, f"Kept one new question after an answer, not {1 + len(left_out)}"
        )
    if result.draft is not None:
        candidate = _candidate(ws, doc, result, rounds_done(doc) or 1)
        changed = ws.apply_agent_output(candidate, deletions=result.draft.deletions)
        message = _real_ids(result.message, candidate, changed)
        # Named in either answer: with "nothing changed" they were lost (review of PR #14).
        later = (
            "\n\nI didn't add these as open questions, so the requirements can come to an "
            "end; tell me if one matters:\n" + "\n".join(f"- {q}" for q in left_out)
            if left_out
            else ""
        )
        if ws.diff_artefact(changed) == "":
            return Reply(AGENT_NAME, f"{message}\n\n(Nothing in the requirements changed.){later}")
        summary = " ".join(message.split())  # one line
        ws.propose_structured(changed, label=f"Requirements change: {title(summary)}")
        return Reply(
            AGENT_NAME,
            f"{message}\n\nI've proposed this change. Review the diff under "
            f'"Proposed changes" in the Requirements tab and accept or discard it.{later}',
        )
    if result.questions:
        return Reply(
            AGENT_NAME,
            f"{result.message}\n\nBefore I change anything:\n{_format_questions(result.questions)}",
        )
    return Reply(AGENT_NAME, result.message)


# ---------------------------------------------------------------- answers + start


def record_answers(ws: Workspace, answers: dict[str, str | None]) -> None:
    """Save the developer's answers (None = skipped) in requirements.yaml."""
    doc = ws.read_requirements()
    if doc is None:
        return
    questions = []
    for q in doc.open_questions:
        if q.id in answers and q.status == "open":
            answer = answers[q.id]
            q = q.model_copy(
                update={"status": "answered" if answer else "skipped", "answer": answer}
            )
        questions.append(q)
    ws.write_requirements(
        doc.model_copy(update={"open_questions": questions}),
        author="environment",
        message="Developer's answers",
    )


def open_questions_to_answer(doc: RequirementsDoc | None) -> list[OpenQuestion]:
    """The questions of the latest round that are still open (shown as a form)."""
    if doc is None or doc.requirements:
        return []
    return [q for q in doc.open_questions if q.status == "open"]


def _approval_check(ws: Workspace) -> str | None:
    try:
        return blocking_problem(ws.read_requirements())
    except WorkspaceError as error:  # a broken file blocks approval with a clear reason
        return str(error)


register_check("requirements", _approval_check)


def analyst_job(ws: Workspace, announcement: str, **kwargs: Any):
    """A background job for the UI buttons: announces itself in the chat (R7), runs the
    analyst, and puts its reply in the chat."""
    chat = ChatLog(ws.root)
    announced: list[bool] = []

    async def run(progress: Progress) -> Reply:
        if not announced:  # once, also on retry
            chat.append("system", announcement)
            announced.append(True)
        from app.agents.requirements_review import current_fingerprint, review_if_changed

        unchanged = current_fingerprint(ws)
        reply = await run_analyst(ws, progress, **kwargs)
        chat.append("assistant", reply.text, agent=reply.agent, context={"tab": "requirements"})
        found = await review_if_changed(ws, progress, unchanged)  # 2026-12-11: by itself
        if found:
            chat.append("assistant", found, agent=AGENT_NAME, context={"tab": "requirements"})
        return reply

    return run
