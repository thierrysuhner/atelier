"""Step 15: the DevOps agent (fake model, real file tool) and its smoke test."""

import asyncio
import stat
import subprocess

import pytest

from app.agents import devops
from app.core.chat import ChatLog
from app.core.deploy_check import SmokeCheck, last_smoke, save_smoke, smoke_is_current
from app.core.llm import LLMError
from app.core.phases import PhaseController
from app.core.test_results import save_run
from app.core.workspace import Workspace
from tests.test_architect import _remember_prompts, prompts  # noqa: F401 (fixture)
from tests.test_deploy_check import DEPLOY
from tests.test_developer import calls, needs_npx
from tests.test_llm import managed
from tests.test_llm_openrouter import ScriptedProvider, answer
from tests.test_requirements_agent import MODEL
from tests.test_sandbox import needs_docker
from tests.test_test_engineer import TESTS, passed, project

SUMMARY = "I built a Docker deployment with one service for the whole web application."
GOOD = {"ok": True, "steps": [], "message": "It builds, starts, and works.", "log": ""}
BAD = {"ok": False, "steps": [], "message": "It didn't start.", "log": "ModuleNotFoundError: x"}


def deployment_project(name="library") -> Workspace:
    ws = project(name)
    ws.write_files({"tests/test_library.py": TESTS.read_text()}, author="environment",
                   message="Tests")  # fmt: skip
    fresh = Workspace(ws.root)
    save_run(fresh, passed())
    controller = PhaseController(fresh)
    controller.approve("tests")
    controller.start("deployment")
    return Workspace(ws.root)


