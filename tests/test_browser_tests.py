"""Step 39: browser tests of the generated project (tests/browser: pytest and Playwright,
whatever the project's language). They are system tests of their own level: left out of the
unit run, run against the same deployment as tests/system, in the Playwright image."""

from app.core import system_tests
from app.core.test_results import base_name, read_tests
from app.core.workspace import Workspace
from app.languages.base import TestInfo
from app.languages.python import PythonAdapter
from app.tools import sandbox
from tests.test_architect import _remember_prompts, prompts  # noqa: F401 (fixture)
from tests.test_developer import calls
from tests.test_llm_openrouter import answer
from tests.test_sandbox import needs_docker
from tests.test_system_tests import (  # noqa: F401 (fixture)
    deployed,
    run_system,
    system_run,
    with_system_tests,
)

BROWSER_FILE = "tests/browser/test_browser_library.py"
BROWSER_TESTS = '''"""Browser tests of the library example."""

import os

from playwright.sync_api import Page

BASE = os.environ["SYSTEM_BASE_URL"]


def test_browser_uc05_the_book_list_opens(page: Page):
    """Verifies: UC-05"""
    answer = page.goto(BASE + "/books")
    assert answer.status == 200 and "books" in page.content()


def test_browser_uc05_a_page_that_does_not_exist(page: Page):
    """Verifies: UC-05"""
    answer = page.goto(BASE + "/no-such-page")
    assert answer.status == 200, "fails on purpose: the app answers 404"
'''


def run(name: str, file: str, status: str = "passed") -> dict:
    tests = [{"name": name, "file": file, "status": status, "message": None, "duration": 0.1}]
    failed = status == "failed"
    return {"ok": not failed, "status": "failed" if failed else "passed", "tests": tests,
            "passed": 0 if failed else 1, "failed": int(failed), "errors": 0, "skipped": 0,
            "structured": True, "exit_code": int(failed), "message": "m", "log": "l"}  # fmt: skip


def test_browser_tests_are_their_own_level_and_left_out_of_the_unit_run():
    test = TestInfo("test_browser_uc01_x", BROWSER_FILE, 3, ["UC-01"])
    assert system_tests.level(test) == "browser" and system_tests.is_system(test)
    assert "--ignore=tests/browser" in PythonAdapter().test_command()
    assert "--ignore=tests/browser" in PythonAdapter().mutation_test_command([test])


def test_a_javascript_project_reads_its_python_browser_tests(tmp_path):
    from app.core.schemas import DesignModel

    (tmp_path / "tests" / "browser").mkdir(parents=True)
    (tmp_path / "tests" / "browser" / "test_browser_board.py").write_text(
        'def test_browser_uc01_board(page):\n    """Verifies: UC-01"""\n    assert page\n'
    )
    (tmp_path / "tests" / "service.test.js").write_text("test('x', () => {})\n")
    design = DesignModel.model_validate({"tech_stack": {"language": "javascript"}})
    found = [(t.file, t.name, t.verifies) for t in read_tests(tmp_path, design)
             if system_tests.is_browser(t)]  # fmt: skip
    assert found == [("tests/browser/test_browser_board.py", "test_browser_uc01_board",
                      ["UC-01"])]  # fmt: skip


def test_the_two_runs_become_one():
    merged = sandbox.merge_runs([
        run("test_system_uc01", "tests/system/test_system.py"),
        run("test_browser_uc01", BROWSER_FILE, "failed"),
    ])  # fmt: skip
    assert [t["file"] for t in merged["tests"]] == ["tests/system/test_system.py", BROWSER_FILE]
    assert (merged["passed"], merged["failed"], merged["ok"], merged["status"]) == (
        1, 1, False, "failed"
    )  # fmt: skip
    assert merged["message"] == "System tests: m Browser tests: m"
    assert sandbox.merge_runs([run("a", "f")]) == run("a", "f")


@needs_docker
def test_the_browser_tests_run_against_the_deployment(deployed):  # noqa: F811
    ws = with_system_tests(deployed)
    ws.write_files({BROWSER_FILE: BROWSER_TESTS}, author="environment", message="Browser tests")
    ws = Workspace(ws.root)
    result = sandbox.run_system_tests(ws.root, [("app-server", 8000)])
    by_name = {base_name(t["name"]): t for t in result["tests"]}  # pytest adds [chromium]
    assert by_name["test_browser_uc05_the_book_list_opens"]["status"] == "passed", result["log"]
    assert by_name["test_browser_uc05_a_page_that_does_not_exist"]["status"] == "failed"
    assert by_name["test_browser_uc05_the_book_list_opens"]["file"] == BROWSER_FILE
    assert by_name["test_system_uc02_register_member"]["status"] == "passed"  # tests/system too
    assert result["status"] == "failed" and result["failed"] == 1


# ---------------------------------------------------------------- the Test Engineer writes them


def write_browser(text):
    path = "/project/tests/browser/test_browser_library.py"
    return calls(("write_file", {"path": path, "content": text}))


def test_the_test_engineer_writes_browser_tests_on_request(deployed, tmp_path, monkeypatch):  # noqa: F811
    runs = []
    monkeypatch.setattr(sandbox, "run_system_tests",
                        lambda folder, targets, timeout=120, services=None:
                        runs.append(targets) or system_run())  # fmt: skip
    form = '<form><label for="t">Title</label><input id="t" name="title"></form>'
    page = {"url": "http://app-server:8000/", "status": 200, "type": "text/html", "body": form}
    monkeypatch.setattr(
        sandbox, "fetch_pages", lambda folder, targets, paths, services=None: [page]
    )
    importing = BROWSER_TESTS.replace("import os\n", "import os\nfrom catalog import Catalog\n")
    reply, fake = run_system(deployed, [
        write_browser(importing), answer("Wrote them."),
        write_browser(BROWSER_TESTS), answer("Fixed the import."),
    ], tmp_path, browser=True)  # fmt: skip
    first = prompts(fake)[0]
    assert "PAGES OF THE RUNNING SOFTWARE" in first and 'label for="t">Title' in first
    assert "SYSTEM_URL_APP_SERVER = http://app-server:8000" in first and "ROUTES:" not in first
    second = next(p for p in prompts(fake) if "OUR CHECK FOUND" in p)
    assert "imports catalog from the code" in second
    assert runs == [[("app-server", 8000)]]
    proposals = Workspace(deployed.root).list_proposals()
    assert len(proposals) == 1 and "browser tests" in proposals[0].label
    assert "I've proposed browser tests" in reply.text


def test_browser_tests_need_a_web_page_in_the_deployment(deployed, monkeypatch):  # noqa: F811
    from app.agents import test_engineer as te

    monkeypatch.setattr(te, "system_interface", lambda folder: [])
    assert "need a deployment with a web page" in te.browser_refusal(deployed)


def test_browser_tests_are_not_offered_for_a_program_without_pages(deployed, monkeypatch):  # noqa: F811
    """Found in the 2026-12-10 run: "Write browser tests" for a REST API."""
    from app.agents import test_engineer as te

    design = deployed.read_design()
    design.tech_stack.interface = "REST API (JSON)"
    monkeypatch.setattr(Workspace, "read_design", lambda self: design)
    assert "this program has none (its interface: REST API (JSON))" in te.browser_refusal(deployed)
