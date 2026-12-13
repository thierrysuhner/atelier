"""Step 14: the Test Engineer (fake model, real file tool) and the test results."""

import asyncio
import json
from pathlib import Path

import pytest

from app.agents import test_engineer as te
from app.core.chat import ChatLog
from app.core.llm import LLMError
from app.core.phases import PhaseController
from app.core.structure_check import read_structure
from app.core.test_results import (
    accept_failures,
    accepted_failures,
    coverage_gaps,
    fingerprint,
    in_scope_criteria,
    last_run,
    open_failures,
    open_gaps,
    read_tests,
    run_is_current,
    save_run,
    traceability_problems,
)
from app.core.workspace import Workspace, WorkspaceError
from app.languages.python import PythonAdapter
from app.tools import sandbox
from app.tools.example import create
from tests.test_architect import _remember_prompts, prompts  # noqa: F401 (fixture)
from tests.test_developer import CODE, calls, needs_npx
from tests.test_llm import managed
from tests.test_llm_openrouter import ScriptedProvider, answer
from tests.test_requirements_agent import MODEL
from tests.test_sandbox import needs_docker

TESTS = Path(__file__).parent / "fixtures" / "library_tests" / "test_library.py"


def code_files() -> dict[str, str]:
    return {
        p.relative_to(CODE).as_posix(): p.read_text(encoding="utf-8")
        for p in CODE.rglob("*")
        if p.is_file()
    }


def project(name="library", phase="tests") -> Workspace:
    ws = create(name)
    controller = PhaseController(ws)
    controller.approve("design")
    controller.start("code")
    ws.write_files(code_files(), author="environment", message="Code")
    if phase == "tests":
        controller = PhaseController(Workspace(ws.root))
        controller.approve("code")
        controller.start("tests")
    return Workspace(ws.root)


