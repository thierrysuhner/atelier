"""Tests for the LLM layer, with a fake model (no API calls, no cost)."""

import asyncio
import json
import shutil
from datetime import UTC, datetime, timedelta

import httpx
import openai
import pytest
from agents.items import ModelResponse
from agents.models.interface import Model, ModelProvider
from agents.usage import Usage
from openai.types.responses import ResponseOutputMessage, ResponseOutputText
from openai.types.responses.response_usage import InputTokensDetails

from app import config
from app.core import llm
from app.core.cache import CacheMissError, ResponseCache
from app.core.llm import (
    BudgetExhaustedError,
    LLMRequestError,
    LLMTimeLimitError,
    LLMUnavailableError,
    ManagedProvider,
    compute_cost,
    make_agent,
    project_ref,
    read_usage_log,
    run_agent,
    spending_status,
)
from app.core.workspace import Workspace

REQUEST = httpx.Request("POST", "https://api.openai.com/v1/responses")
LIGHT = config.MODELS["light"]
# The course allows only one model, so config.FALLBACK is empty. The fallback
# mechanism is still tested with a stand-in model (see the autouse fixture).
LIGHT_FALLBACK = "backup-model"
HANG = "hang"  # a script step: the provider keeps the request open and never answers


# ---------------------------------------------------------------- fakes


def rate_limit(code: str | None = None) -> openai.RateLimitError:
    body = {"code": code, "message": "limit"} if code else None
    return openai.RateLimitError(
        "rate limited", response=httpx.Response(429, request=REQUEST), body=body
    )


def auth_error() -> openai.AuthenticationError:
    return openai.AuthenticationError(
        "bad key", response=httpx.Response(401, request=REQUEST), body=None
    )


def make_response(text: str) -> ModelResponse:
    message = ResponseOutputMessage(
        id="msg_1",
        type="message",
        role="assistant",
        status="completed",
        content=[ResponseOutputText(type="output_text", text=text, annotations=[])],
    )
    usage = Usage(requests=1, input_tokens=20, output_tokens=5, total_tokens=25)
    return ModelResponse(output=[message], usage=usage, response_id=None)


class FakeModel(Model):
    """Fails with the scripted errors first, then answers."""

    def __init__(self, name: str, script: list):
        self.name = name
        self.script = script
        self.calls = 0

    async def get_response(self, *args, **kwargs) -> ModelResponse:
        self.calls += 1
        if self.script:
            step = self.script.pop(0)
            if isinstance(step, Exception):
                raise step
            if step == HANG:
                await asyncio.sleep(3600)
        return make_response(f"answer from {self.name}")

    def stream_response(self, *args, **kwargs):
        raise NotImplementedError


class FakeProvider(ModelProvider):
    def __init__(self, scripts: dict[str, list] | None = None, forbidden: bool = False):
        self.scripts = scripts or {}
        self.models: dict[str, FakeModel] = {}
        self.forbidden = forbidden

    def get_model(self, model_name):
        if self.forbidden:
            raise AssertionError("the real model must not be called here")
        if model_name not in self.models:
            self.models[model_name] = FakeModel(model_name, self.scripts.get(model_name, []))
        return self.models[model_name]


def managed(fake: FakeProvider, tmp_path, delays: list | None = None) -> ManagedProvider:
    async def no_wait(seconds):
        if delays is not None:
            delays.append(seconds)

    return ManagedProvider(inner=fake, cache=ResponseCache(tmp_path / "cache"), sleep=no_wait)


def run(provider, workspace=None, text="Say hi"):
    agent = make_agent("Tester", "Answer briefly.", "light")
    return asyncio.run(run_agent(agent, text, workspace, provider=provider))


@pytest.fixture(autouse=True)
def _stand_in_fallback(monkeypatch):
    monkeypatch.setitem(config.FALLBACK, LIGHT, LIGHT_FALLBACK)
    monkeypatch.setitem(config.PRICES, LIGHT_FALLBACK, (1.0, 0.1, 2.0))


@pytest.fixture
def api_mode(monkeypatch):
    """Tests with a fake model run in 'off' mode (the fake replaces the API)."""
    monkeypatch.setenv("LLM_CACHE_MODE", "off")


# ---------------------------------------------------------------- retries + fallback


def test_temporary_errors_are_retried(api_mode, tmp_path):
    fake = FakeProvider({LIGHT: [rate_limit(), rate_limit()]})
    delays = []
    result = run(managed(fake, tmp_path, delays))
    assert result.final_output == f"answer from {LIGHT}"
    assert fake.models[LIGHT].calls == 3
    assert delays == [1, 2]


