"""Step 13: the Developer agent (fake model, real file-system MCP server)."""

import asyncio
import json
import shutil
from pathlib import Path

import pytest
from agents.items import ModelResponse
from agents.usage import Usage
from openai.types.responses import ResponseFunctionToolCall

from app.agents import developer
from app.core import llm
from app.core.chat import ChatLog, read_events
from app.core.jobs import JobRunner
from app.core.llm import LLMError
from app.core.phases import PhaseController
from app.core.structure_check import accept_differences, check_folder, open_differences
from app.languages import adapter_for
from app.languages.python import PythonAdapter
from app.tools.example import create, example_decisions, example_design, example_requirements
from tests.test_architect import _remember_prompts, prompts  # noqa: F401 (fixture)
from tests.test_llm import managed
from tests.test_llm_openrouter import ScriptedProvider, answer
from tests.test_requirements_agent import MODEL
from tests.test_sandbox import _docker_runs

CODE = Path(__file__).parent / "fixtures" / "library_code"
needs_npx = pytest.mark.skipif(shutil.which("npx") is None, reason="needs Node.js (npx)")
_real_import_problem = developer._import_problem
_ids = iter(range(1, 100_000))


def _tool_context(name: str):
    from agents import RunContextWrapper
    from agents.tool_context import ToolContext

    return ToolContext(
        context=RunContextWrapper(None).context,
        tool_name=name,
        tool_call_id="call_x",
        tool_arguments="{}",
    )


def calls(*steps: tuple[str, dict]) -> ModelResponse:
    output = []
    for name, arguments in steps:
        n = next(_ids)
        output.append(
            ResponseFunctionToolCall(
                type="function_call",
                id=f"fc_{n}",
                call_id=f"call_{n}",
                name=name,
                arguments=json.dumps(arguments),
                status="completed",
            )  # fmt: skip
        )
    usage = Usage(requests=1, input_tokens=30, output_tokens=10, total_tokens=40)
    return ModelResponse(output=output, usage=usage, response_id=None)


def write_all(skip: str | None = None) -> ModelResponse:
    """The agent writes the matching sample code, all files in one step."""
    return calls(
        *[
            (
                "write_file",
                {"path": f"/project/src/{p.name}", "content": p.read_text(encoding="utf-8")},
            )
            for p in sorted((CODE / "src").glob("*.py"))
            if p.name != skip
        ]
    )


