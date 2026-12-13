"""Claude models through Anthropic's own API (step 58), to compare them with the course's model.

The course allows one model (DeepSeek, through OpenRouter). For a comparison the environment can
run its agents on Claude models with the developer's own Claude API credits: MODEL_SET=claude
(see config.py) gives each agent Opus, Sonnet or Haiku. Everything else stays as it is: the
agents, their tools and checks, the cache, the retries and the usage log; only the model behind
`ManagedModel` changes. Anthropic's own SDK is used (not its OpenAI-compatible endpoint), so
thinking, structured output and prompt caching work as Claude documents them.

What differs from the OpenAI-shaped items the Agents SDK passes between turns:
- Claude's answer is kept whole (thinking, text and tool calls in their order) on a reasoning
  item and sent back exactly so: a thinking block is bound to the conversation before it, and a
  changed history makes the API drop it.
- Opus 5.5 and Sonnet 5.5 refuse a forced tool call (tool_choice "required" or a tool's name):
  they are asked with "auto", and `ManagedModel` asks again when no tool was called.
- Their thinking can't be switched off: the tiers' reasoning effort becomes Claude's effort
  ("none" and "low" are both "low").
- The API reports no cost: it is computed here from the usage and the price list below.
"""

import copy
import hashlib
import itertools
import json
import os
import time
from pathlib import Path
from typing import Any

import anthropic
from agents.exceptions import UserError
from agents.items import ModelResponse
from agents.model_settings import ModelSettings
from agents.models.fake_id import FAKE_RESPONSES_ID
from agents.models.interface import Model, ModelProvider
from agents.tool import FunctionTool
from agents.usage import Usage
from openai.types.responses import (
    ResponseFunctionToolCall,
    ResponseOutputMessage,
    ResponseOutputText,
    ResponseReasoningItem,
)
from openai.types.responses.response_usage import InputTokensDetails, OutputTokensDetails

from app import config
from app.core import llm  # llm imports this module only when a Claude model is first used

# Where an answer's own content travels on its reasoning item (in `provider_data`).
ANSWER = "claude_answer"

# Server-side fallback: a request Opus or Sonnet declines for policy reasons is run again on a
# model the API picks, in the same call. Thinking binding: a block whose conversation changed is
# dropped instead of failing the request (it happens when an answer is asked again with what was
# wrong, see llm._with_feedback: that answer's thinking saw the feedback, the history doesn't).
BETAS = ["server-side-fallback-2026-07-01", "thinking-binding-controls-2026-08-01"]
THINKING = {"type": "adaptive", "block_binding": {"prefix_mismatch_behavior": "drop_block"}}

# Models that refuse tool_choice "any" and "tool" with a 400.
NOT_FORCED = {
    "claude-opus-5-5",
    "claude-sonnet-5-5",
    "claude-fable-5-1",
    "claude-fable-5-2",
    "claude-mythos-5-1",
    "claude-mythos-5-2",
}

# Our reasoning efforts (config.EFFORTS) as Claude's. Claude's thinking can't be turned off.
EFFORT = {"none": "low", "minimal": "low", "low": "low", "medium": "medium", "high": "high"}

DEFAULT_MAX_TOKENS = 16000

# USD per 1M tokens: input, 5-minute cache write, cache read, output (platform.claude.com/docs/
# en/about-claude/pricing, 2026-12-11). Haiku 5.5 costs more for prompts over 100,000 tokens.
# The earlier models too: CLAUDE_MODELS may choose one, and a server-side fallback may answer
# with one (found in the review of PR #17: such calls were left out of the cost, or priced as
# the model asked for). A cache write costs 1.25× the input, a read 0.1× (less where noted).
PRICES: dict[str, tuple[float, float, float, float]] = {
    "claude-opus-5-5": (4.00, 5.00, 0.20, 20.00),
    "claude-sonnet-5-5": (2.00, 2.50, 0.10, 10.00),
    "claude-haiku-5-5": (0.10, 0.125, 0.01, 0.50),
    "claude-fable-5-2": (8.00, 10.00, 0.20, 40.00),
    "claude-fable-5-1": (10.00, 12.50, 0.25, 50.00),
    "claude-opus-5": (5.00, 6.25, 0.50, 25.00),
    "claude-opus-4-8": (5.00, 6.25, 0.50, 25.00),
    "claude-opus-4-7": (5.00, 6.25, 0.50, 25.00),
    "claude-opus-4-6": (5.00, 6.25, 0.50, 25.00),
    "claude-sonnet-5": (2.00, 2.50, 0.20, 10.00),
    "claude-sonnet-4-6": (3.00, 3.75, 0.30, 15.00),
    "claude-haiku-4-5": (1.00, 1.25, 0.10, 5.00),
}
LONG_PROMPT = 100_000
LONG_PRICES: dict[str, tuple[float, float, float, float]] = {
    "claude-haiku-5-5": (0.50, 0.625, 0.05, 2.50),
}


