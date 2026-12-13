"""Step 58: Claude models through Anthropic's own API, without the network (a stand-in client)."""

import asyncio
import copy
import json
from types import SimpleNamespace

import anthropic
import httpx2
import pytest
from agents import AgentOutputSchema, ModelSettings, function_tool
from anthropic.types.beta import BetaMessage
from openai.types.shared import Reasoning
from pydantic import BaseModel, Field

from app import config
from app.core import claude, llm
from app.core.cache import ResponseCache
from app.core.llm import ManagedProvider, make_agent, read_usage_log, run_agent

OPUS, SONNET, HAIKU = "claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"
THOUGHT = {"type": "thinking", "thinking": "", "signature": "sig-1"}
SAYS = {"type": "text", "text": "I'll add them."}
ADDS = {"type": "tool_use", "id": "toolu_01", "name": "add", "input": {"a": 2, "b": 3}}


def message(*blocks, model=OPUS, stop="end_turn", usage=None, **extra) -> BetaMessage:
    return BetaMessage.model_validate({
        "id": "msg_1", "type": "message", "role": "assistant", "model": model,
        "content": list(blocks), "stop_reason": stop, "stop_sequence": None,
        "usage": usage or {"input_tokens": 100, "output_tokens": 20}, **extra,
    })  # fmt: skip


def error(kind, status: int, text: str):
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    body = {"type": "error", "error": {"type": "x", "message": text}}
    return kind(text, response=httpx2.Response(status, request=request), body=body)


class Client:
    """Answers like `AsyncAnthropic().beta.messages.create`, with the scripted answers."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.requests: list[dict] = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self.create))

    async def create(self, **request):
        self.requests.append(copy.deepcopy(request))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def close(self):
        pass


@function_tool
def add(a: int, b: int) -> str:
    """Add two numbers."""
    return str(a + b)


def provider(client: Client, tmp_path) -> ManagedProvider:
    async def no_wait(seconds):
        pass

    return ManagedProvider(inner=claude.ClaudeProvider(client), sleep=no_wait,
                           cache=ResponseCache(tmp_path / "cache"))  # fmt: skip


@pytest.fixture(autouse=True)
def _claude(monkeypatch):
    monkeypatch.setattr(claude, "_REFUSED_SCHEMAS", set())
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    monkeypatch.setenv("MODEL_SET", "claude")
    monkeypatch.delenv("CLAUDE_MODELS", raising=False)
    monkeypatch.delenv("REVIEWER_MODEL", raising=False)


# ---------------------------------------------------------------- which agent runs on which model


def test_each_agent_has_its_claude_model_and_the_course_model_stays_the_default(monkeypatch):
    assert config.model_for("Requirements Analyst", "thinking") == OPUS
    assert config.model_for("Requirements Reviewer", "thinking") == SONNET  # not the analyst's
    assert config.model_for("Architect", "thinking") == SONNET
    assert config.model_for("Developer", "working") == SONNET
    assert config.model_for("Test Engineer", "working") == HAIKU
    assert config.model_for("Orchestrator", "light") == HAIKU
    assert config.model_for("someone new", "light") == HAIKU  # by its tier
    monkeypatch.setenv("CLAUDE_MODELS", "Developer=claude-opus-5-5, Explorer = claude-sonnet-5-5")
    assert config.model_for("Developer", "working") == OPUS
    assert config.model_for("Explorer", "working") == SONNET
    monkeypatch.setenv("REVIEWER_MODEL", config.MODEL)  # a reviewer of another lab still wins
    assert config.model_for("Design Reviewer", "thinking") == config.MODEL
    monkeypatch.setenv("MODEL_SET", "course")
    assert config.model_for("Requirements Analyst", "thinking") == config.MODEL
    monkeypatch.setenv("MODEL_SET", "gpt")
    with pytest.raises(ValueError, match="MODEL_SET"):
        config.model_for("Architect", "thinking")
    monkeypatch.setenv("MODEL_SET", "claude")
    monkeypatch.setenv("CLAUDE_MODELS", "Developer")
    with pytest.raises(ValueError, match="CLAUDE_MODELS"):
        config.model_for("Developer", "working")
    monkeypatch.setenv("CLAUDE_MODELS", "Test engineer=claude-sonnet-5-5")  # a misspelt agent
    with pytest.raises(ValueError, match="names no agent of ours: 'Test engineer'"):
        config.model_for("Test Engineer", "working")


def test_a_claude_model_without_a_price_isnt_run_and_a_fallbacks_cost_is_its_own():
    """Found in the review of PR #17: calls of such models were left out of the cost."""
    with pytest.raises(llm.LLMRequestError, match="No price is known for claude-nope"):
        claude.ClaudeProvider(Client()).get_model("claude-nope")
    usage = {"input_tokens": 1000, "output_tokens": 100}
    answered = claude.to_response(SONNET, message(SAYS, model="claude-sonnet-5", usage=usage))
    assert answered.raw_usage["cost"] == pytest.approx((1000 * 2 + 100 * 10) / 1e6)
    assert answered.raw_usage["model"] == "claude-sonnet-5"