def test_a_request_without_an_answer_is_given_up_and_retried(api_mode, tmp_path, monkeypatch):
    # Browser test: OpenRouter's keep-alive bytes kept the request open for 80 minutes.
    monkeypatch.setenv("LLM_CALL_DEADLINE_SECONDS", "0.05")
    fake = FakeProvider({LIGHT: [HANG]})
    delays = []
    result = run(managed(fake, tmp_path, delays))
    assert result.final_output == f"answer from {LIGHT}"
    assert fake.models[LIGHT].calls == 2
    assert delays == [1]
    # Review of PR #9: the usage log says how long the answer took, so the deadline can be
    # checked against the longest real answers.
    assert read_usage_log()[-1]["seconds"] < 1


def test_a_call_ends_after_its_time_limit_with_all_its_tries(api_mode, tmp_path, monkeypatch):
    """Karla's large project: a failed Architect call showed as failed only after about
    35 min, 5 tries of 300 s (step 48). One limit for all tries, then a clear error."""
    monkeypatch.setenv("LLM_CALL_DEADLINE_SECONDS", "0.05")
    monkeypatch.setenv("LLM_CALL_TOTAL_SECONDS", "0.5")
    monkeypatch.delitem(config.FALLBACK, LIGHT)  # the whole time is the model's own
    fake = FakeProvider({LIGHT: [HANG] * 5})
    delays = []
    with pytest.raises(LLMTimeLimitError, match=r"no usable answer within 0.5 s \(1 try; last"):
        run(managed(fake, tmp_path, delays))
    assert fake.models[LIGHT].calls == 1 and delays == []  # the next try wouldn't fit


def test_a_hung_model_leaves_time_for_its_fallback(api_mode, tmp_path, monkeypatch):
    """Review of PR #12: hung tries used up the call's time, and the fallback never ran.
    With a fallback, the model gets half of the time."""
    monkeypatch.setenv("LLM_CALL_DEADLINE_SECONDS", "0.05")
    monkeypatch.setenv("LLM_CALL_TOTAL_SECONDS", "0.5")
    fake = FakeProvider({LIGHT: [HANG] * 5})
    result = run(managed(fake, tmp_path))
    assert result.final_output == f"answer from {LIGHT_FALLBACK}"
    assert fake.models[LIGHT].calls == 1


def test_only_a_model_that_gave_no_answer_is_replaced_after_its_time():
    """Invalid answers that used up the time end the call: the fallback is for no answer."""
    error = llm._out_of_time(LIGHT, 2, llm._InvalidOutput("bad"), 0.25)
    assert not error.unavailable
    assert llm._out_of_time(LIGHT, 2, TimeoutError(), 0.25).unavailable


def test_fallback_model_is_used_when_main_model_keeps_failing(api_mode, tmp_path):
    fake = FakeProvider({LIGHT: [rate_limit()] * 5})
    workspace = tmp_path / "proj"
    result = run(managed(fake, tmp_path), workspace)
    assert result.final_output == f"answer from {LIGHT_FALLBACK}"
    assert fake.models[LIGHT].calls == 5
    assert read_usage_log()[-1]["model"] == LIGHT_FALLBACK
    event = json.loads((workspace / "events.jsonl").read_text().splitlines()[-1])
    assert event["fallbacks"] == [f"{LIGHT} -> {LIGHT_FALLBACK}"]


def test_clear_error_when_model_and_fallback_keep_failing(api_mode, tmp_path):
    fake = FakeProvider({LIGHT: [rate_limit()] * 5, LIGHT_FALLBACK: [rate_limit()] * 10})
    with pytest.raises(LLMUnavailableError, match="both unavailable"):
        run(managed(fake, tmp_path))
    assert fake.models[LIGHT].calls == 5


def test_used_up_quota_stops_immediately(api_mode, tmp_path):
    fake = FakeProvider({LIGHT: [rate_limit("insufficient_quota")]})
    with pytest.raises(BudgetExhaustedError, match="budget"):
        run(managed(fake, tmp_path))
    assert fake.models[LIGHT].calls == 1


def test_permanent_error_is_not_retried_and_readable(api_mode, tmp_path):
    fake = FakeProvider({LIGHT: [auth_error()]})
    with pytest.raises(LLMRequestError, match="API key was rejected"):
        run(managed(fake, tmp_path))
    assert fake.models[LIGHT].calls == 1


# ---------------------------------------------------------------- record / replay