class ClaudeRefusal(llm.LLMRequestError):
    """Claude (and its fallback) declined the request: asking again won't help."""


# ---------------------------------------------------------------- the request


def _text_of(content: Any) -> str:
    """The text of a message's content: a string, or a list of text parts."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    texts = []
    for part in content:
        part = part if isinstance(part, dict) else part.model_dump(exclude_unset=True)
        if part.get("type") in ("input_text", "output_text", "text"):
            texts.append(part.get("text") or "")
        elif part.get("type") == "refusal":
            texts.append(part.get("refusal") or "")
        else:
            raise UserError(f"Claude models here take text only, not {part.get('type')!r}.")
    return "\n\n".join(t for t in texts if t)


def _add(messages: list[dict[str, Any]], role: str, blocks: list[dict[str, Any]]) -> None:
    if not blocks:
        return
    if messages and messages[-1]["role"] == role:
        messages[-1]["content"].extend(blocks)
    else:
        messages.append({"role": role, "content": blocks})


FINAL = "final_answer"  # the tool whose input is the answer, for a schema the API refused
FINAL_NOTE = (
    f"When you are done, call the tool {FINAL} once: its input is your final answer. Don't write "
    "the final answer as text."
)


def to_messages(items: str | list[Any]) -> list[dict[str, Any]]:
    """The Agents SDK's input items as Claude's messages.

    A Claude answer comes back as a reasoning item that carries the answer as Claude gave it,
    followed by its text and tool calls as separate items (what the SDK works with): the answer
    is sent whole, and those items are left out. Tool results that follow each other go into one
    user message, as Claude expects them."""
    if isinstance(items, str):
        items = [{"role": "user", "content": items}]
    messages: list[dict[str, Any]] = []
    sent: set[str] = set()  # tool calls already in a whole answer
    in_answer = False  # right after a whole answer: its text is in it already
    owed: list[str] = []  # final_answer calls in an answer sent back: each needs its result

    def settle() -> None:
        _add(messages, "user", [{"type": "tool_result", "tool_use_id": call_id,
                                 "content": "Received."} for call_id in owed])  # fmt: skip
        owed.clear()

    for raw in items:
        item = raw if isinstance(raw, dict) else raw.model_dump(exclude_unset=True)
        kind, role = item.get("type"), item.get("role")
        if kind == "reasoning":
            answer = (item.get("provider_data") or {}).get(ANSWER)
            if answer and answer.get("content"):
                content = copy.deepcopy(answer["content"])
                _add(messages, "assistant", content)
                calls = [b for b in content if b.get("type") == "tool_use"]
                sent = {b["id"] for b in calls}
                owed += [b["id"] for b in calls if b.get("name") == FINAL]
                in_answer = True
            continue
        if kind == "function_call":
            if item.get("call_id") in sent:
                continue
            arguments = item.get("arguments") or "{}"
            try:
                parsed = json.loads(arguments)
            except ValueError:
                parsed = {"arguments": arguments}
            _add(messages, "assistant", [{"type": "tool_use", "id": item["call_id"],
                                          "name": item["name"], "input": parsed}])  # fmt: skip
            continue
        if kind == "function_call_output":
            in_answer = False
            if owed:
                settle()
            output = _text_of(item.get("output")) or "(no output)"
            _add(messages, "user", [{"type": "tool_result", "tool_use_id": item["call_id"],
                                     "content": output}])  # fmt: skip
            continue
        if role == "assistant":
            text = _text_of(item.get("content"))
            if not in_answer and text:
                _add(messages, "assistant", [{"type": "text", "text": text}])
            continue
        if role in ("user", "system", "developer"):
            in_answer = False
            if owed:
                settle()
            text = _text_of(item.get("content"))
            if role != "user":
                text = f"(Instructions) {text}"
            if text:
                _add(messages, "user", [{"type": "text", "text": text}])
            continue
        raise UserError(f"Claude models here can't take an input item of type {kind or role!r}.")
    if owed:
        settle()
    return messages


def _tool(tool: Any) -> dict[str, Any]:
    """A function tool as Claude's. Not `strict`: the SDK checks the arguments itself and tells
    the model what was wrong, while a strict schema the API can't compile fails the request."""
    if not isinstance(tool, FunctionTool):
        raise UserError(f"Claude models here take function tools only, not {type(tool).__name__}.")
    return {"name": tool.name, "description": tool.description or tool.name,
            "input_schema": tool.params_json_schema}  # fmt: skip


