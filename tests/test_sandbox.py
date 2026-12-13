"""Step 12: running generated code in Docker (R10). Tests that start containers are
skipped if Docker isn't running."""

import asyncio
import json
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from app.agents import devops
from app.core.workspace import Workspace
from app.languages import generic
from app.languages.python import BASE_IMAGE
from app.tools import files_mcp, sandbox, sandbox_mcp

SMALL = Path(__file__).parent / "fixtures" / "pyproject_small"


def _docker_runs() -> bool:
    try:
        return subprocess.run(["docker", "info"], capture_output=True, timeout=15).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


needs_docker = pytest.mark.skipif(not _docker_runs(), reason="needs a running Docker")
needs_npx = pytest.mark.skipif(shutil.which("npx") is None, reason="needs Node.js (npx)")


def project(name="small", tests=None):
    ws = Workspace.create(name)
    for item in ("src", "tests", "pytest.ini"):
        source = SMALL / item
        if source.is_dir():
            shutil.copytree(source, ws.root / item)
        else:
            shutil.copy(source, ws.root / item)
    if tests is not None:
        (ws.root / "tests" / "test_loans.py").write_text(tests, encoding="utf-8")
    return ws


def leftovers() -> str:
    return subprocess.run(
        ["docker", "ps", "-aq", "--filter", f"label={sandbox.LABEL}"],
        capture_output=True,
        text=True,
    ).stdout.strip()


# ---------------------------------------------------------------- tests in Docker


@needs_docker
def test_run_tests_reports_one_pass_and_one_failure_by_name():
    result = sandbox.run_tests(project().root)
    assert (result["status"], result["passed"], result["failed"]) == ("failed", 1, 1)
    tests = {t["name"]: t for t in result["tests"]}
    assert tests["test_borrow_saves_the_loan"]["status"] == "passed"
    failed = tests["test_borrow_with_a_limit_of_zero"]
    assert failed["status"] == "failed" and failed["file"] == "tests/test_loans.py"
    assert "Loan limit reached" in failed["message"]
    assert not result["ok"] and not leftovers()


@needs_docker
def test_an_endless_loop_hits_the_timeout_and_says_so():
    ws = project(tests="def test_forever():\n    while True:\n        pass\n")
    started = time.monotonic()
    result = sandbox.run_tests(ws.root, timeout=6)
    assert time.monotonic() - started < 40
    assert result["status"] == "timeout" and not result["ok"]
    assert "endless loop" in result["message"]
    assert not leftovers()  # the container doesn't keep running


@needs_docker
def test_tests_that_take_too_long_still_show_what_finished():
    """Found in the physio-practice test: 123 tests took longer than the limit, and the run
    showed no results at all."""
    ws = project(
        tests="def test_a():\n    pass\n\ndef test_b():\n    assert 1 == 2\n\n"
        "def test_slow():\n    while True:\n        pass\n\ndef test_after():\n    pass\n"
    )
    result = sandbox.run_tests(ws.root, timeout=40)
    assert result["status"] == "timeout" and not result["ok"]
    assert {t["name"]: t["status"] for t in result["tests"]} == {
        "test_a": "passed", "test_b": "failed"
    }  # fmt: skip
    assert (result["passed"], result["failed"]) == (1, 1)
    assert "after 25 s (the limit is 40 s), in tests/test_loans.py at line" in result["message"]
    assert "the tests after it didn't run" in result["message"]
    assert not leftovers()


def test_the_time_limit_leaves_time_for_the_report():
    from app.languages.python import PythonAdapter

    command = sandbox._time_limited(PythonAdapter(), "python -m pytest", 240)
    assert command == f"timeout -s INT -k 10 {240 - sandbox.REPORT_TIME} python -m pytest"
    assert sandbox._time_limited(PythonAdapter(), "python -m pytest", 6) == "python -m pytest"
    assert sandbox._time_limited(generic.GenericAdapter("go"), "make test", 240) == "make test"
    log = "!!!! KeyboardInterrupt !!!!\n/workspace/tests/test_x.py:4: KeyboardInterrupt\n"
    assert PythonAdapter().interrupted_test(log) == "tests/test_x.py at line 4"


def test_the_browser_image_pins_the_playwright_its_browsers_are_for():
    """Found in CI on 2026-12-11: the plugin pulled Playwright 1.66.0, a day old, whose
    package looked for browsers the 1.65.3 image doesn't have."""
    assert f":v{sandbox.PLAYWRIGHT_VERSION}-" in sandbox.PLAYWRIGHT_IMAGE
    assert f"playwright=={sandbox.PLAYWRIGHT_VERSION} " in sandbox._BROWSER_RECIPE


def test_a_run_killed_after_the_interrupt_says_so():
    """Review of PR #10: a test that catches KeyboardInterrupt is killed 10 s later, and
    `timeout` exits with 137, not 124."""
    from app.languages.python import PythonAdapter

    def run(code, seconds):
        return {**sandbox._nothing_ran(), "exit_code": code, "seconds": seconds}

    killed = sandbox._test_summary(PythonAdapter(), run(137, 236), 240)
    assert killed["status"] == "timeout"
    assert killed["message"] == (
        "The tests were stopped after 225 s (the limit is 240 s). They didn't stop when "
        "asked, so no results could be read."
    )
    early = sandbox._test_summary(PythonAdapter(), run(137, 3), 240)  # killed by something else
    assert early["status"] == "error"


def js_tests(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "a.test.js").write_text(
        "import { describe, test, expect } from 'vitest';\n"
        "describe('loans', () => {\n"
        "  test('test_one', () => { expect(1).toBe(1); });\n"
        "  test('test_two', () => { while (true) {} });\n"
        "  test('test_three', () => { expect(1).toBe(1); });\n"
        "});\n"
    )
    for name, test in (("b", "test_four"), ("c", "test_five")):
        (tmp_path / "tests" / f"{name}.test.js").write_text(
            f"import {{ test, expect }} from 'vitest';\ntest('{test}', () => {{}});\n"
        )
    return tmp_path


