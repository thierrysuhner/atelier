"""Chat log, background jobs, and the temporary router (no UI, no API)."""

import json

import pytest

from app.core.chat import ChatLog, Reply, read_events
from app.core.jobs import JobBusyError, JobRunner, readable_error
from app.core.llm import LLMUnavailableError
from app.core.workspace import Workspace
from tests import fake_routing


def test_chat_log_survives_a_new_reader(tmp_path):
    ChatLog(tmp_path).append("developer", "Hi", context={"tab": "design"})
    ChatLog(tmp_path).append("assistant", "Hello!", agent="Hello")
    messages = ChatLog(tmp_path).messages()  # e.g. after a page reload
    assert [(m.role, m.text, m.agent) for m in messages] == [
        ("developer", "Hi", None),
        ("assistant", "Hello!", "Hello"),
    ]
    assert messages[0].context == {"tab": "design"}


def test_activity_feed_is_newest_first(tmp_path):
    lines = [json.dumps({"agent": f"A{n}"}) for n in range(15)]
    (tmp_path / "events.jsonl").write_text("\n".join(lines) + "\n")
    events = read_events(tmp_path, limit=10)
    assert [e["agent"] for e in events][:2] == ["A14", "A13"] and len(events) == 10


def test_job_runs_in_background_and_reports_progress(tmp_path):
    runner = JobRunner.for_workspace(tmp_path / "a")

    def work(progress):
        progress("half way")
        return 42

    runner.submit("Work", work)
    job = runner.wait()
    assert job.status == "done" and job.result == 42 and job.progress == "half way"


def test_only_one_job_at_a_time(tmp_path):
    import threading

    release = threading.Event()
    runner = JobRunner.for_workspace(tmp_path / "b")
    runner.submit("Slow", lambda progress: release.wait(5))
    with pytest.raises(JobBusyError, match="one job at a time"):
        runner.submit("Second", lambda progress: None)
    release.set()
    runner.wait()
    assert not runner.busy


def test_failed_job_has_readable_error_and_can_be_retried(tmp_path):
    runner = JobRunner.for_workspace(tmp_path / "c")
    attempts = []

    def flaky(progress):
        attempts.append(1)
        if len(attempts) == 1:
            raise LLMUnavailableError("The model is unavailable right now.")
        return "ok"

    runner.submit("Flaky", flaky)
    job = runner.wait()
    assert job.status == "failed" and job.error == "The model is unavailable right now."
    runner.retry()
    assert runner.wait().status == "done"


def test_unexpected_errors_are_still_readable():
    assert "unexpected" in readable_error(KeyError("x")).lower()


def test_async_job_functions_work(tmp_path):
    runner = JobRunner.for_workspace(tmp_path / "d")

    async def work(progress):
        return "async ok"

    runner.submit("Async", work)
    assert runner.wait().result == "async ok"


def test_chat_job_announces_who_answers_and_saves_the_reply():
    from app.agents.orchestrator import chat_job

    ws = Workspace.create("router-demo", description="A demo.")

    def fake(workspace, message, context, progress):
        return Reply(agent="Fake", text=f"echo: {message} ({context['tab']})")

    fake_routing.use(fake)
    try:
        runner = JobRunner.for_workspace(ws.root)
        runner.submit("chat", chat_job(ws, "hello", {"tab": "design"}))
        assert runner.wait().status == "done"
    finally:
        fake_routing.stop()
    messages = ChatLog(ws.root).messages()
    assert messages[0].role == "system" and "Requirements Analyst" in messages[0].text
    assert (messages[1].agent, messages[1].text) == ("Fake", "echo: hello (design)")


def test_project_description_is_saved():
    ws = Workspace.create("described", description="An app for our library.")
    assert Workspace.open("described").description() == "An app for our library."
    assert ws.hand_edits() == []  # saved by the environment, not a hand edit


def test_our_docker_and_diagram_errors_are_shown_as_they_are():
    """Found in the check after step 21: "Something unexpected went wrong (DockerUnavailable:
    Docker isn't running, please start Docker Desktop.)"."""
    from app.core.jobs import readable_error
    from app.tools.plantuml import RendererUnavailable
    from app.tools.sandbox import DockerUnavailable

    message = "Docker isn't running, please start Docker Desktop."
    assert readable_error(DockerUnavailable(message)) == message
    assert readable_error(RendererUnavailable("Install Java.")) == "Install Java."
    assert readable_error(KeyError("x")).startswith("Something unexpected went wrong")