def test_record_then_replay_without_calling_the_model(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_CACHE_MODE", "record")
    recorded = run(managed(FakeProvider(), tmp_path))
    assert len(list((tmp_path / "cache").glob("*.json"))) == 1

    monkeypatch.setenv("LLM_CACHE_MODE", "replay")
    replayed = run(managed(FakeProvider(forbidden=True), tmp_path))
    assert replayed.final_output == recorded.final_output
    last = read_usage_log()[-1]
    assert last["cached"] is True and last["cost_usd"] == 0.0


def test_replay_with_unknown_input_raises_cache_miss(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_CACHE_MODE", "replay")
    with pytest.raises(CacheMissError, match="no saved answer"):
        run(managed(FakeProvider(forbidden=True), tmp_path), text="never recorded")


def test_replay_can_use_the_answer_to_almost_the_same_question(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_CACHE_MODE", "record")
    recorded = run(managed(FakeProvider(), tmp_path), text="Book room A for Monday.")
    monkeypatch.setenv("LLM_CACHE_MODE", "replay")
    provider = managed(FakeProvider(forbidden=True), tmp_path)
    with pytest.raises(CacheMissError):  # strict, the default
        run(provider, text="Book room A for Monday")
    monkeypatch.setenv("LLM_REPLAY_FALLBACK", "nearest")
    replayed = run(provider, text="Book room A for Monday")
    assert replayed.final_output == recorded.final_output
    assert read_usage_log()[-1]["cached"] is True


def test_a_different_question_is_not_answered_from_a_near_one(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_CACHE_MODE", "record")
    run(managed(FakeProvider(), tmp_path), text="Book room A for Monday.")
    monkeypatch.setenv("LLM_CACHE_MODE", "replay")
    monkeypatch.setenv("LLM_REPLAY_FALLBACK", "nearest")
    monkeypatch.setenv("LLM_REPLAY_MAX_DIFF", "10")
    with pytest.raises(CacheMissError):
        run(
            managed(FakeProvider(forbidden=True), tmp_path),
            text="Cancel every booking of the student with the number 12-345-678.",
        )


def test_replay_can_ask_the_model_and_keeps_its_answer(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_CACHE_MODE", "replay")
    monkeypatch.setenv("LLM_REPLAY_FALLBACK", "nearest,live")
    fake = FakeProvider()
    live = run(managed(fake, tmp_path), text="never recorded")
    assert fake.models[LIGHT].calls == 1
    saved = [json.loads(p.read_text()) for p in (tmp_path / "cache").glob("*.json")]
    assert saved[0]["meta"]["live_fallback"] is True and "request" in saved[0]

    monkeypatch.delenv("LLM_REPLAY_FALLBACK")
    again = run(managed(FakeProvider(forbidden=True), tmp_path), text="never recorded")
    assert again.final_output == live.final_output


def test_backfill_adds_the_question_to_an_older_answer(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_CACHE_MODE", "record")
    run(managed(FakeProvider(), tmp_path), text="Book room A for Monday.")
    (path,) = (tmp_path / "cache").glob("*.json")
    data = json.loads(path.read_text())
    del data["request"]  # as saved before 13 December
    path.write_text(json.dumps(data))
    monkeypatch.setenv("LLM_CACHE_MODE", "replay")
    monkeypatch.setenv("LLM_REPLAY_FALLBACK", "nearest")
    provider = managed(FakeProvider(forbidden=True), tmp_path)
    with pytest.raises(CacheMissError):
        run(provider, text="Book room A for Monday")
    monkeypatch.setenv("LLM_CACHE_BACKFILL", "1")
    run(provider, text="Book room A for Monday.")
    assert "request" in json.loads(path.read_text())
    run(provider, text="Book room A for Monday")  # now found as a near question


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        ("same\ntext", "same\ntext", 0),
        ("one line\nthe end", "one line\nthe end!", 1),
        ("a\nb\nc", "a\nc", 2),  # a line and its line break
        ("short", "a much longer text than the limit allows", 6),  # past the limit
    ],
)
def test_differing_characters_are_counted_up_to_a_limit(a, b, expected):
    from app.core.cache import differing_chars

    assert differing_chars(a, b, limit=5) == expected


# ---------------------------------------------------------------- cost + cap


def test_cost_calculation_uses_input_cached_and_output_prices():
    usage = Usage(
        requests=1,
        input_tokens=1000,
        input_tokens_details=InputTokensDetails(cached_tokens=200, cache_write_tokens=0),
        output_tokens=500,
        total_tokens=1500,
    )
    # stand-in fallback: $1 input, $0.10 cached input, $2 output per 1M tokens
    assert compute_cost(LIGHT_FALLBACK, usage) == pytest.approx(
        (800 * 1 + 200 * 0.1 + 500 * 2) / 1e6
    )
    assert compute_cost("unknown-model", usage) is None


def _usage_line(cost: float, project: str, project_id: str | None, time: str = "") -> dict:
    record = {"project": project, "agent": "x", "model": LIGHT, "cached": False, "cost_usd": cost}
    if project_id is not None:
        record["project_id"] = project_id
    if time:
        record["time"] = time
    return record


def _write_usage(*records: dict) -> None:
    logs = config.logs_dir()
    logs.mkdir(parents=True, exist_ok=True)
    (logs / "usage.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records))


def _seed_spending(workspace, cost: float) -> None:
    ref = project_ref(workspace)
    _write_usage(_usage_line(cost, ref.name, ref.id))


def test_there_is_no_spending_cap(api_mode, tmp_path):
    """Removed at the developer's request (2026-12-11): $500 spent stops nothing."""
    _seed_spending(tmp_path / "proj", 500.0)
    fake = FakeProvider()
    run(managed(fake, tmp_path), tmp_path / "proj")
    assert fake.models  # the model was called
    status = spending_status(tmp_path / "proj")
    assert status.message.endswith("has used $500.00.")
    event = json.loads((tmp_path / "proj" / "events.jsonl").read_text().splitlines()[-1])
    assert event["status"] == "done" and "warning" not in event


def test_recreated_project_with_the_same_name_starts_at_zero(api_mode):
    old = Workspace.create("library")
    run(managed(FakeProvider(), old.root.parent), old.root)
    assert spending_status(old.root).spent_usd > 0
    # A line from before project ids existed, also named "library".
    old_id = read_usage_log()[-1]["project_id"]
    _write_usage(
        _usage_line(5.0, "library", old_id),
        _usage_line(5.0, "library", None, time="2026-01-01T00:00:00+00:00"),
    )
    assert spending_status(old.root).spent_usd == pytest.approx(5.0)  # not the legacy line

    shutil.rmtree(old.root)  # the developer deletes the project ...
    new = Workspace.create("library")  # ... and creates one with the same name
    status = spending_status(new.root)
    assert status.spent_usd == 0  # nothing inherited
    run(managed(FakeProvider(), new.root.parent), new.root)
    assert read_usage_log()[-1]["project_id"] == new.project_id != old_id


def test_project_made_before_ids_keeps_its_own_costs(api_mode):
    ws = Workspace.create("library")
    state = json.loads((ws.root / "state.json").read_text())
    del state["project_id"]  # as written before project ids existed
    (ws.root / "state.json").write_text(json.dumps(state))
    later = (datetime.now(UTC) + timedelta(minutes=1)).isoformat(timespec="seconds")
    _write_usage(
        # a deleted project with the same name, before this one was created
        _usage_line(1.0, "library", None, time="2026-01-01T00:00:00+00:00"),
        _usage_line(0.25, "library", None, time=later),  # this project's own
        _usage_line(3.0, "other", None, time=later),
    )
    Workspace.open("library")  # gets an id on first open
    assert spending_status(ws.root).spent_usd == pytest.approx(0.25)
    run(managed(FakeProvider(), ws.root.parent), ws.root)
    assert spending_status(ws.root).spent_usd > 0.25  # old and new lines both count


def test_runs_without_a_project_share_one_budget(api_mode, tmp_path):
    _write_usage(_usage_line(1.0, "(no project)", None))  # line from before ids existed
    run(managed(FakeProvider(), tmp_path))
    assert read_usage_log()[-1]["project_id"] == "(no project)"
    assert spending_status(None).spent_usd > 1.0


# ---------------------------------------------------------------- logs


def test_run_writes_usage_line_and_activity_event(api_mode, tmp_path):
    workspace = tmp_path / "proj"
    run(managed(FakeProvider(), tmp_path), workspace)

    usage = read_usage_log()[-1]
    assert usage["project"] == "proj" and usage["agent"] == "Tester" and usage["model"] == LIGHT
    assert usage["project_id"] == Workspace(workspace).project_id
    assert usage["input_tokens"] == 20 and usage["cost_usd"] > 0

    event = json.loads((workspace / "events.jsonl").read_text().splitlines()[-1])
    assert event["agent"] == "Tester" and event["status"] == "done"
    assert event["api_calls"] == 1 and event["tokens"] == 25


def test_failed_run_writes_failed_event(api_mode, tmp_path):
    workspace = tmp_path / "proj"
    with pytest.raises(LLMRequestError):
        run(managed(FakeProvider({LIGHT: [auth_error()]}), tmp_path), workspace)
    event = json.loads((workspace / "events.jsonl").read_text().splitlines()[-1])
    assert event["status"] == "failed" and "API key" in event["error"]