def test_the_cases_of_a_test_each_dont_hide_the_stuck_test():
    """Review of PR #14: a test.each is one test that runs once per case, so three ended
    cases "covered" a file of two tests, and the stuck test wasn't named."""
    from app.languages.base import TestInfo
    from app.languages.javascript import JavaScriptAdapter

    tests = [
        TestInfo("adds $a", "tests/e.test.js", 1),
        TestInfo("test_stuck", "tests/e.test.js", 9),
    ]
    cases = [f"adds {n}" for n in (1, 2, 3)]
    output = "".join(f" ✓ tests/e.test.js > {c} 1ms\n" for c in cases) + "".join(
        f"ATELIER-STARTED tests/e.test.js > {c}\n" for c in [*cases, "test_stuck"]
    )
    assert JavaScriptAdapter().unfinished_tests(output, tests) == {"tests/e.test.js": "test_stuck"}


def test_a_timeout_names_the_javascript_test_that_was_running(tmp_path):
    """Found in the 2026-12-10 run: the tests stopped after 240 s with no hint where.
    Vitest writes an empty report when stopped, and reports the tests that ended in
    batches: a test looping in plain code keeps the last batch back (28 reported, 35
    started). Our setup file writes each start at once; a file's tests run one after the
    other, so its last start is the test that was running."""
    from app.languages.javascript import JavaScriptAdapter

    copy = js_tests(tmp_path)
    ended = " ✓ tests/c.test.js > test_five 2ms\n"  # test_one ended too: its batch is lost
    started = (
        "ATELIER-STARTED tests/c.test.js > test_five\n"
        "ATELIER-STARTED tests/a.test.js > loans > test_one\n"
        "ATELIER-STARTED tests/a.test.js > loans > test_two\n"
    )
    run = {
        **sandbox._nothing_ran(),
        "timed_out": True,
        "stdout": ended,
        "stderr": started,
        "exit_code": None,
    }
    unfinished = sandbox._unfinished(JavaScriptAdapter(), run, copy)
    assert unfinished == {"tests/a.test.js": "loans > test_two", "tests/b.test.js": None}
    result = sandbox._test_summary(JavaScriptAdapter(), run, 240, unfinished)
    assert result["status"] == "timeout"
    assert result["message"].endswith(
        "Where the run stood: tests/a.test.js was running loans > test_two; tests/b.test.js "
        "didn't get through all its tests. Look for a loop in the test that was running (or "
        "in the code it calls) whose end condition never holds."
    )
    # The test that was running shows the bug: it is a failing test (the run said "no
    # test fails" and sent the report to the Test Engineer, which can't read the code).
    assert [(t["name"], t["file"], t["status"]) for t in result["tests"]] == [
        ("loans > test_two", "tests/a.test.js", "error")
    ]
    assert result["errors"] == 1
    assert result["tests"][0]["message"].startswith(
        "It didn't end: the run was stopped after 240 s while this test ran."
    )
    from app.agents.test_engineer import run_summary

    summary = run_summary(result)
    assert summary.count("Where the run stood") == 1
    assert summary.endswith("Failing: loans > test_two.")

    # Without start lines (the project has its own Vitest config), no test is guessed.
    plain = {**run, "stderr": ""}
    unknown = sandbox._unfinished(JavaScriptAdapter(), plain, copy)
    assert unknown == dict.fromkeys(["tests/a.test.js", "tests/b.test.js"])
    assert sandbox._where_it_stood(unknown).startswith(
        " Where the run stood: tests/a.test.js, tests/b.test.js didn't get through all "
        "their tests. Look for a loop in these tests (or in the code they call)"
    )
    cut = {**run, "stdout": "x" * sandbox.MAX_OUTPUT}  # its start is gone: no guess
    assert sandbox._unfinished(JavaScriptAdapter(), cut, copy) == {}


def test_the_start_lines_need_a_vitest_config_of_ours(tmp_path):
    from app.languages.javascript import TRACE_FOLDER, JavaScriptAdapter

    adapter = JavaScriptAdapter()
    adapter.prepare_test_copy(tmp_path)
    config = tmp_path / TRACE_FOLDER / "vitest.config.mjs"
    assert "setupFiles: ['./.atelier-vitest/started.mjs']" in config.read_text()
    assert "writeSync(2, `ATELIER-STARTED" in (tmp_path / TRACE_FOLDER / "started.mjs").read_text()
    assert f"[ -f {TRACE_FOLDER}/vitest.config.mjs ] && echo --config" in adapter.test_command()
    own = tmp_path / "own"
    own.mkdir()
    (own / "vitest.config.ts").write_text("export default {};\n")
    adapter.prepare_test_copy(own)  # ours would replace the project's
    assert not (own / TRACE_FOLDER).exists()


@needs_docker
def test_a_javascript_test_that_loops_is_the_failing_test():
    """The 2026-12-10 run in Docker: tests that end fast before one that loops in plain
    code, so Vitest's last batch of results never leaves the worker."""
    ws = Workspace.create("jsloop")
    small = Path(__file__).parent / "fixtures" / "jsproject_small"
    shutil.copytree(small / "src", ws.root / "src")
    shutil.copy(small / "package.json", ws.root / "package.json")
    (ws.root / "tests").mkdir()
    quick = "".join(
        f"test('test_quick_{n}', () => {{ expect({n}).toBe({n}); }});\n" for n in range(12)
    )
    (ws.root / "tests" / "loop.test.js").write_text(
        "import { test, expect } from 'vitest';\n"
        + quick
        + "test('test_loops', () => { let n = 0; while (n >= 0) { n = (n + 1) % 7; } });\n"
        "test('test_after', () => { expect(1).toBe(1); });\n"
    )
    result = sandbox.run_tests(ws.root, timeout=45)
    assert result["status"] == "timeout", result["message"]
    assert [(t["name"], t["status"]) for t in result["tests"]] == [("test_loops", "error")]
    assert "tests/loop.test.js was running test_loops" in result["message"]


@needs_docker
def test_a_test_that_ends_the_process_early_is_not_a_success():
    ws = project(tests="import os\n\ndef test_quit():\n    os._exit(0)\n")
    result = sandbox.run_tests(ws.root)
    assert result["status"] == "error" and not result["ok"]
    assert "without a report" in result["message"]