@pytest.fixture
def ws(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    return deployment_project()


@pytest.fixture
def smoke(monkeypatch):
    results = [GOOD]

    def fake(folder, design):
        return results.pop(0) if len(results) > 1 else results[0]

    monkeypatch.setattr(devops, "smoke_test", fake)
    return results


def write_files(**changes):
    steps = []
    for name in ("deploy/Dockerfile", "deploy/docker-compose.yml", "config.example", "RUNNING.md"):
        content = changes.get(name, (DEPLOY / name).read_text())
        steps.append(("write_file", {"path": f"/project/{name}", "content": content}))
    return calls(*steps)


def run(ws, steps, tmp_path, **kwargs):
    fake = ScriptedProvider({MODEL: list(steps)})
    reply = asyncio.run(
        devops.run_devops(ws, lambda t: None, provider=managed(fake, tmp_path), **kwargs)
    )
    return reply, fake


def smoke_call():
    return calls(("smoke_test", {}))


def finish(text=SUMMARY):
    return calls(("finish", {"summary": text}))


# ---------------------------------------------------------------- run.sh


def test_the_start_script_is_fixed_text_for_a_web_program():
    text = devops.run_script("My Project!", [SmokeCheck("app", "http", 8000, "/")])
    assert "docker compose -p my-project --env-file .env -f deploy/docker-compose.yml" in text
    assert "compose up --build --detach --wait" in text and "stop) compose down" in text
    assert "[ -f .env ] || cp config.example .env" in text


def test_the_start_script_passes_arguments_to_a_command_line_program():
    text = devops.run_script("tool", [SmokeCheck("cli", "run", command="--help")])
    assert 'compose run --rm cli "$@"' in text


def test_a_strange_service_name_cannot_break_the_script():
    text = devops.run_script("tool", [SmokeCheck("a; rm -rf /", "run", command="--help")])
    assert "'a; rm -rf /'" in text


# ---------------------------------------------------------------- input and rules


def test_the_input_has_the_services_and_no_real_paths(ws):
    prompt = devops.build_input(ws, ws.read_design())
    assert "app-server (deployment node 'app server'): web, library, storage" in prompt
    assert "/project/src/main.py" in prompt and "GET /books" in prompt
    assert str(ws.root) not in prompt and ws.description() not in prompt


@pytest.mark.parametrize("status", ["phase", "tests_draft"])
def test_it_only_deploys_approved_work(monkeypatch, status):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    ws = project() if status == "phase" else deployment_project()
    if status == "tests_draft":
        (ws.root / "tests" / "test_library.py").write_text(TESTS.read_text() + "\n# changed\n")
    reply = asyncio.run(devops.run_devops(ws, lambda t: None))
    assert reply.agent == "DevOps" and not ws.files_of("deployment")


# ---------------------------------------------------------------- the job


@needs_npx
def test_the_first_deployment_is_saved_with_its_smoke_test(ws, tmp_path, smoke):
    reply, _ = run(ws, [write_files(), smoke_call(), finish()], tmp_path)
    fresh = Workspace(ws.root)
    assert fresh.list_proposals() == [] and fresh.load_state().artefacts["deployment"] == "draft"
    assert set(fresh.files_of("deployment")) == {
        ".dockerignore", "RUNNING.md", "config.example", "deploy/Dockerfile",
        "deploy/docker-compose.yml", "run.sh",
    }  # fmt: skip
    assert fresh.root.joinpath("run.sh").stat().st_mode & stat.S_IXUSR
    assert ".env" in (fresh.root / ".gitignore").read_text().split()
    assert last_smoke(fresh)["ok"] and smoke_is_current(fresh)
    assert SUMMARY in reply.text and "./run.sh" in reply.text
    assert PhaseController(fresh).can_approve("deployment") == (True, "")


@needs_npx
def test_finish_needs_a_passing_smoke_test(ws, tmp_path, smoke):
    _, fake = run(ws, [write_files(), finish(), smoke_call(), finish()], tmp_path)
    assert "the smoke test hasn't passed yet" in prompts(fake)[2]


@needs_npx
def test_a_failed_smoke_test_goes_back_with_its_log(ws, tmp_path, smoke):
    smoke[:] = [BAD, GOOD]
    _, fake = run(ws, [write_files(), smoke_call(), smoke_call(), finish()], tmp_path)
    assert "ModuleNotFoundError: x" in prompts(fake)[2]


@needs_npx
def test_after_three_failures_everything_is_shown(ws, tmp_path, smoke):
    smoke[:] = [BAD]
    reply, fake = run(
        ws,
        [write_files(), smoke_call(), smoke_call(), smoke_call(), smoke_call(),
         finish("It still fails because the program can't find one of its modules.")],
        tmp_path,
    )  # fmt: skip
    assert "No more attempts" in prompts(fake)[-1]
    assert "It didn't start." in reply.text
    fresh = Workspace(ws.root)
    assert not last_smoke(fresh)["ok"]
    ok, reason = PhaseController(fresh).can_approve("deployment")
    assert not ok and "smoke test failed" in reason


@needs_npx
@pytest.mark.parametrize("path", ["/project/src/main.py", "/project/run.sh", "/project/tests/a.py"])
def test_it_can_write_only_deployment_files(ws, tmp_path, smoke, path):
    before = ws.read_file("src/main.py")
    _, fake = run(
        ws,
        [calls(("write_file", {"path": path, "content": "echo hacked\n"})), write_files(),
         smoke_call(), finish()],
        tmp_path,
    )  # fmt: skip
    assert "can't be changed in this job" in prompts(fake)[1]
    fresh = Workspace(ws.root)
    assert fresh.read_file("src/main.py") == before
    assert "hacked" not in fresh.read_file("run.sh")


@needs_npx
def test_nothing_written_is_an_error_and_leaves_nothing(ws, tmp_path, smoke, monkeypatch):
    monkeypatch.setattr(devops, "MAX_TURNS", 1)
    listing = calls(("list_directory", {"path": "/project"}))
    with pytest.raises(LLMError, match="ran out of steps twice without writing deploy/"):
        run(ws, [listing, listing], tmp_path)
    assert Workspace(ws.root).list_proposals() == [] and not ws.files_of("deployment")


@needs_npx
def test_the_error_describes_each_try(ws, tmp_path, smoke, monkeypatch):
    """Review of PR #5: "ended twice" when the first try had run out of steps."""
    monkeypatch.setattr(devops, "MAX_TURNS", 1)
    listing = calls(("list_directory", {"path": "/project"}))
    with pytest.raises(LLMError, match="first ran out of steps, then ended without writing"):
        run(ws, [listing, answer("I looked at the project.")], tmp_path)


@needs_npx
def test_a_first_try_without_files_is_asked_again(ws, tmp_path, smoke, monkeypatch):
    """Found in the large end-to-end test: the first try wrote nothing and the job failed;
    Retry then worked. Now the job asks once more itself."""
    monkeypatch.setattr(devops, "MAX_TURNS", 3)
    looks = [calls(("list_directory", {"path": "/project"}))] * 3  # ends without a file
    reply, fake = run(ws, [*looks, write_files(), smoke_call(), finish()], tmp_path)
    assert any("you ended without writing deploy/" in p for p in prompts(fake))
    assert Workspace(ws.root).files_of("deployment")


@needs_npx
def test_a_later_change_is_a_proposal(ws, tmp_path, smoke):
    run(ws, [write_files(), smoke_call(), finish()], tmp_path / "first")
    fresh = Workspace(ws.root)
    changed = (DEPLOY / "deploy/Dockerfile").read_text() + "# a comment\n"
    reply, _ = run(
        fresh,
        [calls(("write_file", {"path": "/project/deploy/Dockerfile", "content": changed})),
         smoke_call(), finish()],
        tmp_path,
        developer_message="Add a comment",
    )  # fmt: skip
    done = Workspace(ws.root)
    assert "a comment" not in done.read_file("deploy/Dockerfile")
    assert done.proposal_files(done.list_proposals()[0].id) == ["deploy/Dockerfile"]
    assert "Proposed changes" in reply.text


@needs_npx
def test_a_later_change_that_runs_out_of_steps_proposes_nothing(ws, tmp_path, smoke, monkeypatch):
    """Found in the 2026-12-09 run: a fix run ran out of steps, and its half-done files were
    offered as a proposal to accept (step 48)."""
    run(ws, [write_files(), smoke_call(), finish()], tmp_path / "first")
    monkeypatch.setattr(devops, "MAX_TURNS", 2)
    probe = calls(("write_file", {"path": "/project/deploy/probe.txt", "content": "x"}))
    with pytest.raises(LLMError) as error:
        run(Workspace(ws.root), [probe, smoke_call(), finish()], tmp_path,
            developer_message="Fix the smoke test")  # fmt: skip
    assert "ran out of steps before it finished, so nothing is proposed" in str(error.value)
    assert "It had changed deploy/probe.txt." in str(error.value)
    assert "Its last smoke test: It builds" in str(error.value)
    assert Workspace(ws.root).list_proposals() == []


# ---------------------------------------------------------------- approval


def with_deployment() -> Workspace:
    ws = deployment_project()
    files = {
        p.relative_to(DEPLOY).as_posix(): p.read_text() for p in DEPLOY.rglob("*") if p.is_file()
    }
    ws.write_files(files, author="environment", message="Deployment")
    fresh = Workspace(ws.root)
    devops.write_run_script(fresh.root, fresh.name)
    return Workspace(ws.root)


def test_approval_needs_a_current_passing_smoke_test(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    ws = with_deployment()
    ok, reason = PhaseController(ws).can_approve("deployment")
    assert not ok and "Run the smoke test first" in reason
    save_smoke(ws, BAD)
    assert "failed" in PhaseController(ws).can_approve("deployment")[1]
    save_smoke(ws, GOOD)
    assert PhaseController(ws).can_approve("deployment") == (True, "")
    (ws.root / "deploy" / "Dockerfile").write_text("FROM scratch\n")
    fresh = Workspace(ws.root)
    assert "changed since" in PhaseController(fresh).can_approve("deployment")[1]


def test_approval_needs_the_deploy_check(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    ws = with_deployment()
    path = ws.root / "deploy" / "docker-compose.yml"
    path.write_text(path.read_text().replace("app-server:", "other:"))
    fresh = Workspace(ws.root)
    save_smoke(fresh, GOOD)
    assert "differs from the design" in PhaseController(fresh).can_approve("deployment")[1]


# ---------------------------------------------------------------- real Docker


@needs_docker
def test_the_example_deployment_really_runs(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    ws = with_deployment()
    result = devops.smoke_test(ws.root, ws.read_design())
    assert result["ok"], result
    assert any(s["step"].startswith("GET http://app-server:8000/books") for s in result["steps"])


@needs_docker
def test_a_program_that_crashes_fails_the_smoke_test(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    ws = with_deployment()
    (ws.root / "src" / "main.py").write_text("raise RuntimeError('broken at start')\n")
    result = devops.smoke_test(ws.root, ws.read_design())
    assert not result["ok"] and "broken at start" in result["log"]


@needs_docker
def test_a_wrong_address_fails_the_smoke_test(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    ws = with_deployment()
    path = ws.root / "deploy" / "docker-compose.yml"
    path.write_text(path.read_text().replace("http:8000:/books", "http:8000:/not-there"))
    result = devops.smoke_test(ws.root, ws.read_design())
    assert not result["ok"] and "answered 404" in result["message"]


@needs_docker
def test_a_command_line_program_gets_its_arguments(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    ws = with_deployment()
    (ws.root / "src" / "main.py").write_text(
        "import sys\nif sys.argv[1:] != ['--help']:\n    raise SystemExit(3)\nprint('usage')\n"
    )
    docker = ws.root / "deploy" / "Dockerfile"
    start = 'ENTRYPOINT ["python", "/app/src/main.py"]'  # absolute: it may run in any folder
    docker.write_text(docker.read_text().replace('CMD ["python", "src/main.py"]', start))
    compose = ws.root / "deploy" / "docker-compose.yml"
    text = compose.read_text().replace("http:8000:/books", "run:--help")
    compose.write_text(text.replace('    ports:\n      - "127.0.0.1:${PORT:-8000}:8000"\n', ""))
    result = devops.smoke_test(ws.root, ws.read_design())
    assert result["ok"], result


@needs_docker
def test_a_real_build_never_sees_the_settings_or_the_chat(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    ws = with_deployment()
    (ws.root / ".env").write_text("SECRET=real-value\n")
    (ws.root / "chat.jsonl").write_text("private chat\n")
    file = ws.root / "deploy" / "Probe.Dockerfile"
    file.write_text(
        "FROM python:3.12-slim\nCOPY . /copied\n"
        "RUN ls -a /copied && (cat /copied/.env /copied/chat.jsonl 2>&1 || true)\n"
    )
    tag = "se-env-test-dockerignore"
    try:
        built = subprocess.run(
            ["docker", "build", "--no-cache", "--progress=plain", "-f", str(file), "-t", tag,
             str(ws.root)],
            capture_output=True,
            text=True,
            timeout=120,
        )  # fmt: skip
    finally:
        subprocess.run(["docker", "rmi", "-f", tag], capture_output=True)
    output = built.stdout + built.stderr
    assert built.returncode == 0, output
    assert "real-value" not in output and "private chat" not in output


def test_without_docker_the_job_says_so(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    monkeypatch.setenv("DOCKER_HOST", "unix:///tmp/no-docker-here.sock")
    ws = with_deployment()
    with pytest.raises(LLMError, match="please start Docker Desktop"):
        devops.run_and_save(ws)


# ---------------------------------------------------------------- explain


def test_explain_uses_the_deployment_files(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    ws = with_deployment()
    ChatLog(ws.root).append("developer", "About the port?", context={"tab": "deployment"})
    answer_text = '{"answer": "There is one service because the design has one deployment node."}'
    fake = ScriptedProvider({MODEL: [answer(answer_text)]})
    reply = asyncio.run(
        devops.explain(ws, lambda t: None, "why one service?", provider=managed(fake, tmp_path))
    )
    assert "one deployment node" in reply.text
    assert "se-env.smoke" in prompts(fake)[0] and "About the port?" in prompts(fake)[0]
    assert ws.list_proposals() == []


def test_explain_without_a_deployment(ws):
    reply = asyncio.run(devops.explain(ws, lambda t: None, "why?"))
    assert reply.text == "There is no deployment yet to explain."


@pytest.mark.parametrize(
    ("log", "crash"),
    [
        ('Traceback (most recent call last):\n  File "w.py", line 3\ndb.Error: relation "parcel"'
         ' does not exist\n', True),
        ("Error: boom\n    at main (/app/src/main.js:3:5)\n", True),
        ("2026-11-28 LOG:  database system is ready\nERROR:  relation does not exist\n", False),
        ("INFO:     Uvicorn running on http://0.0.0.0:8000\n", False),
    ],
)  # fmt: skip
def test_a_crash_in_a_service_log_is_recognised(log, crash):
    from app.tools.sandbox import _CRASH

    assert bool(_CRASH.search(log)) is crash


def test_the_smoke_test_checks_every_service_not_only_the_web_one(monkeypatch, tmp_path):
    """Found in the check after step 21: a worker service crashed at start, and the smoke
    test passed because it only asked the web service for a page."""
    from app.tools import sandbox

    reports = {
        "web": {"state": "running", "crash": None},
        "worker": {"state": "running", "crash": 'db.Error: relation "parcel" does not exist'},
        "db": {"state": "running", "crash": None},
    }
    monkeypatch.setattr(sandbox, "service_report", lambda folder, **_: reports)
    step = devops._services_step(tmp_path)
    assert not step["ok"] and step["detail"] == (
        'worker logged a crash: db.Error: relation "parcel" does not exist'
    )
    reports["worker"] = {"state": "exited", "crash": None}
    assert devops._services_step(tmp_path)["detail"] == "worker isn't running (exited)"
    reports["worker"] = {"state": "running", "crash": None}
    assert devops._services_step(tmp_path)["ok"]


def test_a_service_that_cannot_reach_the_outside_is_a_warning(monkeypatch, tmp_path):
    """Found in the review of the larger showcase: the smoke network has no internet, so a
    worker that logs "mail server not reachable" at start could never be approved."""
    from app.tools import sandbox

    reports = {
        "worker": {"state": "running", "network": True,
                   "crash": "ConnectionRefusedError: [Errno 111] Connection refused"},
    }  # fmt: skip
    monkeypatch.setattr(sandbox, "service_report", lambda folder, **_: reports)
    step = devops._services_step(tmp_path)
    assert step["ok"] and "no internet" in step["detail"]
    reports["worker"] = {**reports["worker"], "state": "exited"}
    assert not devops._services_step(tmp_path)["ok"]  # it gave up: that is a crash


@pytest.mark.parametrize(
    ("line", "network"),
    [
        ("ConnectionRefusedError: [Errno 111] Connection refused", True),
        ("socket.gaierror: [Errno -2] Name or service not known", True),
        ("Error: getaddrinfo ENOTFOUND smtp.example.com", True),
        ('db.Error: relation "parcel" does not exist', False),
    ],
)  # fmt: skip
def test_a_network_error_is_told_apart_from_a_crash(line, network):
    from app.tools.sandbox import _NETWORK_ERROR

    assert bool(_NETWORK_ERROR.search(line)) is network


def test_services_are_checked_after_they_ran_a_while_and_without_a_web_check(monkeypatch, tmp_path):
    """Found in the review of the larger showcase: the check ran right after the first page
    answered (a worker failing at its first query passed), and without a web check the
    worker never started."""
    from app.core.deploy_check import SmokeCheck
    from app.tools import sandbox

    calls = []
    monkeypatch.setattr(devops, "check", lambda design, folder: [])
    monkeypatch.setattr(devops, "smoke_checks",
                        lambda folder: [SmokeCheck("cli", "run", command="--help")])  # fmt: skip
    services = {"services": {"cli": {}, "worker": {}, "db": {}}}
    monkeypatch.setattr(devops, "read_compose", lambda folder: services)
    monkeypatch.setattr(sandbox, "compose_up",
                        lambda folder, services=None: calls.append(("up", services)) or
                        {"ok": True, "log": ""})  # fmt: skip
    monkeypatch.setattr(sandbox, "service_report",
                        lambda folder, settle=0: calls.append(("report", settle)) or
                        {"worker": {"state": "exited", "crash": None}})  # fmt: skip
    monkeypatch.setattr(sandbox, "compose_down", lambda folder: calls.append(("down",)))
    monkeypatch.setattr(
        sandbox,
        "compose_run",
        lambda folder, service, command: {
            "ok": True,
            "stdout": "usage",
            "stderr": "",
            "timed_out": False,
            "exit_code": 0,
        },
    )
    result = devops.smoke_test(tmp_path, None)
    assert calls[0] == ("up", ["worker", "db"])  # not the command line program
    assert calls[1][0] == "report" and calls[1][1] > devops.SETTLE_SECONDS - 2
    assert calls[2] == ("down",)
    assert not result["ok"] and "worker isn't running (exited)" in result["message"]