def _handoff(handoff: Any) -> dict[str, Any]:
    return {"name": handoff.tool_name, "description": handoff.tool_description,
            "input_schema": handoff.input_json_schema}  # fmt: skip


def _tool_choice(model: str, settings: ModelSettings) -> dict[str, Any]:
    choice = settings.tool_choice
    if choice == "none":
        return {"type": "none"}
    if choice in (None, "auto") or model in NOT_FORCED:
        found: dict[str, Any] = {"type": "auto"}
    elif choice == "required":
        found = {"type": "any"}
    else:  # a tool's name, or an MCP tool choice (it carries the name)
        found = {"type": "tool", "name": getattr(choice, "name", None) or choice}
    if settings.parallel_tool_calls is False:
        found["disable_parallel_tool_use"] = True
    return found


def request_for(
    model: str,
    system_instructions: str | None,
    items: str | list[Any],
    settings: ModelSettings,
    tools: list[Any],
    output_schema: Any,
    handoffs: list[Any],
    *,
    with_format: bool = True,
) -> dict[str, Any]:
    """The arguments of one Messages API call (`client.beta.messages.create`)."""
    request: dict[str, Any] = {
        "model": model,
        "max_tokens": settings.max_tokens or DEFAULT_MAX_TOKENS,
        "messages": to_messages(items),
        "thinking": copy.deepcopy(THINKING),
        "cache_control": {"type": "ephemeral"},  # each turn reads the turns before from cache
        "fallbacks": "default",
        "betas": list(BETAS),
    }
    if system_instructions:
        request["system"] = system_instructions
    output_config: dict[str, Any] = {}
    effort = getattr(settings.reasoning, "effort", None)
    if effort:
        output_config["effort"] = EFFORT.get(effort, effort)
    if with_format and output_schema is not None and not output_schema.is_plain_text():
        # The API's grammar has no length or number limits: transform_schema leaves them out
        # (our own check, llm._check_output, still holds the answer to them).
        schema = anthropic.transform_schema(output_schema.json_schema())
        output_config["format"] = {"type": "json_schema", "schema": schema}
    final = None
    if not with_format and output_schema is not None and not output_schema.is_plain_text():
        # The API refused this schema (a feature its grammar lacks, or too large a grammar): the
        # answer comes as the input of a tool, which the API doesn't compile. Claude ends its
        # work with a tool call readily; asked for text after its tools, it often ends silently.
        final = {
            "name": FINAL,
            "description": "Give your final answer, in the form the instructions ask for.",
            "input_schema": output_schema.json_schema(),
        }
        request["system"] = (
            f"{system_instructions}\n\n{FINAL_NOTE}" if system_instructions else FINAL_NOTE
        )
    if output_config:
        request["output_config"] = output_config
    claude_tools = [_tool(t) for t in tools or []] + [_handoff(h) for h in handoffs or []]
    if final:
        claude_tools.append(final)
    if claude_tools:
        request["tools"] = claude_tools
        request["tool_choice"] = _tool_choice(model, settings)
        if claude_tools == [final] and model not in NOT_FORCED:  # nothing else left to call
            request["tool_choice"] = {"type": "tool", "name": FINAL}
    return request