def test_claude_models_go_to_anthropic_and_the_others_to_openrouter(monkeypatch):
    made = []
    monkeypatch.setattr(llm, "_openai_provider", lambda: made.append("openrouter") or "O")
    monkeypatch.setattr(llm, "_claude_provider", lambda: made.append("claude") or "C")
    routing = llm._RoutingProvider()
    with pytest.raises(AttributeError):  # the stand-ins have no get_model: who was asked counts
        routing.get_model(OPUS)
    with pytest.raises(AttributeError):
        routing.get_model(config.MODEL)
    assert made == ["claude", "openrouter"]


# ---------------------------------------------------------------- the request


class Plan(BaseModel):
    title: str = Field(max_length=20)
    steps: list[str]


def test_a_request_has_the_tools_the_effort_and_the_output_format():
    settings = ModelSettings(reasoning=Reasoning(effort="none"), tool_choice="required",
                             temperature=0.3, max_tokens=4000,
                             extra_body=config.ROUTING)  # fmt: skip
    request = claude.request_for(OPUS, "Be brief.", "Plan it.", settings, [add],
                                 AgentOutputSchema(Plan), [])  # fmt: skip
    assert request["system"] == "Be brief." and request["max_tokens"] == 4000
    asked = [{"role": "user", "content": [{"type": "text", "text": "Plan it."}]}]
    assert request["messages"] == asked
    assert request["output_config"]["effort"] == "low"  # Claude's thinking can't be off
    schema = request["output_config"]["format"]["schema"]
    title = schema["properties"]["title"]  # the limit moves into the text: the model sees it
    assert "maxLength" not in title and "maxLength: 20" in title["description"]
    assert schema["additionalProperties"] is False
    assert request["tools"] == [{"name": "add", "description": "Add two numbers.",
                                 "input_schema": add.params_json_schema}]  # fmt: skip
    assert request["tool_choice"] == {"type": "auto"}  # Opus 5.5 can't be forced
    assert request["thinking"]["block_binding"] == {"prefix_mismatch_behavior": "drop_block"}
    assert request["fallbacks"] == "default" and request["cache_control"]["type"] == "ephemeral"
    assert "temperature" not in request and "extra_body" not in request
    haiku = claude.request_for(HAIKU, None, "x", replace_choice(settings, "add"), [add], None, [])
    assert haiku["tool_choice"] == {"type": "tool", "name": "add"} and "system" not in haiku
    alone = ModelSettings(tool_choice="required", parallel_tool_calls=False)
    assert claude.request_for(HAIKU, None, "x", alone, [add], None, [])["tool_choice"] == {
        "type": "any", "disable_parallel_tool_use": True,
    }  # fmt: skip


def test_the_architects_answer_goes_through_the_final_answer_tool_once_refused():
    from app.agents.architect import ArchitectResult

    schema = AgentOutputSchema(ArchitectResult)  # refers to itself, and too large a grammar
    request = claude.request_for(SONNET, "Design.", "x", ModelSettings(), [add], schema, [],
                                 with_format=False)  # fmt: skip
    assert [t["name"] for t in request["tools"]] == ["add", "final_answer"]
    assert request["tools"][1]["input_schema"] == schema.json_schema()
    assert request["system"].endswith(claude.FINAL_NOTE)


