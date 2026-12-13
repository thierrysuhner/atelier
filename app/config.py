"""Central configuration: provider, model, reasoning effort per tier, paths, limits.

Since 2026-11-07 the course provides OpenRouter with one allowed model
(DeepSeek) and a daily budget, instead of OpenAI keys.

Values that differ per machine or contain secrets come from `.env`
(see `.env.example`). Settings from the environment are read through small
functions, so tests can change them with `monkeypatch.setenv`.
"""

import os
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
# Tool servers that start containers run without the key (R10), see sandbox_mcp.py.
if os.getenv("SE_NO_ENV_FILE") != "1":
    load_dotenv(PROJECT_ROOT / ".env")

# ---------------------------------------------------------------- provider + model

API_KEY_VARIABLE = "OPENROUTER_API_KEY"
DEFAULT_BASE_URL = "https://openrouter.ai/api/v1"

# The only model the course allows (https://openrouter.ai/deepseek/deepseek-v4.1-flash-1017).
MODEL = "deepseek/deepseek-v4.1-flash-1017"

Tier = Literal["thinking", "working", "light"]
TIERS: tuple[Tier, ...] = ("thinking", "working", "light")

# All tiers use the same model; they differ in how much the model reasons.
MODELS: dict[Tier, str] = dict.fromkeys(TIERS, MODEL)

# Reasoning effort per tier. Reasoning tokens are billed as output; "none" makes
# short answers about 10x cheaper (measured 2026-11-07).
REASONING: dict[Tier, str] = {
    "thinking": "medium",  # requirements, design, review, consistency
    "working": "low",  # code, tests, bug fixing, deployment
    "light": "none",  # routing, short summaries
}

# The efforts in order, for the cascade (step 44): after a round that failed our checks,
# the agent's next round reasons one step more than its tier (none → low → medium → high).
EFFORTS: tuple[str, ...] = ("none", "low", "medium", "high")


def cascade() -> bool:
    """Step 44: more reasoning after a failed check round (LLM_CASCADE=on|off). Off: each
    round on its tier, and only an agent's last round on the thinking tier (step 42)."""
    value = os.getenv("LLM_CASCADE", "on").strip().lower()
    if value not in ("on", "off"):
        raise ValueError(f"LLM_CASCADE must be on or off, not {value!r}")
    return value == "on"


# The model per agent (step 44), prepared for more than one model: the course allows one,
# so they all point to it. The reviewers' can be set on their own (REVIEWER_MODEL), so
# that a model of another lab reviews the requirements and the design (step 62: the same
# model tends to miss the same things). An agent not listed uses its tier's.
AGENTS = (
    "Orchestrator",
    "Requirements Analyst",
    "Requirements Reviewer",
    "Architect",
    "Design Reviewer",
    "Developer",
    "Test Engineer",
    "Bug Fixer",
    "DevOps",
    "Consistency Keeper",
    "Explorer",
)
AGENT_MODELS: dict[str, str] = dict.fromkeys(AGENTS, MODEL)


# Step 58: Claude models, for a local comparison with the developer's own Claude API credits
# (not the course's key): MODEL_SET=claude runs each agent on the Claude model below, through
# Anthropic's own API (app/core/claude.py). Chosen by cost from the tokens our projects used:
# Opus only for the requirements (few calls, and everything follows from them), Sonnet where
# the design, the code and the deployment are written, Haiku for the agents with the most calls
# (the Test Engineer and the Explorer make over half of them). CLAUDE_MODELS changes single
# agents, e.g. CLAUDE_MODELS="Architect=claude-opus-5-5,Test Engineer=claude-sonnet-5-5".
OPUS, SONNET, HAIKU = "claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"
CLAUDE_TIER_MODELS: dict[Tier, str] = {"thinking": OPUS, "working": SONNET, "light": HAIKU}
CLAUDE_AGENT_MODELS: dict[str, str] = {
    "Requirements Analyst": OPUS,
    "Requirements Reviewer": SONNET,  # not the analyst's model (step 62)
    "Architect": SONNET,
    "Design Reviewer": SONNET,
    "Developer": SONNET,
    "Bug Fixer": SONNET,
    "DevOps": SONNET,  # few calls; on Haiku it kept a smoke test the program can't pass
    "Test Engineer": HAIKU,
    "Explorer": HAIKU,
    "Consistency Keeper": HAIKU,
    "Orchestrator": HAIKU,
}
CLAUDE_KEY_VARIABLE = "ANTHROPIC_API_KEY"


