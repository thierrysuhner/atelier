"""Step 39: the Explorer, an agent that tries to break the running app.

The browser's commands against a small fixture app (Docker), the findings our code sees by
itself, the step and time limits, a finding's recorded steps, and one exploration with the
real model, replayed from recorded answers (Docker: the real browser and the fixture app).

To re-record (a few cents):
    LLM_CACHE_MODE=record pytest tests/test_explorer.py -m docker -k with_the_model
"""

import asyncio
import re
import subprocess
from pathlib import Path

import pytest

from app.agents import explorer
from app.agents.explorer import Finding, _automatic, _Exploration, describe_page, refer
from app.core.schemas import DesignModel, RequirementsDoc
from app.core.workspace import Workspace
from app.tools import sandbox
from tests.test_sandbox import needs_docker

APP = (Path(__file__).parent / "fixtures" / "explorer_app" / "app.py").read_text()

REQUIREMENTS = RequirementsDoc.model_validate({
    "project": "tasks",
    "initial_description": "A small task list.",
    "requirements": [{
        "id": "REQ-001", "title": "Create a task", "type": "functional", "priority": "must",
        "description": "A user creates a task with a title and a status.",
        "acceptance_criteria": [
            {"id": "REQ-001-AC1", "text": "Given a title of 1 to 20 characters and a status of "
             "'to do', 'in progress' or 'done', when the user submits the form, then the task "
             "is shown in the list with that status."},
            {"id": "REQ-001-AC2", "text": "Given a status that isn't 'to do', 'in progress' or "
             "'done', when a task is created with it, then it is refused and nothing is saved."},
        ],
    }],
})  # fmt: skip
DESIGN = DesignModel.model_validate({
    "tech_stack": {"language": "python"},
    "actors": [{"id": "A-user", "name": "User"}],
    "use_cases": [{"id": "UC-01", "name": "Create a task", "actors": ["A-user"],
                   "requirement_ids": ["REQ-001"]}],
})  # fmt: skip

PAGE = {
    "url": "/", "status": 200, "title": "Tasks", "text": "Tasks\nWrite (DONE)",
    "forms": [{"action": "/tasks", "method": "POST", "buttons": ["Create"], "fields": [
        {"tag": "input", "name": "title", "label": "Title", "type": "text", "maxlength": "20"},
        {"tag": "select", "name": "status", "label": "Status", "type": "select-one",
         "options": [{"value": "TO_DO", "text": "to do"}, {"value": "DONE", "text": "done"}]},
        {"tag": "input", "name": "csrf", "type": "hidden", "value": "abc", "hidden": True},
    ]}],
    "links": [{"text": "Broken page", "href": "/broken"}], "buttons": [], "problems": [],
}  # fmt: skip


