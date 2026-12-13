"""Smallest possible agent: checks that the setup and the API key work.

Usage:
    python -m app.hello "Say hi"
"""

import logging
import sys

from agents import Agent

from app import config
from app.core.cache import CacheMissError
from app.core.llm import LLMError, make_agent, run_agent_sync


def build_agent() -> Agent:
    return make_agent(
        "Hello",
        "You are a friendly assistant. Answer in one or two short sentences.",
        "light",
    )


def main(argv: list[str]) -> int:
    # The SDK logs its own error text with a stack trace before our clear
    # error message; on the command line, show only ours.
    logging.getLogger("openai.agents").setLevel(logging.CRITICAL)
    question = " ".join(argv).strip() or "Say hi"
    try:
        result = run_agent_sync(build_agent(), question)
    except (config.MissingAPIKeyError, LLMError, CacheMissError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    print(result.final_output)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