def model_set() -> Literal["course", "claude"]:
    """Which models the agents run on: the course's (default) or Claude's (step 58)."""
    value = os.getenv("MODEL_SET", "course").strip().lower() or "course"
    if value not in ("course", "claude"):
        raise ValueError(f"MODEL_SET must be course or claude, not {value!r}")
    return value  # type: ignore[return-value]


def claude_models() -> dict[str, str]:
    """The Claude model of each agent, with the changes from CLAUDE_MODELS."""
    models = dict(CLAUDE_AGENT_MODELS)
    for entry in filter(None, (e.strip() for e in os.getenv("CLAUDE_MODELS", "").split(","))):
        agent, sep, model = entry.partition("=")
        if not sep or not agent.strip() or not model.strip():
            raise ValueError(f"CLAUDE_MODELS takes Agent=model pairs, not {entry!r}")
        if agent.strip() not in CLAUDE_AGENT_MODELS:
            # Found in the review of PR #17: a misspelt agent changed nothing, without a word.
            raise ValueError(
                f"CLAUDE_MODELS names no agent of ours: {agent.strip()!r}. The agents: "
                f"{', '.join(CLAUDE_AGENT_MODELS)}"
            )
        models[agent.strip()] = model.strip()
    return models


def is_claude(model: str) -> bool:
    """A model that runs through Anthropic's own API, not OpenRouter."""
    return model.startswith("claude-")


REVIEWERS = ("Requirements Reviewer", "Design Reviewer")


def model_for(agent: str, tier: Tier) -> str:
    """The model an agent runs on."""
    if agent in REVIEWERS and os.getenv("REVIEWER_MODEL", "").strip():
        return os.environ["REVIEWER_MODEL"].strip()
    if model_set() == "claude":
        return claude_models().get(agent) or CLAUDE_TIER_MODELS[tier]
    return AGENT_MODELS.get(agent) or MODELS[tier]


# Only one model is allowed, so there is no fallback model. The fallback
# mechanism in app/core/llm.py stays and is used if models are added here.
FALLBACK: dict[str, str] = {}

# Sent with every request: only route to OpenRouter providers that support all
# parameters we use (tools, structured output). Not all of them do.
ROUTING = {"provider": {"require_parameters": True}}

# OpenRouter reports the real cost of every call (it depends on the provider it
# picks). This estimate in USD per 1M tokens (input, cached input, output) is
# only used if a response has no cost: the most common listing on the model page.
PRICES: dict[str, tuple[float, float, float]] = {
    MODEL: (0.30, 0.30, 1.20),
}


def request_timeout() -> float:
    """Seconds to wait for one answer. Some OpenRouter providers accept a request and
    never answer; the client's default was 10 minutes. After this time the call is
    retried like any temporary error (usually on another provider)."""
    return float(os.getenv("LLM_TIMEOUT_SECONDS", "120"))


def call_deadline() -> float:
    """Seconds one answer may take in all. OpenRouter keeps a waiting request open with
    keep-alive bytes, so the timeout above (between two reads) never fires: seen in the
    browser test, a request waited 80 minutes for nothing. After this time the call is
    retried like a timeout."""
    return float(os.getenv("LLM_CALL_DEADLINE_SECONDS", "300"))


def call_total_seconds() -> float:
    """Seconds one call may take with all its tries (and a fallback model). Karla's large
    project: a failed Architect call showed as failed only after about 35 min, 5 tries of
    the deadline above (step 48). After this time the job ends with a clear message."""
    return float(os.getenv("LLM_CALL_TOTAL_SECONDS", "600"))


def max_output_tokens() -> int:
    """Most output tokens (reasoning included) one answer may use. Karla's large project: a
    runaway answer had 131k tokens ($0.09, more than whole phases). The longest answers in
    our usage logs had 19k and, once, 37k (step 48)."""
    return int(os.getenv("LLM_MAX_OUTPUT_TOKENS", "40000"))