class FakeBrowser:
    """Answers like the driver; each command gets the next scripted answer."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.commands = []

    def call(self, command):
        self.commands.append(command)
        return self.answers.pop(0) if self.answers else {"problems": []}


def state(browser=None, **kwargs) -> _Exploration:
    found = _Exploration(browser or FakeBrowser(), deadline=10**12, **kwargs)
    found.use_case, found.criteria = "UC-01", {"REQ-001-AC2": "a status that isn't known"}
    return found


def tool(found: _Exploration, name: str):
    return next(t for t in explorer._tools(found) if t.name == name)


def invoke(found: _Exploration, name: str, **arguments) -> str:
    import json

    from agents.tool_context import ToolContext

    context = ToolContext(context=None, tool_name=name, tool_call_id="1",
                          tool_arguments=json.dumps(arguments))  # fmt: skip
    return asyncio.run(tool(found, name).on_invoke_tool(context, json.dumps(arguments)))


# ---------------------------------------------------------------- what the model reads


def test_a_page_is_shown_with_its_forms_limits_and_options():
    text = describe_page(PAGE)
    assert text.startswith("PAGE / → 200 Tasks")
    assert "Title [title: text, maxlength 20]" in text
    assert 'options: TO_DO "to do" | DONE "done"' in text
    assert "(hidden) csrf=abc" in text and "buttons: Create" in text
    assert "LINKS: Broken page → /broken" in text


# ---------------------------------------------------------------- findings our code sees


def test_a_server_error_and_a_page_error_are_findings_without_the_model():
    found = state()
    found.actions = [(1.0, 1.5, "opened /"), (2.0, 2.5, "clicked Create")]
    titles = _automatic(found, [
        {"kind": "server-error", "status": 500, "method": "POST", "url": "/tasks?x=1"},
        {"kind": "console-error", "message": "Failed to load resource: the server responded "
         "with a status of 500"},
        {"kind": "page-error", "message": "missing is not defined"},
    ])  # fmt: skip
    assert titles == ["POST /tasks answered 500", "An error in the page: missing is not defined"]
    first = found.findings[0]
    assert (first.id, first.kind, first.use_case) == ("F1", "server-error", "UC-01")
    assert first.steps == ["opened /", "clicked Create"] and (first.started, first.ended) == (
        1,
        2.5,
    )
    # The same failure again isn't a second finding.
    assert _automatic(found, [{"kind": "server-error", "status": 500, "method": "POST",
                               "url": "/tasks"}]) == []  # fmt: skip


def test_a_404_in_the_console_is_no_finding():
    found = state()
    found.actions = [(1.0, 1.5, "opened /tasks")]
    assert _automatic(found, [{"kind": "console-error", "message": "Failed to load resource: "
                               "the server responded with a status of 404"}]) == []  # fmt: skip


def test_a_request_the_browser_cut_off_is_no_finding():
    """Karla's KS9: a poll cut off by a page change was reported as a failed request."""
    found = state()
    found.actions = [(1.0, 1.5, "opened /")]
    assert _automatic(found, [
        {"kind": "request-failed", "url": "/api/scoreboard", "message": "net::ERR_ABORTED"},
        {"kind": "request-failed", "url": "/api/scoreboard", "message": "NS_BINDING_ABORTED"},
    ]) == []  # fmt: skip
    refused = {"kind": "request-failed", "url": "/api/x", "message": "net::ERR_CONNECTION_REFUSED"}
    assert _automatic(found, [refused]) == ["A request failed: /api/x net::ERR_CONNECTION_REFUSED"]


def test_the_next_run_starts_with_the_use_cases_the_last_one_left(monkeypatch):
    """Karla's KS9: it stopped after 8 of 14 use cases, and each run began with the same 8."""
    from app.tools.example import example_design

    design = example_design()
    ids = [u.id for u in design.use_cases]
    monkeypatch.setattr(explorer, "MAX_USE_CASES", 2)
    assert explorer.next_use_cases(design, None) == ids[:2]
    assert explorer.next_use_cases(design, {"use_cases": ids[:2]}) == ids[2:4]
    assert explorer.next_use_cases(design, {"use_cases": ids[1:]}) == [ids[0], ids[1]]


def test_an_unknown_option_that_is_taken_is_a_finding_without_the_model():
    edit = {**PAGE, "url": "/tasks/7/edit", "forms": [{**PAGE["forms"][0],
            "action": "/tasks/7?next=list"}]}  # fmt: skip
    browser = FakeBrowser(edit, {"status": 303, "type": "text/html", "location": "/",
                                 "problems": []},
                          {"status": 400, "type": "text/html", "problems": []})  # fmt: skip
    found = state(browser)
    invoke(found, "open", path="/tasks/7/edit")
    assert found.options == {("/tasks/{id}", "status"): ["TO_DO", "DONE"]}
    text = invoke(
        found,
        "http",
        method="POST",
        path="/tasks/12",
        form=[{"name": "title", "value": "x"}, {"name": "status", "value": "BLOCKED"}],
    )
    title = ("POST /tasks/{id} took status=BLOCKED, which isn't one of its options (TO_DO, "
             "DONE), and answered 303")  # fmt: skip
    assert f"FOUND BY OUR CODE (already reported): {title}" in text
    (finding,) = found.findings
    assert (finding.kind, finding.title) == ("unknown-option", title)
    assert finding.steps == ["opened /tasks/7/edit", "sent POST /tasks/12 with title=x&status="
                             "BLOCKED"]  # fmt: skip
    # Refused (an answer of 400 or more) is right: no finding.
    other = state(FakeBrowser({"status": 400, "type": "text/html", "problems": []}))
    other.options = dict(found.options)
    invoke(other, "http", method="PUT", path="/tasks/3", json_body='{"status": "NOPE"}')
    assert other.findings == []