@needs_docker
def test_an_old_report_in_the_project_cannot_fake_a_result():
    ws = project(tests="import os\n\ndef test_quit():\n    os._exit(0)\n")
    (ws.root / "reports").mkdir()
    (ws.root / "reports" / "junit.xml").write_text(
        '<testsuite><testcase name="fake"/></testsuite>', encoding="utf-8"
    )
    assert sandbox.run_tests(ws.root)["status"] == "error"


@needs_docker
def test_no_tests_is_reported():
    ws = project(tests="# nothing here\n")
    assert sandbox.run_tests(ws.root)["status"] == "no_tests"


@needs_docker
def test_a_proposal_folder_can_be_tested_before_the_developer_sees_it():
    ws = project(tests="def test_ok():\n    assert True\n")
    ws._commit_all("Add code", author="environment")
    proposal = ws.start_proposal("Try it")
    assert sandbox.run_tests(proposal.path)["ok"]


@needs_docker
def test_a_broken_dependency_file_gives_a_clear_error():
    ws = project()
    (ws.root / "requirements.txt").write_text("this-package-does-not-exist-xyz==9.9\n")
    with pytest.raises(sandbox.SandboxError, match="Installing the dependencies failed"):
        sandbox.run_tests(ws.root)


@needs_docker
@pytest.mark.parametrize(("command", "ok"), [("python -c 'exit(0)'", True), ("exit 4", False)])
def test_a_language_without_reports_counts_by_exit_code(monkeypatch, command, ok):
    tool = generic.Toolchain(BASE_IMAGE, "deps.txt", "true", command, (".zig",))
    monkeypatch.setitem(generic.TOOLCHAINS, "zig", tool)
    ws = project(f"zig-{ok}".lower())
    (ws.root / "design").mkdir()
    (ws.root / "design" / "design.json").write_text('{"tech_stack": {"language": "zig"}}')
    result = sandbox.run_tests(ws.root)
    assert result["ok"] is ok and result["structured"] is False


def test_a_language_without_a_toolchain_says_so(monkeypatch):
    monkeypatch.setattr(sandbox, "require_docker", lambda: None)
    ws = project()
    (ws.root / "design").mkdir()
    (ws.root / "design" / "design.json").write_text('{"tech_stack": {"language": "cobol"}}')
    with pytest.raises(sandbox.SandboxError, match="No test command .* cobol"):
        sandbox.run_tests(ws.root)


# ---------------------------------------------------------------- isolation (R10)


