"""LLM layer paths found in the step 2 review: tools, fallback settings, connection, event loops."""

import asyncio

import httpx
import openai
import pytest
from agents import function_tool
from agents.items import ModelResponse
from agents.models.interface import ModelProvider
from agents.usage import Usage
from openai.types.responses import ResponseFunctionToolCall

from app import config
from app.core.cache import ResponseCache
from app.core.llm import LLMConnectionError, ManagedProvider, make_agent, run_agent
from tests.test_llm import (  # noqa: F401 (autouse fixture)
    LIGHT,
    LIGHT_FALLBACK,
    REQUEST,
    FakeModel,
    FakeProvider,
    _stand_in_fallback,
    make_response,
    managed,
)


def tool_call_response() -> ModelResponse:
    call = ResponseFunctionToolCall(
        type="function_call",
        id="fc_1",
        call_id="call_1",
        name="get_number",
        arguments="{}",
        status="completed",
    )
    usage = Usage(requests=1, input_tokens=30, output_tokens=10, total_tokens=40)
    return ModelResponse(output=[call], usage=usage, response_id=None)


class ToolCallingModel(FakeModel):
    """First asks to call the tool, then answers with the tool's result."""

    async def get_response(self, system_instructions, input, *args, **kwargs):
        self.calls += 1
        if self.calls == 1:
            return tool_call_response()
        tool_output = next(item for item in input if item.get("type") == "function_call_output")
        return make_response(f"the number is {tool_output['output']}")


class ToolCallingProvider(FakeProvider):
    def get_model(self, model_name):
        if self.forbidden:
            raise AssertionError("the real model must not be called here")
        self.models.setdefault(model_name, ToolCallingModel(model_name, []))
        return self.models[model_name]


@function_tool
def get_number() -> int:
    """Returns a fixed number."""
    return 42


def test_agent_with_tool_records_and_replays_every_model_call(monkeypatch, tmp_path):
    agent = make_agent("ToolUser", "Use the tool.", "light", tools=[get_number])

    monkeypatch.setenv("LLM_CACHE_MODE", "record")
    fake = ToolCallingProvider()
    recorded = asyncio.run(run_agent(agent, "What number?", provider=managed(fake, tmp_path)))
    assert recorded.final_output == "the number is 42"
    assert fake.models[LIGHT].calls == 2
    assert len(list((tmp_path / "cache").glob("*.json"))) == 2  # one per model call

    monkeypatch.setenv("LLM_CACHE_MODE", "replay")
    forbidden = managed(ToolCallingProvider(forbidden=True), tmp_path)
    replayed = asyncio.run(run_agent(agent, "What number?", provider=forbidden))
    assert replayed.final_output == recorded.final_output


written: list[str] = []


@function_tool
async def slow_write() -> str:
    """Writes a file, slowly."""
    await asyncio.sleep(0.05)
    written.append("RUNNING.md")
    return "written"


@function_tool
def check_files() -> str:
    """Checks what was written."""
    return "found" if written else "missing"


class WriteThenCheckModel(FakeModel):
    """Writes and checks in one turn, as DevOps did (step 52), then says what the check saw."""

    async def get_response(self, system_instructions, input, *args, **kwargs):
        self.calls += 1
        if self.calls == 1:
            calls = [
                ResponseFunctionToolCall(type="function_call", id=f"fc_{n}", call_id=f"call_{n}",
                                         name=name, arguments="{}", status="completed")
                for n, name in enumerate(["slow_write", "check_files"])
            ]  # fmt: skip
            usage = Usage(requests=1, input_tokens=30, output_tokens=10, total_tokens=40)
            return ModelResponse(output=calls, usage=usage, response_id=None)
        outputs = [i["output"] for i in input if i.get("type") == "function_call_output"]
        return make_response(" ".join(outputs))


class WriteThenCheckProvider(FakeProvider):
    def get_model(self, model_name):
        self.models.setdefault(model_name, WriteThenCheckModel(model_name, []))
        return self.models[model_name]


def test_a_turns_tool_calls_run_one_after_the_other(monkeypatch, tmp_path):
    """Step 52: the check ran at the same time as the write and found the file missing."""
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    written.clear()
    agent = make_agent("DevOpsLike", "Write, then check.", "light",
                       tools=[slow_write, check_files])  # fmt: skip
    provider = managed(WriteThenCheckProvider(), tmp_path)
    result = asyncio.run(run_agent(agent, "Deploy", provider=provider))
    assert result.final_output == "written found"


class PickyFallbackModel(FakeModel):
    """Rejects requests that set a reasoning effort, like a model without that option."""

    async def get_response(self, system_instructions, input, model_settings, *args, **kwargs):
        self.calls += 1
        if model_settings.reasoning is not None:
            raise openai.BadRequestError(
                "reasoning effort not supported",
                response=httpx.Response(400, request=REQUEST),
                body=None,
            )
        return make_response(f"answer from {self.name}")


def test_fallback_retries_without_reasoning_setting_if_rejected(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    fake = FakeProvider(
        {
            LIGHT: [
                openai.InternalServerError(
                    "down", response=httpx.Response(500, request=REQUEST), body=None
                )
            ]
            * 5
        }
    )
    fake.models[LIGHT_FALLBACK] = PickyFallbackModel(LIGHT_FALLBACK, [])
    agent = make_agent("Tester", "Answer briefly.", "light")
    result = asyncio.run(run_agent(agent, "Say hi", provider=managed(fake, tmp_path)))
    assert result.final_output == f"answer from {LIGHT_FALLBACK}"
    assert fake.models[LIGHT_FALLBACK].calls == 2  # rejected once, then without reasoning


def test_no_connection_gives_clear_message_without_fallback(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    no_connection = [openai.APIConnectionError(request=REQUEST)] * 5
    fake = FakeProvider({LIGHT: list(no_connection)})
    agent = make_agent("Tester", "Answer briefly.", "light")
    with pytest.raises(LLMConnectionError, match="internet connection"):
        asyncio.run(run_agent(agent, "Say hi", provider=managed(fake, tmp_path)))
    assert LIGHT_FALLBACK not in fake.models  # same server, so no point in the fallback


class CountingFactory:
    def __init__(self):
        self.created = 0

    def __call__(self) -> ModelProvider:
        self.created += 1
        return FakeProvider()


def test_new_event_loop_gets_a_new_connection(monkeypatch, tmp_path):
    """Regression: a second asyncio.run() in the same process failed with
    'Event loop is closed', because the OpenAI client was reused across loops."""
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    factory = CountingFactory()

    async def no_wait(seconds):
        pass

    provider = ManagedProvider(
        cache=ResponseCache(tmp_path / "cache"), sleep=no_wait, inner_factory=factory
    )
    agent = make_agent("Tester", "Answer briefly.", "light")
    asyncio.run(run_agent(agent, "first", provider=provider))
    asyncio.run(run_agent(agent, "second", provider=provider))
    assert factory.created == 2


def test_only_one_model_is_configured():
    """The course allows exactly one model (OpenRouter, since 2026-11-07)."""
    assert set(config.MODELS.values()) == {config.MODEL}