@pytest.fixture
def ws(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    project = create("library")
    controller = PhaseController(project)
    controller.approve("design")
    controller.start("code")
    return project


@pytest.fixture(autouse=True)
def _no_docker_in_unit_tests(request, monkeypatch):
    if "real_import_check" not in request.keywords:
        monkeypatch.setattr(developer, "_import_problem", lambda ws, folder, adapter: None)


def run(ws, steps, tmp_path, **kwargs):
    fake = ScriptedProvider({MODEL: list(steps)})
    reply = asyncio.run(
        developer.run_developer(ws, lambda t: None, provider=managed(fake, tmp_path), **kwargs)
    )
    return reply, fake


# ---------------------------------------------------------------- R4: its input


def test_the_input_has_no_description_requirement_texts_or_chat():
    design, decisions = example_design(), example_decisions()
    prompt = developer.build_input(design, decisions, PythonAdapter())
    for requirement in example_requirements().requirements:
        assert requirement.description not in prompt
        for criterion in requirement.acceptance_criteria:
            assert criterion.text not in prompt
    assert "APPROVED DESIGN" in prompt and "D-002" in prompt
    assert "src/loan_service.py: class LoanService" in prompt
    assert "LoanService.borrow: Implements: UC-03, SC-01, REQ-003-AC1" in prompt


@needs_npx
def test_the_model_never_sees_description_chat_or_real_paths(ws, tmp_path):
    ChatLog(ws.root).append("developer", "SECRET CHAT MESSAGE", context={"tab": "code"})
    _, fake = run(ws, [write_all(), calls(("check_structure", {})), answer("Done.")], tmp_path)
    everything = "\n".join(prompts(fake))
    assert ws.description() not in everything
    assert "SECRET CHAT MESSAGE" not in everything
    assert str(ws.root) not in everything and str(ws.root.resolve()) not in everything
    assert "/project/src/book.py" in everything


@needs_npx
def test_the_progress_says_how_far_the_structure_check_is(ws, tmp_path):
    """Found in the 2026-12-10 run: "reading the approved design" stayed for minutes while
    the Developer wrote and checked its code."""
    shown: list[str] = []
    fake = ScriptedProvider({MODEL: [write_all(), calls(("check_structure", {})), answer("Done.")]})
    asyncio.run(developer.run_developer(ws, shown.append, provider=managed(fake, tmp_path)))
    assert "The Developer's code matches the design; it finishes …" in shown


# ---------------------------------------------------------------- phase rules (R1)


@pytest.mark.parametrize("step", ["design_draft", "design_stale", "design_phase"])
def test_it_only_works_from_the_approved_design_in_the_code_phase(monkeypatch, step):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    project = create("rules")
    controller = PhaseController(project)
    if step != "design_phase":
        controller.approve("design")
        controller.start("code")
        if step == "design_draft":
            project.write_design(project.read_design(), author="environment")
            design = project.read_design()
            design.classes[0].attributes[0].type = "Other"
            project.write_design(design, author="developer")
        else:
            requirements = project.read_requirements()
            requirements.requirements[0].title = "Changed"
            project.write_requirements(requirements, author="developer")
    reply = asyncio.run(developer.run_developer(project, lambda t: None))
    assert reply.agent == "Developer" and not project.files_of("code")
    assert project.list_proposals() == []
    assert "approved" in reply.text or "hasn't started" in reply.text


# ---------------------------------------------------------------- first draft


@needs_npx
def test_the_first_code_is_saved_as_a_draft_and_matches_the_design(ws, tmp_path):
    reply, _ = run(
        ws,
        [
            write_all(),
            calls(("set_dependencies", {"content": "flask==3.1.2\n"})),
            calls(("check_structure", {})),
            answer("I built the library."),
        ],
        tmp_path,
    )
    assert ws.list_proposals() == []  # R5: the first draft is accepted automatically
    assert ws.load_state().artefacts["code"] == "draft"
    assert "src/loan_service.py" in ws.files_of("code") and "requirements.txt" in ws.files_of(
        "code"
    )
    assert ws.read_file("requirements.txt") == "flask==3.1.2\n"
    assert check_folder(ws.root, ws.read_design()) == []
    assert "structure check passes" in reply.text and "I built the library." in reply.text
    assert PhaseController(ws).can_approve("code") == (True, "")


@needs_npx
def test_differences_are_sent_back_and_fixed(ws, tmp_path):
    book = (CODE / "src" / "book.py").read_text(encoding="utf-8")
    _, fake = run(
        ws,
        [
            write_all(skip="book.py"),
            answer("Done."),  # a class is missing
            calls(("write_file", {"path": "/project/src/book.py", "content": book})),
            answer("Added Book."),
        ],
        tmp_path,
    )
    assert "Class Book is in the design but not the code." in prompts(fake)[-2]
    assert check_folder(ws.root, ws.read_design()) == []


@needs_npx
def test_a_draft_without_its_page_is_sent_back_in_the_same_job(ws, tmp_path):
    # Step 49 (K10): every first draft of Karla's showcases lacked the browser page and
    # needed a chat round. Now the job's own structure check sends it back.
    main = (CODE / "src" / "main.py").read_text(encoding="utf-8")
    without = main.replace('    @app.get("/")\n', "").replace("def page(", "def _page(")
    first = calls(
        *[
            ("write_file", {"path": f"/project/src/{p.name}",
                            "content": without if p.name == "main.py" else p.read_text()})
            for p in sorted((CODE / "src").glob("*.py"))
        ]
    )  # fmt: skip
    _, fake = run(
        ws,
        [
            first,
            answer("Done."),
            calls(("write_file", {"path": "/project/src/main.py", "content": main})),
            answer("Added the start page."),
        ],
        tmp_path,
    )
    assert "nothing serves the page at /: no route answers GET /" in prompts(fake)[-2]
    assert check_folder(ws.root, ws.read_design()) == []


@needs_npx
def test_what_stays_open_is_shown_and_blocks_the_approval(ws, tmp_path):
    reply, _ = run(
        ws,
        [write_all(skip="book.py"), answer("Done."), answer("Done."), answer("Done.")],
        tmp_path,
    )
    assert "still finds" in reply.text and "Class Book" in reply.text
    ok, reason = PhaseController(ws).can_approve("code")
    assert not ok and "differs from the design" in reason


@needs_npx
def test_the_last_round_thinks_and_what_stays_open_goes_into_the_fix_log(ws, tmp_path,
                                                                         monkeypatch):  # fmt: skip
    """Step 42 (without the cascade): rounds 1 and 2 on the working tier, the last one on
    the thinking tier; what is left is in the fix log, and a later run's fix round is told
    what was tried."""
    from app.core import fix_log

    monkeypatch.setenv("LLM_CASCADE", "off")
    tiers: list[str] = []
    make = developer.make_agent

    def spy(name, instructions, tier, **options):
        tiers.append(tier)
        return make(name, instructions, tier, **options)

    monkeypatch.setattr(developer, "make_agent", spy)
    _, fake = run(ws, [write_all(skip="book.py"), answer("Done."), answer("Done."),
                       answer("Done.")], tmp_path)  # fmt: skip
    assert tiers == ["working", "working", "thinking"]
    assert all("TRIED BEFORE" not in p for p in prompts(fake))  # nothing tried before it
    missing = "structure:Class Book is in the design but not the code."
    (entry,) = fix_log.entries(ws, missing)
    assert entry["agent"] == "Developer" and entry["level"] == 2
    assert entry["tried"] == "3 round(s), the last on the thinking tier"

    _, fake = run(ws, [answer("Not yet."), answer("Still not."), answer("No.")], tmp_path,
                  developer_message="Add Book", fix_differences=True)  # fmt: skip
    assert "TRIED BEFORE" in prompts(fake)[1] and "Developer (level 2)" in prompts(fake)[1]


@needs_npx
def test_no_code_is_an_error_and_leaves_nothing_behind(ws, tmp_path):
    with pytest.raises(LLMError, match="wrote no code"):
        run(ws, [answer("Done."), answer("Done."), answer("Done.")], tmp_path)
    assert ws.list_proposals() == [] and not ws.files_of("code")


@needs_npx
def test_a_failure_while_writing_discards_the_half_written_code(ws, tmp_path):
    with pytest.raises(llm.LLMError):
        run(ws, [write_all(), llm.LLMRequestError("The request failed.")], tmp_path)
    assert ws.list_proposals() == [] and not ws.files_of("code")


@needs_npx
def test_running_out_of_steps_continues_with_what_is_written(ws, tmp_path, monkeypatch):
    monkeypatch.setattr(developer, "MAX_TURNS", 1)
    reply, _ = run(ws, [write_all(), write_all(), write_all()], tmp_path)
    assert "src/book.py" in ws.files_of("code") and "structure check passes" in reply.text


# ---------------------------------------------------------------- file access


@needs_npx
@pytest.mark.parametrize("path", ["/project/tests/x.py", "/project/requirements.txt", "/etc/x"])
def test_it_can_write_only_in_src(ws, tmp_path, path):
    run(
        ws,
        [
            calls(("write_file", {"path": path, "content": "x = 1\n"})),
            write_all(),
            answer("Done."),
        ],
        tmp_path,
    )
    assert not (ws.root / "tests" / "x.py").exists()
    assert "requirements.txt" not in ws.files_of("code")
    assert not Path("/etc/x").exists()


@needs_npx
@pytest.mark.parametrize(
    "content", ["--index-url http://evil/\nflask\n", "git+https://x/y.git\n", "./local\n"]
)
def test_dependency_files_only_name_packages(ws, tmp_path, content):
    run(
        ws,
        [write_all(), calls(("set_dependencies", {"content": content})), answer("Done.")],
        tmp_path,
    )
    assert "requirements.txt" not in ws.files_of("code")


@pytest.mark.parametrize(
    ("text", "ok"),
    [
        ("flask==3.1.2\nrequests>=2,<3\n# note\n\nuvicorn[standard]\n", True),
        ("--extra-index-url http://x\n", False),
        ("-r other.txt\n", False),
        ("pkg @ https://example.com/p.whl\n", False),
    ],
)
def test_requirements_rules(text, ok):
    assert (PythonAdapter().dependency_problem(text) is None) is ok


# ---------------------------------------------------------------- changes


@pytest.fixture
def written(ws, tmp_path):
    run(ws, [write_all(), calls(("check_structure", {})), answer("Done.")], tmp_path / "first")
    return ws


@needs_npx
def test_a_change_is_a_proposal(written, tmp_path):
    before = written.read_file("src/loan_service.py")
    changed = before.replace("self.fee_per_day = 0.50", "self.fee_per_day = FEE").replace(
        "class NotAvailable", "FEE = 0.50\n\n\nclass NotAvailable"
    )
    reply, _ = run(
        written,
        [
            calls(("write_file", {"path": "/project/src/loan_service.py", "content": changed})),
            answer("Used a constant."),
        ],
        tmp_path,
        developer_message="Use a constant for the fee",
    )
    assert written.read_file("src/loan_service.py") == before
    proposal = written.list_proposals()[0]
    assert written.proposal_files(proposal.id) == ["src/loan_service.py"]
    assert "Proposed changes" in reply.text


@needs_npx
def test_a_change_that_changes_nothing_leaves_no_proposal(written, tmp_path):
    reply, _ = run(
        written,
        [answer("That needs a new method, so the Architect has to change the design first.")],
        tmp_path,
        developer_message="Add a method renew",
    )
    assert written.list_proposals() == [] and "Architect" in reply.text


@needs_npx
def test_the_button_job_announces_and_answers_in_the_code_tab(ws, tmp_path, monkeypatch):
    fake = ScriptedProvider(
        {MODEL: [write_all(), calls(("check_structure", {})), answer("Built it.")]}
    )
    monkeypatch.setattr(llm, "_default_provider", managed(fake, tmp_path))
    runner = JobRunner.for_workspace(ws.root)
    runner.submit("Writing", developer.developer_job(ws, "The Developer starts."))
    job = runner.wait(60)
    assert job.status == "done", job.error
    messages = ChatLog(ws.root).messages()
    assert [m.role for m in messages] == ["system", "assistant"]
    assert messages[1].agent == "Developer" and messages[1].context == {"tab": "code"}


@needs_npx
def test_a_later_change_leaves_accepted_differences_and_hand_edits_alone(written, tmp_path):
    ws = written
    path = ws.root / "src" / "catalog.py"
    helper = '    def my_helper(self):\n        """Mine."""\n\n    def search(self'
    path.write_text(path.read_text().replace("    def search(self", helper))
    ws._commit_all("Hand edit", author="developer")
    accept_differences(ws, open_differences(ws), "keep it")
    book = (ws.root / "src" / "book.py").read_text().replace("A book in the catalogue.", "A book.")
    reply, fake = run(
        ws,
        [
            calls(("write_file", {"path": "/project/src/book.py", "content": book})),
            answer("Shortened it."),  # one round: nothing is sent back
        ],
        tmp_path,
        developer_message="Shorten the docstring of book.py",
    )
    assert fake.models[MODEL].calls == 2
    assert "KNOWN DIFFERENCES" in prompts(fake)[0] and "my_helper" in prompts(fake)[0]
    assert "adds no new differences" in reply.text


@needs_npx
def test_fix_works_on_the_differences(written, tmp_path):
    ws = written
    path = ws.root / "src" / "catalog.py"
    original = path.read_text()
    path.write_text(original.replace("def search(self", "def find(self"))
    ws._commit_all("Hand edit", author="developer")
    reply, fake = run(
        ws,
        [
            answer("Not yet."),  # the difference is sent back
            calls(("write_file", {"path": "/project/src/catalog.py", "content": original})),
            answer("Fixed it."),
        ],
        tmp_path,
        developer_message="Fix these differences",
        fix_differences=True,
    )
    assert "KNOWN DIFFERENCES" not in prompts(fake)[0]
    assert "Method Catalog.search is in the design but not the code." in prompts(fake)[1]
    assert "structure check passes" in reply.text


@needs_npx
def test_it_works_on_hand_edits_made_outside_the_environment(written, tmp_path):
    """Found in the browser: Fix said "nothing to fix", because the proposal started from
    the last commit and didn't have the edit made in another editor."""
    ws = written
    path = ws.root / "src" / "catalog.py"
    original = path.read_text()
    path.write_text(original.replace("def search(self", "def find(self"))  # not committed
    run(
        ws,
        [
            calls(("read_text_file", {"path": "/project/src/catalog.py"})),
            calls(("write_file", {"path": "/project/src/catalog.py", "content": original})),
            answer("Renamed it back."),
        ],
        tmp_path,
        developer_message="Fix these differences",
        fix_differences=True,
    )
    proposal = ws.list_proposals()[0]
    assert (proposal.path / "src" / "catalog.py").read_text() == original
    assert "def find(self" in ws.proposal_diff(proposal.id)  # the diff shows the fix
    assert "def find(self" in path.read_text()  # still a proposal


@needs_npx
def test_a_dependency_file_alone_is_not_code(ws, tmp_path):
    with pytest.raises(LLMError, match="wrote no code"):
        run(
            ws,
            [
                calls(("set_dependencies", {"content": "flask\n"})),
                answer("Done."),
                answer("Done."),
                answer("Done."),
            ],
            tmp_path,
        )
    assert ws.list_proposals() == [] and not ws.files_of("code")


@needs_npx
def test_an_empty_summary_never_reaches_the_chat(ws, tmp_path):
    reply, _ = run(ws, [write_all(), answer("placeholder")], tmp_path)
    assert "placeholder" not in reply.text and "I wrote 9 file(s)" in reply.text


def test_it_reads_the_current_status_not_the_pages_cached_one(ws):
    ws.refresh_status()  # the page has this cached
    path = ws.root / "design" / "design.json"
    path.write_text(path.read_text().replace('"Add book"', '"Add a book"'))
    reply = asyncio.run(developer.run_developer(ws, lambda t: None))
    assert "the design is draft" in reply.text and ws.list_proposals() == []


def test_an_unknown_language_can_still_save_no_dependency_file(ws, tmp_path):
    design = ws.read_design()
    design.tech_stack.language = "cobol"
    tools = developer._tools(tmp_path, design, adapter_for("cobol"), ws, set())
    tool = next(t for t in tools if t.name == "set_dependencies")
    result = asyncio.run(
        tool.on_invoke_tool(_tool_context(tool.name), json.dumps({"content": "x"}))
    )
    assert "No dependency file" in str(result)


@needs_npx
def test_a_dependency_file_in_src_is_moved_to_the_project(ws, tmp_path):
    steps = calls(("write_file", {"path": "/project/src/requirements.txt", "content": "flask\n"}))
    run(ws, [write_all(), steps, answer("Done.")], tmp_path)
    assert ws.read_file("requirements.txt") == "flask\n"
    assert "src/requirements.txt" not in ws.files_of("code")


@needs_npx
def test_a_bad_dependency_file_in_src_is_refused_and_sent_back(ws, tmp_path):
    bad = calls(("write_file", {"path": "/project/src/requirements.txt", "content": "-e .\n"}))
    _, fake = run(ws, [write_all(), bad, answer("Done."), answer("Fixed.")], tmp_path)
    assert "src/requirements.txt" not in ws.files_of("code")
    assert "requirements.txt" not in ws.files_of("code")
    assert "dependency file was refused" in prompts(fake)[-1]


@needs_npx
def test_code_that_crashes_when_imported_is_sent_back(ws, tmp_path, monkeypatch):
    results = iter(["sqlite3.OperationalError: unable to open database file", None])
    monkeypatch.setattr(developer, "_import_problem", lambda w, f, a: next(results))
    reply, fake = run(ws, [write_all(), answer("Done."), answer("Fixed it.")], tmp_path)
    assert "THE CODE CRASHES WHEN IT IS IMPORTED" in prompts(fake)[-1]
    assert "unable to open database file" in prompts(fake)[-1]
    assert "doesn't load" not in reply.text


@needs_npx
def test_code_that_stays_broken_says_so(ws, tmp_path, monkeypatch):
    monkeypatch.setattr(developer, "_import_problem", lambda w, f, a: "ImportError: boom")
    reply, _ = run(ws, [write_all(), answer("a"), answer("b"), answer("c")], tmp_path)
    assert "doesn't load yet" in reply.text and "ImportError: boom" in reply.text


@pytest.mark.real_import_check
@pytest.mark.skipif(not _docker_runs(), reason="needs a running Docker")
@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("x = 1\n", None),
        ("open('/missing/folder/file', 'w')\n", "FileNotFoundError"),
        ("import time\nwhile True:\n    time.sleep(1)\n", "didn't finish"),
    ],
)
def test_the_import_check_in_real_docker(ws, code, expected, monkeypatch):
    monkeypatch.setattr(developer, "IMPORT_TIMEOUT", 5)
    proposal = ws.start_proposal("Try")
    (proposal.path / "src").mkdir()
    (proposal.path / "src" / "app_module.py").write_text(code)
    problem = developer._import_problem(ws, proposal.path, PythonAdapter())
    assert (problem is None) if expected is None else expected in problem