@needs_docker
def test_the_api_key_never_reaches_a_container(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-value-that-must-stay-outside")
    result = sandbox.run_command(project().root, "env")
    assert result["ok"] and "test-value-that-must-stay-outside" not in result["stdout"]


def test_docker_gets_a_minimal_environment(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "x")
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    assert not [k for k in sandbox._environment() if "KEY" in k]


def test_the_mcp_server_process_gets_no_key(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "x")
    assert "OPENROUTER_API_KEY" not in sandbox_mcp.stdio_params()["env"]
    assert "OPENROUTER_API_KEY" not in files_mcp.stdio_params(".")["env"]


@needs_docker
def test_containers_have_no_network():
    code = "import socket; socket.create_connection(('1.1.1.1', 53), 2)"
    result = sandbox.run_command(project().root, f'python -c "{code}"')
    assert result["exit_code"] != 0 and "unreachable" in result["stderr"].lower()


@needs_docker
def test_containers_have_no_capabilities_and_see_no_project_internals():
    ws = project()
    (ws.root / ".env").write_text("OPENROUTER_API_KEY=secret\n")
    (ws.root / "chat.jsonl").write_text("private\n")
    result = sandbox.run_command(ws.root, "ls -a; grep CapEff /proc/self/status")
    names = result["stdout"].split()
    assert "src" in names and not {".git", ".env", "chat.jsonl", "state.json"} & set(names)
    assert "0000000000000000" in result["stdout"]


@needs_docker
def test_changes_in_the_container_do_not_reach_the_project():
    ws = project()
    sandbox.run_command(ws.root, "rm -rf src && echo x > created.txt")
    assert (ws.root / "src" / "loan_service.py").exists()
    assert not (ws.root / "created.txt").exists()


@needs_docker
def test_a_report_that_is_a_link_is_not_followed(tmp_path):
    (tmp_path / "file").write_text("x")
    command = "mkdir -p reports && ln -s /etc/passwd reports/junit.xml"
    seen = sandbox._execute(BASE_IMAGE, tmp_path, command, 30, sandbox._report)
    assert seen["kept"] is None


def test_the_copy_leaves_out_everything_private(tmp_path):
    ws = project()
    root = ws.root
    (root / ".env").write_text("secret")
    (root / ".env.local").write_text("secret")
    (root / ".env.example").write_text("KEY=")
    (root / "src" / ".env").write_text("secret")
    (root / "src" / ".ENV.prod").write_text("secret")
    (root / ".env.d").mkdir()
    (root / ".env.d" / "values").write_text("secret")
    (root / "chat.jsonl").write_text("private")
    (root / "reports").mkdir()
    (root / "reports" / "junit.xml").write_text("old")
    outside = tmp_path / "outside.txt"
    outside.write_text("private")
    (root / "src" / "absolute_link").symlink_to(outside)
    (root / "src" / "escaping_link").symlink_to("../../../outside.txt")
    (root / "src" / "fine_link.py").symlink_to("loan_service.py")
    target = tmp_path / "copy"
    target.mkdir()
    sandbox.clean_copy(root, target)
    names = {p.relative_to(target).as_posix() for p in target.rglob("*")}
    assert {"src/loan_service.py", ".env.example", "src/fine_link.py"} <= names
    assert not names & {
        ".git",
        ".env",
        ".env.local",
        "src/.env",
        "src/.ENV.prod",
        ".env.d",
        ".env.d/values",
        "chat.jsonl",
        "state.json",
        "reports",
        "reports/junit.xml",
        "src/absolute_link",
        "src/escaping_link",
    }


@pytest.mark.parametrize("path", ["/etc", "/", "~", "../.."])
def test_only_project_folders_are_accepted(path):
    with pytest.raises(sandbox.SandboxError, match="isn't a project"):
        sandbox.project_folder(path)


def test_a_subfolder_of_a_project_is_not_a_project():
    ws = project()
    with pytest.raises(sandbox.SandboxError):
        sandbox.project_folder(ws.root / "src")


def test_docker_not_running_gives_the_clear_message(monkeypatch):
    monkeypatch.setenv("DOCKER_HOST", "unix:///tmp/no-docker-here.sock")
    ws = project()
    for action in (
        lambda: sandbox.run_tests(ws.root),
        lambda: sandbox.run_command(ws.root, "ls"),
        lambda: sandbox.build_image(ws.root),
        lambda: sandbox.compose_up(ws.root),
    ):
        with pytest.raises(sandbox.DockerUnavailable, match="please start Docker Desktop"):
            action()


def test_docker_not_running_through_mcp_is_a_message_not_a_crash(monkeypatch):
    monkeypatch.setenv("DOCKER_HOST", "unix:///tmp/no-docker-here.sock")
    result = sandbox_mcp.run_tests(str(project().root))
    assert result == {"ok": False, "error": sandbox.NOT_RUNNING}


# ---------------------------------------------------------------- compose rules


def service(**settings):
    return {"services": {"web": {"image": "x", **settings}}}


@pytest.mark.parametrize(
    "settings",
    [
        {"privileged": True},
        {"cap_add": ["SYS_ADMIN"]},
        {"network_mode": "host"},
        {"pid": "host"},
        {"ipc": "host"},
        {"devices": ["/dev/mem"]},
        {"extra_hosts": ["host.docker.internal:host-gateway"]},
        {"security_opt": ["seccomp:unconfined"]},
        {"volumes_from": ["other"]},
        {"volumes": [{"type": "bind", "source": "/var/run/docker.sock", "target": "/d"}]},
        {"volumes": [{"type": "bind", "source": "/", "target": "/host"}]},
        {"build": {"context": "/etc"}},
        {"build": {"context": "COPY", "ssh": ["default"]}},
        {"build": {"context": "COPY", "secrets": ["key"]}},
        {"build": {"context": "COPY", "args": {"BUILDKIT_SYNTAX": "evil/image"}}},
    ],
)
def test_dangerous_compose_settings_are_refused(tmp_path, settings):
    if "build" in settings and settings["build"]["context"] == "COPY":
        settings = {"build": {**settings["build"], "context": str(tmp_path)}}
    with pytest.raises(sandbox.SandboxError):
        sandbox.secure_compose(service(**settings), tmp_path)


@pytest.mark.parametrize(
    "extra",
    [
        {"networks": {"outside": {"external": True}}},
        {"networks": {"h": {"driver": "host"}}},
        {"volumes": {"root": {"driver_opts": {"device": "/", "o": "bind"}}}},
    ],
)
def test_outside_networks_and_volumes_are_refused(tmp_path, extra):
    with pytest.raises(sandbox.SandboxError):
        sandbox.secure_compose({**service(), **extra}, tmp_path)


def test_a_safe_service_gets_limits_and_an_isolated_network(tmp_path):
    secured = sandbox.secure_compose(
        service(
            ports=[{"target": 80, "published": "8080", "host_ip": "0.0.0.0"}],
            volumes=[
                {
                    "type": "bind",
                    "source": str(tmp_path / "data"),
                    "target": "/data",
                    "read_only": True,
                }
            ],
            restart="always",
            container_name="fixed",
            privileged=False,
        ),
        tmp_path,
    )["services"]["web"]
    assert "ports" not in secured and secured["networks"] == {sandbox.NETWORK: None}
    assert secured["mem_limit"] == sandbox.MEMORY and secured["pids_limit"] == 256
    assert secured["security_opt"] == ["no-new-privileges:true"]
    assert secured["restart"] == "no" and "container_name" not in secured
    assert secured["labels"]["se-env.sandbox"] == "1"


@pytest.mark.parametrize(
    "text",
    [
        "include: [../other.yml]\nservices: {web: {image: x}}\n",
        "services: {web: {extends: {file: /etc/x.yml, service: a}}}\n",
        "services: {web: {image: x, env_file: /Users/me/.env}}\n",
        "services: {web: {image: x, env_file: ../../.env}}\n",
        "services: {web: {image: x, env_file: [{path: ../.env}]}}\n",
        "secrets: {key: {file: /etc/passwd}}\nservices: {web: {image: x}}\n",
        "not: [valid\n",
        "services: nothing\n",
    ],
)
def test_compose_files_cannot_pull_in_outside_files(tmp_path, text):
    file = tmp_path / "compose.yaml"
    file.write_text(text, encoding="utf-8")
    with pytest.raises(sandbox.SandboxError):
        sandbox._check_source(file, tmp_path)


def test_a_dockerfile_cannot_load_its_own_build_tool(tmp_path):
    file = tmp_path / "Dockerfile"
    file.write_text("# syntax=evil/frontend\nFROM scratch\n", encoding="utf-8")
    with pytest.raises(sandbox.SandboxError, match="syntax"):
        sandbox._check_dockerfile(file)


@pytest.mark.parametrize(
    "url",
    [
        "https://web:8000/",
        "http://web/",
        "file:///etc/passwd",
        "http://user:secret@web:8000/",
        "http://[::1",
        "http://web:99999/",
        "http://web:x/",
    ],
)
def test_http_check_refuses_anything_but_a_service_url(url):
    assert sandbox.http_check(project().root, url)["ok"] is False


@needs_docker
def test_http_check_refuses_what_is_not_a_running_service():
    result = sandbox.http_check(project().root, "http://host.docker.internal:8501/")
    assert not result["ok"] and "isn't a running service" in result["error"]


@needs_docker
def test_build_image_and_a_failing_build():
    ws = project()
    (ws.root / "Dockerfile").write_text(f"FROM {BASE_IMAGE}\nCOPY src /app\n", encoding="utf-8")
    built = sandbox.build_image(ws.root)
    assert built["ok"], built["log"]
    try:
        (ws.root / "Dockerfile").write_text(f"FROM {BASE_IMAGE}\nRUN exit 3\n", encoding="utf-8")
        assert not sandbox.build_image(ws.root)["ok"]
    finally:
        subprocess.run(["docker", "rmi", "-f", built["image"]], capture_output=True)


@needs_docker
def test_compose_up_check_and_down():
    ws = project()
    (ws.root / "compose.yaml").write_text(
        "services:\n"
        "  web:\n"
        f"    image: {BASE_IMAGE}\n"
        "    command: ['sh', '-c', 'head -c 5000000 /dev/zero > /tmp/big; cd /tmp; "
        "exec python -m http.server 8000']\n"
        "    ports:\n"
        '      - "8000:8000"\n',
        encoding="utf-8",
    )
    try:
        started = sandbox.compose_up(ws.root, timeout=90)
        assert started["ok"], started
        assert started["services"] == ["web"]
        for _ in range(20):
            checked = sandbox.http_check(ws.root, "http://web:8000/")
            if checked["ok"]:
                break
            time.sleep(0.5)
        assert checked["ok"] and checked["status"] == 200
        assert not sandbox.http_check(ws.root, "http://web:8000/", expect_status=404)["ok"]
        big = sandbox.http_check(ws.root, "http://web:8000/big")  # not read into memory
        assert big["ok"] and len(big["body_excerpt"]) <= 500
        published = subprocess.run(
            ["docker", "ps", "--filter", f"label={sandbox.LABEL}", "--format", "{{.Ports}}"],
            capture_output=True,
            text=True,
        ).stdout
        assert "->" not in published  # nothing is reachable from this machine
    finally:
        assert sandbox.compose_down(ws.root)["ok"]
    assert not leftovers()


@needs_docker
def test_compose_services_have_no_way_out():
    ws = project()
    (ws.root / "compose.yaml").write_text(
        f"services:\n  app:\n    image: {BASE_IMAGE}\n", encoding="utf-8"
    )
    code = (
        "import socket\n"
        "for host, port in (('1.1.1.1', 53), ('host.docker.internal', 8501)):\n"
        "    try:\n"
        "        socket.create_connection((host, port), 2)\n"
        "        print('REACHED', host)\n"
        "    except OSError:\n"
        "        print('blocked', host)\n"
    )
    (ws.root / "probe.py").write_text(code)
    (ws.root / "compose.yaml").write_text(
        f"services:\n  app:\n    image: {BASE_IMAGE}\n    volumes: ['./probe.py:/probe.py:ro']\n",
        encoding="utf-8",
    )
    result = sandbox.compose_run(ws.root, "app", "python /probe.py", timeout=30)
    assert result["ok"], result
    assert "REACHED" not in result["stdout"] and result["stdout"].count("blocked") == 2
    assert not leftovers()


@needs_docker
def test_compose_run_reports_the_exit_code_and_cleans_up():
    ws = project()
    (ws.root / "compose.yaml").write_text(
        f"services:\n  app:\n    image: {BASE_IMAGE}\n", encoding="utf-8"
    )
    result = sandbox.compose_run(ws.root, "app", "python -c 'raise SystemExit(4)'", timeout=30)
    assert not result["ok"] and result["exit_code"] == 4
    assert not leftovers()


@needs_docker
def test_a_build_cannot_replace_a_real_local_image():
    ws = project()
    (ws.root / "Dockerfile").write_text(f"FROM {BASE_IMAGE}\nLABEL se-env-test=replaced\n")
    (ws.root / "compose.yaml").write_text(
        f"services:\n  app:\n    build: .\n    image: {BASE_IMAGE.split('@')[0]}\n",
        encoding="utf-8",
    )
    assert sandbox.compose_run(ws.root, "app", "python -c 'print(1)'", timeout=60)["ok"]
    labels = subprocess.run(
        ["docker", "image", "inspect", "--format", "{{json .Config.Labels}}",
         BASE_IMAGE.split("@")[0]],
        capture_output=True,
        text=True,
    ).stdout  # fmt: skip
    assert "se-env-test" not in labels


@needs_docker
def test_config_example_cannot_steer_docker():
    ws = project()
    (ws.root / "compose.yaml").write_text(
        f"services:\n  app:\n    image: {BASE_IMAGE}\n", encoding="utf-8"
    )
    (ws.root / "config.example").write_text("COMPOSE_FILE=/etc/evil.yml\n")
    with pytest.raises(sandbox.SandboxError, match="COMPOSE_FILE isn't allowed"):
        sandbox.compose_up(ws.root, timeout=30)


@needs_docker
def test_a_service_that_crashes_is_reported_and_cleaned_up():
    ws = project()
    (ws.root / "compose.yaml").write_text(
        f"services:\n  web:\n    image: {BASE_IMAGE}\n"
        '    command: ["sh", "-c", "echo broken-start; exit 7"]\n',
        encoding="utf-8",
    )
    result = sandbox.compose_up(ws.root, timeout=60)
    assert not result["ok"] and "broken-start" in result["log"]
    assert not leftovers()


# ---------------------------------------------------------------- MCP


def test_the_server_offers_the_planned_tools():
    tools = {t.name for t in asyncio.run(sandbox_mcp.server.list_tools())}
    assert tools == {
        "run_tests",
        "build_image",
        "compose_up",
        "compose_down",
        "http_check",
        "compose_run",
        "run_command",
    }


@needs_docker
def test_run_tests_through_a_real_mcp_connection():
    from agents.mcp import MCPServerStdio

    ws = project()

    async def call():
        async with MCPServerStdio(
            params=sandbox_mcp.stdio_params(), client_session_timeout_seconds=120
        ) as server:
            return await server.call_tool("run_tests", {"path": str(ws.root)})

    result = asyncio.run(call())
    data = json.loads(result.content[0].text)
    assert (data["passed"], data["failed"]) == (1, 1)


@pytest.fixture
def proposal_folder():
    """A real proposal: it lives under .proposals/, which must not count against it."""
    ws = project("files")
    (ws.root / "chat.jsonl").write_text("private\n")
    ws._commit_all("Add code", author="environment")
    return ws, ws.start_proposal("Try it").path.resolve()


@pytest.mark.parametrize(
    "path",
    [
        ".git",
        ".GIT/config",
        ".env",
        "src/.ENV",
        "src/.env.local",
        "chat.jsonl",
        "CHAT.JSONL",
        "state.json",
        "src/../.git",
        "../outside.txt",
        "/etc/passwd",
    ],
)
def test_file_access_blocks_private_paths(proposal_folder, path):
    assert files_mcp.blocked(path, proposal_folder[1])


@pytest.mark.parametrize(
    "path",
    ["src/loan_service.py", "src/new.py", ".env.example", "tests/test_chat.py", "src/state.json"],
)
def test_file_access_allows_normal_paths_in_a_proposal(proposal_folder, path):
    _, folder = proposal_folder
    assert not files_mcp.blocked(path, folder)
    assert not files_mcp.blocked(str(folder / path), folder)  # as an agent writes it


def test_a_subfolder_job_cannot_leave_it(proposal_folder):
    _, folder = proposal_folder
    assert files_mcp.blocked(str(folder / "tests" / "test_loans.py"), folder / "src")
    assert not files_mcp.blocked(str(folder / "src" / "state.json"), folder / "src")


def test_the_main_workspace_blocks_proposals(proposal_folder):
    ws, folder = proposal_folder
    assert files_mcp.blocked(str(folder / "src" / "loan_service.py"), ws.root)


def test_a_link_cannot_lead_to_the_chat(proposal_folder):
    ws, _ = proposal_folder
    (ws.root / "src" / "innocent.txt").symlink_to("../chat.jsonl")
    assert files_mcp.blocked("src/innocent.txt", ws.root)


def _text(result) -> str:
    return " ".join(getattr(c, "text", "") for c in result.content)


@needs_npx
def test_a_write_job_works_in_a_real_proposal_and_stays_in_its_folder(proposal_folder):
    _, folder = proposal_folder
    source = folder / "src"

    async def scenario():
        async with files_mcp.file_server(source, write=True) as server:
            names = {t.name for t in await server.list_tools()}
            assert {"read_text_file", "write_file"} <= names and "move_file" not in names
            read = await server.call_tool("read_text_file", {"path": f"{source}/loan_service.py"})
            assert "class LoanService" in _text(read)
            await server.call_tool("write_file", {"path": f"{source}/new.py", "content": "y = 2\n"})
            for path in (f"{folder}/pytest.ini", f"{folder}/.git", f"{source}/.env"):
                refused = await server.call_tool("read_text_file", {"path": path})
                assert refused.is_error and "outside this job" in _text(refused)

    asyncio.run(scenario())
    assert (source / "new.py").read_text() == "y = 2\n"


@needs_npx
def test_a_job_that_asks_for_it_can_delete_only_files_it_may_change(proposal_folder):
    """Found in the 2026-12-09 run: a check said "remove deploy/config.example" and no agent
    could (step 48). Only for jobs that name the tool; the deletion is in the proposal."""
    ws, folder = proposal_folder
    (folder / "src" / "link").symlink_to("loan_service.py")
    (folder / "src" / "folder").mkdir()
    tools = frozenset({"read_text_file", "write_file", files_mcp.DELETE_TOOL})

    async def scenario():
        async with files_mcp.file_server(folder, write=True) as plain:
            assert files_mcp.DELETE_TOOL not in {t.name for t in await plain.list_tools()}
            refused = await plain.call_tool("delete_file", {"path": f"{folder}/src/link"})
            assert refused.is_error and "isn't available" in _text(refused)
        async with files_mcp.file_server(folder, write=True, virtual="/project", tools=tools,
                                         writable=("src/",)) as server:  # fmt: skip
            names = [t.name for t in await server.list_tools()]
            assert names[-1] == files_mcp.DELETE_TOOL and "write_file" in names
            for path, why in [
                ("/project/pytest.ini", "can't be changed in this job"),
                ("/project/.git/config", "outside this job"),
                ("/project/src/link", "is a link"),
                ("/project/src/folder", "isn't a file"),
                ("/project/src/gone.py", "isn't a file"),
            ]:
                refused = await server.call_tool("delete_file", {"path": path})
                assert refused.is_error and why in _text(refused), path
            done = await server.call_tool("delete_file", {"path": "/project/src/loan_service.py"})
            assert not done.is_error and _text(done) == "Deleted /project/src/loan_service.py."

    asyncio.run(scenario())
    assert not (folder / "src" / "loan_service.py").exists()
    assert (folder / "pytest.ini").is_file()
    (folder / "src" / "link").unlink()
    proposal = ws.list_proposals()[0]
    assert ws.proposal_files(proposal.id) == ["src/loan_service.py"]
    assert "deleted file mode" in ws.proposal_diff(proposal.id)


def test_the_agents_that_write_files_can_delete_one():
    """Step 51 (N3): DevOps had delete_file since step 48; the Developer and the Test
    Engineer get it too (a change can make a file useless)."""
    from app.agents import developer, devops, test_engineer

    assert all(files_mcp.DELETE_TOOL in a.FILE_TOOLS for a in (developer, devops, test_engineer))


@needs_npx
def test_a_read_only_job_cannot_write_and_sees_no_internals(proposal_folder):
    ws, _ = proposal_folder
    root = ws.root.resolve()

    async def scenario():
        async with files_mcp.file_server(root) as server:
            names = {t.name for t in await server.list_tools()}
            assert "write_file" not in names and "read_text_file" in names
            refused = await server.call_tool("write_file", {"path": f"{root}/x", "content": "y"})
            assert refused.is_error
            tree = _text(await server.call_tool("directory_tree", {"path": str(root)}))
            assert "loan_service.py" in tree
            assert not any(n in tree for n in ('".git"', ".proposals", "chat.jsonl", "state.json"))

    asyncio.run(scenario())
    assert not (root / "x").exists()


@pytest.mark.parametrize(
    ("path", "hidden"),
    [
        ("requirements/requirements.yaml", True),
        ("requirements", True),
        ("REQUIREMENTS/requirements.md", True),  # on macOS the same folder
        ("src/../requirements/requirements.yaml", True),
        ("requirements.txt", False),  # Python's dependency file, which DevOps must read
        ("src/requirements.txt", False),
        ("deploy/Dockerfile", False),
        ("design/design.json", False),
    ],
)
def test_devops_cannot_read_the_requirements(proposal_folder, path, hidden):
    """Found in the slide check of 2026-12-11: DevOps' file server reached the whole
    proposal, so it could read requirements/requirements.yaml, which isn't an input of
    the deployment (R4)."""
    _, folder = proposal_folder
    server = files_mcp.GuardedFileServer(folder, hidden=devops.HIDDEN)
    assert server._is_hidden(str(folder / path)) is hidden
    assert server._is_hidden(path) is hidden


@needs_npx
def test_a_hidden_folder_can_be_neither_read_nor_listed(proposal_folder):
    _, folder = proposal_folder
    (folder / "requirements").mkdir()
    (folder / "requirements" / "requirements.yaml").write_text("project: secret\n")
    (folder / "requirements.txt").write_text("flask\n")

    async def scenario():
        async with files_mcp.file_server(
            folder, write=True, virtual="/project", hidden=devops.HIDDEN, writable=devops.WRITABLE
        ) as server:
            refused = await server.call_tool(
                "read_text_file", {"path": "/project/requirements/requirements.yaml"}
            )
            assert refused.is_error and "outside this job" in _text(refused)
            listing = _text(await server.call_tool("list_directory", {"path": "/project"}))
            assert "requirements.txt" in listing and "src" in listing
            assert "[DIR] requirements" not in listing
            read = await server.call_tool("read_text_file", {"path": "/project/requirements.txt"})
            assert "flask" in _text(read)

    asyncio.run(scenario())


def _listing(text: str):
    return files_mcp.CallToolResult(content=[files_mcp.TextContent(type="text", text=text)])


def test_a_listing_with_a_link_outside_and_long_names_hides_only_the_hidden(proposal_folder):
    """Found in the review of PR #18: a link leading outside the folder made a listing
    raise ValueError, and with sizes a name of 30 characters or more ran into its size."""
    _, folder = proposal_folder
    long_name = "requirements-of-the-whole-shop.yaml"  # 35 characters
    (folder / "requirements").mkdir()
    (folder / "requirements extra").mkdir()  # starts like it, but isn't hidden
    (folder / "requirements.txt").write_text("flask\n")
    (folder / long_name).write_text("x\n")
    (folder / "outside").symlink_to("/tmp")
    server = files_mcp.GuardedFileServer(folder, hidden=(*devops.HIDDEN, long_name))
    plain = "\n".join(["[DIR] outside", "[DIR] requirements", "[DIR] requirements extra",
                       "[FILE] requirements.txt", f"[FILE] {long_name}"])  # fmt: skip
    sized = "\n".join([f"[DIR] {'requirements'.ljust(30)} {''.rjust(10)}",
                       f"[FILE] {long_name.ljust(30)} {'1023.45 KB'.rjust(10)}",
                       f"[FILE] {'requirements.txt'.ljust(30)} {'6 B'.rjust(10)}"])  # fmt: skip
    shown = server._without_hidden(_listing(plain), str(folder)).content[0].text.split("\n")
    assert shown == ["[DIR] outside", "[DIR] requirements extra", "[FILE] requirements.txt"]
    shown = server._without_hidden(_listing(sized), str(folder)).content[0].text
    assert "requirements.txt" in shown and long_name not in shown and "[DIR] req" not in shown
    assert server._is_hidden(str(folder / "outside")) is False  # refused by `blocked` instead


def test_only_the_paths_as_written_may_be_changed(proposal_folder):
    """Found in the review of PR #18: compared without case, Deploy/ counted as deploy/,
    a second folder on a case-sensitive disk. Hidden paths are still found without case."""
    _, folder = proposal_folder
    server = files_mcp.GuardedFileServer(folder, writable=devops.WRITABLE, hidden=devops.HIDDEN)
    assert server._may_write("deploy/Dockerfile") and server._may_write("RUNNING.md")
    assert not server._may_write("Deploy/Dockerfile") and not server._may_write("running.md")
    assert server._is_hidden("Requirements/requirements.yaml")


def test_a_hidden_file_cant_be_deleted_even_where_writing_is_allowed(proposal_folder):
    _, folder = proposal_folder
    (folder / "requirements").mkdir()
    (folder / "requirements" / "requirements.yaml").write_text("project: x\n")
    server = files_mcp.GuardedFileServer(
        folder, write=True, tools=frozenset({files_mcp.DELETE_TOOL}),
        writable=("requirements/",), hidden=devops.HIDDEN,
    )  # fmt: skip
    answer = asyncio.run(
        server.call_tool(files_mcp.DELETE_TOOL, {"path": "requirements/requirements.yaml"})
    )
    assert answer.is_error and "outside this job" in _text(answer)
    assert (folder / "requirements" / "requirements.yaml").exists()


@needs_npx
def test_a_tree_leaves_out_only_the_hidden_folder_itself(proposal_folder):
    """Found in the review of PR #18: the server matches a bare name at any depth, so
    "requirements" also left out a src/requirements/ package."""
    _, folder = proposal_folder
    (folder / "requirements").mkdir()
    (folder / "requirements" / "requirements.yaml").write_text("project: x\n")
    (folder / "src" / "requirements").mkdir(parents=True)
    (folder / "src" / "requirements" / "__init__.py").write_text("")
    server = files_mcp.GuardedFileServer(folder, hidden=devops.HIDDEN)
    assert server._hidden_patterns(str(folder)) == ["requirements/**"]
    assert server._hidden_patterns(str(folder / "src")) == []

    async def scenario():
        async with files_mcp.file_server(folder, virtual="/project", hidden=devops.HIDDEN) as s:
            whole = _text(await s.call_tool("directory_tree", {"path": "/project"}))
            below = _text(await s.call_tool("directory_tree", {"path": "/project/src"}))
            found = _text(await s.call_tool("search_files", {"path": "/project", "pattern": "**"}))
            return whole, below, found

    whole, below, found = asyncio.run(scenario())
    assert "requirements.yaml" not in whole and "__init__.py" in whole
    assert "__init__.py" in below
    assert "requirements.yaml" not in found and "src/requirements" in found


def test_a_deployments_copy_has_no_requirements(tmp_path):
    """Found in the review of PR #18: DevOps writes the Dockerfile and the compose file and
    reads the smoke test's log, so a copy with the requirements still let it read them."""
    root, target = tmp_path / "p", tmp_path / "copy"
    for name in ("requirements/requirements.yaml", "src/requirements/x.py", "requirements.txt"):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text("x\n")
    sandbox.clean_copy(root, target, leave_out=sandbox.NOT_DEPLOYED)
    assert not (target / "requirements").exists()
    assert (target / "src" / "requirements" / "x.py").exists()
    assert (target / "requirements.txt").exists()
    assert "requirements" in devops.NOT_IN_IMAGES  # nor in an image ./run.sh builds


# ---------------------------------------------------------------- found in the step 12 check


@needs_docker
def test_a_run_stopped_early_is_not_a_pass():
    ws = project(
        tests="import pytest\ndef test_a(): pass\n"
        "def test_b():\n    pytest.exit('x', returncode=0)\n"
        "def test_c():\n    assert False\n"
    )
    result = sandbox.run_tests(ws.root)
    assert not result["ok"] and "not all tests ran" in result["message"]


@needs_docker
def test_only_skipped_tests_check_nothing():
    ws = project(tests="import pytest\n@pytest.mark.skip\ndef test_a(): pass\n")
    result = sandbox.run_tests(ws.root)
    assert (result["ok"], result["status"]) == (False, "no_tests")
    assert "skipped" in result["message"]


@needs_docker
def test_one_huge_file_is_stopped(monkeypatch):
    monkeypatch.setattr(sandbox, "MAX_FILE_BYTES", 10_000_000)
    result = sandbox.run_command(project().root, "dd if=/dev/zero of=big bs=1M count=100")
    assert not result["ok"] and result["error"] == sandbox.DISK_FULL


@needs_docker
def test_many_files_are_stopped_by_the_disk_watch(monkeypatch):
    monkeypatch.setattr(sandbox, "MAX_DISK_BYTES", 50_000_000)
    write = "for i in 1 2 3 4 5 6 7 8; do dd if=/dev/zero of=f$i bs=1M count=20; sleep 1; done"
    result = sandbox.run_command(project().root, f"{write}; echo finished", timeout=30)
    assert result["error"] == sandbox.DISK_FULL and "finished" not in result["stdout"]
    assert not leftovers()


@needs_docker
def test_the_real_mcp_process_has_no_key():
    params = sandbox_mcp.stdio_params()
    code = "import os, app.tools.sandbox_mcp; print('OPENROUTER_API_KEY' in os.environ)"
    done = subprocess.run(
        [params["command"], "-c", code],
        cwd=params["cwd"],
        env=params["env"],
        capture_output=True,
        text=True,
    )
    assert done.stdout.strip() == "False", done.stderr


def test_an_agent_gets_the_tests_that_need_attention():
    tests = [{"name": f"t{i}", "status": "passed"} for i in range(500)]
    tests += [{"name": f"f{i}", "status": "failed"} for i in range(40)]
    short = sandbox_mcp._for_agent({"ok": False, "tests": tests})
    assert len(short["tests"]) == sandbox_mcp.MAX_TESTS_FOR_AGENT
    assert all(t["status"] == "failed" for t in short["tests"])
    assert short["tests_not_shown"] > 0
    assert sandbox_mcp._for_agent({"ok": False, "error": "x"}) == {"ok": False, "error": "x"}


def test_compose_allows_extension_fields_and_read_only_folders(tmp_path):
    file = tmp_path / "compose.yaml"
    file.write_text("x-common: &c\n  image: x\nservices:\n  web:\n    <<: *c\n")
    sandbox._check_source(file, tmp_path)
    data = {
        "x-common": {"image": "x"},
        **service(
            **{"x-note": "fine"},
            volumes=[
                {"type": "bind", "source": str(tmp_path), "target": "/a", "read_only": True},
            ],
        ),
    }
    secured = sandbox.secure_compose(data, tmp_path)
    assert "x-common" not in secured and "x-note" not in secured["services"]["web"]


def test_a_writable_project_folder_is_refused(tmp_path):
    volume = {"type": "bind", "source": str(tmp_path / "data"), "target": "/data"}
    with pytest.raises(sandbox.SandboxError, match="read-only"):
        sandbox.secure_compose(service(volumes=[volume]), tmp_path)


def test_a_design_without_a_language_is_a_clear_error():
    ws = project()
    (ws.root / "design").mkdir()
    (ws.root / "design" / "design.json").write_text('{"tech_stack": {"language": 5}}')
    with pytest.raises(sandbox.SandboxError, match="language"):
        sandbox._language(ws.root)


def test_the_file_tool_tries_again_if_it_fails_to_start(tmp_path, monkeypatch):
    attempts = []
    real = files_mcp.GuardedFileServer.connect

    async def flaky(self):
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("npx failed")
        await real(self)

    monkeypatch.setattr(files_mcp.GuardedFileServer, "connect", flaky)

    async def scenario():
        async with files_mcp.file_server(tmp_path):
            pass

    if shutil.which("npx"):
        asyncio.run(scenario())
        assert len(attempts) == 2


def test_the_file_tool_says_so_if_it_cannot_start(tmp_path, monkeypatch):
    async def broken(self):
        raise RuntimeError("no npx")

    monkeypatch.setattr(files_mcp.GuardedFileServer, "connect", broken)

    async def scenario():
        async with files_mcp.file_server(tmp_path):
            pass

    with pytest.raises(files_mcp.FileAccessError, match="Node.js"):
        asyncio.run(scenario())


def test_a_run_without_a_report_names_the_failing_tests_go_names():
    """Found in the 2026-12-11 night check: a Go run said only "exit code 1" although
    `go test` named the failing test."""
    log = (
        "?   \tunit-convert/src\t[no test files]\n--- FAIL: Test_uc01_go_test_passes (0.00s)\n"
        "    cli_test.go:527: go list . failed\n    --- FAIL: TestSub/case (0.00s)\nFAIL\n"
    )
    run = {**sandbox._nothing_ran(), "exit_code": 1, "stdout": log}
    result = sandbox._test_summary(generic.GenericAdapter("go"), run, 240)
    assert result["message"] == (
        "The test command ended with exit code 1. Failing: Test_uc01_go_test_passes, TestSub/case."
    )
    assert not result["ok"] and not result["structured"]
    rust = "test convert::km_to_mi ... FAILED\ntest convert::kg ... ok\n"
    assert generic.GenericAdapter("rust").failing_in_log(rust) == ["convert::km_to_mi"]
    assert generic.GenericAdapter("ruby").failing_in_log(log) == []
