"""Step 11: the Orchestrator routes chat messages (fake model, no API)."""

import asyncio
import json
from unittest.mock import patch

import pytest
from agents.exceptions import MaxTurnsExceeded, ModelBehaviorError

from app.agents import architect, requirements, reviewer
from app.agents import orchestrator as o
from app.core import llm
from app.core.chat import (
    ChatLog,
    Reply,
    discussion,
    not_an_answer,
    open_exchange,
    read_events,
    title,
)
from app.core.jobs import JobRunner
from app.core.llm import LLMUnavailableError
from app.core.phases import PhaseController
from app.core.schemas import Requirement
from app.core.workspace import REQUIREMENTS_FILE, Workspace
from app.tools.example import create, example_requirements
from tests.test_architect import _remember_prompts, prompts, tool_call  # noqa: F401 (fixture)
from tests.test_llm import managed
from tests.test_llm_openrouter import ScriptedProvider, answer
from tests.test_requirements_agent import MODEL

CONTEXT = {"tab": "design"}


@pytest.fixture
def library(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    return create("library")  # design phase, approved requirements, design (draft)


def project_in_tests_phase():
    from tests.test_test_engineer import project

    return project()


def route_to(name: str, **arguments):
    return tool_call(name, {"why": "It fits.", **arguments})


def use_fake_model(monkeypatch, tmp_path, *steps):
    fake = ScriptedProvider({MODEL: list(steps)})
    monkeypatch.setattr(llm, "_default_provider", managed(fake, tmp_path))
    return fake


def fake_specialists(calls: list) -> dict:
    def make(name):
        def handler(ws, message, context, progress):
            calls.append((name, message, context.get("element")))
            return Reply("Specialist", f"{name} answered")

        return handler

    return {name: make(name) for name in o.SPECIALISTS}


def run_job(ws, message, context=CONTEXT):
    ChatLog(ws.root).append("developer", message, context=context)
    runner = JobRunner.for_workspace(ws.root)
    runner.submit("chat", o.chat_job(ws, message, context))
    return runner, runner.wait()


# ---------------------------------------------------------------- routing


@pytest.mark.parametrize("name", [n for n in o.SPECIALISTS if n != "consistency_keeper"])
def test_the_chosen_specialist_gets_the_message_unchanged(library, tmp_path, monkeypatch, name):
    flag = {"asks_for_change": False} if name in o.ASKED_TO_CHANGE else {}
    flag |= {"test_engineer": {"only_tests": False, "system": False},
             "run_tests": {"system": False}}.get(name, {})  # fmt: skip
    use_fake_model(monkeypatch, tmp_path, route_to(name, **flag))
    if name == "bug_fixer":  # without a failing test, a bug report gets its test first
        monkeypatch.setattr(o, "_failing_now", lambda ws: [{"name": "test_uc01_x"}])
    calls = []
    with patch.dict(o.SPECIALISTS, fake_specialists(calls)):
        _, job = run_job(library, "Do it", {"tab": "design", "element": "class:Loan"})
    assert job.status == "done"
    assert calls == [(name, "Do it", "class:Loan")]
    messages = ChatLog(library.root).messages()
    assert [m.role for m in messages] == ["developer", "system", "assistant"]
    assert messages[1].text == f"Orchestrator → {o.AGENT_OF[name]} ({o.DOING[name]}): It fits."
    assert messages[1].context["routed_to"] == o.AGENT_OF[name]
    actions = [e["action"] for e in read_events(library.root)]
    assert f"Handled by {o.AGENT_OF[name]}" in actions  # the activity feed (R7)


def test_plan_why_goes_to_the_architect(library, tmp_path, monkeypatch):
    explanation = json.dumps(
        {
            "answer": "A book is lent many times over, as decided in D-002.",
            "cited": ["D-002"],
            "covered_by_decision": True,
            "suggested_decision": None,
        }
    )
    use_fake_model(
        monkeypatch,
        tmp_path,
        route_to("architect_explain", asks_for_change=False),
        answer(explanation),
    )
    _, job = run_job(library, "Why is Loan a separate class?")
    assert job.status == "done" and job.result.agent == "Architect"
    assert "D-002" in job.result.text
    assert library.list_proposals() == []


def test_plan_new_requirement_goes_to_the_analyst_then_design_is_stale(
    library, tmp_path, monkeypatch
):
    PhaseController(library).approve("design")
    doc = library.read_requirements()
    new = Requirement(
        id="REQ-NEW-1",
        title="Export to CSV",
        type="functional",
        priority="should",
        description="The system shall export the catalogue to CSV.",
        acceptance_criteria=[
            {"id": "REQ-NEW-1-AC-NEW-1", "text": "Given books, when exported, then a CSV exists."}
        ],
    )
    draft = {
        "requirements": [r.model_dump(mode="json") for r in [*doc.requirements, new]],
        "new_open_questions": [],
        "deletions": [],
    }
    analyst = json.dumps(
        {"message": "Added the export.", "questions": [], "draft": draft, "answered_questions": []}
    )
    use_fake_model(monkeypatch, tmp_path, route_to("requirements_analyst"), answer(analyst))
    _, job = run_job(library, "add requirement: export to CSV")
    assert job.status == "done", job.error
    assert job.result.agent == "Requirements Analyst"
    assert "Accepting this makes the design out of date" in job.result.text
    assert library.load_state().artefacts["design"] == "approved"  # nothing changed yet (R5)
    library.accept_proposal(library.list_proposals()[0].id)
    state = library.load_state()
    assert state.artefacts["requirements"] == "draft" and state.artefacts["design"] == "stale"


def test_plan_generate_code_before_approval_is_refused(library, tmp_path, monkeypatch):
    use_fake_model(monkeypatch, tmp_path, route_to("phase_rules", action="start", target="code"))
    calls = []
    before = library.load_state().to_json()
    with patch.dict(o.SPECIALISTS, fake_specialists(calls)):
        _, job = run_job(library, "generate the code")
    assert calls == []  # no specialist
    assert job.result.text == "The code phase can't start yet: Approve the design first."
    assert library.load_state().to_json() == before
    assert "checking the phase rules" in ChatLog(library.root).messages()[1].text


def test_asking_to_start_an_earlier_phase_points_to_the_chat(library):
    """Found in the check after the larger showcase: phases only move forward."""
    state = library.load_state()
    state.phase = "code"
    library.save_state(state)
    reply = o.phase_rules(library, "start", "design")
    assert reply.startswith("The project is past the design phase.")
    assert "can't start yet" not in reply


def test_answer_directly(library, tmp_path, monkeypatch):
    use_fake_model(monkeypatch, tmp_path, tool_call("answer", {"text": "You are in design."}))
    _, job = run_job(library, "what phase are we in?")
    assert (job.result.agent, job.result.text) == ("Orchestrator", "You are in design.")


def test_it_can_look_at_the_state_before_deciding(library, tmp_path, monkeypatch):
    decision = tool_call("answer", {"text": "Approve the design next."})
    decision.output[0].call_id = "call_2"  # a second call in the same run
    fake = use_fake_model(monkeypatch, tmp_path, tool_call("get_state", {}), decision)
    _, job = run_job(library, "what should I do next?")
    assert job.status == "done", job.error
    assert job.result.text == "Approve the design next."
    assert "Current phase: design" in prompts(fake)[1]


# ---------------------------------------------------------------- phase rules (R1)


def test_phase_rules_only_explain_and_never_act(library):
    before = library.load_state().to_json()
    assert "click ✅ Approve in the Design tab" in o.phase_rules(library, "approve", "design")
    assert "already approved" in o.phase_rules(library, "approve", "requirements")
    assert "already the current phase" in o.phase_rules(library, "start", "design")
    assert "Approve the design first" in o.phase_rules(library, "start", "code")
    assert "nothing to approve" in o.phase_rules(library, "approve", "maintenance")
    assert library.load_state().to_json() == before
    PhaseController(library).approve("design")
    assert "click ▶ Start code in the Design tab" in o.phase_rules(library, "start", "code")
    assert library.load_state().phase == "design"  # still only explained


def test_no_tool_can_approve_or_start(library):
    names = {t.name for t in o._tools(library, [])}
    assert not {n for n in names if "approve" in n or n.startswith("start")}


# ---------------------------------------------------------------- failures (R8)


def test_no_decision_falls_back_to_simple_rules(library, tmp_path, monkeypatch):
    use_fake_model(monkeypatch, tmp_path, answer("I think the Architect should do this."))
    calls = []
    with patch.dict(o.SPECIALISTS, fake_specialists(calls)):
        _, job = run_job(library, "Why is Loan a class?")
    assert job.status == "done" and calls[0][0] == "architect_explain"
    assert any("No decision" in e["action"] for e in read_events(library.root))


def test_running_out_of_steps_falls_back(library, monkeypatch):
    async def out_of_steps(*args, **kwargs):
        raise MaxTurnsExceeded("Max turns (4) exceeded")

    monkeypatch.setattr(o, "run_agent", out_of_steps)
    route = asyncio.run(o.decide(library, "Show me an alternative", CONTEXT))
    assert route.name == "architect_alternative"


@pytest.mark.parametrize(
    ("message", "phase", "name"),
    [
        ("Add a field", "requirements", "requirements_analyst"),
        ("Why this?", "design", "architect_explain"),
        ("What if it were simpler?", "design", "architect_alternative"),
        ("Review the design", "design", "design_reviewer"),
        ("Add a field", "design", "architect_change"),
        ("Add a field", "code", "developer_change"),
    ],
)
def test_fallback_rules(library, message, phase, name):
    state = library.load_state()
    state.phase = phase
    library.save_state(state)
    assert o.fallback_route(library, message).name == name


def test_an_api_error_while_routing_is_shown_and_retry_works(library, tmp_path, monkeypatch):
    calls = []
    results = [LLMUnavailableError("Can't reach the provider."), o.Route("architect_change")]

    async def flaky(ws, message, context, provider=None):
        step = results.pop(0)
        if isinstance(step, Exception):
            raise step
        return step

    monkeypatch.setattr(o, "decide", flaky)
    with patch.dict(o.SPECIALISTS, fake_specialists(calls)):
        runner, job = run_job(library, "Change it")
        assert job.status == "failed" and "Can't reach" in job.error
        assert [m.role for m in ChatLog(library.root).messages()] == ["developer"]
        runner.retry()
        assert runner.wait().status == "done"
    assert len(calls) == 1


def test_a_specialist_error_is_shown_and_retry_doesnt_decide_again(library, monkeypatch):
    decisions = []

    async def once(ws, message, context, provider=None):
        decisions.append(message)
        return o.Route("architect_change", why="It fits.")

    attempts = []

    def fails_once(ws, message, context, progress):
        attempts.append(message)
        if len(attempts) == 1:
            raise LLMUnavailableError("The Architect couldn't be reached.")
        return Reply("Architect", "Done.")

    monkeypatch.setattr(o, "decide", once)
    with patch.dict(o.SPECIALISTS, {"architect_change": fails_once}):
        runner, job = run_job(library, "Change it")
        assert job.status == "failed" and "couldn't be reached" in job.error  # not swallowed
        runner.retry()
        assert runner.wait().result.text == "Done."
    assert len(decisions) == 1
    lines = [m for m in ChatLog(library.root).messages() if m.role == "system"]
    assert len(lines) == 1  # announced once


def test_usage_is_logged_under_each_agents_own_name(library, tmp_path, monkeypatch):
    explanation = json.dumps(
        {
            "answer": "A book is lent many times over, as decided in D-002.",
            "cited": ["D-002"],
            "covered_by_decision": True,
            "suggested_decision": None,
        }
    )
    use_fake_model(
        monkeypatch,
        tmp_path,
        route_to("architect_explain", asks_for_change=False),
        answer(explanation),
    )
    run_job(library, "Why is Loan a class?")
    log = (tmp_path / "logs" / "usage.jsonl").read_text().splitlines()
    assert [json.loads(line)["agent"] for line in log] == ["Orchestrator", "Architect"]


# ---------------------------------------------------------------- input + memory


def test_the_input_is_complete_and_repeatable(library):
    chat = ChatLog(library.root)
    chat.append("developer", "Earlier question", context=CONTEXT)
    chat.append("assistant", "Earlier answer", agent="Architect", context=CONTEXT)
    chat.append("developer", "Now this", context=CONTEXT)
    context = {"tab": "design", "element": "class:Loan"}
    first = o.build_input(library, "Now this", context)
    assert first == o.build_input(library, "Now this", context)
    assert "CURRENT PHASE: design" in first and "design=draft" in first
    assert "SELECTED ELEMENT: class:Loan" in first
    assert "Architect: Earlier answer" in first
    assert first.count("Now this") == 1
    assert str(library.root) not in first


def test_the_question_at_the_end_of_its_last_answer_is_in_the_input(library):
    """Found in the ski-app run (2026-12-11): the Orchestrator's own question stood at the
    end of a long answer and was cut off, so "Typescript, ja" was read as "start a phase"."""
    chat = ChatLog(library.root)
    long = "A plan in five steps. " * 30 + "Shall I start with step 1, in TypeScript or Python?"
    chat.append("assistant", long, agent="Orchestrator", context=CONTEXT)
    chat.append("developer", "Typescript, ja", context=CONTEXT)
    text = o.build_input(library, "Typescript, ja", CONTEXT)
    assert "in TypeScript or Python?" in text and " … " in text
    chat.append("assistant", "Short.", agent="Orchestrator", context=CONTEXT)
    assert "in TypeScript or Python?" not in o.build_input(library, "Next", CONTEXT)  # older


def test_discussion_memory_is_the_last_six_about_the_same_tab(library):
    chat = ChatLog(library.root)
    chat.append("developer", "about requirements", context={"tab": "requirements"})
    for n in range(8):
        chat.append("developer", f"question {n}", context=CONTEXT)
        chat.append("assistant", f"answer {n}", agent="Architect", context=CONTEXT)
    chat.append("developer", "current", context=CONTEXT)
    chat.append("system", "Orchestrator → Architect", context={"routed_to": "Architect"})
    memory = discussion(library.root, "design", "current")
    assert len(memory) == 6 and memory[-1] == ("Architect", "answer 7")
    assert not any("about requirements" in text or text == "current" for _, text in memory)


def test_generating_jobs_get_no_history_unless_the_agent_just_asked(library):
    chat = ChatLog(library.root)
    routed = {"routed_to": "Architect"}
    chat.append("developer", "Old topic", context=CONTEXT)
    chat.append("system", "To the Architect", context=routed)
    chat.append("assistant", "Done, added it.", agent="Architect", context=CONTEXT)
    chat.append("developer", "New request", context=CONTEXT)
    assert open_exchange(library.root, "Architect", "New request") == []  # R4

    chat.append("system", "To the Architect", context=routed)
    chat.append("assistant", "Which class do you mean?", agent="Architect", context=CONTEXT)
    chat.append("developer", "The second", context=CONTEXT)
    assert open_exchange(library.root, "Architect", "The second") == [
        ("Developer", "New request"),
        ("Architect", "Which class do you mean?"),
    ]
    assert open_exchange(library.root, "Requirements Analyst", "The second") == []


def test_the_app_uses_the_orchestrator(monkeypatch):
    """The web API's chat (step 22) answers through the Orchestrator."""
    from app.services import project

    seen = []
    monkeypatch.setattr(o, "chat_job", lambda ws, text, context: seen.append(text) or "job")
    ws = Workspace.create("chatty", description="x")
    assert project.send_message(ws, "Hello", {"tab": "design"}).function == "job"
    assert seen == ["Hello"]


def test_a_workspace_without_design_routes_to_the_architect(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    ws = Workspace.create("fresh")
    ws.write_requirements(example_requirements(), author="environment")
    controller = PhaseController(ws)
    controller.approve("requirements")
    controller.start("design")
    assert o.fallback_route(ws, "Why this?").name == "architect_change"


# ---------------------------------------------------------------- found in the step 11 check


def test_a_requirements_question_changes_nothing_and_remembers_the_discussion(
    library, tmp_path, monkeypatch
):
    chat = ChatLog(library.root)
    tab = {"tab": "requirements"}
    chat.append("developer", "Explain REQ-003", context=tab)
    chat.append(
        "assistant", "REQ-003 is about borrowing.", agent="Requirements Analyst", context=tab
    )
    before = library.head()
    fake = use_fake_model(
        monkeypatch,
        tmp_path,
        route_to("requirements_question", asks_for_change=False),
        answer(json.dumps({"answer": "It is a must because lending is the core of the system."})),
    )
    _, job = run_job(library, "and why is it a must?", tab)
    assert job.status == "done"
    assert "REQ-003 is about borrowing." in prompts(fake)[-1]  # the follow-up has its context
    assert library.head() == before and library.list_proposals() == []
    assert ChatLog(library.root).messages()[-1].agent == "Requirements Analyst"


def test_a_requirements_answer_cannot_cite_an_invented_id(library, tmp_path):
    fake = ScriptedProvider(
        {
            MODEL: [
                answer(json.dumps({"answer": "This comes from REQ-999, which covers all loans."})),
                answer(json.dumps({"answer": "This comes from REQ-003, which covers borrowing."})),
            ]
        }
    )
    reply = asyncio.run(
        requirements.explain(
            library, lambda t: None, "Where from?", provider=managed(fake, tmp_path)
        )
    )
    assert "REQ-003" in reply.text and "REQ-999" not in reply.text
    assert "REQ-999 don't exist" in prompts(fake)[-1]


@pytest.mark.parametrize(
    ("job", "tab"),
    [
        (lambda ws: requirements.analyst_job(ws, "Started"), "requirements"),
        (lambda ws: architect.architect_job(ws, "Started"), "design"),
        (lambda ws: reviewer.review_job(ws, "Started"), "design"),
        (lambda ws: architect.fix_job(ws, ["F-001"]), "design"),
    ],
)
def test_button_replies_count_as_discussion_of_their_tab(library, monkeypatch, job, tab):
    async def fake_run(*args, **kwargs):
        return Reply("Agent", "Button reply")

    monkeypatch.setattr(requirements, "run_analyst", fake_run)
    monkeypatch.setattr(architect, "run_architect", fake_run)
    monkeypatch.setattr(reviewer, "review_current", fake_run)
    monkeypatch.setattr(reviewer, "current_review", lambda ws: {"findings": [{"id": "F-001"}]})
    monkeypatch.setattr(reviewer, "drop_finding", lambda ws, finding: None)
    asyncio.run(job(library)(lambda t: None))
    assert ("Agent", "Button reply") in discussion(library.root, tab, "Next question")


def test_the_job_sees_an_edit_made_outside_the_environment(library, tmp_path, monkeypatch):
    library.refresh_status()  # the page has this status cached
    path = library.root / REQUIREMENTS_FILE
    path.write_text(path.read_text(encoding="utf-8") + "\n# changed outside\n", encoding="utf-8")
    fake = use_fake_model(monkeypatch, tmp_path, route_to("answer", text="Noted."))
    run_job(library, "What is the status?")
    assert "requirements=draft" in prompts(fake)[0]


def test_phase_rules_name_only_buttons_that_exist(library):
    text = o.phase_rules(library, "start", "requirements")
    assert "Start requirements" not in text and "Quick edit" in text
    current = o.phase_rules(library, "start", "design")
    assert "already the current phase" in current and "Approve the design first" in current
    PhaseController(library).approve("design")
    assert "▶ Start code in the Design tab" in o.phase_rules(library, "start", "design")


def test_a_very_long_reason_is_shortened_in_the_chat():
    line, _ = o.announcement(o.Route("architect_change", why="word " * 200))
    assert len(line) < 260 and line.endswith("…")


@pytest.mark.parametrize("text", ["", "x", "placeholder"])
def test_an_empty_direct_answer_is_not_shown(library, text):
    reply = asyncio.run(o.dispatch(library, o.Route("answer", text=text), "Hi", {}, print))
    assert reply.text == "I couldn't answer that. Please rephrase it."


def test_the_fallback_sends_a_requirement_question_to_the_analyst(library):
    assert o.fallback_route(library, "Why is REQ-003 a must?").name == "requirements_question"


@pytest.mark.parametrize(
    ("text", "bad"),
    [
        ("REQ-003 is a functional requirement that comes from your description (", True),
        ("REQ-003 is a functional requirement from your description (the first line", True),
        ("REQ-003 is a functional requirement and it comes from:", True),
        ("...", True),
        ("REQ-003 is a must (borrowing is the core) and it comes from your description.", False),
        ("Two reasons: 1) it is core, and 2) members asked for it in the description", False),
    ],
)
def test_an_answer_that_stops_mid_sentence_is_sent_back(text, bad):
    assert not_an_answer(text) is bad


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Short summary", "Short summary"),
        (
            "Thanks — I've recorded both answers: IDs are stable and assigned in increasing order",
            "Thanks — I've recorded both answers: IDs are stable and…",
        ),
        (
            "Renamed A to B everywhere: the class,   the attribute and the scenarios",
            "Renamed A to B everywhere: the class, the attribute and the…",
        ),
        ("x" * 80, "x" * 60 + "…"),
    ],
)
def test_proposal_titles_are_cut_at_a_word(text, expected):
    assert title(text) == expected