def test_without_docker_the_import_check_is_skipped_and_logged(ws, monkeypatch):
    monkeypatch.setattr(developer, "_import_problem", _real_import_problem)
    monkeypatch.setenv("DOCKER_HOST", "unix:///tmp/no-docker-here.sock")
    proposal = ws.start_proposal("Try")
    (proposal.path / "src").mkdir()
    (proposal.path / "src" / "a.py").write_text("x = 1\n")
    assert developer._import_problem(ws, proposal.path, PythonAdapter()) is None
    assert any("Couldn't try loading" in e["action"] for e in read_events(ws.root))


# ---------------------------------------------------------------- explain mode


def explanation(text: str):
    return answer(json.dumps({"answer": text}))


def explain(ws, steps, tmp_path, message="Why is borrow written like this?", element=None):
    fake = ScriptedProvider({MODEL: list(steps)})
    reply = asyncio.run(
        developer.explain(
            ws, lambda t: None, message, element=element, provider=managed(fake, tmp_path)
        )
    )
    return reply, fake


def test_explain_without_code(ws, tmp_path):
    reply, _ = explain(ws, [], tmp_path)
    assert reply.text == "There is no code yet to explain."


@pytest.fixture
def with_code(ws):
    files = {
        p.relative_to(CODE).as_posix(): p.read_text(encoding="utf-8")
        for p in CODE.rglob("*")
        if p.is_file()
    }
    ws.write_files(files, author="environment", message="Code")
    return ws