# ---------------------------------------------------------------- the answer


def cost_of(model: str, usage: Any) -> float | None:
    """USD for one call; None for a model without a known price."""
    read = usage.cache_read_input_tokens or 0
    written = usage.cache_creation_input_tokens or 0
    prompt = (usage.input_tokens or 0) + read + written
    prices = PRICES.get(model)
    if prompt > LONG_PROMPT and model in LONG_PRICES:
        prices = LONG_PRICES[model]
    if prices is None:
        return None
    given, write, cached, output = prices
    return (
        (usage.input_tokens or 0) * given
        + written * write
        + read * cached
        + (usage.output_tokens or 0) * output
    ) / 1_000_000


def json_only(text: str) -> str:
    """The JSON object in an answer written without the API's format: without the fence or
    a sentence around it, which the model sometimes adds."""
    start, end = text.find("{"), text.rfind("}")
    return text[start : end + 1] if 0 <= start < end else text


def to_response(model: str, message: Any, *, json_answer: bool = False) -> ModelResponse:
    """Claude's answer as the Agents SDK's items: a reasoning item carrying the whole answer
    (sent back as it is), its text as one message, and its tool calls. `json_answer`: a final
    answer that should be JSON but was written without the API's format."""
    blocks = [block.to_dict(mode="json", exclude_none=True) for block in message.content]
    output: list[Any] = [
        ResponseReasoningItem(
            id=FAKE_RESPONSES_ID,
            summary=[],
            type="reasoning",
            provider_data={"model": model, ANSWER: {"model": message.model, "content": blocks}},
        )
    ]
    texts = [b.text for b in message.content if b.type == "text" and b.text]
    finals = [b for b in message.content if b.type == "tool_use" and b.name == FINAL]
    if finals:
        texts = [json.dumps(finals[-1].input)]  # the answer is that tool's input
    elif texts and json_answer and not any(b.type == "tool_use" for b in message.content):
        texts = [json_only("\n\n".join(texts))]
    if texts:
        output.append(
            ResponseOutputMessage(
                id=FAKE_RESPONSES_ID,
                type="message",
                role="assistant",
                status="completed",
                content=[
                    ResponseOutputText(type="output_text", text="\n\n".join(texts), annotations=[])
                ],  # fmt: skip
            )
        )
    for block in message.content:
        if block.type == "tool_use" and block.name != FINAL:
            output.append(
                ResponseFunctionToolCall(
                    id=FAKE_RESPONSES_ID,
                    call_id=block.id,
                    name=block.name,
                    arguments=json.dumps(block.input),
                    type="function_call",
                    status="completed",
                )
            )
    usage = message.usage
    read = usage.cache_read_input_tokens or 0
    written = usage.cache_creation_input_tokens or 0
    prompt = (usage.input_tokens or 0) + read + written
    served = message.model if message.model in PRICES else model  # a fallback model, if any
    return ModelResponse(
        output=output,
        usage=Usage(
            requests=1,
            input_tokens=prompt,
            output_tokens=usage.output_tokens or 0,
            total_tokens=prompt + (usage.output_tokens or 0),
            input_tokens_details=InputTokensDetails(cached_tokens=read, cache_write_tokens=written),
            output_tokens_details=OutputTokensDetails(reasoning_tokens=0),
        ),
        response_id=message.id,
        request_id=getattr(message, "_request_id", None),
        raw_usage={
            "cost": cost_of(served, usage),  # read by llm.reported_cost
            "model": message.model,
            "input_tokens": usage.input_tokens or 0,
            "cache_read_input_tokens": read,
            "cache_creation_input_tokens": written,
            "output_tokens": usage.output_tokens or 0,
        },
    )


def _about_format(error: Exception) -> bool:
    """A 400 about the output's schema, in the API's words (seen 2026-12-11): a feature its
    grammar lacks ("output_config.format.schema: Invalid schema: Circular reference …") or too
    large a grammar ("The compiled grammar is too large …": our tools aren't strict, so the
    grammar is the format's). Not one about a tool's schema or the effort: found in the review
    of PR #17, where those marked the output schema refused for good."""
    text = str(error).lower()
    return isinstance(error, anthropic.BadRequestError) and (
        "output_config.format" in text or "compiled grammar" in text
    )


