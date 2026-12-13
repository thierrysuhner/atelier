"""Checks the hello agent without calling the API."""

from pathlib import Path

import agents

from app import config
from app.hello import build_agent


def test_agents_import_is_the_sdk_not_our_folder():
    # Our folder app/agents/ has the same name as the SDK package `agents`.
    # If this ever points into app/, imports are broken (see README).
    assert "site-packages" in Path(agents.__file__).parts


def test_hello_agent_uses_light_tier():
    agent = build_agent()
    assert agent.model == config.MODELS["light"]
    assert agent.model_settings.reasoning.effort == config.REASONING["light"]
