"""Step 28: system tests against the running deployment."""

import asyncio
import subprocess
from pathlib import Path

import pytest

from app.agents import test_engineer as te
from app.core import system_tests, test_results
from app.core.deploy_check import save_smoke
from app.core.phases import PhaseController
from app.core.workspace import Workspace
from app.languages import adapter_for
from app.languages.base import TestInfo
from app.tools import sandbox
from tests.test_architect import _remember_prompts, prompts  # noqa: F401 (fixture)
from tests.test_developer import calls
from tests.test_devops import GOOD, with_deployment
from tests.test_llm import managed
from tests.test_llm_openrouter import ScriptedProvider, answer
from tests.test_requirements_agent import MODEL
from tests.test_sandbox import needs_docker
from tests.test_test_engineer import TESTS, passed, project

SYSTEM = Path(__file__).parent / "fixtures" / "library_system" / "tests" / "system"
SYSTEM_FILE = "tests/system/test_system_library.py"


def system_text() -> str:
    return (SYSTEM / "test_system_library.py").read_text(encoding="utf-8")


def system_run(statuses=None) -> dict:
    names = ["test_system_uc01_add_book_and_find_it", "test_system_uc02_register_member",
             "test_system_uc03_borrow_and_uc04_return"]  # fmt: skip
    statuses = statuses or {}
    tests = [{"name": n, "file": SYSTEM_FILE, "status": statuses.get(n, "passed"),
              "message": "assert 0 == 1" if statuses.get(n) == "failed" else None,
              "duration": 0.2} for n in names]  # fmt: skip
    failed = sum(1 for t in tests if t["status"] == "failed")
    return {"ok": not failed, "status": "failed" if failed else "passed", "tests": tests,
            "passed": len(tests) - failed, "failed": failed, "errors": 0, "skipped": 0,
            "structured": True, "exit_code": 1 if failed else 0, "message": "",
            "log": ""}  # fmt: skip


