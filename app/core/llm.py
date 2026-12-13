"""The one way agents are created and run.

Every model call goes through `ManagedModel`, which adds:
- record/replay cache (see cache.py),
- retries with backoff on temporary errors, then a fallback model,
- a usage + cost line per call in `logs/usage.jsonl`,
- a spending cap per project (counted by the project's id, not its name).

Every agent run goes through `run_agent`, which also writes to the project's activity
feed (`events.jsonl`, behaviour rule R7): a line when it starts and when it ends (with
its cost and time), and one per tool call the model made (step 40). Lines written by our
code during a run (`log_event`: a check, a test run, a rule) carry the run's id, so the
feed shows what the model did and what our code did, each under its run.
"""

import asyncio
import json
import logging
import re
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import anthropic
import openai
from agents import (
    Agent,
    ModelSettings,
    RunConfig,
    RunHooks,
    Runner,
    RunResult,
    ToolExecutionConfig,
)
from agents.exceptions import ModelBehaviorError
from agents.items import ModelResponse
from agents.models.interface import Model, ModelProvider
from agents.models.openai_provider import OpenAIProvider
from agents.usage import Usage
from openai.types.shared import Reasoning
from pydantic import ValidationError

from app import config
from app.core.cache import CacheMissError, ResponseCache, key_of, request_payload
from app.core.masking import mask_text
from app.core.workspace import Workspace

log = logging.getLogger(__name__)

NO_PROJECT = "(no project)"


# ---------------------------------------------------------------- errors


class LLMError(RuntimeError):
    """Base class: a model call failed. The message is meant for the developer (R8)."""


class LLMUnavailableError(LLMError):
    """The model (and its fallback) kept failing with temporary errors."""


class LLMConnectionError(LLMUnavailableError):
    """OpenAI can't be reached at all (no internet). A fallback model wouldn't help."""


class BudgetExhaustedError(LLMError):
    """OpenAI says the key's quota is used up. Retrying won't help."""


class LLMInvalidOutputError(LLMError):
    """The model kept returning answers that don't match the required format."""


class LLMTimeLimitError(LLMError):
    """The call took longer than config.call_total_seconds() with all its tries (step 48).
    `unavailable`: its tries failed for lack of an answer (no answer, a server error), not
    for invalid answers, so a fallback model may still answer."""

    def __init__(self, message: str, *, unavailable: bool = False):
        super().__init__(message)
        self.unavailable = unavailable


class _InvalidOutput(Exception):
    """One answer didn't match the required format (retried like a temporary error)."""


class LLMRequestError(LLMError):
    """A permanent error (bad key, unknown model, invalid request)."""


__all__ = [
    "BudgetExhaustedError",
    "CacheMissError",
    "LLMConnectionError",
    "LLMError",
    "LLMInvalidOutputError",
    "LLMRequestError",
    "LLMUnavailableError",
    "ManagedProvider",
    "ProjectRef",
    "compute_cost",
    "make_agent",
    "project_ref",
    "run_agent",
    "run_agent_sync",
    "spending_status",
]


# ---------------------------------------------------------------- run context


@dataclass(frozen=True)
class ProjectRef:
    """The project usage-log lines belong to. Lines are matched by `id`, so a new
    project never inherits the costs of a deleted one with the same name."""

    name: str
    id: str
    # Projects made before ids existed: id-less lines with this name, from this time on.
    legacy_since: str | None = None

    def owns(self, record: dict[str, Any]) -> bool:
        if "project_id" in record:
            return record["project_id"] == self.id
        return (
            self.legacy_since is not None
            and record.get("project") == self.name
            and str(record.get("time", "")) >= self.legacy_since
        )


# Runs without a workspace (scripts) share one budget, as before ids existed.
NO_PROJECT_REF = ProjectRef(name=NO_PROJECT, id=NO_PROJECT, legacy_since="")


def project_ref(workspace: Path | None) -> ProjectRef:
    """Name and stable id of the project in this folder (gives it an id if it has none)."""
    if workspace is None:
        return NO_PROJECT_REF
    root = Path(workspace)
    root.mkdir(parents=True, exist_ok=True)  # events.jsonl is written there anyway
    ws = Workspace(root)
    project_id = ws.project_id
    return ProjectRef(root.name, project_id, ws.load_state().legacy_usage_since)


# Which agent and project the current model call belongs to (set by run_agent).
_current_agent: ContextVar[str] = ContextVar("current_agent", default="(unknown agent)")
_current_project: ContextVar[ProjectRef] = ContextVar("current_project", default=NO_PROJECT_REF)
_run_totals: ContextVar["_RunTotals | None"] = ContextVar("run_totals", default=None)
# How many run_agent calls are active in this task (agents can run agents).
_run_depth: ContextVar[int] = ContextVar("run_depth", default=0)
# The activity feed's id of the current run, and the project's phase when it started.
_current_run: ContextVar[str | None] = ContextVar("current_run", default=None)
_current_phase: ContextVar[str | None] = ContextVar("current_phase", default=None)


