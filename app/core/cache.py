"""Record/replay cache for model calls.

Every model call is identified by a key: a SHA-256 hash of everything that
determines the answer (model, instructions, input, settings, tools, output
schema, handoffs). Saved answers are JSON files in the cache folder.

Important: agent inputs must be deterministic (no timestamps, random IDs, or
absolute paths in prompts), otherwise the key changes on every run and
replay never finds a match.

For the live demo (13 December) a miss can be forgiven: each saved answer also
keeps what was asked (`request`), so `nearest` finds an answer to almost the same
question (a typo, a missing line break), and the caller may ask the real model.
"""

import difflib
import hashlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agents import ModelSettings
from agents.items import ModelResponse
from pydantic import TypeAdapter

_RESPONSE_ADAPTER = TypeAdapter(ModelResponse)


class CacheMissError(RuntimeError):
    """Replay mode found no saved answer for this call."""


def _to_jsonable(value: Any) -> Any:
    """Turn SDK/pydantic objects into plain JSON data for hashing.

    Empty (None) fields are dropped everywhere: a replayed answer can contain
    the same item with extra `null` fields (e.g. `"caller": null`), which must
    not change the key, or replay misses the follow-up calls of tool-using agents.
    """
    if hasattr(value, "model_dump"):
        return _to_jsonable(value.model_dump(mode="json", exclude_none=True))
    if isinstance(value, dict):
        return {str(k): _to_jsonable(v) for k, v in value.items() if v is not None}
    if isinstance(value, list | tuple):
        return [_to_jsonable(v) for v in value]
    if isinstance(value, str | int | float | bool) or value is None:
        return value
    return repr(value)


def _describe_tool(tool: Any) -> dict[str, Any]:
    return {
        "type": type(tool).__name__,
        "name": getattr(tool, "name", None),
        "description": getattr(tool, "description", None),
        "schema": getattr(tool, "params_json_schema", None),
    }


def _describe_handoff(handoff: Any) -> dict[str, Any]:
    return {
        "name": getattr(handoff, "tool_name", None),
        "description": getattr(handoff, "tool_description", None),
        "schema": getattr(handoff, "input_json_schema", None),
    }


def _describe_output_schema(output_schema: Any) -> Any:
    if output_schema is None or output_schema.is_plain_text():
        return "text"
    return {"name": output_schema.name(), "schema": output_schema.json_schema()}


def request_payload(
    *,
    model: str,
    system_instructions: str | None,
    input: Any,
    model_settings: ModelSettings,
    tools: list[Any],
    output_schema: Any,
    handoffs: list[Any],
) -> dict[str, Any]:
    """Everything that determines the answer, as plain JSON data."""
    return {
        "model": model,
        "instructions": system_instructions,
        "input": _to_jsonable(input),
        "settings": model_settings.to_json_dict(),
        "tools": [_describe_tool(t) for t in tools],
        "output_schema": _describe_output_schema(output_schema),
        "handoffs": [_describe_handoff(h) for h in handoffs],
    }


def key_of(payload: dict[str, Any]) -> str:
    text = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=repr)
    key = hashlib.sha256(text.encode("utf-8")).hexdigest()
    trace = os.environ.get("LLM_CACHE_TRACE_DIR")
    if trace:  # step 31: what was asked, to find why a recorded answer doesn't replay
        folder = Path(trace)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{key}.json").write_text(text, encoding="utf-8")
    return key


def cache_key(**parts: Any) -> str:
    return key_of(request_payload(**parts))


def shape_of(payload: dict[str, Any]) -> str:
    """What must be the same for a near answer: the model, its settings, tools, output
    schema, and handoffs (the same agent asked the same kind of question)."""
    rest = {k: v for k, v in payload.items() if k not in ("instructions", "input")}
    text = json.dumps(rest, sort_keys=True, ensure_ascii=False, default=repr)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def text_of(payload: dict[str, Any]) -> str:
    """The instructions and the input as lines of text, to compare two questions."""
    body = json.dumps(
        {"instructions": payload.get("instructions"), "input": payload.get("input")},
        sort_keys=True,
        ensure_ascii=False,
        indent=1,
        default=repr,
    )
    return body.replace("\\n", "\n")


def differing_chars(a: str, b: str, limit: int) -> int:
    """How many characters differ between two texts, compared line by line first (fast
    for long prompts). Stops counting past `limit`: then it returns limit + 1."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    left, right = a.split("\n"), b.split("\n")
    lines = difflib.SequenceMatcher(None, left, right, autojunk=False)
    count = 0
    for tag, i1, i2, j1, j2 in lines.get_opcodes():
        if tag == "equal":
            continue
        old, new = "\n".join(left[i1:i2]), "\n".join(right[j1:j2])
        if tag != "replace":  # lines only removed or only added: each with its line break
            count += len(old) + len(new) + 1
        elif abs(len(old) - len(new)) > limit:
            count += abs(len(old) - len(new))
        else:
            chars = difflib.SequenceMatcher(None, old, new, autojunk=False)
            same = sum(block.size for block in chars.get_matching_blocks())
            count += max(len(old), len(new)) - same
        if count > limit:
            return limit + 1
    return count


class ResponseCache:
    """Saved model answers, one JSON file per call."""

    def __init__(self, directory: Path):
        self.directory = directory

    def _path(self, key: str) -> Path:
        return self.directory / f"{key}.json"

    def get(self, key: str) -> ModelResponse | None:
        path = self._path(key)
        if not path.exists():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        return _RESPONSE_ADAPTER.validate_python(data["response"])

    def remember_request(self, key: str, payload: dict[str, Any]) -> None:
        """Add what was asked to an answer saved before it was kept (LLM_CACHE_BACKFILL)."""
        path = self._path(key)
        data = json.loads(path.read_text(encoding="utf-8"))
        if "request" in data:
            return
        data["request"] = {"shape": shape_of(payload), "text": text_of(payload)}
        path.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")

    def put(
        self,
        key: str,
        response: ModelResponse,
        meta: dict[str, Any],
        payload: dict[str, Any] | None = None,
    ) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        record: dict[str, Any] = {
            "saved_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "meta": meta,
            "response": _RESPONSE_ADAPTER.dump_python(response, mode="json"),
        }
        if payload is not None:
            record["request"] = {"shape": shape_of(payload), "text": text_of(payload)}
        self._path(key).write_text(
            json.dumps(record, indent=1, ensure_ascii=False), encoding="utf-8"
        )

    def nearest(
        self, payload: dict[str, Any], max_diff: int
    ) -> tuple[ModelResponse, str, int] | None:
        """The saved answer to the most similar question of the same shape, if at most
        `max_diff` characters of the instructions and input differ: (answer, key, diff)."""
        if not self.directory.is_dir():
            return None
        shape, text = shape_of(payload), text_of(payload)
        best: tuple[int, Path, dict[str, Any]] | None = None
        for path in self.directory.glob("*.json"):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            request = data.get("request")
            if not isinstance(request, dict) or request.get("shape") != shape:
                continue
            limit = max_diff if best is None else min(max_diff, best[0] - 1)
            if limit < 0:
                break
            diff = differing_chars(text, str(request.get("text", "")), limit)
            if diff <= limit:
                best = (diff, path, data)
        if best is None:
            return None
        diff, path, data = best
        return _RESPONSE_ADAPTER.validate_python(data["response"]), path.stem, diff
