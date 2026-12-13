"""OpenRouter specifics (since 2026-11-07): budget errors, invalid structured answers,
real cost per call, and closing the connection after a run."""

import asyncio

import httpx
import openai
import pytest
from agents.exceptions import ModelBehaviorError
from agents.items import ModelResponse
from agents.usage import Usage
from openai.types.responses import ResponseOutputMessage, ResponseOutputText

from app import config
from app.core.cache import ResponseCache
from app.core.llm import (
    BudgetExhaustedError,
    LLMInvalidOutputError,
    LLMRequestError,
    ManagedProvider,
    make_agent,
    read_usage_log,
    run_agent,
)
from app.core.schemas import RequirementsDoc
from tests import factories
from tests.test_llm import REQUEST, FakeModel, FakeProvider, managed


def status_error(status: int, body: dict) -> openai.APIStatusError:
    cls = {401: openai.AuthenticationError, 403: openai.PermissionDeniedError}.get(
        status, openai.APIStatusError
    )
    return cls("error", response=httpx.Response(status, request=REQUEST), body=body)


def answer(text: str, cost: float | None = None, output_tokens: int = 5) -> ModelResponse:
    message = ResponseOutputMessage(
        id="m",
        type="message",
        role="assistant",
        status="completed",
        content=[ResponseOutputText(type="output_text", text=text, annotations=[])],
    )
    usage = Usage(
        requests=1, input_tokens=10, output_tokens=output_tokens, total_tokens=10 + output_tokens
    )
    raw = {"cost": cost} if cost is not None else None
    return ModelResponse(output=[message], usage=usage, response_id=None, raw_usage=raw)


class Scripted(FakeModel):
    """Returns the scripted answers (or raises the scripted errors) in order."""

    async def get_response(self, *args, **kwargs):
        self.calls += 1
        self.inputs = [*getattr(self, "inputs", []), args[1]]
        self.settings = [*getattr(self, "settings", []), args[2]]
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return step


class ScriptedProvider(FakeProvider):
    def get_model(self, model_name):
        self.models.setdefault(model_name, Scripted(model_name, self.scripts.get(model_name, [])))
        return self.models[model_name]


LIGHT = config.MODELS["light"]


def run(provider, output_type=None):
    agent = make_agent("Tester", "Answer.", "light", output_type=output_type)
    return asyncio.run(run_agent(agent, "go", provider=provider))