def test_a_form_action_is_known_by_its_path_without_ids():
    assert explorer.action_path("/tasks/7/edit?x=1") == "/tasks/{id}/edit"
    assert explorer.action_path("/tasks/3f2a9c1e-77aa-4b0e-9d11-0c5e2b7a8f00") == "/tasks/{id}"
    assert explorer.action_path("/tasks/") == "/tasks" and explorer.action_path("/") == "/"


def test_read_page_looks_for_a_text_in_the_whole_page():
    long_page = {**PAGE, "text": "x" * 2000, "text_length": 9000,
                 "matches": ["Write it (DONE)"]}  # fmt: skip
    browser = FakeBrowser(long_page)
    found = state(browser)
    text = invoke(found, "read_page", find="Write")
    assert browser.commands == [{"do": "read_page", "find": "Write"}]
    assert "read_page with find searches all of it" in text
    assert "FOUND ON THE PAGE: Write it (DONE)" in text
    assert found.actions[0][2] == "looked for 'Write' on the page"


def test_a_finding_points_at_the_steps_since_the_last_one():
    found = state()
    found.actions = [(float(i), i + 0.5, f"step {i}") for i in range(20)]
    found.add_finding(Finding("", "criterion", "first", "UC-01"), "a")
    assert len(found.findings[0].steps) == explorer.WINDOW  # at most the last ones
    found.actions.append((30.0, 30.5, "sent POST /tasks"))
    found.add_finding(Finding("", "criterion", "second", "UC-01"), "b")
    assert found.findings[1].steps == ["sent POST /tasks"]


def test_the_steps_become_a_reference_into_the_recorded_session():
    finding = Finding("F1", "criterion", "Unknown status saved", "UC-01", "REQ-001-AC2",
                      "refused", "saved with NOPE", started=100.0, ended=104.0)  # fmt: skip
    events = [{"n": 1, "time": 90.0}, {"n": 2, "time": 99.8}, {"source": "log", "time": 101.0},
              {"n": 3, "time": 102.0}, {"n": 4, "time": 105.2},
              {"n": 5, "time": 120.0}]  # fmt: skip
    refer([finding], "S4", events)
    assert finding.reference == "@S4#2-4"
    assert finding.bug_report() == (
        "Bug: @S4#2-4 — Unknown status saved (REQ-001-AC2: expected refused; instead saved "
        "with NOPE)"
    )
    assert finding.to_dict()["reference"] == "@S4#2-4"


# ---------------------------------------------------------------- the tools and their limits


def test_a_report_names_a_criterion_of_the_use_case():
    found = state()
    assert "try it first" in invoke(found, "report", criterion_id="REQ-001-AC2", title="x",
                                    expected="refused", actual="saved")  # fmt: skip
    found.actions.append((1.0, 2.0, "sent POST /tasks"))
    refused = invoke(found, "report", criterion_id="REQ-009-AC1", title="x", expected="a",
                     actual="b")  # fmt: skip
    assert "isn't a criterion of this use case (REQ-001-AC2)" in refused
    assert invoke(found, "report", criterion_id="REQ-001-AC2", title="Unknown status saved",
                  expected="refused", actual="saved") == "Reported as F1."  # fmt: skip
    assert invoke(found, "report", criterion_id="REQ-001-AC2", title="unknown status saved",
                  expected="refused", actual="saved") == "Already reported."  # fmt: skip


def test_an_empty_report_is_refused():
    found = state()
    found.actions.append((1.0, 2.0, "sent POST /tasks"))
    refused = invoke(found, "report", criterion_id="REQ-001-AC2", title="N/A", expected="N/A",
                     actual="n/a")  # fmt: skip
    assert refused.startswith("Not reported: title, expected, actual are empty.")
    assert "is empty" in invoke(found, "report", criterion_id="REQ-001-AC2",
                                title="Unknown status saved", expected="refused",
                                actual=" - ")  # fmt: skip
    assert not found.findings


def test_http_is_sent_as_another_visitor_when_asked():
    browser = FakeBrowser({"status": 403, "type": "text/html", "body": "", "problems": []})
    found = state(browser)
    invoke(found, "http", method="POST", path="/decks/7/delete", as_another_visitor=True)
    assert browser.commands == [{"do": "http", "method": "POST", "path": "/decks/7/delete",
                                 "visitor": "other"}]  # fmt: skip
    assert found.actions[0][2] == "sent POST /decks/7/delete as another visitor"