@pytest.fixture
def ws(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    return project()


def passed(names=("test_uc01_add_book",)) -> dict:
    tests = [
        {"name": n, "file": "tests/test_library.py", "status": "passed", "message": None,
         "duration": 0.1}
        for n in names
    ]  # fmt: skip
    return {"ok": True, "status": "passed", "tests": tests, "passed": len(tests), "failed": 0,
            "errors": 0, "skipped": 0, "structured": True, "exit_code": 0, "message": "ok",
            "log": ""}  # fmt: skip


def failed(name="test_uc04_late_fee", message="assert 1.2 == 1.5") -> dict:
    run = passed(("test_uc01_add_book",))
    run["tests"].append({"name": name, "file": "tests/test_library.py", "status": "failed",
                         "message": message, "duration": 0.1})  # fmt: skip
    run.update(ok=False, status="failed", failed=1, exit_code=1)
    return run


@pytest.fixture
def no_docker(monkeypatch):
    results = [passed()]
    monkeypatch.setattr(te, "_try_run", lambda folder: (results[-1], None))
    return results


def write_tests(text=None):
    content = text if text is not None else TESTS.read_text(encoding="utf-8")
    return calls(("write_file", {"path": "/project/tests/test_library.py", "content": content}))


def run(ws, steps, tmp_path, **kwargs):
    fake = ScriptedProvider({MODEL: list(steps)})
    reply = asyncio.run(
        te.run_test_engineer(ws, lambda t: None, provider=managed(fake, tmp_path), **kwargs)
    )
    return reply, fake


# ---------------------------------------------------------------- R4: its input


def test_the_input_has_signatures_but_no_method_bodies(ws):
    design, requirements = ws.read_design(), ws.read_requirements()
    code = read_structure(ws.root, design)
    prompt = te.build_input(requirements, design, code, PythonAdapter())
    assert "borrow(member_id: int, book_id: int) -> Loan" in prompt
    assert "__init__(repository: LibraryRepository)" in prompt
    assert "fields, in order: id: int, title: str, author: str, on_loan: bool" in prompt
    assert "class NotAvailable" in prompt  # tests need the exceptions
    for body in ("self.repository", "timedelta", "count_open_loans(member_id) >=", "raise "):
        assert body not in prompt
    assert ws.description() not in prompt
    assert "REQ-003-AC2: Given a book that is on loan" in prompt  # from the requirements
    assert "contract" not in prompt  # the design's implementation notes stay out


@pytest.mark.parametrize(("database", "told"), [("PostgreSQL", True), ("SQLite", False)])
def test_the_input_says_the_tests_have_no_database_server(ws, database, told):
    """Found in the comparison on Claude (2026-12-11): the tests connected to a PostgreSQL
    server the test run doesn't have. Without one, the prompt (and its recordings) stay."""
    design, requirements = ws.read_design(), ws.read_requirements()
    code = read_structure(ws.root, design)
    before = te.build_input(requirements, design, code, PythonAdapter())
    design.tech_stack.database = database
    prompt = te.build_input(requirements, design, code, PythonAdapter())
    assert ("TEST RUN:" in prompt) is told
    if told:
        assert f"no network and no database server, so {database} isn't there" in prompt
        assert "in-memory stand-in for the storage layer" in prompt
        assert "Never let a test skip or fail because the server is missing" in prompt
    else:
        assert prompt.lower() == before.lower()  # the fixture's own "sqlite"


def test_private_methods_are_not_in_the_signatures(tmp_path):
    (tmp_path / "a.py").write_text(
        "class A:\n    def _hidden(self): pass\n    def shown(self, x: int) -> str: pass\n"
        "def create_app(path: str = 'x') -> object: pass\n"
        "def _private(): pass\n"
    )
    text = te.signatures(PythonAdapter().extract_structure(tmp_path))
    assert "shown(x: int) -> str" in text and "create_app(path: str) -> object" in text
    assert "_hidden" not in text and "_private" not in text


def test_routes_are_found_for_the_test_client(tmp_path):
    (tmp_path / "main.py").write_text(
        "def create_app():\n"
        "    @app.post('/books')\n"
        "    def add(): pass\n"
        "    @app.route('/search', methods=['GET', 'POST'])\n"
        "    def search(): pass\n"
        "    app.add_url_rule('/loans', 'x', view, methods=['DELETE'])\n"
        "    data.get('not-a-route')\n"
    )
    routes = PythonAdapter().extract_structure(tmp_path).routes
    assert [r.split(" (")[0] for r in routes] == [
        "POST /books", "GET, POST /search", "DELETE /loans",
    ]  # fmt: skip


def test_errors_for_the_agent_have_no_traceback():
    run_data = failed(message="assert 1.2 == 1.5\nfull traceback line with self.repository")
    run_data["log"] = "    self.repository.save()\nE   assert 1.2 == 1.5\n"
    found = te._failures(run_data)
    assert found == ["test_uc04_late_fee: assert 1.2 == 1.5"]


@needs_npx
def test_the_model_cannot_read_the_code(ws, tmp_path, no_docker):
    _, fake = run(
        ws,
        [
            calls(("read_text_file", {"path": "/project/src/loan_service.py"})),
            calls(("read_text_file", {"path": str(ws.root / "src" / "loan_service.py")})),
            write_tests(),
            answer("Done."),
        ],
        tmp_path,
    )
    text = "\n".join(prompts(fake))
    assert "outside this job's files" in text and "self.repository" not in text
    assert str(ws.root.resolve()) not in text.replace(str(ws.root), "")


# ---------------------------------------------------------------- phase rules


@pytest.mark.parametrize("status", ["phase", "code_draft"])
def test_it_only_works_from_approved_inputs(monkeypatch, status):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    ws = project(phase="code" if status == "phase" else "tests")
    if status == "code_draft":
        (ws.root / "src" / "book.py").write_text("# changed\n")
    reply = asyncio.run(te.run_test_engineer(ws, lambda t: None))
    assert reply.agent == "Test Engineer" and not ws.files_of("tests")
    assert ws.list_proposals() == []


# ---------------------------------------------------------------- first tests


@needs_npx
def test_the_first_tests_are_saved_as_a_draft_with_their_result(ws, tmp_path, no_docker):
    reply, _ = run(ws, [write_tests(), answer("I wrote the tests.")], tmp_path)
    fresh = Workspace(ws.root)
    assert fresh.list_proposals() == [] and fresh.load_state().artefacts["tests"] == "draft"
    assert "tests/test_library.py" in fresh.files_of("tests")
    assert "I wrote 12 test(s)" in reply.text and "1 passed" in reply.text
    assert last_run(fresh)["ok"] and run_is_current(fresh)


@needs_npx
def test_every_criterion_and_scenario_of_the_example_is_mapped(ws, tmp_path, no_docker):
    run(ws, [write_tests(), answer("Done.")], tmp_path)
    design, requirements = ws.read_design(), ws.read_requirements()
    tests = read_tests(ws.root, design)
    assert coverage_gaps(tests, requirements, design) == []
    assert traceability_problems(tests, requirements, design) == []
    graph = Workspace(ws.root).trace()
    for criterion in in_scope_criteria(requirements, design):
        assert graph.links_from(criterion, "tested_by"), criterion
    assert graph.links_from("SC-01", "tested_by") == [
        "test:tests/test_library.py::test_uc03_borrow_for_fourteen_days"
    ]


@needs_npx
def test_a_missing_criterion_is_sent_back(ws, tmp_path, no_docker):
    text = TESTS.read_text().replace("Verifies: REQ-006-AC1", "Verifies: REQ-005-AC1")
    _, fake = run(
        ws, [write_tests(text), answer("Done."), write_tests(), answer("Fixed.")], tmp_path
    )
    assert "REQ-006-AC1 has no test." in prompts(fake)[2]
    assert coverage_gaps(read_tests(ws.root, ws.read_design()), ws.read_requirements(),
                         ws.read_design()) == []  # fmt: skip


@pytest.mark.parametrize(
    ("old", "new", "problem"),
    [
        ('"""Verifies: REQ-001-AC1"""', '"""A test."""', "has no 'Verifies:' line"),
        ("Verifies: REQ-001-AC2", "Verifies: REQ-001-AC2, REQ-999-AC1", "don't exist: REQ-999"),
        ('    assert library[2].register("Ann", "ann@example.org").id\n',
         '    library[2].register("Ann", "ann@example.org")\n', "no assertion"),
    ],
)  # fmt: skip
def test_tests_that_cannot_be_traced_or_cannot_fail_are_found(tmp_path, old, new, problem, ws):
    (ws.root / "tests").mkdir()
    (ws.root / "tests" / "test_library.py").write_text(TESTS.read_text().replace(old, new))
    design, requirements = ws.read_design(), ws.read_requirements()
    found = traceability_problems(read_tests(ws.root, design), requirements, design)
    assert any(problem in p for p in found), found


@needs_npx
def test_a_failing_test_it_has_judged_stays_failing(ws, tmp_path, no_docker):
    no_docker.append(failed())
    message = "test_uc04_late_fee: assert 1.2 == 1.5"
    tool = calls(("run_tests", {}))
    reply, fake = run(ws, [write_tests(), tool, answer("It shows a real bug.")], tmp_path)
    assert fake.models[MODEL].calls == 3  # no extra round to make it pass
    assert message in prompts(fake)[2]
    assert "Failing: test_uc04_late_fee" in reply.text


@needs_npx
def test_a_failure_it_has_not_seen_is_sent_back_with_the_rule(ws, tmp_path, no_docker):
    no_docker.append(failed())
    _, fake = run(ws, [write_tests(), answer("Done."), answer("It is a real bug.")], tmp_path)
    assert "If it correctly shows that the code breaks a criterion, keep it" in prompts(fake)[-1]


@needs_npx
def test_running_out_of_steps_with_failing_tests_ends_the_job(ws, tmp_path, no_docker, monkeypatch):
    monkeypatch.setattr(te, "MAX_TURNS", 1)
    no_docker.append(failed())
    reply, fake = run(ws, [write_tests(), write_tests()], tmp_path)
    assert fake.models[MODEL].calls == 1  # no more rounds: the Bug Fixer takes it from here
    assert "Failing: test_uc04_late_fee" in reply.text


@needs_npx
def test_a_leftover_diagnostic_test_is_sent_back(ws, tmp_path, no_docker):
    extra = TESTS.read_text() + ("\n\ndef test_zz_diagnostic():\n    assert True\n")
    _, fake = run(ws, [write_tests(extra), answer("Done."), write_tests(), answer("Removed.")],
                  tmp_path)  # fmt: skip
    assert "test_zz_diagnostic (tests/test_library.py) has no 'Verifies:' line" in prompts(fake)[2]


@needs_npx
def test_no_tests_is_an_error_and_leaves_nothing_behind(ws, tmp_path, no_docker):
    with pytest.raises(LLMError, match="wrote no tests"):
        run(ws, [answer("Done.")] * 3, tmp_path)
    assert Workspace(ws.root).list_proposals() == [] and not ws.files_of("tests")


@needs_npx
def test_without_docker_the_tests_are_kept_and_it_says_so(ws, tmp_path, monkeypatch):
    monkeypatch.setattr(te, "_try_run", lambda folder: (None, sandbox.NOT_RUNNING))
    reply, _ = run(ws, [write_tests(), answer("Done.")], tmp_path)
    assert "tests/test_library.py" in ws.files_of("tests")
    assert "please start Docker Desktop" in reply.text and last_run(ws) is None


@needs_npx
def test_a_later_request_is_a_proposal_with_a_new_test(ws, tmp_path, no_docker):
    run(ws, [write_tests(), answer("Done.")], tmp_path / "first")
    added = TESTS.read_text() + (
        '\n\ndef test_uc03_borrow_twice(library):\n    """Verifies: REQ-003-AC2"""\n'
        "    assert library\n"
    )
    reply, fake = run(
        Workspace(ws.root),
        [write_tests(added), answer("Added a test.")],
        tmp_path,
        developer_message="borrowing a book twice should fail",
    )
    fresh = Workspace(ws.root)
    assert "test_uc03_borrow_twice" not in fresh.read_file("tests/test_library.py")
    assert fresh.proposal_files(fresh.list_proposals()[0].id) == ["tests/test_library.py"]
    assert "borrowing a book twice should fail" in prompts(fake)[0]
    assert "TESTS THAT EXIST" in prompts(fake)[0] and "Proposed changes" in reply.text


# ---------------------------------------------------------------- results


@pytest.fixture
def with_tests(ws):
    ws.write_files({"tests/test_library.py": TESTS.read_text()}, author="environment",
                   message="Tests")  # fmt: skip
    return Workspace(ws.root)


def test_a_run_is_only_current_for_the_same_code_and_tests(with_tests):
    ws = with_tests
    save_run(ws, passed())
    assert run_is_current(ws)
    before = fingerprint(ws)
    (ws.root / "src" / "book.py").write_text("# changed\n")
    assert fingerprint(ws) != before and not run_is_current(ws)


def test_tests_can_be_approved_only_after_a_passing_current_run(with_tests):
    ws = with_tests
    controller = PhaseController(ws)
    ok, reason = controller.can_approve("tests")
    assert not ok and "Run the tests first" in reason
    save_run(ws, failed())
    ok, reason = controller.can_approve("tests")
    assert not ok and "1 test(s) fail" in reason
    save_run(ws, passed())
    assert controller.can_approve("tests") == (True, "")
    (ws.root / "tests" / "test_library.py").write_text(TESTS.read_text() + "\n# changed\n")
    fresh = PhaseController(Workspace(ws.root))
    ok, reason = fresh.can_approve("tests")
    assert not ok and "changed since the last run" in reason


def test_failures_can_be_accepted_only_with_a_reason(with_tests):
    ws = with_tests
    save_run(ws, failed())
    key = "tests/test_library.py::test_uc04_late_fee"
    with pytest.raises(WorkspaceError, match="why"):
        accept_failures(ws, [key], "   ")
    accept_failures(ws, [key], "Known issue, fixed next sprint")
    assert open_failures(ws) == [] and accepted_failures(ws)["reason"].startswith("Known")
    assert PhaseController(ws).can_approve("tests") == (True, "")


def test_an_accepted_failure_ends_when_the_code_changes(with_tests):
    ws = with_tests
    save_run(ws, failed())
    accept_failures(ws, ["tests/test_library.py::test_uc04_late_fee"], "Known")
    (ws.root / "src" / "book.py").write_text("# changed\n")
    assert accepted_failures(ws)["tests"] == []


def test_a_timeout_or_error_run_blocks_the_approval(with_tests):
    ws = with_tests
    save_run(ws, {"ok": False, "status": "timeout", "tests": [], "message": "Stopped."})
    ok, reason = PhaseController(ws).can_approve("tests")
    assert not ok and reason == "Stopped."


@pytest.mark.parametrize(
    ("run_data", "text"),
    [
        (passed(("a", "b")), "2 passed, 0 failed."),
        (failed(), "1 passed, 1 failed. Failing: test_uc04_late_fee."),
        ({"structured": False, "status": "passed", "message": "It worked."}, "It worked."),
        ({"ok": False, "status": "timeout", "tests": [], "message": "Stopped."}, "Stopped."),
    ],
)
def test_run_summaries(run_data, text):
    assert te.run_summary(run_data) == text


@needs_docker
def test_the_hand_written_tests_pass_in_real_docker(with_tests):
    run_data = te.run_and_save(with_tests)
    assert run_data["ok"], run_data["message"]
    assert run_data["passed"] == 12 and run_is_current(with_tests)


def test_run_without_docker_is_a_clear_error(with_tests, monkeypatch):
    monkeypatch.setenv("DOCKER_HOST", "unix:///tmp/no-docker-here.sock")
    with pytest.raises(LLMError, match="please start Docker Desktop"):
        te.run_and_save(with_tests)


@needs_docker
def test_a_test_only_package_is_installed(ws):
    (ws.root / "tests").mkdir()
    (ws.root / "tests" / "requirements.txt").write_text("iniconfig\n")
    (ws.root / "tests" / "test_x.py").write_text(
        'def test_it():\n    """Verifies: REQ-001-AC1"""\n'
        "    import iniconfig\n    assert iniconfig\n"
    )
    assert sandbox.run_tests(ws.root)["ok"]


def test_a_test_requirements_file_cannot_use_other_sources(ws, monkeypatch):
    (ws.root / "tests").mkdir()
    (ws.root / "tests" / "requirements.txt").write_text("--index-url http://evil/\n")
    monkeypatch.setattr(sandbox, "require_docker", lambda: None)
    with pytest.raises(sandbox.SandboxError, match="isn't allowed"):
        sandbox.run_tests(ws.root)


# ---------------------------------------------------------------- explain


def explanation(text):
    return answer(json.dumps({"answer": text}))


def test_explain_says_what_a_test_checks_and_remembers_the_chat(with_tests, tmp_path):
    ws = with_tests
    ChatLog(ws.root).append("developer", "What about the fee?", context={"tab": "tests"})
    ChatLog(ws.root).append("assistant", "It is 0.50.", agent="Test Engineer",
                            context={"tab": "tests"})  # fmt: skip
    save_run(ws, failed())
    fake = ScriptedProvider(
        {MODEL: [explanation("It checks REQ-004-AC2: three late days cost 1.50.")]}
    )
    reply = asyncio.run(
        te.explain(
            ws,
            lambda t: None,
            "What does it check?",
            element="test:tests/test_library.py::test_uc04_late_fee",
            provider=managed(fake, tmp_path),
        )
    )
    assert "REQ-004-AC2" in reply.text
    prompt = prompts(fake)[0]
    assert "def test_uc04_late_fee" in prompt and "It is 0.50." in prompt
    assert "assert 1.2 == 1.5" in prompt and "self.repository" not in prompt


def test_explain_sees_the_system_run_and_the_named_test_first(with_tests, tmp_path, monkeypatch):
    """F11 (2026-12-10 run): a question about a system test got "it doesn't appear in the
    LAST TEST RUN" (only the unit run was given), and its file was cut by the size limit."""
    from app.core import system_tests

    ws = with_tests
    system = ws.root / "tests" / "system" / "test_api.py"
    system.parent.mkdir(parents=True)
    system.write_text('def test_api_07_create_part():\n    """Verifies: REQ-001-AC1"""\n'
                      "    assert 409 == 201\n")  # fmt: skip
    system_tests.save_run(ws, {"ok": False, "tests": [
        {"name": "test_api_07_create_part", "file": "tests/system/test_api.py",
         "status": "failed", "message": "assert 409 == 201"}]})  # fmt: skip
    monkeypatch.setattr(te, "MAX_TEST_CHARS", len(system.read_text()) + 10)
    why = "The test expects 201 for a new part, but the code answers 409 because it finds it twice."
    fake = ScriptedProvider({MODEL: [explanation(why)]})
    asyncio.run(te.explain(ws, lambda t: None, "Why does test_api_07_create_part fail?",
                           provider=managed(fake, tmp_path)))  # fmt: skip
    prompt = prompts(fake)[0]
    assert "LAST SYSTEM TEST RUN" in prompt and "test_api_07_create_part error: assert 409" in (
        prompt
    )
    assert "def test_api_07_create_part" in prompt and "def test_uc04_late_fee" not in prompt


def test_explain_without_tests(ws, tmp_path):
    reply = asyncio.run(te.explain(ws, lambda t: None, "What does it check?"))
    assert reply.text == "There are no tests yet to explain."


def test_explain_sends_back_invented_ids(with_tests, tmp_path):
    fake = ScriptedProvider(
        {MODEL: [explanation("It verifies REQ-999-AC1 as the requirement says."),
                 explanation("It verifies REQ-001-AC1 as the requirement says.")]}
    )  # fmt: skip
    reply = asyncio.run(
        te.explain(with_tests, lambda t: None, "What?", provider=managed(fake, tmp_path))
    )
    assert "REQ-001-AC1" in reply.text and "REQ-999" not in reply.text


# ---------------------------------------------------------------- found in the step 14 check


def test_project_settings_are_part_of_what_a_run_was_made_on(with_tests):
    ws = with_tests
    save_run(ws, passed())
    (ws.root / "pytest.ini").write_text("[pytest]\naddopts = -k nothing\n")
    assert not run_is_current(Workspace(ws.root))


def test_a_changed_document_does_not_make_the_run_old(with_tests):
    ws = with_tests
    save_run(ws, passed())
    (ws.root / "requirements" / "note.md").write_text("A note.\n")
    assert run_is_current(Workspace(ws.root))


def test_coverage_gaps_block_the_approval_until_accepted(with_tests):
    ws = with_tests
    path = ws.root / "tests" / "test_library.py"
    path.write_text(path.read_text().replace("Verifies: REQ-006-AC1", "Verifies: REQ-005-AC1"))
    fresh = Workspace(ws.root)
    save_run(fresh, passed())
    ok, reason = PhaseController(fresh).can_approve("tests")
    assert not ok and "1 criteria or scenarios have no test that ran" in reason
    accept_failures(fresh, [], "Measured by hand", open_gaps(fresh))
    assert open_gaps(fresh) == []
    assert PhaseController(fresh).can_approve("tests") == (True, "")


def test_a_criterion_checked_only_by_skipped_tests_is_a_gap(with_tests):
    """Found in the check after step 21: tests needing a PostgreSQL server skipped themselves
    in the sandbox, and the criteria they verify looked tested although nothing ran."""
    ws = with_tests
    run = passed(("test_uc01_add_book", "test_uc04_late_fee"))
    run["tests"].append({"name": "test_uc05_search_is_fast", "file": "tests/test_library.py",
                         "status": "skipped", "message": "PostgreSQL is not reachable",
                         "duration": 0.0})  # fmt: skip
    run["tests"] += [
        {"name": "test_uc03_borrow_for_fourteen_days[0]", "file": "tests/test_library.py",
         "status": s, "message": None, "duration": 0.0}
        for s in ("skipped", "passed")  # one case ran: SC-01 and REQ-003-AC1 are checked
    ]  # fmt: skip
    save_run(ws, run)
    fresh = Workspace(ws.root)
    gaps = open_gaps(fresh)
    assert gaps == [
        "REQ-006-AC1 is only checked by skipped tests (test_uc05_search_is_fast): "
        "PostgreSQL is not reachable"
    ]
    ok, reason = PhaseController(fresh).can_approve("tests")
    assert not ok and "have no test that ran" in reason


def test_a_load_error_names_its_reason():
    report = (
        '<testsuite><testcase classname="" name="tests.test_a" file="tests/test_a.py">'
        '<error message="collection failure">tests/test_a.py:1: in module\n'
        "    from catalogue import Catalog\n"
        "E   ModuleNotFoundError: No module named 'catalogue'</error></testcase></testsuite>"
    )
    result = PythonAdapter().parse_results(report)[0]
    assert result.message == (
        "collection failure: ModuleNotFoundError: No module named 'catalogue'"
    )
    assert "from catalogue" not in result.message  # no code in what the agent sees (R4)


@needs_npx
def test_a_bad_test_dependency_file_is_sent_back(ws, tmp_path, no_docker):
    bad = calls(("write_file", {"path": "/project/tests/requirements.txt", "content": "-e .\n"}))
    good = calls(("write_file", {"path": "/project/tests/requirements.txt", "content": "httpx\n"}))
    _, fake = run(ws, [write_tests(), bad, answer("Done."), good, answer("Fixed.")], tmp_path)
    assert "tests/requirements.txt: '-e .' isn't allowed" in prompts(fake)[3]
    assert ws.read_file("tests/requirements.txt") == "httpx\n"


@needs_npx
def test_a_dependency_file_alone_is_not_tests(ws, tmp_path, no_docker):
    only = calls(("write_file", {"path": "/project/tests/requirements.txt", "content": "httpx\n"}))
    with pytest.raises(LLMError, match="wrote no tests"):
        run(ws, [only, answer("Done."), answer("Done."), answer("Done.")], tmp_path)
    assert not ws.files_of("tests") and Workspace(ws.root).list_proposals() == []


def test_an_accepted_gap_outlasts_a_change_but_an_accepted_failure_does_not(with_tests):
    """Found in the check after step 21: an accepted "needs a real database" gap came back
    after an unrelated change, and closing it again weakened the test."""
    ws = with_tests
    path = ws.root / "tests" / "test_library.py"
    path.write_text(path.read_text().replace("Verifies: REQ-006-AC1", "Verifies: REQ-005-AC1"))
    fresh = Workspace(ws.root)
    save_run(fresh, failed())
    accept_failures(fresh, ["tests/test_library.py::test_uc04_late_fee"], "Known", open_gaps(fresh))
    assert open_gaps(fresh) == [] and open_failures(fresh) == []
    fresh.write_file("src/loan_service.py", fresh.read_file("src/loan_service.py") + "\n# x\n",
                     "developer")  # fmt: skip
    changed = Workspace(ws.root)
    save_run(changed, failed(message="assert 1.3 == 1.5"))  # the change made it fail otherwise
    assert open_gaps(changed) == []  # still accepted: the reason is about the requirement
    assert [t["name"] for t in open_failures(changed)] == ["test_uc04_late_fee"]


def test_an_accepted_failure_that_fails_the_same_way_outlasts_an_unrelated_change(with_tests):
    """Found in the physio-practice test: a failure accepted for a known design gap came back
    after an unrelated change and had to be accepted again."""
    ws = with_tests
    save_run(ws, failed())
    key = "tests/test_library.py::test_uc04_late_fee"
    accept_failures(ws, [key], "Known design gap, fixed as its own change")
    ws.write_file("src/loan_service.py", ws.read_file("src/loan_service.py") + "\n# x\n",
                  "developer")  # fmt: skip
    changed = Workspace(ws.root)
    assert accepted_failures(changed)["tests"] == []  # not run since the change: unknown
    save_run(changed, failed())
    assert open_failures(changed) == [] and accepted_failures(changed)["reason"].startswith("Known")
    import json

    from app.core.test_results import ACCEPTED_FILE

    saved = changed.root / ".proposals" / ACCEPTED_FILE
    data = json.loads(saved.read_text())
    data["failures"][0].update(file=None, file_hash=None)  # a report that names no file
    saved.write_text(json.dumps(data))
    assert [t["name"] for t in open_failures(Workspace(ws.root))] == ["test_uc04_late_fee"]
    accept_failures(changed, [key], "Known design gap, fixed as its own change")  # with file
    path = changed.root / "tests" / "test_library.py"
    path.write_text(path.read_text() + "\n# the test changed\n")
    edited = Workspace(ws.root)
    save_run(edited, failed())
    assert [t["name"] for t in open_failures(edited)] == ["test_uc04_late_fee"]


def test_an_accepted_gap_ends_when_its_criterion_changes_and_can_be_taken_back(with_tests):
    """Found in the review of the larger showcase: a criterion a later change rewrote stayed
    accepted (so the new behaviour got no test), every gap showed the last reason given, and
    an acceptance couldn't be taken back."""
    from app.core.test_results import revoke_gap

    ws = with_tests
    path = ws.root / "tests" / "test_library.py"
    path.write_text(path.read_text().replace("Verifies: REQ-006-AC1", "Verifies: REQ-005-AC1"))
    fresh = Workspace(ws.root)
    save_run(fresh, passed())
    (gap,) = open_gaps(fresh)
    element = gap.split(" ", 1)[0]
    accept_failures(fresh, [], "Measured by hand", [gap])
    accept_failures(fresh, [], "Something else", [gap])  # the first reason stays
    assert [g["reason"] for g in accepted_failures(fresh)["accepted_gaps"]] == ["Measured by hand"]
    revoke_gap(fresh, element)
    assert open_gaps(fresh) == [gap]
    accept_failures(fresh, [], "Measured by hand", [gap])
    requirements = fresh.read_requirements()
    for requirement in requirements.requirements:
        for criterion in requirement.acceptance_criteria:
            if criterion.id == element:
                criterion.text += " It is also shown in red."
    fresh.write_requirements(requirements, author="developer")
    assert open_gaps(Workspace(ws.root)) == [gap]  # a new criterion: accept it again or test it