@pytest.fixture(autouse=True)
def _api_mode(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")


def test_daily_budget_used_up_says_when_it_resets(tmp_path):
    body = {
        "code": 403,
        "message": "Key limit exceeded",
        "metadata": {"limit_source": "openrouter_key_limit", "resets_at": "2026-11-08T00:00:00Z"},
    }
    fake = ScriptedProvider({LIGHT: [status_error(403, body)]})
    with pytest.raises(BudgetExhaustedError, match="resets at 2026-11-08T00:00:00Z"):
        run(managed(fake, tmp_path))
    assert fake.models[LIGHT].calls == 1  # not retried


def test_no_credits_left(tmp_path):
    fake = ScriptedProvider({LIGHT: [status_error(402, {"code": 402, "message": "no credits"})]})
    with pytest.raises(BudgetExhaustedError, match="no credits left"):
        run(managed(fake, tmp_path))


def test_moderation_block_is_not_mistaken_for_a_budget_problem(tmp_path):
    body = {"code": 403, "message": "Flagged by moderation", "metadata": {}}
    fake = ScriptedProvider({LIGHT: [status_error(403, body)]})
    with pytest.raises(LLMRequestError, match="Flagged by moderation"):
        run(managed(fake, tmp_path))


def test_rejected_key_names_the_right_variable(tmp_path):
    fake = ScriptedProvider({LIGHT: [status_error(401, {"code": 401, "message": "bad"})]})
    with pytest.raises(LLMRequestError, match="OPENROUTER_API_KEY"):
        run(managed(fake, tmp_path))


def _valid_requirements_json() -> str:
    return factories.requirements(1, placeholder=True).model_dump_json(by_alias=True)


def test_invalid_structured_answer_is_asked_again_and_never_cached(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_CACHE_MODE", "record")
    bad_id = _valid_requirements_json().replace("REQ-NEW-1", "OQ-NEW-1", 1)
    fake = ScriptedProvider(
        {LIGHT: [answer(""), answer(bad_id), answer(_valid_requirements_json())]}
    )
    result = run(managed(fake, tmp_path), output_type=RequirementsDoc)
    assert isinstance(result.final_output, RequirementsDoc)
    assert fake.models[LIGHT].calls == 3
    assert len(read_usage_log()) == 3  # the invalid answers cost money too, so they're logged
    assert len(list((tmp_path / "cache").glob("*.json"))) == 1  # only the valid one is saved


def test_the_next_try_is_told_what_was_wrong(monkeypatch, tmp_path):
    """Karla's large project: the same question got the same invalid answer five times, and
    the job ended (step 48). The retry has the problem; the recorded key stays the same."""
    monkeypatch.setenv("LLM_CACHE_MODE", "record")
    bad_id = _valid_requirements_json().replace("REQ-NEW-1", "OQ-NEW-1", 1)
    fake = ScriptedProvider({LIGHT: [answer(bad_id), answer(_valid_requirements_json())]})
    run(managed(fake, tmp_path), output_type=RequirementsDoc)
    first, second = fake.models[LIGHT].inputs
    assert second[:-1] == ([{"role": "user", "content": first}] if isinstance(first, str)
                           else first)  # fmt: skip
    told = second[-1]["content"]
    assert told.startswith("Your last answer couldn't be used: ") and "OQ-NEW-1" in told
    monkeypatch.setenv("LLM_CACHE_MODE", "replay")
    again = ScriptedProvider({LIGHT: []})
    assert isinstance(run(managed(again, tmp_path), output_type=RequirementsDoc).final_output,
                      RequirementsDoc)  # fmt: skip


def test_every_call_has_an_output_limit(monkeypatch, tmp_path):
    """Karla's large project: one runaway answer of 131k tokens cost $0.09 (step 48)."""
    fake = ScriptedProvider({LIGHT: [answer("Hello")]})
    run(managed(fake, tmp_path))
    assert fake.models[LIGHT].settings[0].max_tokens == config.max_output_tokens() == 40_000
    monkeypatch.setenv("LLM_MAX_OUTPUT_TOKENS", "100")
    fake = ScriptedProvider({LIGHT: [answer("Hello")]})
    run(managed(fake, tmp_path))
    assert fake.models[LIGHT].settings[0].max_tokens == 100


def test_an_answer_cut_off_at_the_limit_is_asked_again_shorter_then_given_up(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_MAX_OUTPUT_TOKENS", "100")
    runaway = answer("Hello" * 50, output_tokens=100)
    fake = ScriptedProvider({LIGHT: [runaway, answer("Hello")]})
    assert run(managed(fake, tmp_path)).final_output == "Hello"
    assert (
        "cut off at the limit of 100 output tokens" in fake.models[LIGHT].inputs[1][-1]["content"]
    )
    fake = ScriptedProvider({LIGHT: [runaway] * 5})
    with pytest.raises(LLMInvalidOutputError, match="cut off twice at the limit of 100"):
        run(managed(fake, tmp_path))
    assert fake.models[LIGHT].calls == 2  # not five runaways
    assert len(read_usage_log()) == 4  # each one cost money, so each is logged


def test_a_provider_stopping_with_no_answer_is_asked_again(tmp_path):
    cut_off = ModelBehaviorError("finish_reason='length' but produced no assistant text")
    fake = ScriptedProvider({LIGHT: [cut_off, answer("Hello")]})
    assert run(managed(fake, tmp_path)).final_output == "Hello"
    assert fake.models[LIGHT].calls == 2


def test_a_provider_that_keeps_stopping_gives_an_error_the_app_handles(tmp_path):
    cut_off = ModelBehaviorError("finish_reason='length' but produced no assistant text")
    fake = ScriptedProvider({LIGHT: [cut_off] * 10})
    with pytest.raises(LLMInvalidOutputError):
        run(managed(fake, tmp_path))


def test_answers_that_stay_invalid_give_a_clear_error(tmp_path):
    fake = ScriptedProvider({LIGHT: [answer("not json")] * 5})
    with pytest.raises(LLMInvalidOutputError, match="don't match the required format"):
        run(managed(fake, tmp_path), output_type=RequirementsDoc)


def test_plain_text_agents_are_not_checked(tmp_path):
    fake = ScriptedProvider({LIGHT: [answer("just text")]})
    assert run(managed(fake, tmp_path)).final_output == "just text"


def test_real_cost_reported_by_the_provider_is_used(tmp_path):
    fake = ScriptedProvider({LIGHT: [answer("hi", cost=0.000123)]})
    run(managed(fake, tmp_path))
    assert read_usage_log()[-1]["cost_usd"] == pytest.approx(0.000123)


def test_without_reported_cost_the_estimate_is_used(tmp_path):
    fake = ScriptedProvider({LIGHT: [answer("hi")]})
    run(managed(fake, tmp_path))
    assert read_usage_log()[-1]["cost_usd"] == pytest.approx((10 * 0.30 + 5 * 1.20) / 1e6)


class ClosableClient:
    def __init__(self):
        self.closed = False

    async def close(self):
        self.closed = True


def test_connection_is_closed_after_the_run(tmp_path):
    clients = []

    def factory():
        provider = ScriptedProvider({LIGHT: [answer("one")]})
        provider._se_client = ClosableClient()
        clients.append(provider._se_client)
        return provider

    async def no_wait(seconds):
        pass

    provider = ManagedProvider(
        cache=ResponseCache(tmp_path / "c"), sleep=no_wait, inner_factory=factory
    )
    agent = make_agent("Tester", "Answer.", "light")
    asyncio.run(run_agent(agent, "go", provider=provider))
    assert [c.closed for c in clients] == [True]


def test_every_request_asks_for_providers_that_support_our_parameters():
    settings = make_agent("x", "y", "thinking").model_settings
    assert settings.extra_body == {"provider": {"require_parameters": True}}
    assert settings.preserve_raw_usage is True