def test_explain_uses_the_design_and_changes_nothing(with_code, tmp_path):
    ws = with_code
    ChatLog(ws.root).append("developer", "SECRET CHAT MESSAGE", context={"tab": "code"})
    head = ws.head()
    reply, fake = explain(
        ws,
        [explanation("It follows SC-01 and the contract of LoanService.borrow in that order.")],
        tmp_path,
        element="method:LoanService.borrow",
    )
    assert "SC-01" in reply.text and ws.head() == head and ws.list_proposals() == []
    prompt = prompts(fake)[0]
    assert "class LoanService" in prompt and "class Catalog:" not in prompt  # only its file
    assert "SECRET CHAT MESSAGE" not in prompt and ws.description() not in prompt


def test_explain_can_be_about_a_file(with_code, tmp_path):
    _, fake = explain(
        with_code,
        [explanation("This file holds the catalogue and follows the design for UC-05.")],
        tmp_path,
        element="file:src/catalog.py",
    )
    assert "class Catalog" in prompts(fake)[0] and "class LoanService" not in prompts(fake)[0]


def test_explain_sends_back_empty_answers_and_invented_ids(with_code, tmp_path):
    reply, fake = explain(
        with_code,
        [
            explanation("placeholder"),
            explanation("This implements SC-99 from the design, as described there."),
            explanation("This implements SC-01 from the design, as described there."),
        ],
        tmp_path,
    )
    assert "SC-01" in reply.text and "SC-99" not in reply.text
    assert "SC-99 don't exist" in prompts(fake)[-1]