def replace_choice(settings: ModelSettings, choice) -> ModelSettings:
    return settings.resolve(ModelSettings(tool_choice=choice))


def test_tool_results_in_a_row_go_into_one_message_and_notes_become_user_text():
    items = [
        {"role": "user", "content": "Add twice."},
        {"type": "function_call", "call_id": "c1", "name": "add", "arguments": '{"a":1,"b":2}'},
        {"type": "function_call", "call_id": "c2", "name": "add", "arguments": '{"a":3,"b":4}'},
        {"type": "function_call_output", "call_id": "c1", "output": "3"},
        {"type": "function_call_output", "call_id": "c2", "output": [{"type": "input_text",
                                                                      "text": "7"}]},
        {"role": "developer", "content": "Now answer."},
    ]  # fmt: skip
    assert claude.to_messages(items) == [
        {"role": "user", "content": [{"type": "text", "text": "Add twice."}]},
        {"role": "assistant", "content": [
            {"type": "tool_use", "id": "c1", "name": "add", "input": {"a": 1, "b": 2}},
            {"type": "tool_use", "id": "c2", "name": "add", "input": {"a": 3, "b": 4}}]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "c1", "content": "3"},
            {"type": "tool_result", "tool_use_id": "c2", "content": "7"},
            {"type": "text", "text": "(Instructions) Now answer."}]},
    ]  # fmt: skip


# ---------------------------------------------------------------- the answer


def test_an_answer_becomes_items_and_goes_back_whole():
    response = claude.to_response(OPUS, message(THOUGHT, SAYS, ADDS, stop="tool_use"))
    kinds = [item.type for item in response.output]
    assert kinds == ["reasoning", "message", "function_call"]
    assert response.output[1].content[0].text == "I'll add them."
    assert (response.output[2].call_id, json.loads(response.output[2].arguments)) == (
        "toolu_01", {"a": 2, "b": 3})  # fmt: skip
    back = [*response.to_input_items(), {"type": "function_call_output", "call_id": "toolu_01",
                                         "output": "5"}]  # fmt: skip
    assert claude.to_messages([{"role": "user", "content": "2+3?"}, *back]) == [
        {"role": "user", "content": [{"type": "text", "text": "2+3?"}]},
        {"role": "assistant", "content": [THOUGHT, SAYS, ADDS]},  # once, in Claude's order
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_01",
                                      "content": "5"}]},
    ]  # fmt: skip


def test_the_cost_counts_cache_writes_and_reads_and_haikus_long_prompts():
    usage = {"input_tokens": 1000, "cache_creation_input_tokens": 2000,
             "cache_read_input_tokens": 10000, "output_tokens": 500}  # fmt: skip
    response = claude.to_response(OPUS, message(SAYS, usage=usage))
    # 1000 × $4 + 2000 × $5 + 10000 × $0.20 + 500 × $20, per million
    assert response.raw_usage["cost"] == pytest.approx(0.026)
    assert response.usage.input_tokens == 13000
    assert response.usage.input_tokens_details.cached_tokens == 10000
    long = {"input_tokens": 120_000, "output_tokens": 1000}
    assert claude.cost_of(HAIKU, message(SAYS, usage=long).usage) == pytest.approx(0.0625)
    assert claude.cost_of("claude-unknown", message(SAYS).usage) is None


# ---------------------------------------------------------------- through ManagedModel


