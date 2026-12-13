"""Recorded sessions (step 27): the gateway records what the developer does in the running
software, and a bug report or change request can point at it ("@S3#10-14")."""

import asyncio
import base64
import json
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from app.agents import consistency
from app.core import change as plans
from app.core.workspace import Workspace
from app.services import sessions
from app.tools import sandbox
from tests.api.test_api_projects import answering, create  # noqa: F401 (fixture)
from tests.api.test_api_run import _free_port
from tests.test_consistency import keeper, step
from tests.test_consistency import ws as maintenance  # noqa: F401 (fixture)
from tests.test_llm import managed
from tests.test_llm_openrouter import ScriptedProvider, answer
from tests.test_requirements_agent import MODEL

PAGE = b"<!doctype html><html><head><title>Library</title></head><body>Books</body></html>"


class App(BaseHTTPRequestHandler):
    """A small web app: a page, a JSON API that fails on purpose, a chunked page."""

    def do_GET(self):
        if self.path == "/chunked":
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            for part in (PAGE[:30], PAGE[30:]):
                self.wfile.write(f"{len(part):x}\r\n".encode() + part + b"\r\n")
            self.wfile.write(b"0\r\n\r\n")
            return
        if self.path == "/":
            body, kind = PAGE, "text/html"
        else:
            body, kind = b'{"books": []}', "application/json"
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Security-Policy", "script-src 'none'")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        self.rfile.read(length)
        body = b'{"detail": "the book is on loan"}'
        self.send_response(409)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def gateway():
    """The gateway's program, run here (not in Docker) in front of the small app."""
    server = HTTPServer(("127.0.0.1", 0), App)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    listen = _free_port()
    recorder = base64.b64encode(b"/* recorder */").decode()
    process = subprocess.Popen(
        [sys.executable, "-c", sandbox._GATEWAY_PROGRAM, "--recorder", recorder,
         f"{listen}=127.0.0.1:{server.server_port}"],
        stdout=subprocess.PIPE, text=True,
    )  # fmt: skip
    assert process.stdout.readline().strip() == "ready"
    lines: list[dict] = []

    def read():
        for line in process.stdout:
            if line.startswith("SE_EVENT "):
                lines.append(json.loads(line[len("SE_EVENT ") :]))

    threading.Thread(target=read, daemon=True).start()

    def events(count):
        deadline = time.time() + 5
        while len(lines) < count and time.time() < deadline:
            time.sleep(0.02)
        return lines

    yield f"http://127.0.0.1:{listen}", events
    process.kill()
    server.shutdown()