def test_explain_that_stays_empty_is_an_error(with_code, tmp_path):
    with pytest.raises(LLMError, match="didn't give an explanation"):
        explain(with_code, [explanation("x")] * 3, tmp_path)


@pytest.mark.parametrize(
    ("name", "before", "after", "removed"),
    [
        ("old.py", "class Old:\n    pass\n", '"""Superseded by new.py."""\n', True),
        ("old.py", "class Old:\n    pass\n", "# moved\n", True),
        ("old.py", "class Old:\n    pass\n", "class Old:\n    x = 1\n", False),
        ("__init__.py", "", "", False),  # was empty before: not emptied by the agent
        ("old.ts", "export class Old {}\n", "// Superseded by new.ts\nexport {};\n", True),
        ("old.ts", "export class Old {}\n", "/* moved */\n", True),
        ("old.ts", "export class Old {}\n", "export const x = 1;\n", False),
        ("notes.md", "text", "", False),  # not a source file
    ],
)
def test_a_file_the_developer_emptied_is_deleted(tmp_path, name, before, after, removed):
    """Seen in a step 20 showcase: after a rename the old file kept only a "Superseded"
    docstring, because the file tools can't delete."""
    from app.core.workspace import Workspace

    ws = Workspace.create("emptied")
    ws.write_file(f"src/{name}", before, "environment")
    folder = tmp_path / "proposal"
    (folder / "src").mkdir(parents=True)
    (folder / "src" / name).write_text(after)
    adapter = adapter_for("typescript" if name.endswith(".ts") else "python")
    assert developer._remove_emptied(ws, folder, adapter) == ([f"src/{name}"] if removed else [])
    assert (folder / "src" / name).exists() is not removed