def test_an_agent_sends_claudes_whole_answer_back_and_its_cost_is_logged(tmp_path):
    client = Client(
        message(THOUGHT, SAYS, ADDS, stop="tool_use"),
        message({"type": "text", "text": "5"}),
    )
    agent = make_agent("Tester", "Use the tool.", "thinking", tools=[add])
    result = asyncio.run(run_agent(agent, "What is 2+3?", provider=provider(client, tmp_path)))
    assert result.final_output == "5"
    first, second = client.requests
    assert first["model"] == OPUS and first["output_config"] == {"effort": "medium"}
    assert second["messages"] == [
        {"role": "user", "content": [{"type": "text", "text": "What is 2+3?"}]},
        {"role": "assistant", "content": [THOUGHT, SAYS, ADDS]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_01",
                                      "content": "5"}]},
    ]  # fmt: skip
    logged = read_usage_log()
    assert [line["model"] for line in logged] == [OPUS, OPUS]
    assert logged[0]["cost_usd"] == pytest.approx((100 * 4 + 20 * 20) / 1e6)


def test_a_tool_call_that_cant_be_forced_is_asked_for_again(tmp_path):
    client = Client(
        message({"type": "text", "text": "It is 5."}),  # no tool called
        message(ADDS, stop="tool_use"),
        message({"type": "text", "text": "5"}),
    )
    agent = make_agent("Tester", "Use the tool.", "working", tools=[add], tool_choice="required")
    result = asyncio.run(run_agent(agent, "What is 2+3?", provider=provider(client, tmp_path)))
    assert result.final_output == "5"
    assert client.requests[0]["tool_choice"] == {"type": "auto"}
    again = client.requests[1]["messages"]
    assert len(again) == 1 and "it called no tool" in again[0]["content"][-1]["text"]
    assert len(read_usage_log()) == 3  # the answer without a tool is paid for too


def test_a_missing_mcp_tool_call_is_asked_for_by_the_tools_name():
    """Found in the review of PR #17: the feedback named the tool choice's repr."""
    from agents.model_settings import MCPToolChoice

    answered = claude.to_response(SONNET, message({"type": "text", "text": "Done."}))
    settings = ModelSettings(tool_choice=MCPToolChoice(server_label="files", name="read_file"))
    with pytest.raises(llm._InvalidOutput) as raised:
        llm._check_tool_call(answered, settings, [add])
    assert str(raised.value).endswith("answer by calling the tool read_file")


def test_each_call_is_kept_for_debugging_in_a_file_of_its_own(tmp_path, monkeypatch):
    """Found in the review of PR #17: files named by how many were there already overwrote
    each other when two jobs answered at once."""
    folder = tmp_path / "debug"
    monkeypatch.setenv("CLAUDE_DEBUG_DIR", str(folder))
    monkeypatch.setattr(claude, "_RECORDS", iter([7, 8]))
    for _ in range(2):
        claude._keep_for_debugging({"model": OPUS}, message(SAYS))
    names = sorted(p.name for p in folder.glob("*.json"))
    assert [n.split("-")[3] for n in names] == ["00007", "00008"]  # date-time-process-count
    assert json.loads((folder / names[0]).read_text())["answer"]["content"] == [SAYS]


def test_a_refusal_ends_the_call_and_a_busy_api_is_asked_again(tmp_path):
    refused = message(stop="refusal", stop_details={"type": "refusal", "category": "cyber",
                                                    "explanation": "Not this."})  # fmt: skip
    client = Client(error(anthropic.OverloadedError, 529, "Overloaded"), refused)
    agent = make_agent("Tester", "Answer.", "light")
    with pytest.raises(llm.LLMRequestError, match="declined the request \\(Not this.\\)"):
        asyncio.run(run_agent(agent, "x", provider=provider(client, tmp_path)))
    assert len(client.requests) == 2


@pytest.mark.parametrize(
    ("failure", "raised", "text"),
    [
        (error(anthropic.BadRequestError, 400, "Your credit balance is too low to access the "
                                               "Anthropic API."),
         llm.BudgetExhaustedError, "Claude API credits are used up"),
        (error(anthropic.AuthenticationError, 401, "invalid x-api-key"),
         llm.LLMRequestError, "ant auth login"),
        (error(anthropic.NotFoundError, 404, "model: claude-nope"),
         llm.LLMRequestError, "was not found"),
    ],
)  # fmt: skip
def test_claudes_errors_end_the_call_with_what_to_do(tmp_path, failure, raised, text):
    client = Client(failure)
    agent = make_agent("Tester", "Answer.", "light")
    with pytest.raises(raised, match=text):
        asyncio.run(run_agent(agent, "x", provider=provider(client, tmp_path)))
    assert len(client.requests) == 1


