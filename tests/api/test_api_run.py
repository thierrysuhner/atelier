"""Running the deployed software inside the environment (step 26)."""

import json
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from app.services import run as runs
from app.tools import sandbox
from tests.api.test_api_projects import create
from tests.test_devops import with_deployment
from tests.test_sandbox import needs_docker


@pytest.fixture
def deployed(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    return with_deployment()  # the library example with its Dockerfile and compose file


def test_the_plan_opens_the_web_service_on_its_smoke_test_page(deployed):
    plan = runs.plan(deployed.root)
    assert [(t.service, t.port, t.path) for t in plan["targets"]] == [
        ("app-server", 8000, "/books")
    ]
    assert plan["terminals"] == [] and plan["services"] is None


def test_a_command_line_program_gets_a_terminal_and_is_not_started(deployed):
    compose = deployed.root / "deploy" / "docker-compose.yml"
    compose.write_text(compose.read_text().replace("http:8000:/books", "run:--help"))
    plan = runs.plan(deployed.root)
    assert plan["terminals"] == ["app-server"] and plan["services"] == []
    assert plan["targets"] == []  # its ports aren't served while it isn't running


def test_settings_are_only_the_keys_of_config_example(tmp_path):
    (tmp_path / "config.example").write_text("# comment\nPORT=8000\nLATE_FEE=0.5\n")
    assert sandbox.config_keys(tmp_path) == [("PORT", "8000"), ("LATE_FEE", "0.5")]
    name = sandbox._write_settings(tmp_path, {"LATE_FEE": "1.0"})
    assert (tmp_path / name).read_text() == "PORT=8000\nLATE_FEE=1.0\n"
    with pytest.raises(sandbox.SandboxError, match="Not a setting"):
        sandbox._write_settings(tmp_path, {"OPENROUTER_API_KEY": "x"})
    with pytest.raises(sandbox.SandboxError, match="one line"):
        sandbox._write_settings(tmp_path, {"PORT": "1\nDOCKER_HOST=tcp://evil"})


def test_the_gateway_is_only_reachable_from_this_computer():
    args = sandbox.gateway_arguments("se-run-abc", [("web", 8000), ("api", 3000)])
    published = [args[i + 1] for i, a in enumerate(args) if a == "-p"]
    assert published == ["127.0.0.1::9000", "127.0.0.1::9001"]
    assert "--read-only" in args and "ALL" in args and sandbox.PROBE_IMAGE in args
    assert args[-2:] == ["9000=web:8000", "9001=api:3000"]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_the_forwarder_passes_requests_through_unchanged(tmp_path):
    """The gateway's script, run here against a small web server."""

    class Hello(BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps({"path": self.path}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Hello)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    listen = _free_port()
    forwarder = subprocess.Popen(
        [sys.executable, "-c", sandbox._FORWARDER, f"{listen}=127.0.0.1:{server.server_port}"],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert forwarder.stdout.readline().strip() == "ready"
        with urllib.request.urlopen(f"http://127.0.0.1:{listen}/books?x=1", timeout=5) as page:
            assert json.loads(page.read()) == {"path": "/books?x=1"}
    finally:
        forwarder.kill()
        server.shutdown()


# ---------------------------------------------------------------- the API


def test_a_project_without_a_deployment_cannot_run(client):
    create(client)
    state = client.get("/api/projects/demo/run").json()
    assert state["status"] == "stopped" and not state["can_run"]
    refused = client.post("/api/projects/demo/run/start", json={})
    assert refused.status_code == 409
    assert (
        client.get("/api/projects/demo/run/logs", params={"service_name": "web"}).status_code == 409
    )
    assert (
        "wasn't running" in client.post("/api/projects/demo/run/stop").json()["notices"][0]["text"]
    )


def test_the_terminal_refuses_when_nothing_runs(client):
    create(client)
    with client.websocket_connect(
        "/api/projects/demo/run/terminal?service_name=web", headers={"host": "127.0.0.1:8000"}
    ) as ws:
        assert "isn't running" in ws.receive_text()


def test_another_page_cannot_open_a_terminal(client):
    from starlette.websockets import WebSocketDisconnect

    create(client)
    with (
        pytest.raises(WebSocketDisconnect),
        client.websocket_connect(
            "/api/projects/demo/run/terminal?service_name=web",
            headers={"origin": "http://127.0.0.1:55123"},
        ) as ws,
    ):
        ws.receive_text()


@needs_docker
def test_the_example_runs_is_reachable_and_stops_without_a_trace(client, deployed):
    started = client.post("/api/projects/library/run/start", json={"settings": {"PORT": "8000"}})
    assert started.status_code == 202, started.text
    for _ in range(240):
        state = client.get("/api/projects/library/run").json()
        if state["status"] != "starting":
            break
        time.sleep(1)
    try:
        assert state["status"] == "running", state
        (endpoint,) = state["endpoints"]
        assert endpoint["url"].startswith("http://127.0.0.1:") and endpoint["path"] == "/books"
        with urllib.request.urlopen(endpoint["url"], timeout=10) as page:
            assert page.status == 200
        assert state["services"]["app-server"]["state"] == "running"
        assert not state["outdated"]
        with client.stream(
            "GET", "/api/projects/library/run/logs",
            params={"service_name": "app-server", "follow": "false"},
        ) as response:  # fmt: skip
            text = "".join(response.iter_text())
        assert "event: line" in text and "event: end" in text
        (deployed.root / "src" / "catalog.py").write_text(
            (deployed.root / "src" / "catalog.py").read_text() + "\n# changed\n"
        )
        assert client.get("/api/projects/library/run").json()["outdated"]
    finally:
        client.post("/api/projects/library/run/stop")
    name = sandbox.run_name(sandbox.project_folder(deployed.root))
    left = subprocess.run(
        ["docker", "ps", "-a", "-q", "--filter", f"label=com.docker.compose.project={name}"],
        capture_output=True, text=True,
    ).stdout.strip()  # fmt: skip
    gateway = subprocess.run(
        ["docker", "ps", "-a", "-q", "--filter", f"name={name}-gateway"],
        capture_output=True, text=True,
    ).stdout.strip()  # fmt: skip
    networks = subprocess.run(
        ["docker", "network", "ls", "-q", "--filter", f"name={name}"], capture_output=True,
        text=True,
    ).stdout.strip()  # fmt: skip
    assert left == gateway == networks == ""


LOCAL = {"host": "127.0.0.1:8000"}  # the test client's websockets say "testserver"


def _wait_until_started(client, name="library", seconds=240):
    for _ in range(seconds):
        state = client.get(f"/api/projects/{name}/run").json()
        if state["status"] != "starting":
            return state
        time.sleep(1)
    return state


@needs_docker
def test_a_command_line_program_runs_in_a_terminal(client, deployed):
    (deployed.root / "src" / "main.py").write_text(
        "import sys\n"
        "if sys.argv[1:] == ['--help']:\n"
        "    print('usage: library [--help]')\n"
        "else:\n"
        "    print('hello ' + input('Your name? '))\n"
    )
    docker = deployed.root / "deploy" / "Dockerfile"
    docker.write_text(docker.read_text().replace('CMD ["python"', 'ENTRYPOINT ["python"'))
    compose = deployed.root / "deploy" / "docker-compose.yml"
    compose.write_text(compose.read_text().replace("http:8000:/books", "run:--help"))
    assert client.post("/api/projects/library/run/start", json={}).status_code == 202
    state = _wait_until_started(client)
    try:
        assert state["status"] == "running", state
        assert state["terminals"] == ["app-server"] and state["endpoints"] == []
        url = "/api/projects/library/run/terminal?service_name=app-server&args=--help"
        with client.websocket_connect(url, headers=LOCAL) as ws:
            text = ""
            while "exit code" not in text:
                text += ws.receive_text()
        assert "usage: library" in text and "exit code 0" in text
        with client.websocket_connect(
            "/api/projects/library/run/terminal?service_name=app-server", headers=LOCAL
        ) as ws:
            ws.send_text("World\n")
            text = ""
            while "exit code" not in text:
                text += ws.receive_text()
        assert "hello World" in text
    finally:
        client.post("/api/projects/library/run/stop")
    assert client.get("/api/projects/library/run").json()["status"] == "stopped"


def test_a_run_started_while_leftovers_are_removed_waits_for_it(deployed, monkeypatch):
    """Seen live: the API restarted, the run started at once had its leftover's compose
    name, and the cleanup removed the new run's files while it was being prepared."""
    order = []
    release = threading.Event()

    def remove_run(name):
        release.wait(5)
        order.append("leftover removed")

    def run_up(*args, **kwargs):
        order.append("run started")
        return {"ok": False, "error": "stopped here", "log": ""}

    monkeypatch.setattr(sandbox, "run_leftovers", lambda: ["se-run-old"])
    monkeypatch.setattr(sandbox, "remove_run", remove_run)
    monkeypatch.setattr(sandbox, "run_up", run_up)
    runs.begin_removing_leftovers()
    threading.Thread(target=runs.remove_leftovers, daemon=True).start()
    runs.start(deployed)
    time.sleep(0.3)
    assert order == []  # the run waits
    release.set()
    for _ in range(50):
        if runs.state(deployed)["status"] == "failed":
            break
        time.sleep(0.1)
    assert order == ["leftover removed", "run started"]


def test_stop_while_it_builds_takes_it_down_once_the_build_is_over(deployed, monkeypatch):
    """Found in the review of PR #2: Stop during "Building and starting it in Docker" took
    down what existed then; what compose started afterwards kept running, untracked."""
    order = []
    built = threading.Event()

    def run_up(*args, **kwargs):
        built.wait(5)
        order.append("built")
        return {"ok": True, "project": "se-run-x", "command": [], "endpoints": []}

    monkeypatch.setattr(sandbox, "run_up", run_up)
    mine = Path(deployed.root).resolve()  # an earlier test's run is stopped too
    monkeypatch.setattr(
        sandbox, "run_down", lambda root: Path(root).resolve() == mine and order.append("down")
    )
    runs.start(deployed)
    assert runs.stop(deployed)
    assert runs.state(deployed)["status"] == "stopping"
    with pytest.raises(sandbox.SandboxError, match="already starting or stopping"):
        runs.start(deployed)  # not again before the first one is gone
    built.set()
    for _ in range(50):
        if runs.state(deployed)["status"] == "stopped":
            break
        time.sleep(0.1)
    assert order == ["down", "built", "down"]  # taken down again after the build
    assert runs.current(deployed) is None


# ---------------------------------------------------------------- when it counts as running


def _said(stdout="", error=""):
    return sandbox._Output(0, stdout.encode(), error.encode())


def _gateway_says(monkeypatch, logs, running="true"):
    """A gateway whose log grows with each look at it."""
    looks = iter(logs)
    seen = [""]

    def docker(*args, **kwargs):
        if args[0] == "inspect":
            return _said(running + "\n")
        if args[0] == "logs":
            seen[0] = next(looks, seen[0])
            return _said(seen[0])
        return _said()

    monkeypatch.setattr(sandbox, "_docker", docker)


def test_a_run_waits_until_its_gateway_listens(monkeypatch):
    """Found in CI: "Connection reset by peer" on the first request after "running", because
    `docker run -d` returns before the gateway listens."""
    _gateway_says(monkeypatch, ["", "", 'SE_EVENT {"path": "/ready"}\n', "ready\n"])
    assert sandbox._gateway_is_ready("se-run-x", 5)
    _gateway_says(monkeypatch, ["Traceback …\n"])
    assert not sandbox._gateway_is_ready("se-run-x", 0.3)  # never ready
    _gateway_says(monkeypatch, ["ready\n"], running="false")
    assert not sandbox._gateway_is_ready("se-run-x", 5)  # it ended, or Stop removed it


def test_a_gateway_that_never_listens_is_a_failed_run_with_its_log(deployed, monkeypatch):
    down = []

    def docker(*args, **kwargs):
        return _said(error="bind: address in use")

    monkeypatch.setattr(sandbox, "require_docker", lambda: None)
    monkeypatch.setattr(sandbox, "_prepare_compose", lambda f, n, s: (n, f, ["compose"]))
    monkeypatch.setattr(sandbox, "_docker", docker)
    monkeypatch.setattr(sandbox, "run_down", lambda root: down.append(root))
    monkeypatch.setattr(sandbox, "_gateway_is_ready", lambda name, timeout: False)
    result = sandbox.run_up(deployed.root, [("app-server", 8000)])
    assert not result["ok"] and "didn't get ready" in result["error"]
    assert "address in use" in result["log"] and len(down) == 1


def test_a_slow_service_is_waited_for_and_a_silent_one_is_named():
    late = socket.socket()
    late.bind(("127.0.0.1", 0))  # bound, but not listening yet
    silent = socket.socket()
    silent.bind(("127.0.0.1", 0))
    ports = [s.getsockname()[1] for s in (late, silent)]
    threading.Timer(0.8, late.listen).start()

    def ask(limit, *targets):
        done = subprocess.run(
            [sys.executable, "-c", sandbox._LISTENING_PROGRAM, str(limit), *targets],
            capture_output=True, text=True, timeout=30,
        )  # fmt: skip
        return json.loads(done.stdout)

    try:
        late_target, silent_target = (f"127.0.0.1:{p}" for p in ports)
        assert ask(10, late_target) == []
        assert ask(1, late_target, silent_target) == [silent_target]
    finally:
        late.close()
        silent.close()


def test_a_silent_service_is_shown_while_the_run_stays_open(deployed, monkeypatch):
    up = {"ok": True, "project": "se-run-x", "command": [], "silent": ["app-server:8000"],
          "endpoints": [{"service": "app-server", "port": 8000, "local_port": 5}]}  # fmt: skip
    monkeypatch.setattr(sandbox, "run_up", lambda *args, **kwargs: up)
    monkeypatch.setattr(sandbox, "run_down", lambda root: None)
    monkeypatch.setattr(sandbox, "service_report", lambda root, project=None: {})
    runs.start(deployed)
    try:
        for _ in range(50):
            state = runs.state(deployed)
            if state["status"] == "running" and state["endpoints"]:
                break
            time.sleep(0.1)
        assert state["silent"] == ["app-server:8000"] and state["endpoints"]
        assert state["listen_seconds"] == sandbox.LISTEN_TIMEOUT  # what the note says
    finally:
        runs.stop(deployed)


@needs_docker
def test_the_first_request_to_a_slow_service_is_answered(deployed, monkeypatch):
    dockerfile = deployed.root / "deploy" / "Dockerfile"
    command = 'CMD ["python", "src/main.py"]'
    assert command in dockerfile.read_text()
    slow = 'CMD ["sh", "-c", "sleep 4; exec python src/main.py"]'
    dockerfile.write_text(dockerfile.read_text().replace(command, slow))
    try:
        result = sandbox.run_up(deployed.root, [("app-server", 8000)])
        assert result["ok"] and result["silent"] == [], result
        url = f"http://127.0.0.1:{result['endpoints'][0]['local_port']}/books"
        with urllib.request.urlopen(url, timeout=10) as page:  # at once, no retry
            assert page.status == 200
        # The gateway records the request after answering it: give the line a moment.
        for _ in range(20):
            log = sandbox._docker("logs", sandbox._gateway(result["project"]), timeout=15).stdout
            if "SE_EVENT" in log:
                break
            time.sleep(0.25)
        assert log.count("SE_EVENT") == 1  # the wait itself isn't recorded
        sandbox.run_down(deployed.root)
        dockerfile.write_text(dockerfile.read_text().replace(slow, 'CMD ["sleep", "300"]'))
        monkeypatch.setattr(sandbox, "LISTEN_TIMEOUT", 3)
        assert sandbox.run_up(deployed.root, [("app-server", 8000)])["silent"] == [
            "app-server:8000"
        ]
    finally:
        sandbox.run_down(deployed.root)