@pytest.fixture
def deployed(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    ws = with_deployment()
    save_smoke(ws, GOOD)
    return Workspace(ws.root)


def with_system_tests(ws, text=None, approve=True) -> Workspace:
    """Adding them makes the tests a draft; approving them again works at once, because the
    unit run leaves system tests out and stays current."""
    ws.write_files({SYSTEM_FILE: text or system_text()}, author="environment",
                   message="System tests")  # fmt: skip
    if approve and ws.load_state().phase == "deployment":
        PhaseController(Workspace(ws.root)).approve("tests")
    return Workspace(ws.root)


# ---------------------------------------------------------------- levels and coverage


def test_each_test_has_a_level():
    assert system_tests.level(TestInfo("t", SYSTEM_FILE, 1, ["UC-01"])) == "system"
    assert system_tests.level(TestInfo("t", "tests/test_x.py", 1, ["SC-01"])) == "scenario"
    assert system_tests.level(TestInfo("t", "tests/test_x.py", 1, ["REQ-001-AC1"])) == "unit"


def test_the_unit_run_leaves_the_system_tests_out(deployed):
    """Adding system tests in P6 doesn't make the approved unit run outdated."""
    test_results.save_run(deployed, passed())
    before = system_tests.fingerprint(deployed)
    ws = with_system_tests(deployed)
    assert test_results.run_is_current(ws)
    assert system_tests.fingerprint(ws) != before
    python = adapter_for("python")
    assert "--ignore=tests/system" in python.test_command()
    assert python.system_test_command().startswith("python -m pytest tests/system")
    javascript = adapter_for("javascript")
    assert "--exclude 'system/**'" in javascript.test_command()  # relative to --dir tests
    assert "--dir tests/system" in javascript.system_test_command()


def test_a_system_test_does_not_close_a_p5_gap(deployed):
    """They don't run in P5: a scenario only they verify still needs a P5 test."""
    design = deployed.read_design()
    requirements = deployed.read_requirements()
    tests = [TestInfo("test_system_x", SYSTEM_FILE, 1, ["SC-01"])]
    assert "SC-01 has no test." in test_results.coverage_gaps(tests, requirements, design)


def test_each_use_case_needs_a_system_test_that_ran(deployed):
    ws = with_system_tests(deployed)
    design = ws.read_design()
    assert system_tests.written_gaps(ws, design) == []
    assert system_tests.gaps(ws, design, system_run()) == []
    skipped = system_run({"test_system_uc02_register_member": "skipped"})
    assert system_tests.gaps(ws, design, skipped) == ["UC-02 has no system test that ran."]
    only_one = with_system_tests(ws, system_text().split("def test_system_uc02")[0])
    assert system_tests.written_gaps(only_one, design) == [
        "UC-02 has no system test.", "UC-03 has no system test.", "UC-04 has no system test."
    ]  # fmt: skip


def test_a_system_test_may_not_import_the_code(tmp_path):
    file = tmp_path / "test_system_x.py"
    file.write_text("import os\nfrom catalog import Catalog\nimport src.main\nimport json\n")
    assert system_tests.imports_the_code(file, {"catalog", "book"}) == ["catalog", "src"]
    js = tmp_path / "x.system.test.js"
    js.write_text("import { add } from '../../src/main.js'\n")
    assert system_tests.imports_the_code(js, set()) == ["../../src/main.js"]


def test_a_system_test_may_only_import_what_is_in_tests_system(tmp_path):
    """Found in the end-to-end check: books-client.js imported ../color.js. Only tests/system
    goes into the system test container, so every system test failed to load."""
    system = tmp_path / "tests" / "system"
    system.mkdir(parents=True)
    (system / "books-client.js").write_text(
        "import { textIsRed } from '../color.js';\nimport { x } from './local.js';\n"
        "export * from \"./more.js\";\nconst m = await import('../../src/main.js');\n"
    )
    (system / "test_system_x.py").write_text(
        "from .helpers import a\nfrom ..conftest import b\nfrom tests.color import c\n"
        "from tests.system.helpers import d\n"
    )
    assert system_tests.imports_outside(system / "books-client.js", system) == [
        "../../src/main.js", "../color.js"
    ]  # fmt: skip
    found = system_tests.import_problems(tmp_path, set())
    assert found == [
        "tests/system/books-client.js imports the code (../../src/main.js): a system test may "
        "only use the running software.",
        "tests/system/books-client.js imports ../color.js, outside tests/system: only "
        "tests/system goes into the system test container, so it can't load there. Put what "
        "it needs into tests/system.",
        "tests/system/test_system_x.py imports ..conftest, tests.color, outside tests/system: "
        "only tests/system goes into the system test container, so it can't load there. Put "
        "what it needs into tests/system.",
    ]


def test_absolute_python_imports_from_tests_are_found(tmp_path):
    """Found in the review of PR #3: only "from tests.x import" was caught."""
    system = tmp_path / "tests" / "system"
    (system / "pages").mkdir(parents=True)
    for name in ("conftest.py", "color.py", "client.py", "json.py"):
        (tmp_path / "tests" / name).write_text("")
    for name in ("client.py", "__init__.py"):
        (system / name).write_text("")
    file = system / "test_system_x.py"
    file.write_text(
        "from tests import color, system\nimport conftest\nfrom color import red\n"
        "import tests.helpers as h, os\nfrom tests.systematic import s\n"
        "def late():\n    from tests.color import (\n        red,\n    )\n"
        # fine: next to it, the standard library, a package, and tests/system itself
        "import client\nimport json\nimport httpx\nimport pages\n"
        "from . import client\nfrom tests.system import client\n"
    )
    assert system_tests.imports_outside(file, system) == [
        "color", "conftest", "tests.color", "tests.helpers", "tests.systematic"
    ]  # fmt: skip
    inner = system / "pages" / "test_y.py"
    inner.write_text("from .. import client\nfrom ...color import red\n")
    assert system_tests.imports_outside(inner, system) == ["...color"]
    file.write_text("from tests import (\n")  # a syntax error is reported on its own
    assert system_tests.imports_outside(file, system) == []


# ---------------------------------------------------------------- the P6 approval


def test_without_system_tests_the_deployment_can_be_approved(deployed):
    assert PhaseController(deployed).can_approve("deployment") == (True, "")


def test_with_system_tests_the_approval_needs_a_current_passing_run(deployed):
    ws = with_system_tests(deployed)
    ok, reason = PhaseController(ws).can_approve("deployment")
    assert not ok and "Run the system tests first" in reason
    system_tests.save_run(ws, system_run({"test_system_uc02_register_member": "failed"}))
    assert "1 system test(s) fail" in PhaseController(ws).can_approve("deployment")[1]
    system_tests.accept(ws, [f"{SYSTEM_FILE}::test_system_uc02_register_member"], [],
                        "The mail server isn't reachable in the sandbox.")  # fmt: skip
    assert PhaseController(ws).can_approve("deployment") == (True, "")
    system_tests.save_run(ws, system_run({"test_system_uc02_register_member": "skipped"}))
    reason = PhaseController(ws).can_approve("deployment")[1]
    assert "1 use case(s) have no system test" in reason
    system_tests.accept(ws, [], ["UC-02 has no system test that ran."], "Checked by hand.")
    assert PhaseController(ws).can_approve("deployment") == (True, "")
    (ws.root / "src" / "book.py").write_text("# changed\n")
    fresh = Workspace(ws.root)
    problem = system_tests.approval_problem(fresh, fresh.read_design())
    assert "changed since the system tests ran" in problem


def test_accepting_needs_a_reason(deployed):
    with pytest.raises(Exception, match="why"):
        system_tests.accept(deployed, [], ["UC-01 has no system test that ran."], " ")


# ---------------------------------------------------------------- the Test Engineer


def write_system(text=None):
    content = text if text is not None else system_text()
    path = "/project/tests/system/test_system_library.py"
    return calls(("write_file", {"path": path, "content": content}))


def run_system(ws, steps, tmp_path, **kwargs):
    fake = ScriptedProvider({MODEL: list(steps)})
    reply = asyncio.run(
        te.run_system_test_engineer(ws, lambda t: None, provider=managed(fake, tmp_path), **kwargs)
    )
    return reply, fake


@pytest.fixture
def in_p5(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    ws = project()
    ws.write_files({"tests/test_library.py": TESTS.read_text()}, author="environment",
                   message="Tests")  # fmt: skip
    return Workspace(ws.root)


def test_in_p5_it_writes_them_from_the_routes_without_signatures(in_p5, tmp_path):
    reply, fake = run_system(in_p5, [write_system(), answer("Wrote three system tests.")],
                             tmp_path)  # fmt: skip
    prompt = prompts(fake)[0]
    assert "ROUTES:" in prompt and "POST /loans" in prompt
    assert "SYSTEM_BASE_URL" in prompt and "CODE SIGNATURES" not in prompt
    fresh = Workspace(in_p5.root)
    assert SYSTEM_FILE in fresh.files_of("tests") and fresh.list_proposals() == []
    assert "from P6 on" in reply.text  # nothing to run them against yet


def test_a_missing_use_case_or_an_import_of_the_code_is_sent_back(in_p5, tmp_path):
    partial = system_text().split("def test_system_uc02")[0] + "from catalog import Catalog\n"
    reply, fake = run_system(
        in_p5, [write_system(partial), answer("Done."), write_system(), answer("Fixed.")], tmp_path
    )
    second = next(p for p in prompts(fake) if "OUR CHECK FOUND" in p)
    assert "UC-02 has no system test." in second
    assert "imports the code (catalog)" in second
    assert "Still open" not in reply.text


def test_in_p6_it_runs_them_and_proposes_them(deployed, tmp_path, monkeypatch):
    seen = []

    def fake_run(folder, targets, timeout=120, services=None):
        seen.append(targets)
        return system_run()

    opened = []

    def fake_pages(folder, targets, paths, services=None):
        opened.append(paths)
        return [{"url": "http://app-server:8000/books", "status": 200, "type": "application/json",
                 "body": '{"books": []}'}]  # fmt: skip

    monkeypatch.setattr(sandbox, "run_system_tests", fake_run)
    monkeypatch.setattr(sandbox, "fetch_pages", fake_pages)
    reply, fake = run_system(deployed, [write_system(), answer("Wrote them.")], tmp_path)
    assert seen == [[("app-server", 8000)]]
    assert opened == [["/", "/books"]]  # the GET routes without parameters
    prompt = prompts(fake)[0]
    assert "SYSTEM_URL_APP_SERVER = http://app-server:8000" in prompt
    assert "PAGES OF THE RUNNING SOFTWARE" in prompt and '{"books": []}' in prompt
    assert "Proposed changes" in reply.text and "3 passed" in reply.text
    assert len(Workspace(deployed.root).list_proposals()) == 1  # the tests were approved
    # Found in the 2026-12-11 run: accepting them lost the run, and with it the failing
    # system tests the run had found. It counts once accepted, if nothing changed since.
    from app.services import artefacts

    fresh = Workspace(deployed.root)
    proposal = fresh.list_proposals()[0]
    assert system_tests.last_run(fresh) is None
    artefacts.accept(fresh, "tests", proposal)
    after = Workspace(deployed.root)
    run = system_tests.last_run(after)
    assert run["passed"] == 3 and system_tests.run_is_current(after, run)
    assert system_tests.proposal_run(after, proposal.id) is None  # removed with the proposal


def test_a_command_line_program_gets_no_system_tests(in_p5, monkeypatch):
    monkeypatch.setattr(te, "read_structure", lambda folder, design: type(
        "Code", (), {"routes": [], "classes": [], "functions": []})())  # fmt: skip
    assert "no web routes" in te.system_refusal(in_p5)


# ---------------------------------------------------------------- with Docker


@needs_docker
def test_the_example_s_system_tests_pass_and_catch_a_bug(deployed):
    ws = with_system_tests(deployed)
    pages = sandbox.fetch_pages(ws.root, [("app-server", 8000)], ["/books"])
    assert pages[0]["status"] == 200 and '"books"' in pages[0]["body"]
    run = te.run_system_and_save(ws)
    assert run["ok"], run["message"] + run["log"][-2000:]
    assert run["passed"] == 3 and system_tests.run_is_current(ws)
    assert PhaseController(Workspace(ws.root)).can_approve("deployment") == (True, "")
    controller = ws.root / "src" / "library_controller.py"
    controller.write_text(controller.read_text().replace(
        '"books": [b.title for b in self.catalog.search(query)]', '"books": []'))  # fmt: skip
    broken = te.run_system_and_save(Workspace(ws.root))
    assert [t["name"] for t in system_tests.failing(broken)] == [
        "test_system_uc01_add_book_and_find_it"
    ]
    name = sandbox.system_name(sandbox.project_folder(ws.root))
    left = subprocess.run(
        ["docker", "ps", "-a", "-q", "--filter", f"label=com.docker.compose.project={name}"],
        capture_output=True, text=True,
    ).stdout.strip()  # fmt: skip
    assert left == ""


# ---------------------------------------------------------------- fixing them


def in_a_change(ws):
    """A change in progress whose tests step has its proposal waiting."""
    from app.core import change as plans

    plans.save(ws, {"id": "C-009", "status": "running", "steps": []})
    assert plans.tab_refusal(ws, "tests")


@pytest.fixture
def fixes(deployed, monkeypatch):
    """(ask the Bug Fixer, what the Test Engineer was asked): the unit tests are green."""
    from app.agents import bug_fixer
    from app.core.chat import Reply

    ws = with_system_tests(deployed)
    asked = []

    async def fake_engineer(ws, progress, *, developer_message=None, provider=None):
        asked.append(developer_message)
        return Reply("Test Engineer", "I've proposed system tests.")

    monkeypatch.setattr(bug_fixer, "_current_run", lambda ws: {"ok": True, "tests": []})
    monkeypatch.setattr(te, "run_system_test_engineer", fake_engineer)

    def ask(test=None):
        fresh = Workspace(ws.root)
        return asyncio.run(bug_fixer.propose_fix(fresh, lambda t: None, test=test)).text

    return ws, ask, asked


ONE = "test_system_uc02_register_member"
TWO = "test_system_uc01_add_book_and_find_it"


def test_asking_about_a_passing_unit_test_fixes_no_system_test(fixes):
    """Found in the review of PR #3: the named test was dropped, and a paid job started."""
    ws, ask, asked = fixes
    system_tests.save_run(ws, system_run({ONE: "failed"}))
    assert ask("test:tests/test_loans.py::test_uc04_late_fee") == (
        "test_uc04_late_fee isn't failing right now."
    )
    assert asked == []


def test_accepted_failures_are_not_fixed_again(fixes):
    """Found in the review of PR #3: an accepted failure still counted as fixable, and
    "Add system tests" was hidden."""
    from app.services import testing

    ws, ask, asked = fixes
    system_tests.save_run(ws, system_run({ONE: "failed", TWO: "failed"}))
    system_tests.accept(ws, [f"{SYSTEM_FILE}::{ONE}"], [], "No mail server here.")
    assert testing.system_state(Workspace(ws.root))["fixable"]
    ask()
    assert TWO in asked[0] and ONE not in asked[0]
    assert "you accepted that: No mail server here." in ask(f"test:{SYSTEM_FILE}::{ONE}")
    ask(f"test:{SYSTEM_FILE}::{TWO}")
    assert len(asked) == 2
    system_tests.save_run(ws, system_run({ONE: "failed"}))
    system_tests.accept(ws, [f"{SYSTEM_FILE}::{ONE}"], [], "No mail server here.")
    state = testing.system_state(Workspace(ws.root))
    assert not state["fixable"] and state["can_write"]
    assert "No test is failing" in ask()


def test_during_a_change_only_its_plan_starts_the_test_agents(fixes):
    """Found in the review of PR #3: "Fix failing system tests" wrote next to the change's
    tests step, whose proposal then couldn't be applied."""
    from app.services import testing

    ws, ask, asked = fixes
    system_tests.save_run(ws, system_run({ONE: "failed"}))
    in_a_change(ws)
    state = testing.system_state(Workspace(ws.root))
    assert not state["can_write"] and not state["fixable"]
    assert "C-009 is in progress" in state["blocked"]
    tests = testing.state(Workspace(ws.root))
    assert "C-009 is in progress" in tests["fix_refusal"] and not tests["can_inject"]
    assert "from its plan in P7 Maintenance" in ask() and asked == []


def test_a_proposal_still_being_written_is_not_waiting(deployed, monkeypatch):
    """Found in the review of PR #3: during the job the panel and the plan already said
    "waiting, accept it in the Tests tab"."""
    from app.core import change as plans
    from app.core.jobs import JobRunner
    from app.services import testing

    ws = with_system_tests(deployed)
    save_smoke(ws, GOOD)
    ws.start_proposal(f"{system_tests.PROPOSAL_LABEL} Fix the failing ones")
    assert testing.system_state(ws, busy=True)["waiting"] is None
    assert testing.system_state(ws)["waiting"]
    assert plans._prepare_and_approve(ws, "deployment").kind == "fix_system_tests"
    monkeypatch.setattr(JobRunner, "busy", property(lambda self: True))
    assert plans._prepare_and_approve(ws, "deployment").kind == "wait"


def test_one_proposal_for_the_system_tests_at_a_time(deployed):
    """Found in the end-to-end check: "Add system tests" pressed twice made two proposals for
    the same files, and "Run system tests" ran the old ones, so nothing seemed to change."""
    from app.services import testing

    ws = with_system_tests(deployed)
    assert te.system_refusal(ws) is None
    proposal = ws.start_proposal(f"{system_tests.PROPOSAL_LABEL} Fix the failing ones")
    state = testing.system_state(Workspace(ws.root))
    assert state["waiting"] == proposal.id and not state["can_write"]
    assert "waiting in the Tests tab" in te.system_refusal(ws)
    ws.discard_proposal(proposal.id)
    assert testing.system_state(Workspace(ws.root))["waiting"] is None


def test_failing_system_tests_are_fixed_against_the_deployment(deployed, monkeypatch):
    """Found in the end-to-end check: all system tests failed, and the Bug Fixer answered
    "No test is failing right now", because it only looked at the unit run."""
    from app.agents import bug_fixer
    from app.core.chat import Reply
    from app.services import testing

    ws = with_system_tests(deployed)
    asked = []

    async def fake_engineer(ws, progress, *, developer_message=None, provider=None):
        asked.append(developer_message)
        return Reply("Test Engineer", "I've proposed system tests.")

    monkeypatch.setattr(bug_fixer, "_current_run", lambda ws: {"ok": True, "tests": []})
    monkeypatch.setattr(te, "run_system_test_engineer", fake_engineer)

    def ask(test=None):
        return asyncio.run(bug_fixer.propose_fix(Workspace(ws.root), lambda t: None, test=test))

    assert "No test is failing" in ask().text
    system_tests.save_run(ws, system_run({"test_system_uc02_register_member": "failed"}))
    assert testing.system_state(Workspace(ws.root))["fixable"]
    # The fake changes nothing, so the test still fails: the way to the code fix is named.
    assert ask().text == f"I've proposed system tests.\n\n{bug_fixer.CODE_FIX_PATH}"
    assert f"{SYSTEM_FILE}::test_system_uc02_register_member: assert 0 == 1" in asked[0]
    assert "don't weaken the test" in asked[0]
    passing = f"test:{SYSTEM_FILE}::test_system_uc01_add_book_and_find_it"
    assert "isn't failing right now" in ask(passing).text  # from the row's chat button
    assert len(asked) == 1
    (ws.root / "src" / "book.py").write_text("# changed\n")
    assert "Run them again in the Deployment tab" in ask().text
    assert not testing.system_state(Workspace(ws.root))["fixable"]  # not a current run


def test_a_change_plan_runs_and_fixes_the_system_tests(deployed):
    """Found in use: during a change the plan said "changed since the system tests ran", and
    only the Deployment tab, far down, could run them again."""
    from app.core import change as plans

    ws = with_system_tests(deployed)
    save_smoke(ws, GOOD)  # current again: the smoke test is not what this is about

    def next_step():
        return plans._prepare_and_approve(Workspace(ws.root), "deployment")

    assert next_step().kind == "run_system_tests"
    system_tests.save_run(ws, system_run({"test_system_uc02_register_member": "failed"}))
    action = next_step()
    assert action.kind == "fix_system_tests" and "1 system test(s) fail" in action.text
    assert "accept them with a reason in P6 Deployment" in action.text
    proposal = ws.start_proposal(f"{system_tests.PROPOSAL_LABEL} Fix the failing ones")
    assert "waiting in P5 Tests" in next_step().text
    ws.discard_proposal(proposal.id)
    system_tests.save_run(ws, system_run())
    assert next_step().kind == "approve"
    save_smoke(ws, {**GOOD, "ok": False, "message": "No answer."})
    assert next_step().kind != "run_system_tests"  # a failing smoke test comes first


def test_the_plan_has_a_button_for_a_run_that_broke_and_for_missing_tests(deployed):
    """Found in the review of PR #3: both were still blocked text without a button."""
    from app.core import change as plans

    ws = with_system_tests(deployed)
    save_smoke(ws, GOOD)

    def next_step():
        return plans._prepare_and_approve(Workspace(ws.root), "deployment")

    broken = {**system_run(), "ok": False, "tests": [], "message": "It didn't start."}
    system_tests.save_run(ws, broken)
    action = next_step()
    assert action.kind == "run_system_tests" and "It didn't start." in action.text
    system_tests.save_run(ws, system_run({ONE: "skipped"}))
    action = next_step()
    assert action.kind == "write_system_tests" and "UC-02 has no system test" in action.text
    system_tests.accept(ws, [], ["UC-02 has no system test that ran."], "Checked by hand.")
    assert next_step().kind == "approve"


def test_without_system_tests_the_plan_goes_on_after_the_smoke_test(deployed):
    from app.core import change as plans

    assert plans._prepare_and_approve(deployed, "deployment").kind == "approve"


def test_each_accepted_failure_keeps_its_own_reason(fixes):
    """Found in the review of PR #3: asking about one accepted failure quoted the reason given
    later for another one."""
    ws, ask, asked = fixes
    system_tests.save_run(ws, system_run({ONE: "failed", TWO: "failed"}))
    system_tests.accept(ws, [f"{SYSTEM_FILE}::{ONE}"], [], "No mail server here.")
    system_tests.accept(ws, [f"{SYSTEM_FILE}::{TWO}"], [], "Clock in the container.")
    assert ask(f"test:{SYSTEM_FILE}::{ONE}").endswith("you accepted that: No mail server here.")
    assert ask(f"test:{SYSTEM_FILE}::{TWO}").endswith("you accepted that: Clock in the container.")
    assert asked == []


# ---------------------------------------------------------------- step 50


def test_the_writer_gets_the_settings_the_deployment_runs_with(deployed, tmp_path, monkeypatch):
    """K4: found on the medium showcase, the Test Engineer guessed the admin's login in 306
    places instead of reading config.example (7 of 84 tests passed)."""
    (deployed.root / "config.example").write_text(
        "# The admin's login.\nADMIN_USER=admin\nADMIN_PASSWORD=change-me\nPORT=8000\n"
    )
    compose = deployed.root / "deploy" / "docker-compose.yml"
    compose.write_text(compose.read_text().replace(
        '      PORT: "8000"\n',
        '      PORT: "8000"\n      ADMIN_PASSWORD: ${ADMIN_PASSWORD:-admin}\n'
        "      SECRET_KEY: ${SECRET_KEY:-dev-secret}\n",
    ))  # fmt: skip
    assert te.deployment_settings(deployed.root) == [
        "config.example: ADMIN_USER=admin",
        "config.example: ADMIN_PASSWORD=change-me",
        "config.example: PORT=8000",
        "service app-server: HOST=0.0.0.0",
        "service app-server: PORT=8000",
        "service app-server: ADMIN_PASSWORD=change-me",  # config.example's value wins
        "service app-server: SECRET_KEY=dev-secret",  # else the compose file's default
    ]
    monkeypatch.setattr(sandbox, "run_system_tests", lambda *a, **k: system_run())
    monkeypatch.setattr(sandbox, "fetch_pages", lambda *a, **k: [])
    _, fake = run_system(Workspace(deployed.root), [write_system(), answer("Wrote them.")],
                         tmp_path)  # fmt: skip
    prompt = prompts(fake)[0]
    assert "DEPLOYMENT SETTINGS" in prompt and "config.example: ADMIN_PASSWORD=change-me" in prompt
    assert prompt.index("INTERFACE") < prompt.index("DEPLOYMENT SETTINGS")


def test_without_a_deployment_the_prompt_has_no_settings(in_p5):
    assert te.deployment_settings(in_p5.root) == []


def test_a_system_test_the_code_breaks_leads_to_the_code_fix(fixes, monkeypatch):
    """Found in the 2026-12-11 run: the Test Engineer kept two system tests that showed a
    fault of the code, and the answer ended there: no way to the code fix was named."""
    from app.agents import bug_fixer
    from app.core.chat import Reply

    ws, ask, asked = fixes
    system_tests.save_run(ws, system_run({ONE: "failed"}))
    assert ask() == f"I've proposed system tests.\n\n{bug_fixer.CODE_FIX_PATH}"

    async def fixed(ws, progress, *, developer_message=None, provider=None):
        system_tests.save_run(Workspace(ws.root), system_run({ONE: "passed"}))
        return Reply("Test Engineer", "I fixed the test.")

    monkeypatch.setattr(te, "run_system_test_engineer", fixed)
    system_tests.save_run(ws, system_run({ONE: "failed"}))
    assert ask() == "I fixed the test."


def test_a_documented_status_code_is_not_weakened_away():
    """Found in the 2026-12-11 run: asked to fix two system tests that showed 403 where the
    API contract documents 404, the Test Engineer loosened them ("no acceptance criterion
    mandates it"), after it had called them real defects itself."""
    failing = {"file": "tests/system/uc06.system.test.js", "name": "test_uc06", "message": "403"}
    text = system_tests.fix_request([failing])
    assert "a requirement or the API contract says (a documented status code counts)" in text
    assert text.endswith("The code is fixed then, not the test.")