@needs_npx
def test_with_the_cascade_each_round_sent_back_reasons_one_step_more(ws, tmp_path, monkeypatch):
    """Step 44: low, then medium after the structure check sent it back, then high; the
    feed says so with the reason. A round that passes is not followed by more reasoning."""
    monkeypatch.setenv("LLM_CASCADE", "on")
    efforts: list[str] = []
    make = developer.make_agent

    def spy(name, instructions, tier, **options):
        agent = make(name, instructions, tier, **options)
        efforts.append(agent.model_settings.reasoning.effort)
        return agent

    monkeypatch.setattr(developer, "make_agent", spy)
    run(ws, [write_all(skip="book.py"), answer("Done."), answer("Done."), answer("Done.")],
        tmp_path)  # fmt: skip
    assert efforts == ["low", "medium", "high"]
    lines = [json.loads(line) for line in (ws.root / "events.jsonl").read_text().splitlines()]
    raised = [line for line in lines if "more reasoning" in line.get("action", "")]
    assert [line["action"] for line in raised] == [
        "Round 2 with more reasoning (low → medium)",
        "Round 3 with more reasoning (medium → high)",
    ]
    assert raised[0]["why"] == "Structure check: 1 difference(s) → sent back"
    assert raised[0]["agent"] == "Developer" and raised[0]["kind"] == "code"

    efforts.clear()
    book = (CODE / "src" / "book.py").read_text(encoding="utf-8")
    run(ws, [calls(("write_file", {"path": "/project/src/book.py", "content": book})),
             answer("Added Book.")], tmp_path, developer_message="Add Book",
        fix_differences=True)  # fmt: skip
    assert efforts == ["low"]  # it passed: no second round