@dataclass
class _RunTotals:
    tokens: int = 0
    cost_usd: float = 0.0
    cached_calls: int = 0
    api_calls: int = 0
    fallbacks: list[str] = field(default_factory=list)


# ---------------------------------------------------------------- cost + usage log


def compute_cost(model: str, usage: Usage) -> float | None:
    """Cost in USD of one call, or None if the model has no known price."""
    prices = config.PRICES.get(model)
    if prices is None:
        return None
    input_price, cached_price, output_price = prices
    cached = usage.input_tokens_details.cached_tokens or 0
    uncached = max(usage.input_tokens - cached, 0)
    return (
        uncached * input_price + cached * cached_price + usage.output_tokens * output_price
    ) / 1_000_000


def _usage_log_path() -> Path:
    return config.logs_dir() / "usage.jsonl"


def _append_jsonl(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as file:
        file.write(json.dumps(record, ensure_ascii=False) + "\n")


def reported_cost(response: ModelResponse) -> float | None:
    """The real cost OpenRouter reports for a call (it depends on the provider it picked)."""
    raw = response.raw_usage or {}
    cost = raw.get("cost")
    return float(cost) if isinstance(cost, int | float) else None


def _log_usage(
    model: str,
    usage: Usage,
    *,
    cached: bool,
    provider_cost: float | None = None,
    seconds: float | None = None,
) -> float:
    if cached:
        cost: float | None = 0.0
    elif provider_cost is not None:
        cost = provider_cost
    else:
        cost = compute_cost(model, usage)  # estimate from config.PRICES
    if cost is None:
        log.warning("No price known for model %s; its cost is not counted.", model)
    record = {
        "time": datetime.now(UTC).isoformat(timespec="seconds"),
        "project": _current_project.get().name,  # for people reading the log
        "project_id": _current_project.get().id,  # what costs are counted by
        "agent": _current_agent.get(),
        "model": model,
        "input_tokens": usage.input_tokens,
        "cached_input_tokens": usage.input_tokens_details.cached_tokens or 0,
        "output_tokens": usage.output_tokens,
        "reasoning_tokens": usage.output_tokens_details.reasoning_tokens or 0,
        "cached": cached,
        "cost_usd": cost,
    }
    if _current_phase.get():
        record["phase"] = _current_phase.get()  # cost per phase (step 40)
    if seconds is not None:
        # How long the answer took: shows whether the deadline (LLM_CALL_DEADLINE_SECONDS)
        # is safe for the longest real answers (review of PR #9).
        record["seconds"] = round(seconds, 1)
    _append_jsonl(_usage_log_path(), record)
    totals = _run_totals.get()
    if totals is not None:
        totals.tokens += usage.input_tokens + usage.output_tokens
        totals.cost_usd += cost or 0.0
        if cached:
            totals.cached_calls += 1
        else:
            totals.api_calls += 1
    return cost or 0.0


def read_usage_log() -> list[dict[str, Any]]:
    path = _usage_log_path()
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


# ---------------------------------------------------------------- spending
# There is no cap of our own (removed 2026-12-11, at the developer's request): the
# provider's own budget and key limit still stop the calls (BudgetExhaustedError).


@dataclass
class SpendingStatus:
    project: str
    spent_usd: float

    @property
    def message(self) -> str:
        return f"Project {self.project!r} has used ${self.spent_usd:.2f}."


def spending_status(project: Path | ProjectRef | None = None) -> SpendingStatus:
    """How much a project (its workspace folder, or the current run's project) has spent."""
    if project is None:
        ref = _current_project.get()
    elif isinstance(project, ProjectRef):
        ref = project
    else:
        ref = project_ref(project)
    spent = sum(
        (record.get("cost_usd") or 0.0)
        for record in read_usage_log()
        if ref.owns(record) and not record.get("cached")
    )
    return SpendingStatus(project=ref.name, spent_usd=spent)


# ---------------------------------------------------------------- retry + fallback

_TEMPORARY_ERRORS = (
    openai.RateLimitError,
    openai.InternalServerError,
    openai.APITimeoutError,
    openai.APIConnectionError,
    # Claude's API (step 58): 429, 5xx and 529 (overloaded), and a connection that failed
    anthropic.RateLimitError,
    anthropic.InternalServerError,
    anthropic.APIConnectionError,
)
_API_ERRORS = (openai.APIError, anthropic.APIError)
_CONNECTION_ERRORS = (openai.APIConnectionError, anthropic.APIConnectionError)
_TIMEOUT_ERRORS = (openai.APITimeoutError, anthropic.APITimeoutError)


class _NoAnswer(Exception):
    """The provider kept the request open past config.call_deadline() without answering."""


def _error_body(error: Exception) -> dict[str, Any]:
    body = getattr(error, "body", None)
    return body if isinstance(body, dict) else {}


def _is_quota_error(error: Exception) -> bool:
    """Budget or credits used up: waiting a few seconds won't help.

    OpenRouter: 402 = no credits left; 403 with metadata.limit_source = a spent
    budget or key limit (e.g. the course's daily budget). OpenAI used 429 codes.
    Claude's API: 402, or a 400 saying the credit balance is too low (step 58).
    """
    if isinstance(error, anthropic.APIStatusError):
        return error.status_code == 402 or "credit balance is too low" in str(error).lower()
    if not isinstance(error, openai.APIStatusError):
        return False
    if error.status_code == 402:
        return True
    if error.status_code == 403 and _error_body(error).get("metadata", {}).get("limit_source"):
        return True
    return isinstance(error, openai.RateLimitError) and getattr(error, "code", None) in (
        "insufficient_quota",
        "billing_hard_limit_reached",
    )


def _budget_message(error: Exception) -> str:
    if isinstance(error, anthropic.APIError):
        return (
            "Your Claude API credits are used up. Add credits in the Claude Console "
            "(platform.claude.com, Billing), or run with the course's model (MODEL_SET=course)."
        )
    metadata = _error_body(error).get("metadata", {}) or {}
    resets_at = metadata.get("resets_at")
    if resets_at:
        return (
            f"Today's AI budget for the course key is used up. It resets at {resets_at} "
            "(UTC); you can continue after that."
        )
    if getattr(error, "status_code", None) == 402:
        return "The course key has no credits left. Ask the professor whether it can be topped up."
    return "The course key's budget is used up. Ask the professor whether it can be raised."


def _is_temporary(error: Exception) -> bool:
    if isinstance(error, (_InvalidOutput, _NoAnswer)):
        return True  # ask again: OpenRouter often picks another provider
    if _is_quota_error(error):
        return False
    if isinstance(error, _TEMPORARY_ERRORS):
        return True
    return isinstance(error, (openai.APIStatusError, anthropic.APIStatusError)) and (
        error.status_code >= 500 or error.status_code == 408
    )


def _permanent_error_message(error: Exception, model: str) -> str:
    if isinstance(error, anthropic.APIError):
        detail = (_error_body(error).get("error") or {}).get("message") or str(error)
        if isinstance(error, anthropic.AuthenticationError):
            return (
                "The Claude API refused the credentials. Sign in with `ant auth login`, or set "
                f"{config.CLAUDE_KEY_VARIABLE} in .env."
            )
        if isinstance(error, anthropic.NotFoundError):
            return f"Model {model} was not found on the Claude API: {detail}"
        return f"The Claude API rejected the request for model {model}: {detail}"
    if isinstance(error, openai.AuthenticationError):
        return (
            f"The API key was rejected. Check {config.API_KEY_VARIABLE} in .env "
            "(and whether the course still uses this key)."
        )
    if isinstance(error, openai.PermissionDeniedError):
        detail = _error_body(error).get("message") or str(error)
        return f"The request was refused (no access, or blocked by a moderation filter): {detail}"
    if isinstance(error, openai.NotFoundError):
        return f"Model {model} was not found, or no provider can serve the request right now."
    detail = _error_body(error).get("message") or str(error)
    return f"The AI provider rejected the request for model {model}: {detail}"


def _check_output(response: ModelResponse, output_schema: Any) -> None:
    """For agents with a structured output (requirements, design, ...): a final answer
    must be valid, or it is asked for again and never cached. Some OpenRouter providers
    sometimes return empty or invalid answers despite strict mode (measured: 4 of 10)."""
    if output_schema is None or output_schema.is_plain_text():
        return
    texts = []
    for item in response.output:
        kind = getattr(item, "type", None)
        if kind == "message":
            texts += [p.text for p in item.content if getattr(p, "type", None) == "output_text"]
        elif kind not in ("reasoning",):
            return  # a tool call or handoff: not the final answer yet
    text = "".join(texts).strip()
    if not text:
        raise _InvalidOutput("the answer was empty")
    try:
        output_schema.validate_json(text)
    except Exception as error:
        repaired, unwrapped = _repaired(output_schema, text)
        if repaired is None:
            # What is wrong with the JSON it meant, if there is one: "text: Field required"
            # tells the next try more than "Invalid JSON" about a fence around it.
            if unwrapped is not None:
                try:
                    output_schema.validate_json(unwrapped)
                except Exception as inner:
                    raise _InvalidOutput(_problem_of(output_schema, unwrapped, inner)) from error
            raise _InvalidOutput(_problem_of(output_schema, text, error)) from error
        _replace_answer(response, repaired)


_FENCED = re.compile(r"```(?:json|JSON)?\s*\n(.*?)\n?```", re.DOTALL)


def _repaired(output_schema: Any, text: str) -> tuple[str | None, str | None]:
    """The answer as it was meant, or None. Seen on 2026-12-13 (the Consistency Keeper on a
    ticket): the model wrote its JSON in a ```json fence, and left out fields it had nothing
    for (summary, affects), five times in a row, so the job failed. Tried here, only after the
    answer failed the check: the JSON in a fence, or between the first { and the last }; and
    an output type may fill fields it declares as safe to leave out (`repair`). Nothing is
    guessed beyond that, and the result must still pass the check. The instructions and the
    schema stay as they are, so the recorded answers still fit. Returns (the repaired answer
    or None, the first JSON found, to say what is wrong with it)."""
    candidates = [m.group(1) for m in _FENCED.finditer(text)]
    if "{" in text and "}" in text:
        candidates.append(text[text.index("{") : text.rindex("}") + 1])
    output_type = getattr(output_schema, "output_type", None)
    repair = getattr(output_type, "repair", None)
    unwrapped = None  # the first JSON found, repaired or not: what the model meant
    for candidate in [text, *candidates]:
        try:
            data = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(data, dict) and callable(repair):
            data = repair(data)
        answer = json.dumps(data, ensure_ascii=False)
        unwrapped = unwrapped or answer
        try:
            output_schema.validate_json(answer)
        except Exception:
            continue
        return answer, answer
    return None, unwrapped


def _replace_answer(response: ModelResponse, answer: str) -> None:
    """The repaired answer in place of the model's text, so the agent reads it (and a
    recording keeps it)."""
    first = True
    for item in response.output:
        if getattr(item, "type", None) != "message":
            continue
        for part in item.content:
            if getattr(part, "type", None) == "output_text":
                part.text = answer if first else ""
                first = False


def _check_tool_call(response: ModelResponse, settings: ModelSettings, tools: Any) -> None:
    """Claude's Opus 5.5 and Sonnet 5.5 can't be made to call a tool (step 58): they are asked
    with "auto" (claude.py), so an answer without the tool call that was asked for is asked
    for again, told what was missing."""
    choice = settings.tool_choice
    if not tools or choice in (None, "auto", "none"):
        return
    if any(getattr(item, "type", None) == "function_call" for item in response.output):
        return
    # An MCP tool choice carries the name (found in the review of PR #17: its repr was sent)
    name = getattr(choice, "name", None) or choice
    wanted = "one of your tools" if choice == "required" else f"the tool {name}"
    raise _InvalidOutput(f"it called no tool; answer by calling {wanted}")


def _problem_of(output_schema: Any, text: str, error: Exception) -> str:
    """What was wrong, short enough to tell the model (step 48). The SDK's own message is
    only "Invalid JSON when parsing model output" (it leaves out the model's data), so the
    answer is checked again here for the validation error itself."""
    adapter = getattr(output_schema, "_type_adapter", None)
    if adapter is not None:
        try:
            adapter.validate_json(text, strict=True)
        except ValidationError as invalid:
            return "; ".join(
                f"{'.'.join(str(p) for p in e['loc']) or 'the answer'}: {e['msg']}"
                for e in invalid.errors()[:5]
            )[:500]
        except Exception:  # noqa: BLE001 - only for a better message; the error below stays
            pass
    return str(error)[:300]


def _limited(args: tuple) -> tuple:
    """The call's arguments with the output limit (config.max_output_tokens, step 48)."""
    settings: ModelSettings = args[2]
    limit = config.max_output_tokens()
    if settings.max_tokens is not None and settings.max_tokens <= limit:
        return args
    return (*args[:2], replace(settings, max_tokens=limit), *args[3:])


def _out_of_time(
    model: str, tries: int, error: Exception | None, window: float
) -> LLMTimeLimitError:
    """`window`: the seconds this model had (all of the call's time, or its share of it)."""
    took = f"{window / 60:.0f} min" if window >= 60 else f"{window:.3g} s"
    last = f"; last problem: {error}" if error is not None and str(error) else ""
    return LLMTimeLimitError(
        f"{model} gave no usable answer within {took} ({tries} {'try' if tries == 1 else 'tries'}"
        f"{last}). The job stopped "
        "instead of waiting on; please try again later (LLM_CALL_TOTAL_SECONDS).",
        unavailable=error is not None and not isinstance(error, _InvalidOutput),
    )


def _with_feedback(args: tuple, problem: str) -> tuple:
    """The call's arguments with one more message: why the last answer couldn't be used.
    Only for the retry: the recorded answer's key stays the original question's."""
    system_instructions, given, *rest = args
    feedback = {
        "role": "user",
        "content": f"Your last answer couldn't be used: {problem}. Answer again in the required "
        "format, and fix that.",
    }
    history = [{"role": "user", "content": given}] if isinstance(given, str) else list(given)
    return (system_instructions, [*history, feedback], *rest)


class ManagedModel(Model):
    """Wraps a real model with cache, retries, fallback, usage log, and cap."""

    def __init__(self, model_name: str, provider: "ManagedProvider"):
        self.model_name = model_name
        self.provider = provider

    async def get_response(
        self,
        system_instructions,
        input,
        model_settings,
        tools,
        output_schema,
        handoffs,
        tracing,
        *,
        previous_response_id=None,
        conversation_id=None,
        prompt=None,
    ) -> ModelResponse:
        mode = config.cache_mode()
        cache = self.provider.cache
        payload = request_payload(
            model=self.model_name,
            system_instructions=system_instructions,
            input=input,
            model_settings=model_settings,
            tools=tools,
            output_schema=output_schema,
            handoffs=handoffs,
        )
        key = key_of(payload)

        save = mode == "record"
        if mode in ("record", "replay"):
            saved = cache.get(key)
            if saved is not None:
                if config.cache_backfill():
                    cache.remember_request(key, payload)
                _log_usage(self.model_name, saved.usage, cached=True)
                return saved
            if mode == "replay":
                fallback = config.replay_fallback()
                if "nearest" in fallback:
                    near = cache.nearest(payload, config.replay_max_diff())
                    if near is not None:
                        answer, near_key, diff = near
                        log.warning(
                            "Replay: no saved answer for this %s call (agent %r); using the "
                            "one for almost the same question (%s, %d character(s) differ).",
                            self.model_name,
                            _current_agent.get(),
                            near_key[:12],
                            diff,
                        )
                        _log_usage(self.model_name, answer.usage, cached=True)
                        return answer
                if "live" not in fallback:
                    raise CacheMissError(
                        f"Replay mode: no saved answer for this {self.model_name} call "
                        f"(agent {_current_agent.get()!r}). Record it first with "
                        "LLM_CACHE_MODE=record."
                    )
                log.warning(
                    "Replay: no saved answer for this %s call (agent %r); asking the model.",
                    self.model_name,
                    _current_agent.get(),
                )
                save = True

        call_args = (system_instructions, input, model_settings, tools, output_schema, handoffs)
        call_kwargs = {
            "tracing": tracing,
            "previous_response_id": previous_response_id,
            "conversation_id": conversation_id,
            "prompt": prompt,
        }
        # Every API answer (also an invalid one that is retried) is logged with its cost
        # inside _call_with_retries.
        response, used_model = await self._call_with_fallback(call_args, call_kwargs)

        if save:
            meta = {"model": used_model, "agent": _current_agent.get()}
            if mode == "replay":
                meta["live_fallback"] = True
            cache.put(key, response, meta=meta, payload=payload)
        return response

    async def _call_with_fallback(self, args, kwargs) -> tuple[ModelResponse, str]:
        started = time.monotonic()
        until = started + config.call_total_seconds()  # for every try, fallback too
        fallback = config.FALLBACK.get(self.model_name)
        # Review of PR #12: two hung tries used up all the time, so the fallback was never
        # tried. With a fallback, the model gets half of the time, the fallback the rest.
        own = started + config.call_total_seconds() / 2 if fallback else until
        try:
            return (
                await self._call_with_retries(self.model_name, args, kwargs, own),
                self.model_name,
            )
        except LLMConnectionError:
            raise  # the fallback is on the same server
        except (LLMUnavailableError, LLMTimeLimitError) as first_error:
            if not fallback:
                raise
            if isinstance(first_error, LLMTimeLimitError) and not first_error.unavailable:
                raise  # it answered, but not usably: the time went on that
            log.warning("%s unavailable, switching to fallback %s", self.model_name, fallback)
            totals = _run_totals.get()
            if totals is not None:
                totals.fallbacks.append(f"{self.model_name} -> {fallback}")
            try:
                return await self._call_fallback(fallback, args, kwargs, until), fallback
            except LLMUnavailableError:
                raise LLMUnavailableError(
                    f"{self.model_name} and its fallback {fallback} are both unavailable "
                    "right now. Please try again in a few minutes."
                ) from first_error

    async def _call_fallback(self, model: str, args, kwargs, until: float) -> ModelResponse:
        try:
            return await self._call_with_retries(model, args, kwargs, until)
        except LLMRequestError:
            # The fallback model may not support our reasoning setting:
            # try once more with the model's default reasoning.
            settings: ModelSettings = args[2]
            if settings.reasoning is None:
                raise
            args = (*args[:2], replace(settings, reasoning=None), *args[3:])
            return await self._call_with_retries(model, args, kwargs, until)

    async def _call_with_retries(self, model: str, args, kwargs, until: float) -> ModelResponse:
        inner = self.provider.inner.get_model(model)
        delays = list(config.RETRY_DELAYS)
        attempt = 0
        window = until - time.monotonic()  # this model's time, for the message
        args = _limited(args)  # applied here: the recorded answer's key stays the same
        limit = args[2].max_tokens
        asked = args  # the next try's arguments: with what was wrong, after an invalid answer
        cut_off = 0  # answers that reached the output limit
        error: Exception | None = None
        while True:
            attempt += 1
            started = time.monotonic()
            deadline = min(config.call_deadline(), until - started)
            if deadline <= 0:
                raise _out_of_time(model, attempt - 1, error, window)
            try:
                try:
                    response = await asyncio.wait_for(
                        inner.get_response(*asked, **kwargs), deadline
                    )
                except TimeoutError as timeout:
                    # Not in the usage log: a cancelled request has no usage to read, so
                    # if the provider bills it anyway, the spending cap doesn't see it.
                    log.warning(
                        "%s: no answer after %.0f s; giving up on this request", model, deadline
                    )
                    raise _NoAnswer(f"no answer after {deadline:.0f} s") from timeout
                except ModelBehaviorError as invalid:
                    # Seen when re-recording in step 12: a provider stopped at its length
                    # limit with no answer. Asked again like any invalid answer; before,
                    # this ended the job and lost the Architect's finished change.
                    if "length" in str(invalid):
                        cut_off += 1
                    raise _InvalidOutput(str(invalid)[:300]) from invalid
                _log_usage(
                    model,
                    response.usage,
                    cached=False,
                    provider_cost=reported_cost(response),
                    seconds=time.monotonic() - started,
                )
                if limit and (response.usage.output_tokens or 0) >= limit:
                    # Karla's large project: one runaway answer of 131k tokens (step 48).
                    cut_off += 1
                    raise _InvalidOutput(
                        f"it was cut off at the limit of {limit} output tokens; answer shorter"
                    )
                _check_output(response, args[4])
                if config.is_claude(model):
                    _check_tool_call(response, args[2], args[3])
                return response
            except Exception as caught:
                error = caught
                if cut_off >= 2:
                    raise LLMInvalidOutputError(
                        f"The AI's answers were cut off twice at the limit of {limit} output "
                        "tokens (LLM_MAX_OUTPUT_TOKENS). Please try again, or ask for less at "
                        "once."
                    ) from error
                if isinstance(error, _InvalidOutput) and not delays:
                    raise LLMInvalidOutputError(
                        f"The AI returned {attempt} answers in a row that don't match the "
                        f"required format. Last problem: {error}"
                    ) from error
                if _is_quota_error(error):
                    raise BudgetExhaustedError(_budget_message(error)) from error
                if not _is_temporary(error):
                    if isinstance(error, _API_ERRORS):
                        raise LLMRequestError(_permanent_error_message(error, model)) from error
                    raise
                if not delays:
                    if isinstance(error, _CONNECTION_ERRORS) and not isinstance(
                        error, _TIMEOUT_ERRORS
                    ):
                        raise LLMConnectionError(
                            "Can't reach the AI provider. Check your internet connection and "
                            "try again."
                        ) from error
                    raise LLMUnavailableError(
                        f"{model} failed {attempt} times in a row ({type(error).__name__})."
                    ) from error
                delay = delays.pop(0)
                if time.monotonic() + delay >= until:
                    raise _out_of_time(model, attempt, error, window) from error
                log.info("%s: %s, retrying in %ss", model, type(error).__name__, delay)
                if isinstance(error, _InvalidOutput):
                    # Karla's large project (step 48): the same question got the same invalid
                    # answer five times, and the job ended. The next try is told what was wrong.
                    asked = _with_feedback(args, str(error))
                await self.provider.sleep(delay)

    def stream_response(self, *args, **kwargs) -> AsyncIterator[Any]:
        raise NotImplementedError(
            "Streaming is not supported by ManagedModel; run agents with run_agent()."
        )


class ManagedProvider(ModelProvider):
    """Model provider used for every agent run (passed to the SDK via RunConfig)."""

    def __init__(
        self,
        inner: ModelProvider | None = None,
        cache: ResponseCache | None = None,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
        inner_factory: Callable[[], ModelProvider] | None = None,
    ):
        self._fixed_inner = inner
        self._inner_factory = inner_factory or _RoutingProvider
        self._loop_inner: tuple[asyncio.AbstractEventLoop, ModelProvider] | None = None
        self._cache = cache
        self.sleep = sleep

    @property
    def inner(self) -> ModelProvider:
        """The real model provider. A new OpenAI client is created for each event
        loop: a client can't be reused after its loop is closed (every
        asyncio.run() call, e.g. each agent job in a background thread, has its own)."""
        if self._fixed_inner is not None:
            return self._fixed_inner
        loop = asyncio.get_running_loop()
        if self._loop_inner is None or self._loop_inner[0] is not loop:
            self._loop_inner = (loop, self._inner_factory())
        return self._loop_inner[1]

    @property
    def cache(self) -> ResponseCache:
        return self._cache or ResponseCache(config.cache_dir())

    def get_model(self, model_name: str | None) -> Model:
        return ManagedModel(model_name or config.model_for("", "light"), self)

    async def release(self) -> None:
        """Close this event loop's HTTP clients. Without this, a client is cleaned up
        after its loop has closed, which prints "Event loop is closed" errors."""
        if self._loop_inner is None or self._loop_inner[0] is not asyncio.get_running_loop():
            return
        inner = self._loop_inner[1]
        self._loop_inner = None
        providers = getattr(inner, "providers", None) or {"": inner}
        for provider in providers.values():
            client = getattr(provider, "_se_client", None)
            if client is not None:
                await client.close()


class _RoutingProvider(ModelProvider):
    """Claude models (claude-...) to Anthropic's own API, every other model to OpenRouter
    (step 58). Each is made when first needed: a run on Claude needs no OpenRouter key."""

    def __init__(self):
        self.providers: dict[str, ModelProvider] = {}

    def get_model(self, model_name: str | None) -> Model:
        name = model_name or config.model_for("", "light")
        kind = "claude" if config.is_claude(name) else "openrouter"
        if kind not in self.providers:
            self.providers[kind] = _claude_provider() if kind == "claude" else _openai_provider()
        return self.providers[kind].get_model(name)


def _claude_provider() -> ModelProvider:
    from app.core.claude import ClaudeProvider  # it imports this module

    return ClaudeProvider()


def _openai_provider() -> ModelProvider:
    config.require_api_key()
    # OpenRouter speaks the OpenAI Chat Completions API (not the Responses API).
    # max_retries=0: our own retry policy is the only one.
    client = openai.AsyncOpenAI(
        base_url=config.base_url(),
        api_key=config.api_key(),
        max_retries=0,
        timeout=config.request_timeout(),
    )
    provider = OpenAIProvider(openai_client=client, use_responses=False)
    provider._se_client = client  # closed by ManagedProvider.release() (the SDK doesn't)
    return provider


_default_provider: ManagedProvider | None = None


def default_provider() -> ManagedProvider:
    global _default_provider
    if _default_provider is None:
        _default_provider = ManagedProvider()
    return _default_provider


# ---------------------------------------------------------------- public API


def make_agent(
    name: str,
    instructions: str,
    tier: config.Tier,
    *,
    tools: list[Any] | None = None,
    output_type: Any = None,
    mcp_servers: list[Any] | None = None,
    tool_choice: str | None = None,
    failed: int = 0,
) -> Agent:
    """Create an agent with its model and the reasoning effort of its tier.
    `tool_choice` (a tool name) makes the first step call that tool; afterwards the
    model is free again (the SDK resets it), so it can't loop on the tool.
    `failed`: rounds before this one that failed our checks (step 44, the cascade)."""
    return Agent(
        name=name,
        instructions=instructions,
        model=config.model_for(name, tier),
        model_settings=ModelSettings(
            reasoning=Reasoning(effort=effort(tier, failed)),
            extra_body=config.ROUTING,  # only providers supporting tools/structured output
            preserve_raw_usage=True,  # keeps OpenRouter's real cost per call
            tool_choice=tool_choice,
        ),
        tools=tools or [],
        output_type=output_type,
        mcp_servers=mcp_servers or [],
    )


# ---------------------------------------------------------------- the cascade (step 44)


def effort(tier: config.Tier, failed: int = 0) -> str:
    """The reasoning effort of a round: its tier's, one step more per round before it that
    failed our checks (none → low → medium → high). With the cascade off, the tier's."""
    base = config.REASONING[tier]
    if failed <= 0 or not config.cascade():
        return base
    steps = config.EFFORTS
    return steps[min(steps.index(base) + failed, len(steps) - 1)]


def more_reasoning(
    workspace: Path | None, agent: str, tier: config.Tier, failed: int, reason: str
) -> str:
    """The effort of the next round, written to the activity feed when the cascade raises
    it: "Round 2 with more reasoning (low → medium)", with the failed check as the reason."""
    now = effort(tier, failed)
    before = effort(tier, failed - 1) if failed > 0 else now
    if now != before:
        log_event(
            workspace,
            agent,
            f"Round {failed + 1} with more reasoning ({before} → {now})",
            reason,
            kind="code",
        )
    return now


def raise_effort(agent: Agent, tier: config.Tier, failed: int) -> None:
    """For an agent that is asked again in the same object (DevOps): the next round's
    effort."""
    agent.model_settings = replace(
        agent.model_settings, reasoning=Reasoning(effort=effort(tier, failed))
    )


def _write_event(workspace: Path | None, record: dict[str, Any]) -> None:
    if workspace is not None:
        _append_jsonl(Path(workspace) / "events.jsonl", record)


def log_event(
    workspace: Path | None,
    agent: str,
    action: str,
    why: str | None = None,
    kind: Literal["code", "model"] = "code",
) -> None:
    """Show what our code did in the activity feed (R7): a check and its verdict, a test
    run, a rule applied ("Structure check: 2 differences → sent back"). During an agent
    run it is shown under that run. `kind="model"` for a decision the model made."""
    record: dict[str, Any] = {
        "time": datetime.now(UTC).isoformat(timespec="seconds"),
        "agent": agent,
        "action": action,
        "why": why,
        "status": "done",
        "kind": kind,
    }
    if _current_run.get():
        record["run"] = _current_run.get()
    _write_event(workspace, record)


SHORT = 160  # characters of a tool call's arguments and of its result in the feed


def short(value: Any, limit: int = SHORT) -> str:
    """A tool call's arguments or result as the feed shows them: one line, cut, and with
    secrets masked (the same rule as the recorder's, R13)."""
    value = _mcp_text(value)
    if isinstance(value, str):
        text = value
    else:
        try:
            text = json.dumps(value, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            text = str(value)
    text = mask_text(" ".join(text.split()))
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _mcp_text(value: Any) -> Any:
    """An MCP tool's answer ({"type": "text", "text": …}, or a list of them) as its text."""
    if isinstance(value, str) and value.lstrip().startswith(("{", "[")):
        try:
            value = json.loads(value)
        except ValueError:
            return value
    items = value if isinstance(value, list) else [value]
    if items and all(isinstance(i, dict) and i.get("type") == "text" for i in items):
        return " ".join(str(i.get("text", "")) for i in items)
    return value


class _ToolLog(RunHooks):
    """Each tool call of a run in the feed, as it happens: the tool, its arguments and its
    result, short (step 40)."""

    def __init__(self, workspace: Path | None, run: str):
        self.workspace, self.run = workspace, run
        self.started: dict[str, float] = {}

    @staticmethod
    def _call_id(context: Any) -> str:
        return str(getattr(context, "tool_call_id", "") or id(context))

    async def on_tool_start(self, context, agent, tool) -> None:
        self.started[self._call_id(context)] = time.monotonic()

    async def on_tool_end(self, context, agent, tool, result) -> None:
        began = self.started.pop(self._call_id(context), None)
        arguments: Any = getattr(context, "tool_arguments", None) or ""
        try:
            arguments = json.loads(arguments) if arguments else {}
        except ValueError:
            pass
        record: dict[str, Any] = {
            "time": datetime.now(UTC).isoformat(timespec="seconds"),
            "run": self.run,
            "agent": agent.name,
            "kind": "tool",
            "tool": getattr(tool, "name", type(tool).__name__),
            "arguments": short(arguments) if arguments not in ({}, "") else "",
            "result": short(result),
        }
        if began is not None:
            record["seconds"] = round(time.monotonic() - began, 1)
        _write_event(self.workspace, record)


def _phase_of(workspace: Path | None) -> str | None:
    if workspace is None or not (Path(workspace) / "state.json").exists():
        return None
    try:
        return Workspace(Path(workspace)).load_state().phase
    except Exception:  # a half-made project: no phase, nothing breaks
        return None


async def run_agent(
    agent: Agent,
    input: Any,
    workspace: Path | None = None,
    *,
    action: str | None = None,
    why: str | None = None,
    provider: ManagedProvider | None = None,
    max_turns: int = 10,
) -> RunResult:
    """Run an agent. The only way agents are run in this project."""
    project = project_ref(workspace)
    provider = provider or default_provider()
    depth_token = _run_depth.set(_run_depth.get() + 1)
    totals = _RunTotals()
    run_id = uuid.uuid4().hex[:10]
    parent = _current_run.get()
    phase = _phase_of(workspace)
    tokens = (
        _current_agent.set(agent.name),
        _current_project.set(project),
        _run_totals.set(totals),
        _current_run.set(run_id),
        _current_phase.set(phase or _current_phase.get()),
    )
    event: dict[str, Any] = {
        "time": datetime.now(UTC).isoformat(timespec="seconds"),
        "agent": agent.name,
        "action": action or "run",
        "why": why,
        "run": run_id,
        "kind": "run",  # the model's work; its tool calls and our checks follow under it
    }
    if parent:
        event["parent"] = parent
    if phase:
        event["phase"] = phase
    _write_event(workspace, {**event, "status": "running"})  # shown while it runs
    began = time.monotonic()
    try:
        result = await Runner.run(
            agent,
            input,
            max_turns=max_turns,
            hooks=_ToolLog(workspace, run_id),
            run_config=RunConfig(
                model_provider=provider,
                tracing_disabled=not config.tracing_enabled(),
                # A turn's tool calls run one after the other, in the model's order: DevOps
                # wrote RUNNING.md and called deploy_check in one turn, and the check, run at
                # the same time, sometimes found the file missing (step 52).
                tool_execution=ToolExecutionConfig(max_function_tool_concurrency=1),
            ),
        )
    except Exception as error:
        _write_event(
            workspace,
            {**event, "status": "failed", "error": str(error), **_totals_fields(totals),
             "seconds": round(time.monotonic() - began, 1)},
        )  # fmt: skip
        raise
    else:
        _write_event(
            workspace,
            {
                **event,
                "status": "done",
                **_totals_fields(totals),
                "seconds": round(time.monotonic() - began, 1),
            },
        )
        return result
    finally:
        _current_agent.reset(tokens[0])
        _current_project.reset(tokens[1])
        _run_totals.reset(tokens[2])
        _current_run.reset(tokens[3])
        _current_phase.reset(tokens[4])
        _run_depth.reset(depth_token)
        if _run_depth.get() == 0:
            await provider.release()  # the outermost run closes the connection


def _totals_fields(totals: _RunTotals) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "tokens": totals.tokens,
        "cost_usd": round(totals.cost_usd, 6),
        "api_calls": totals.api_calls,
        "cached_calls": totals.cached_calls,
    }
    if totals.fallbacks:
        fields["fallbacks"] = totals.fallbacks
    return fields


def run_agent_sync(agent: Agent, input: Any, workspace: Path | None = None, **kwargs) -> RunResult:
    """Convenience wrapper for scripts (not for use inside a running event loop)."""
    return asyncio.run(run_agent(agent, input, workspace, **kwargs))