def fetch(url, data=None, headers=None):
    request = urllib.request.Request(url, data=data, headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, dict(response.headers), response.read()
    except urllib.error.HTTPError as error:
        return error.code, dict(error.headers), error.read()


# ---------------------------------------------------------------- the gateway


def test_pages_get_the_recorder_and_lose_their_csp(gateway):
    url, _ = gateway
    status, headers, body = fetch(url + "/", headers={"Accept": "text/html"})
    assert status == 200
    assert body.startswith(b'<!doctype html><html><head><script src="/__se_env__/recorder.js"')
    assert int(headers["Content-Length"]) == len(body)
    assert "Content-Security-Policy" not in headers  # it would block the recorder
    status, _, chunked = fetch(url + "/chunked", headers={"Sec-Fetch-Dest": "iframe"})
    assert status == 200 and b"__se_env__/recorder.js" in chunked and chunked.endswith(b"</html>")
    assert fetch(url + "/__se_env__/recorder.js")[2] == b"/* recorder */"
    _, _, api = fetch(url + "/api/books")
    assert api == b'{"books": []}'  # anything else passes unchanged
    # Seen live: a Flask API answers text/html; its answers to fetch() stay untouched.
    for asked in ({"Sec-Fetch-Dest": "empty", "Accept": "text/html"}, {"Accept": "*/*"}):
        assert fetch(url + "/", headers=asked)[2] == PAGE


def test_every_request_is_logged_with_masked_bodies(gateway):
    url, events = gateway
    status, _, _ = fetch(
        url + "/loans",
        data=json.dumps({"book": "B-1", "password": "hunter2"}).encode(),
        headers={"Content-Type": "application/json"},
    )
    assert status == 409
    (event,) = events(1)
    assert event["source"] == "http" and event["method"] == "POST" and event["path"] == "/loans"
    assert event["status"] == 409 and event["ms"] >= 0
    assert json.loads(event["request"]) == {"book": "B-1", "password": "•••"}
    assert "on loan" in event["response"]
    assert "hunter2" not in json.dumps(event)


def test_the_pages_events_come_back_through_the_gateway(gateway):
    url, events = gateway
    sent = [{"kind": "click", "target": 'button "Lend"', "page": "/"},
            {"kind": "input", "target": "field", "api_key": "secret!", "value": "x"}]  # fmt: skip
    status, _, _ = fetch(url + "/__se_env__/events", data=json.dumps(sent).encode(),
                         headers={"Content-Type": "application/json"})  # fmt: skip
    assert status == 204
    found = events(2)
    assert [e["kind"] for e in found] == ["click", "input"]
    assert all(e["source"] == "page" for e in found)
    assert found[1]["api_key"] == "•••"
    fetch(url + "/__se_env__/events", data=b"not json")  # ignored, nothing breaks
    assert fetch(url + "/__se_env__/nothing")[0] == 404


def test_a_service_that_does_not_answer_is_a_502(tmp_path):
    listen, closed = _free_port(), _free_port()
    process = subprocess.Popen(
        [sys.executable, "-c", sandbox._GATEWAY_PROGRAM, f"{listen}=127.0.0.1:{closed}"],
        stdout=subprocess.PIPE, text=True,
    )  # fmt: skip
    try:
        assert process.stdout.readline().strip() == "ready"
        assert fetch(f"http://127.0.0.1:{listen}/")[0] == 502
        line = process.stdout.readline()
        assert line.startswith("SE_EVENT ") and '"status": 502' in line
    finally:
        process.kill()


def test_the_gateway_gets_the_recorder_only_when_recording():
    args = sandbox.gateway_arguments("se-run-abc", [("web", 8000)])
    index = args.index("--recorder")
    assert base64.b64decode(args[index + 1]) == sandbox._RECORDER
    quiet = sandbox.gateway_arguments("se-run-abc", [("web", 8000)], record=False)
    assert "--recorder" not in quiet


# ---------------------------------------------------------------- the sessions


@pytest.fixture
def ws():
    return Workspace.create("recorded")


def recorded(ws, events, number="S1"):
    recorder = sessions.Recorder(ws, number)
    for event in events:
        recorder.add(event)
    recorder.stop()
    return recorder


T = 1_700_000_000.0
BUG = [
    {"source": "page", "kind": "page", "page": "/", "title": "Library", "time": T},
    {"source": "page", "kind": "input", "page": "/", "target": 'field "Member"', "value": "M-7",
     "time": T + 1},
    {"source": "page", "kind": "input", "page": "/", "target": 'field "Password" #password',
     "value": "hunter2", "time": T + 2},
    {"source": "page", "kind": "click", "page": "/", "target": 'button "Lend"', "time": T + 3},
    {"source": "http", "service": "web", "method": "POST", "path": "/loans", "status": 500,
     "request": '{"book": "B-1"}', "response": "Internal Server Error", "ms": 12, "time": T + 3.1},
    {"source": "log", "service": "web", "line": "Traceback (most recent call last):",
     "time": T + 3.2},
    {"source": "log", "service": "web", "line": "    ^^^^^^^^^^", "time": T + 3.3},
    {"source": "log", "service": "web", "line": "much later", "time": T + 60},
]  # fmt: skip


def test_steps_are_numbered_problems_flagged_and_secrets_masked(ws):
    recorder = recorded(ws, BUG)
    assert recorder.steps == 5 and recorder.problems == 1
    items = sessions.events(ws, "S1")
    assert [e.get("n") for e in items] == [1, 2, 3, 4, 5, None, None, None]
    assert items[2]["value"] == "•••"  # the field looks like a password
    assert items[4]["problem"] and items[5]["problem"] and not items[7].get("problem")
    assert "hunter2" not in (ws.root / ".proposals/runs/S1/events.jsonl").read_text()
    assert sessions.listing(ws) == [
        {"id": "S1", "started": items and sessions._info(ws.root / ".proposals/runs/S1")["started"],
         "ended": sessions._info(ws.root / ".proposals/runs/S1")["ended"], "by": None, "steps": 5,
         "problems": 1}
    ]  # fmt: skip


def test_the_sessions_folder_is_not_a_proposal(ws):
    """Seen live: .proposals/runs was listed as a proposal and the overview failed."""
    recorded(ws, BUG)
    assert ws.list_proposals() == []
    proposal = ws.start_proposal("Something")
    assert [p.id for p in ws.list_proposals()] == [proposal.id]


def test_a_paused_recorder_records_nothing(ws):
    recorder = sessions.Recorder(ws, "S1")
    recorder.paused = True
    assert recorder.add(BUG[0]) is None
    recorder.paused = False
    assert recorder.add(BUG[0])["n"] == 1


def test_steps_are_numbered_in_the_order_they_happened(ws):
    """Seen live: the form's POST reached the gateway before the page's batch with the
    click that sent it, so the POST came first."""
    recorder = sessions.Recorder(ws, "S1")
    now = time.time()
    recorder.add({"source": "http", "method": "POST", "path": "/loans", "status": 500,
                  "time": now - 0.2})  # fmt: skip
    recorder.add({"source": "page", "kind": "click", "page": "/", "target": 'button "Borrow"',
                  "time": now - 0.3})  # fmt: skip
    assert recorder.steps == 0  # held for late arrivals
    recorder.stop()  # writes what's held
    assert [e["n"] for e in sessions.events(ws, "S1")] == [1, 2]
    assert [e.get("kind", "http") for e in sessions.events(ws, "S1")] == ["click", "http"]


def test_secrets_in_log_lines_are_masked_too():
    masked = sessions.mask({"source": "log", "line": 'login ok token=abc123 "api_key": "xyz"'})
    assert "abc123" not in masked["line"] and "xyz" not in masked["line"]
    assert "token=•••" in masked["line"]


def test_short_password_names_and_whole_credentials_are_masked():
    """Found in the review of PR #2: pwd/pw/pin were masked in the page but not in the
    gateway or here, and "Authorization: Bearer <token>" lost only the word "Bearer"."""
    from app.tools import gateway_proxy

    form = "application/x-www-form-urlencoded"
    logged = gateway_proxy.body_for_log(b"user=karla&pwd=hunter2&pw=x1&pin=1234&otp=99", form)
    assert logged == "user=karla&pwd=•••&pw=•••&pin=•••&otp=•••"
    sent = gateway_proxy.body_for_log(b'{"user_pw": "x1", "spinner": 3}', "application/json")
    assert json.loads(sent) == {"user_pw": "•••", "spinner": 3}
    line = sessions.mask({"source": "log", "line": "authorization: Bearer eyJhbGciOi.abc.def ok"})
    assert line["line"] == "authorization: ••• ok"
    cookie = sessions.mask({"source": "log", "line": "Cookie: theme=dark; sid=s3cr3t"})
    assert "s3cr3t" not in cookie["line"]
    typed = sessions.mask({"source": "page", "kind": "input", "target": "field [name=pwd]",
                           "value": "hunter2"})  # fmt: skip
    assert typed["value"] == "•••"


def test_the_page_the_gateway_and_the_sessions_mask_the_same_names():
    import re
    from pathlib import Path

    from app.tools import gateway_proxy

    script = (Path(gateway_proxy.__file__).with_name("recorder.js")).read_text()
    in_page = re.search(r"var SECRET = /(.+)/i", script).group(1)
    assert in_page == gateway_proxy.SECRET_WORDS == sessions.SECRET.pattern


def test_a_transcript_has_the_steps_and_the_logs_of_that_time(ws):
    recorded(ws, BUG)
    text = sessions.transcript(ws, "S1", 4, 5)
    assert text.startswith("Recorded session S1, steps 4–5")
    assert '#4 on /: clicked button "Lend"' in text
    failed = '#5 [problem] POST /loans → 500 (12 ms); sent: {"book": "B-1"}; answer: Internal'
    assert failed in text
    assert "log of web: Traceback" in text and "^^^" not in text
    assert "much later" not in text and "M-7" not in text  # other steps, other times
    assert "#2 on /: entered 'M-7'" in sessions.transcript(ws, "S1")
    assert "no such steps" in sessions.transcript(ws, "S1", 40, 41)
    with pytest.raises(KeyError):
        sessions.transcript(ws, "S9")
    with pytest.raises(KeyError):
        sessions.events(ws, "../../etc")


def test_a_reference_in_a_message_brings_its_transcript(ws):
    recorded(ws, BUG)
    text, found = sessions.expand(ws, "Lending fails: @S1#4–5, and see @S7")
    assert found == ["@S1#4–5", "@S7"]
    assert text.startswith("Lending fails: @S1#4–5, and see @S7\n\nRecorded session S1, steps 4–5")
    assert "(Recorded session S7 doesn't exist anymore.)" in text
    assert sessions.recorded_part(text).startswith("Recorded session S1")
    mail = "No reference, mail me@S1.com"
    assert sessions.expand(ws, mail) == (mail, [])
    assert sessions.recorded_part("No reference") is None


def test_a_bare_reference_brings_only_the_last_steps(ws):
    """Karla's KS5: "@S1" alone pulled all 431 recorded steps into the prompt."""
    clicks = [
        {"source": "page", "kind": "click", "page": "/", "target": f'button "Cell {n}"',
         "time": T + n}
        for n in range(sessions.BARE_STEPS + 5)
    ]  # fmt: skip
    recorded(ws, clicks)
    text, _ = sessions.expand(ws, "The board is stuck: @S1")
    part = sessions.recorded_part(text)
    assert part.startswith(
        f"Recorded session S1, steps 6–{sessions.BARE_STEPS + 5} (from 2023-11-14 22:13:25 UTC), "
        f"what the developer did while using the running software (it has "
        f"{sessions.BARE_STEPS + 5} steps; these are the last {sessions.BARE_STEPS}: if the "
        "problem started earlier, ask the developer to point at its steps, e.g. @S1#1-20):"
    )
    assert "#5 " not in part and f"#{sessions.BARE_STEPS + 5} " in part
    pointed, _ = sessions.expand(ws, "The board is stuck: @S1#1-3")
    assert "#1 " in pointed and "these are the last" not in pointed
    # Shown in the UI (no reader), a session is shown whole.
    assert "#1 " in sessions.transcript(ws, "S1")


def test_a_session_reads_the_logs_from_its_own_start_in_utc(ws, monkeypatch):
    zurich = timezone(timedelta(hours=1))
    assert sessions.log_time(datetime(2026, 12, 11, 11, 38, 47, 123456, tzinfo=zurich)) == (
        "2026-12-11T10:38:47.123456Z"
    )
    commands = []
    monkeypatch.setattr(sessions.Recorder, "follow", lambda self, command, parse: None)
    monkeypatch.setattr(sandbox, "docker_command", lambda *args: commands.append(args) or [])
    monkeypatch.setattr(sandbox, "container_of", lambda project, service: f"{project}-{service}")
    sessions.start(ws, "se-run-x", ["web"]).stop()
    assert [c[:2] for c in commands] == [("logs", "-f"), ("logs", "-f")]
    assert all(c[3].endswith("Z") and c[2] == "--since" for c in commands)


def test_only_the_last_sessions_are_kept(ws, monkeypatch):
    monkeypatch.setattr(sessions, "KEEP", 2)
    monkeypatch.setattr(sessions.Recorder, "follow", lambda self, command, parse: None)
    monkeypatch.setattr(sandbox, "container_of", lambda project, service: None)
    for _ in range(3):
        sessions.start(ws, "se-run-x", []).stop()
    assert [s["id"] for s in sessions.listing(ws)] == ["S3", "S2"]


# ---------------------------------------------------------------- bug reports


def test_a_bug_report_with_a_recording_tells_the_tests_step_what_happened(
    maintenance,  # noqa: F811
    tmp_path,
):
    recorded(maintenance, BUG)
    message, _ = sessions.expand(maintenance, "Lending a book fails: @S1#4-5")
    fake = ScriptedProvider({MODEL: [answer(keeper("bug_report", [step("tests"), step("code")]))]})
    asyncio.run(consistency.plan_change(maintenance, lambda t: None, message,
                                        provider=managed(fake, tmp_path)))  # fmt: skip
    steps = {s["artefact"]: s for s in plans.load(maintenance)["steps"]}
    assert "repeats these steps and fails the same way" in steps["tests"]["instruction"]
    assert "#5 [problem] POST /loans → 500" in steps["tests"]["instruction"]
    assert "Recorded session" not in steps["code"]["instruction"]


# ---------------------------------------------------------------- the API


def test_sessions_are_listed_shown_and_deleted(client):
    create(client)
    ws = Workspace.open("demo")
    recorded(ws, BUG)
    assert [s["id"] for s in client.get("/api/projects/demo/sessions").json()] == ["S1"]
    shown = client.get("/api/projects/demo/sessions/S1").json()
    assert shown["events"][3]["text"] == 'on /: clicked button "Lend"'
    assert shown["events"][5]["text"] is None  # a log line
    problems = client.get("/api/projects/demo/sessions/S1", params={"problems_only": True}).json()
    assert [e.get("n") for e in problems["events"]] == [5, None]  # the 500 and the traceback
    text = client.get("/api/projects/demo/sessions/S1/transcript", params={"first": 4, "last": 4})
    assert text.json()["text"].startswith("Recorded session S1, step 4")
    assert client.get("/api/projects/demo/sessions/S2").status_code == 404
    assert client.delete("/api/projects/demo/sessions/S1").status_code == 200
    assert client.get("/api/projects/demo/sessions").json() == []
    assert client.post("/api/projects/demo/run/recording", json={"paused": True}).status_code == 409


def test_the_chat_keeps_the_reference_and_the_agents_get_the_transcript(client, answering):  # noqa: F811
    create(client)
    recorded(Workspace.open("demo"), BUG)
    sent = client.post(
        "/api/projects/demo/chat",
        json={"text": "It fails: @S1#4-5", "view": "code"},
    )
    assert sent.status_code == 202
    from tests.api.conftest import wait

    wait(client, "demo")
    message, context = answering[0]
    assert message.startswith("It fails: @S1#4-5\n\nRecorded session S1, steps 4–5")
    assert context["sessions"] == ["@S1#4-5"]
    chat = client.get("/api/projects/demo/chat").json()
    assert chat[0]["text"] == "It fails: @S1#4-5"  # the developer's words, as written


# ---------------------------------------------------------------- a real run (Docker)

from tests.api.test_api_run import _wait_until_started  # noqa: E402
from tests.test_devops import with_deployment  # noqa: E402
from tests.test_sandbox import needs_docker  # noqa: E402


def _steps(client, seconds=20):
    for _ in range(seconds * 4):
        found = client.get("/api/projects/library/sessions").json()
        if found and found[0]["steps"] >= 4:
            break
        time.sleep(0.25)
    return client.get(f"/api/projects/library/sessions/{found[0]['id']}").json()["events"]


@needs_docker
def test_a_run_records_what_the_developer_does(client, monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    with_deployment()
    assert client.post("/api/projects/library/run/start", json={}).status_code == 202
    state = _wait_until_started(client)
    try:
        assert state["status"] == "running", state
        assert state["recording"]["session"] == "S1" and not state["recording"]["paused"]
        base = state["endpoints"][0]["url"].split("/books")[0]
        assert fetch(base + "/books")[0] == 200
        assert fetch(base + "/no-such-page")[0] == 404
        clicked = [{"kind": "click", "target": 'button "Lend"', "page": "/books"}]
        fetch(base + "/__se_env__/events", data=json.dumps(clicked).encode(),
              headers={"Content-Type": "application/json"})  # fmt: skip
        events = _steps(client)
        texts = [e["text"] for e in events if e.get("n")]
        assert any(t.startswith("GET /books → 200") for t in texts), texts
        assert any(t.startswith("GET /no-such-page → 404") for t in texts), texts
        assert 'on /books: clicked button "Lend"' in texts
        assert any(e.get("problem") for e in events if e.get("n"))
        assert client.post("/api/projects/library/run/recording", json={"paused": True}).json()
        fetch(base + "/books?while=paused")
        time.sleep(1.5)
        after = client.get("/api/projects/library/sessions/S1").json()["events"]
        assert not any("paused" in (e.get("text") or "") for e in after)
    finally:
        client.post("/api/projects/library/run/stop")
    (session,) = client.get("/api/projects/library/sessions").json()
    assert session["ended"] is not None


def test_the_browsers_own_icon_requests_are_not_problems():
    """Found in the end-to-end check of the new UI: all 5 problems of a session were the
    browser asking for /favicon.ico."""
    for path in ("/favicon.ico", "/apple-touch-icon.png", "/apple-touch-icon-precomposed.png"):
        assert not sessions.is_problem(
            {"source": "http", "method": "GET", "path": path, "status": 404}
        )
    assert sessions.is_problem(
        {"source": "http", "method": "GET", "path": "/books/7", "status": 404}
    )
    assert sessions.is_problem(
        {"source": "http", "method": "GET", "path": "/favicon.ico", "status": 500}
    )