def test_http_sends_a_form_and_shows_the_answer_and_its_redirect():
    browser = FakeBrowser({"status": 303, "type": "text/html", "location": "/", "body": "",
                           "problems": []})  # fmt: skip
    found = state(browser)
    text = invoke(found, "http", method="POST", path="/tasks",
                  form=[{"name": "status", "value": "NOPE"}])  # fmt: skip
    assert browser.commands == [{"do": "http", "method": "POST", "path": "/tasks",
                                 "form": {"status": "NOPE"}}]  # fmt: skip
    # What the app answered is data (step 43): framed, its status and redirect inside.
    assert text.startswith('<untrusted source="the running app"')
    assert "\nANSWER 303 text/html, redirects to /\n</untrusted>" in text
    assert found.actions[0][2] == "sent POST /tasks with status=NOPE"
    assert "isn't valid JSON" in invoke(found, "http", method="POST", path="/t", json_body="{")


def test_the_browser_steps_per_use_case_and_the_time_are_limited(monkeypatch):
    monkeypatch.setattr(explorer, "MAX_STEPS", 2)
    found = state(FakeBrowser(PAGE, PAGE, PAGE))
    found.steps_left = 2
    assert "1 browser steps left" in invoke(found, "open", path="/")
    invoke(found, "read_page")
    assert "No browser steps left" in invoke(found, "read_page")
    late = state(FakeBrowser(PAGE))
    late.deadline = 0
    assert "time for exploring is up" in invoke(late, "open", path="/")


def test_a_browser_that_stops_ends_the_use_case():
    class Stopped:
        def call(self, command):
            raise sandbox.SandboxError("The browser has stopped.")

    found = state(Stopped())
    assert "The browser stopped" in invoke(found, "open", path="/")
    assert found.finished


# ---------------------------------------------------------------- with Docker


@pytest.fixture
def fixture_app():
    """The fixture app as a run's gateway would be: on an internal network of its own."""
    project = "se-explorer-test"
    names = [f"{project}-gateway"]
    subprocess.run(["docker", "rm", "-f", *names], capture_output=True)
    subprocess.run(["docker", "network", "create", "--internal", f"{project}_sandbox"],
                   capture_output=True)  # fmt: skip
    subprocess.run(["docker", "run", "-d", "--name", names[0], "--label", sandbox.LABEL,
                    "--network", f"{project}_sandbox", sandbox.PROBE_IMAGE, "python", "-c", APP,
                    "9000"], check=True, capture_output=True)  # fmt: skip
    yield project
    subprocess.run(["docker", "rm", "-f", *names], capture_output=True)
    subprocess.run(["docker", "network", "rm", f"{project}_sandbox"], capture_output=True)


@pytest.mark.docker
@needs_docker
def test_the_browser_finds_a_500_a_page_error_and_reaches_nothing_else(fixture_app):
    with sandbox.Browser(fixture_app, sandbox.gateway_address(fixture_app)) as browser:
        page = browser.call({"do": "open", "path": "/"})
        assert page["status"] == 200 and page["forms"][0]["fields"][0]["maxlength"] == "20"
        assert browser.call({"do": "fill", "target": "Status", "value": "done"})["problems"] == []
        failed = browser.call({"do": "click", "target": "Create"})  # the title is empty
        assert {"kind": "server-error", "status": 500, "method": "POST", "url": "/tasks"} in (
            failed["problems"]
        )
        broken = browser.call({"do": "open", "path": "/broken"})
        assert broken["problems"] == [{"kind": "page-error", "message": "missing is not defined"}]
        sent = browser.call({"do": "http", "method": "POST", "path": "/tasks",
                             "form": {"title": "x", "status": "NOPE"}})  # fmt: skip
        assert (sent["status"], sent["location"]) == (303, "/")
        assert "Give a path" in browser.call({"do": "open", "path": "http://example.com/"})["error"]