# Waits (seconds) between attempts when a call fails with a temporary error:
# 1 first try + 4 retries = 5 tries.
RETRY_DELAYS: tuple[float, ...] = (1, 2, 4, 8)

CacheMode = Literal["off", "record", "replay"]


class MissingAPIKeyError(RuntimeError):
    """Raised when the API key is not set."""


def test_timeout() -> float:
    """Seconds one test or system test run may take in the sandbox. Found in the
    physio-practice test: 123 tests with property tests took longer than 120 s."""
    return float(os.getenv("SANDBOX_TEST_TIMEOUT_SECONDS", "240"))


def api_key() -> str | None:
    return os.getenv(API_KEY_VARIABLE)


def require_api_key() -> None:
    """Fail early with a clear message if the key is missing."""
    if not api_key():
        raise MissingAPIKeyError(
            f"{API_KEY_VARIABLE} is not set. Create a .env file in the project root "
            "(see .env.example and the README)."
        )


def base_url() -> str:
    return os.getenv("LLM_BASE_URL", DEFAULT_BASE_URL)


def cache_mode() -> CacheMode:
    """off: always call the API. record: reuse saved answers, save new ones.
    replay: only use saved answers, never call the API."""
    mode = os.getenv("LLM_CACHE_MODE", "off").strip().lower()
    if mode not in ("off", "record", "replay"):
        raise ValueError(f"LLM_CACHE_MODE must be off, record, or replay, not {mode!r}")
    return mode  # type: ignore[return-value]


def replay_fallback() -> set[str]:
    """What replay does when no answer was saved for exactly this question (13 December,
    for the live demo). Empty, the default: it fails (the tests rely on that). "nearest":
    the saved answer to almost the same question (at most replay_max_diff() characters
    differ: a typo, a missing line break). "live": ask the real model, and save its
    answer. Both: "nearest,live"."""
    raw = os.getenv("LLM_REPLAY_FALLBACK", "")
    chosen = {part.strip().lower() for part in raw.split(",") if part.strip()}
    unknown = chosen - {"nearest", "live"}
    if unknown:
        raise ValueError(f"LLM_REPLAY_FALLBACK takes nearest and live, not {sorted(unknown)}")
    return chosen


def replay_max_diff() -> int:
    """How many characters of a question may differ for "nearest" (default 40)."""
    return int(os.getenv("LLM_REPLAY_MAX_DIFF", "40"))


def cache_backfill() -> bool:
    """LLM_CACHE_BACKFILL=1: a replayed answer saved without its question gets it, so
    "nearest" can find it later (run the demo path once in replay with it)."""
    return os.getenv("LLM_CACHE_BACKFILL", "") == "1"


def cache_dir() -> Path:
    return Path(os.getenv("LLM_CACHE_DIR", PROJECT_ROOT / "cache")).expanduser()


def logs_dir() -> Path:
    return Path(os.getenv("LOGS_DIR", PROJECT_ROOT / "logs")).expanduser()


def requirements_auto_review() -> bool:
    """After the requirements change, the analyst looks for conflicts by itself (2026-12-11,
    the developer's request: automatically, not only on request). Off only for tests whose
    recorded flows have no such call (REQUIREMENTS_AUTO_REVIEW=0)."""
    return os.getenv("REQUIREMENTS_AUTO_REVIEW", "1").strip().lower() not in ("0", "false", "no")


def design_review_required() -> bool:
    """P3 is part of the standard flow (2026-12-11, the developer's request): the design is
    approved only after the Design Reviewer reviewed it. Off only for tests whose recorded
    flows approve the design without a review (DESIGN_REVIEW_REQUIRED=0)."""
    return os.getenv("DESIGN_REVIEW_REQUIRED", "1").strip().lower() not in ("0", "false", "no")


def workspaces_dir() -> Path:
    """Generated projects live outside this repo."""
    return Path(os.getenv("WORKSPACES_DIR", Path.home() / "se-workspaces")).expanduser()


def tracing_enabled() -> bool:
    """The Agents SDK's tracing uploads to OpenAI and needs an OpenAI key, which we no
    longer have. Off unless LLM_TRACING=on (and never in replay mode)."""
    return cache_mode() != "replay" and os.getenv("LLM_TRACING", "off").lower() == "on"