# Output schemas the API refused (a feature its grammar doesn't have, or too large a grammar,
# as the Architect's answer): later calls with them go without the format at once.
_REFUSED_SCHEMAS: set[str] = set()


def _schema_key(output_schema: Any) -> str | None:
    if output_schema is None or output_schema.is_plain_text():
        return None
    text = json.dumps(output_schema.json_schema(), sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()


def _keep_for_debugging(request: dict[str, Any], message: Any) -> None:
    """CLAUDE_DEBUG_DIR set: each call's request and answer as one JSON file there."""
    folder = os.getenv("CLAUDE_DEBUG_DIR", "").strip()
    if not folder:
        return
    path = Path(folder).expanduser()
    path.mkdir(parents=True, exist_ok=True)
    record = {"request": request, "answer": message.to_dict(mode="json")}
    # Named by time, process and a counter, not by the files there already: found in the
    # review of PR #17, two jobs answering at once both took the same number.
    stamp = time.strftime("%Y%m%d-%H%M%S")
    name = f"{stamp}-{os.getpid()}-{next(_RECORDS):05d}-{request['model']}.json"
    (path / name).write_text(json.dumps(record, indent=1, default=str))


_RECORDS = itertools.count(1)


class ClaudeModel(Model):
    def __init__(self, model: str, client: Any):
        self.model = model
        self.client = client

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
        args = (self.model, system_instructions, input, model_settings, tools, output_schema,
                handoffs)  # fmt: skip
        key = _schema_key(output_schema)
        try:
            request = request_for(*args, with_format=key not in _REFUSED_SCHEMAS)
            message = await self.client.beta.messages.create(**request)
        except anthropic.BadRequestError as error:
            if "format" not in request.get("output_config", {}) or not _about_format(error):
                raise
            # Without the format the schema goes in the instructions, and the answer is still
            # checked (llm._check_output) and asked again with what was wrong; only the API's
            # guarantee is lost.
            request = request_for(*args, with_format=False)
            message = await self.client.beta.messages.create(**request)
            _REFUSED_SCHEMAS.add(key)  # only once the request without the format went through
        if message.stop_reason == "refusal":
            details = getattr(message, "stop_details", None)
            why = getattr(details, "explanation", None) or getattr(details, "category", None)
            raise ClaudeRefusal(
                f"{self.model} declined the request{f' ({why})' if why else ''}, and so did its "
                "fallback."
            )
        _keep_for_debugging(request, message)
        written = key is not None and "format" not in request.get("output_config", {})
        return to_response(self.model, message, json_answer=written)

    def stream_response(self, *args, **kwargs):
        raise NotImplementedError("Claude models are run with get_response (see ManagedModel).")


class ClaudeProvider(ModelProvider):
    """Claude models with the credentials on this computer: `ant auth login`, or
    ANTHROPIC_API_KEY in .env."""

    def __init__(self, client: Any = None):
        if client is None:
            try:
                # max_retries=0: ManagedModel's retries are the only ones. The timeout is the
                # longest one answer may take (no streaming: Claude sends nothing until done).
                client = anthropic.AsyncAnthropic(max_retries=0, timeout=config.call_deadline())
            except anthropic.AnthropicError as error:
                raise config.MissingAPIKeyError(
                    "Claude models need credentials of your own: run `ant auth login`, or set "
                    f"ANTHROPIC_API_KEY in .env ({error})."
                ) from error
        self._se_client = client  # closed by ManagedProvider.release()

    def get_model(self, model_name: str | None) -> Model:
        name = model_name or config.model_for("", "light")
        if name not in PRICES:
            # Found in the review of PR #17: a model without a price ran, and its calls were
            # left out of the project's cost.
            raise llm.LLMRequestError(
                f"No price is known for {name}, so its cost couldn't be counted. Choose one of "
                f"{', '.join(PRICES)} in CLAUDE_MODELS, or add its price to PRICES in "
                "app/core/claude.py."
            )
        return ClaudeModel(name, self._se_client)