@pytest.mark.docker
@needs_docker
def test_http_is_the_same_visitor_unless_it_asks_for_another(fixture_app):
    """Seen live (2026-12-11): the Explorer took http for a client of its own and reported
    that anyone can delete a deck, while it was the deck's owner deleting it."""
    with sandbox.Browser(fixture_app, sandbox.gateway_address(fixture_app)) as browser:

        def visitor(**extra):
            return browser.call({"do": "http", "method": "GET", "path": "/visitor", **extra})

        browser.call({"do": "open", "path": "/"})
        first = visitor()["body"]
        assert visitor()["body"] == first  # the page's cookie, kept
        other = visitor(visitor="other")["body"]
        assert other != first and visitor(visitor="other")["body"] == other
        assert visitor()["body"] == first


@pytest.mark.docker
@needs_docker
def test_the_explorer_finds_the_planted_problems_with_the_model(fixture_app, monkeypatch):
    """Recorded answers: the real model against the fixture app, through the real browser."""
    monkeypatch.setattr(explorer, "MAX_STEPS", 14)
    ws = Workspace.create("explorer")
    with sandbox.Browser(fixture_app, sandbox.gateway_address(fixture_app)) as browser:
        findings, tried = asyncio.run(explorer.explore_with(
            browser, ws, DESIGN, REQUIREMENTS, "/", lambda text: None,
        ))  # fmt: skip
    assert tried == ["UC-01"]
    kinds = {f.kind: f for f in findings}
    assert set(kinds) - {"criterion"} == {"unknown-option", "server-error"}, [
        f.title for f in findings
    ]
    # The server takes a title over the 20 characters of REQ-001-AC1 (only the page limits
    # it): the recording of 2026-12-11 reports that too, and nothing else of its own.
    assert all(f.criterion == "REQ-001-AC1" and "20" in f.title
               for f in findings if f.kind == "criterion")  # fmt: skip
    # It sent a status that isn't an option, straight to the form's action: taken (303).
    # Which value it tries is the model's choice (BOGUS, archived, …): our code judges it.
    unknown = kinds["unknown-option"]
    took = (r"POST /tasks took status=(\w+), which isn't one of its options "
            r"\(TO_DO, IN_PROGRESS, DONE\), and answered 303")  # fmt: skip
    value = re.fullmatch(took, unknown.title)
    assert value and value[1] not in {"TO_DO", "IN_PROGRESS", "DONE"}, unknown.title
    assert unknown.steps[0] == "opened /"
    assert re.fullmatch(rf"sent POST /tasks with title=[^&]*&status={value[1]}", unknown.steps[-1])
    # An empty title: the fixture app answers 500.
    assert kinds["server-error"].title == "POST /tasks answered 500"
    # The status is the model's choice too: a value or an option's text ("to do").
    empty_title = r"sent POST /tasks with title=&status=[^&]+"
    assert re.fullmatch(empty_title, kinds["server-error"].steps[-1])


def test_a_browser_that_never_starts_says_why_and_gives_the_recording_back(monkeypatch, tmp_path):
    """Review of 2026-12-13 (H3): the Explorer's own session recorded nothing, its events file
    was never written, and the job crashed with KeyError before the developer's recording was
    started again. Now the job says why, and the developer records again."""
    import asyncio
    from types import SimpleNamespace

    from app.services import run as runs
    from app.services import sessions
    from tests.test_drift import maintenance_project

    ws = maintenance_project()
    started: list[str | None] = []

    class Recorder:
        def __init__(self, session_id):
            self.id, self.paused = session_id, False

        def stop(self):
            pass

    developer = Recorder("S1")
    run = SimpleNamespace(status="running", endpoints=[{"path": "/"}], project="se-run-x",
                          services=["web"], recorder=developer)  # fmt: skip
    monkeypatch.setattr(runs, "current", lambda ws: run)
    monkeypatch.setattr(runs, "touch", lambda ws: None)
    monkeypatch.setattr(sessions, "HOLD", 0)

    def start(ws, project, services, by=None):
        started.append(by)
        return Recorder("S2" if by else "S3")

    monkeypatch.setattr(sessions, "start", start)

    class NoBrowser:
        def __init__(self, *args):
            pass

        def __enter__(self):
            raise sandbox.SandboxError("The browser image couldn't be built.")

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(sandbox, "Browser", NoBrowser)
    reply = asyncio.run(explorer.explore(ws, lambda text: None))
    assert "browser image couldn't be built" in reply.text, reply.text
    assert started == ["Explorer", None]  # its own session, then the developer's again
    assert run.recorder.id == "S3"
    assert explorer.last_exploration(ws)["session"] is None  # no empty session referred to