def test_a_cut_off_requirements_answer_is_asked_again(library, tmp_path):
    fake = ScriptedProvider(
        {
            MODEL: [
                answer(json.dumps({"answer": "REQ-003 is a must and it comes from your text ("})),
                answer(json.dumps({"answer": "REQ-003 is a must and it comes from your text."})),
            ]
        }
    )
    reply = asyncio.run(
        requirements.explain(library, lambda t: None, "Why?", provider=managed(fake, tmp_path))
    )
    assert reply.text == "REQ-003 is a must and it comes from your text."


def test_a_routing_call_that_keeps_stopping_falls_back(library, tmp_path, monkeypatch):
    cut_off = ModelBehaviorError("finish_reason='length' but produced no assistant text")
    use_fake_model(monkeypatch, tmp_path, *[cut_off] * 10)
    route = asyncio.run(o.decide(library, "Why is Loan a class?", CONTEXT))
    assert route.name == "architect_explain"


def test_asking_to_start_the_running_phase_goes_to_its_agent(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    ws = project_in_tests_phase()
    use_fake_model(monkeypatch, tmp_path, route_to("phase_rules", action="start", target="tests"))
    assert asyncio.run(o.decide(ws, "write the tests", CONTEXT)).name == "test_engineer"


def test_with_tests_already_there_the_phase_rules_answer(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    ws = project_in_tests_phase()
    ws.write_files({"tests/test_a.py": "x = 1\n"}, author="environment", message="Tests")
    use_fake_model(monkeypatch, tmp_path, route_to("phase_rules", action="start", target="tests"))
    assert asyncio.run(o.decide(Workspace(ws.root), "start tests", CONTEXT)).name == "phase_rules"


def test_routing_sees_only_tests_that_fail_now(monkeypatch):
    from app.core.test_results import save_run
    from tests.test_test_engineer import TESTS, failed

    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    ws = project_in_tests_phase()
    ws.write_files({"tests/test_library.py": TESTS.read_text()}, author="environment",
                   message="Tests")  # fmt: skip
    fresh = Workspace(ws.root)
    save_run(fresh, failed())
    assert "FAILING TESTS: test_uc04_late_fee" in o.build_input(fresh, "why?", CONTEXT)
    (fresh.root / "src" / "book.py").write_text("# changed\n")
    assert "FAILING TESTS: (none)" in o.build_input(Workspace(ws.root), "why?", CONTEXT)


def test_a_failing_test_the_message_names_is_the_one_fixed(monkeypatch):
    """Found in the 2026-12-11 run: "please fix test_uc01_…" fixed the first failing test."""
    from app.core.test_results import save_run
    from tests.test_test_engineer import TESTS, failed

    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    ws = project_in_tests_phase()
    ws.write_files({"tests/test_library.py": TESTS.read_text()}, author="environment",
                   message="Tests")  # fmt: skip
    run = failed("test_uc04_late_fee")
    run["tests"].append({**run["tests"][-1], "name": "test_uc01_add_book[2]"})
    fresh = Workspace(ws.root)
    save_run(fresh, run)
    asked = []

    async def fix(ws, progress, *, test=None, message=None):
        asked.append(test)
        return Reply("Bug Fixer", "ok")

    monkeypatch.setattr(o.bug_fixer, "fix", fix)
    for message in ("Next please fix test_uc01_add_book: it fails.",
                    "Fix test_uc01_add_book, then test_uc04_late_fee.",
                    "Fix test_uc04_late_fee_x.", "Fix it."):  # fmt: skip
        asyncio.run(o._fix_test(fresh, message, {}, print))
    assert asked == [
        "test:tests/test_library.py::test_uc01_add_book[2]",
        "test:tests/test_library.py::test_uc01_add_book[2]",
        None,
        None,
    ]
    asyncio.run(o._fix_test(fresh, "Fix it.", {"element": "test:a::b"}, print))
    assert asked[-1] == "test:a::b"  # the test selected in the tab comes first


@pytest.mark.parametrize(
    ("route", "artefact"),
    [("bug_fixer", "tests"), ("test_engineer", "tests"), ("developer_change", "code"),
     ("devops_change", "deployment")],
)  # fmt: skip
def test_the_chat_starts_no_agent_a_change_s_plan_runs(library, monkeypatch, route, artefact):
    """Found in the review of PR #3: the tabs refused these while a change was open, but
    "fix it" in the chat still made a Bug Fixer proposal outside the plan."""
    from app.core import change as plans

    def started(*args):
        raise AssertionError("an agent was started")

    monkeypatch.setitem(o.SPECIALISTS, route, started)
    plans.save(library, {"id": "C-001", "status": "running", "steps": []})
    reply = asyncio.run(o.dispatch(library, o.Route(route), "Fix it.", {}, print))
    assert (
        reply.text.startswith("Change C-001 is in progress")
        and plans.LABELS[artefact] in reply.text
    )
    assert reply.agent == o.AGENT_OF[route]
    plans.save(library, {"id": "C-001", "status": "done", "steps": []})
    with pytest.raises(AssertionError, match="an agent was started"):
        asyncio.run(o.dispatch(library, o.Route(route), "Fix it.", {}, print))


REPORTED = (
    "Three things in the code don't meet the requirements: 1) REQ-020 says PostgreSQL, but "
    "the repositories keep everything in memory: use a real PostgreSQL database. 2) REQ-011 "
    "says the e-mails go through the venue's SMTP server, but MailSender only logs them: "
    "send them over SMTP. 3) AdminController keeps one session for everybody."
)


def test_a_demanded_change_routed_as_a_question_becomes_a_change(monkeypatch, tmp_path):
    """Found in the large end-to-end test: this message in the Code tab went to the
    Requirements Analyst as a question, and nothing changed. The router now says whether a
    message on a question route asks for a change."""
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    ws = project_in_tests_phase()
    use_fake_model(monkeypatch, tmp_path, route_to("requirements_question", asks_for_change=True))
    route = asyncio.run(o.decide(ws, REPORTED, CONTEXT))
    assert route.name == "consistency_keeper"  # a change to an earlier artefact: a plan
    assert "It asks for a change" in route.why


@pytest.mark.parametrize(("question", "change"), list(o.ASKED_TO_CHANGE.items()))
def test_each_question_route_has_its_change_route(library, monkeypatch, tmp_path, question, change):
    use_fake_model(monkeypatch, tmp_path, route_to(question, asks_for_change=True))
    assert asyncio.run(o.decide(library, "x", CONTEXT)).name in (change, "consistency_keeper")
    use_fake_model(monkeypatch, tmp_path, route_to(question, asks_for_change=False))
    assert asyncio.run(o.decide(library, "x", CONTEXT)).name == question


def test_the_router_is_told_when_a_question_asks_for_a_change():
    """Reviews of PR #5: statements and declined suggestions aren't changes."""
    assert "No, that is not needed" in o.INSTRUCTIONS and "When unsure, false" in o.INSTRUCTIONS
    tools = {t.name: t for t in o._tools(None, [])}
    for name in o.ASKED_TO_CHANGE:
        assert tools[name].params_json_schema["required"] == ["asks_for_change", "why"]


# ---------------------------------------------------------------- step 50


def test_the_test_tools_carry_what_the_message_is_about(library, tmp_path, monkeypatch):
    """K8: whether only the tests change, and whether it is about the system tests."""
    use_fake_model(monkeypatch, tmp_path, route_to("test_engineer", only_tests=True, system=True))
    route = asyncio.run(o.decide(library, "fix the system tests' login", CONTEXT))
    assert (route.name, route.only_tests, route.system) == ("test_engineer", True, True)
    use_fake_model(monkeypatch, tmp_path / "2", route_to("test_explain", asks_for_change=True))
    route = asyncio.run(o.decide(library, "why 403? It should be 401, change it", CONTEXT))
    assert (route.name, route.only_tests) == ("test_engineer", True)  # the tests alone
    use_fake_model(monkeypatch, tmp_path / "3", route_to("run_tests", system=True))
    assert asyncio.run(o.decide(library, "run the system tests", CONTEXT)).system


def test_the_flags_reach_the_specialist(library, monkeypatch):
    seen = []

    def engineer(ws, message, context, progress):
        seen.append(context)
        return Reply("Test Engineer", "ok")

    monkeypatch.setitem(o.SPECIALISTS, "test_engineer", engineer)
    route = o.Route("test_engineer", only_tests=True, system=True)
    asyncio.run(o.dispatch(library, route, "Fix them.", {"tab": "tests"}, print))
    asyncio.run(o.dispatch(library, o.Route("test_engineer"), "A test for it.", {}, print))
    assert seen == [{"tab": "tests", "only_tests": True, "system": True}, {}]


@pytest.fixture
def deployed(monkeypatch):
    from tests.test_drift import maintenance_project
    from tests.test_system_tests import with_system_tests

    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    return with_system_tests(maintenance_project())


def test_failing_system_tests_count_for_the_routing(deployed):
    """K8: found on the medium showcase, they didn't, so "fix the failing system tests" had
    no failing test to go to."""
    from app.core import system_tests
    from tests.test_system_tests import system_run

    system_tests.save_run(deployed, system_run({"test_system_uc02_register_member": "failed"}))
    text = o.build_input(Workspace(deployed.root), "fix them", {"tab": "tests"})
    assert "FAILING TESTS: test_system_uc02_register_member" in text
    route = o._bug_without_a_failing_test(Workspace(deployed.root), o.Route("bug_fixer"))
    assert route.name == "bug_fixer"
    system_tests.accept(deployed, ["tests/system/test_system_library.py::"
                                   "test_system_uc02_register_member"], [], "known")  # fmt: skip
    assert "FAILING TESTS: (none)" in o.build_input(Workspace(deployed.root), "x", {})


def test_a_system_test_fix_goes_to_the_system_test_engineer_with_the_failures(
    deployed, monkeypatch
):
    from app.core import system_tests
    from tests.test_system_tests import system_run

    system_tests.save_run(deployed, system_run({"test_system_uc02_register_member": "failed"}))
    asked = []

    async def engineer(ws, progress, developer_message=None, **kwargs):
        asked.append(developer_message)
        return Reply("Test Engineer", "Fixed.")

    monkeypatch.setattr(o.test_engineer, "run_system_test_engineer", engineer)
    route = o.Route("test_engineer", only_tests=True, system=True)
    reply = asyncio.run(o.dispatch(Workspace(deployed.root), route, "Use the admin login.",
                                   {"tab": "tests"}, print))  # fmt: skip
    assert reply.text == "Fixed."
    assert asked[0].startswith("Use the admin login.\n\nTHE SYSTEM TESTS FAIL NOW LIKE THIS")
    assert "test_system_uc02_register_member: assert 0 == 1" in asked[0]


def test_a_tests_change_asked_as_a_question_finds_its_system_tests(deployed, monkeypatch):
    """Review of PR #13: test_explain with asks_for_change has no `system` flag, so "this
    system test accepts 403, the contract says 401" went to the unit Test Engineer."""
    seen = []

    def engineer(ws, message, context, progress):
        seen.append(context.get("system", False))
        return Reply("Test Engineer", "ok")

    monkeypatch.setitem(o.SPECIALISTS, "test_engineer", engineer)
    ws, route = Workspace(deployed.root), o.Route("test_engineer", only_tests=True)
    for message, context in [
        ("This system test accepts 403; the contract says 401. Change it.", {}),
        ("Why 403? Change it to 401.",
         {"element": "test:tests/system/test_system_library.py::test_system_uc02_register_member"}),
        ("test_system_uc02_register_member should expect 401, change it.", {}),
        ("test_uc04_late_fee should round the fee, change it.", {}),
    ]:  # fmt: skip
        asyncio.run(o.dispatch(ws, route, message, context, print))
    assert seen == [True, True, True, False]


def test_run_the_system_tests_runs_them_or_says_why_not(deployed, monkeypatch):
    """KS3: found on the medium showcase, the unit tests ran instead, without saying so."""
    from tests.test_system_tests import system_run

    route = o.Route("run_tests", system=True)
    monkeypatch.setattr(o.test_engineer, "run_system_and_save", lambda ws: system_run())
    reply = asyncio.run(o.dispatch(Workspace(deployed.root), route, "run them", {}, print))
    assert reply.text.startswith("System test run: 3 passed")
    monkeypatch.setattr(o.test_engineer, "system_interface", lambda folder: [])
    reply = asyncio.run(o.dispatch(Workspace(deployed.root), route, "run them", {}, print))
    assert "there is none with a web service yet" in reply.text
    (deployed.root / "tests" / "system" / "test_system_library.py").unlink()
    reply = asyncio.run(o.dispatch(Workspace(deployed.root), route, "run them", {}, print))
    assert reply.text.startswith("There are no system tests yet to run")


def test_a_unit_test_run_says_the_system_tests_did_not_run(deployed, monkeypatch):
    from tests.test_test_engineer import passed

    monkeypatch.setattr(o.test_engineer, "run_and_save", lambda ws: passed())
    reply = asyncio.run(o.dispatch(deployed, o.Route("run_tests"), "run the tests", {}, print))
    assert reply.text.startswith("Test run: 1 passed")
    assert "The system tests didn't run" in reply.text


def test_a_label_that_ends_a_sentence_gets_no_second_period():
    """Found in the 2026-12-11 night check: "…as requested.." in the notice."""
    from app.core.chat import sentence

    assert sentence("Accepted: Fixing F-1 as requested.") == "Accepted: Fixing F-1 as requested."
    assert sentence("Accepted: Add a deck") == "Accepted: Add a deck."
    assert sentence("Accepted: A long title cut…") == "Accepted: A long title cut…"