def test_a_schema_the_api_cant_take_is_answered_through_a_tool(tmp_path):
    finished = {"type": "tool_use", "id": "toolu_09", "name": "final_answer",
                "input": {"title": "Tea", "steps": ["boil"]}}  # fmt: skip
    client = Client(
        error(anthropic.BadRequestError, 400, "The compiled grammar is too large"),
        message(THOUGHT, finished, stop="tool_use"),
    )
    agent = make_agent("Tester", "Plan.", "thinking", output_type=Plan)
    result = asyncio.run(run_agent(agent, "Plan tea.", provider=provider(client, tmp_path)))
    assert result.final_output == Plan(title="Tea", steps=["boil"])
    refused, sent = client.requests
    assert "format" in refused["output_config"] and "format" not in sent["output_config"]
    assert sent["system"] == "Plan.\n\n" + claude.FINAL_NOTE
    assert [t["name"] for t in sent["tools"]] == ["final_answer"]
    assert "steps" in sent["tools"][0]["input_schema"]["properties"]  # the real schema
    assert sent["tool_choice"] == {"type": "auto"}  # Opus 5.5 can't be forced

    # A Haiku with nothing else to call is made to answer; an answer as text still counts.
    client.answers.append(message({"type": "text", "text": 'Here it is:\n```json\n{"title": '
                                   '"Tea", "steps": []}\n```'}, model=HAIKU))  # fmt: skip
    haiku = make_agent("Tester", "Plan.", "light", output_type=Plan)
    again = asyncio.run(run_agent(haiku, "Plan tea.", provider=provider(client, tmp_path)))
    assert again.final_output == Plan(title="Tea", steps=[])  # the fence and sentence dropped
    assert "format" not in client.requests[2]["output_config"]  # refused once: not tried again
    assert client.requests[2]["tool_choice"] == {"type": "tool", "name": "final_answer"}


def test_only_a_refused_format_marks_the_output_schema(tmp_path):
    """Found in the review of PR #17: a 400 about a tool's schema marked the output schema
    refused for good, and so did a refused format whose answer without it failed too."""
    client = Client(error(anthropic.BadRequestError, 400,
                          "tools.0.custom.input_schema: JSON schema is invalid"))  # fmt: skip
    agent = make_agent("Tester", "Plan.", "thinking", output_type=Plan)
    with pytest.raises(llm.LLMRequestError, match="input_schema"):
        asyncio.run(run_agent(agent, "Plan tea.", provider=provider(client, tmp_path)))
    assert len(client.requests) == 1 and not claude._REFUSED_SCHEMAS

    grammar = error(anthropic.BadRequestError, 400, "The compiled grammar is too large")
    plan = message({"type": "text", "text": '{"title": "Tea", "steps": []}'})
    client.answers += [grammar, error(anthropic.OverloadedError, 529, "Overloaded"), grammar, plan]
    result = asyncio.run(run_agent(agent, "Plan tea.", provider=provider(client, tmp_path)))
    assert result.final_output == Plan(title="Tea", steps=[])
    with_format = ["format" in r["output_config"] for r in client.requests[1:]]
    assert with_format == [True, False, True, False]  # the busy API's retry tried the format
    assert len(claude._REFUSED_SCHEMAS) == 1  # refused once the answer without it came


def test_a_final_answer_sent_back_gets_its_result():
    finished = {"type": "tool_use", "id": "toolu_09", "name": "final_answer", "input": {"a": 1}}
    response = claude.to_response(OPUS, message(THOUGHT, finished, stop="tool_use"))
    assert [item.type for item in response.output] == ["reasoning", "message"]
    assert response.output[1].content[0].text == '{"a": 1}'
    later = [{"role": "user", "content": "x"}, *response.to_input_items(),
             {"role": "user", "content": "And now?"}]  # fmt: skip
    assert claude.to_messages(later)[-1] == {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "toolu_09", "content": "Received."},
        {"type": "text", "text": "And now?"}]}  # fmt: skip
