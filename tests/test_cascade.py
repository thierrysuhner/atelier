"""Step 44: the cascade (more reasoning after a round that failed our checks), and the model
per agent."""

import json

import pytest

from app import config
from app.core import escalation, llm


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("LLM_CASCADE", "on")


def test_each_failed_round_raises_the_effort_one_step_up_to_high(on):
    assert [llm.effort("working", failed) for failed in range(5)] == [
        "low", "medium", "high", "high", "high"
    ]  # fmt: skip
    assert [llm.effort("light", failed) for failed in range(3)] == ["none", "low", "medium"]
    assert [llm.effort("thinking", failed) for failed in range(3)] == ["medium", "high", "high"]


def test_without_the_cascade_every_round_keeps_its_tier(monkeypatch):
    monkeypatch.setenv("LLM_CASCADE", "off")
    assert llm.effort("working", 2) == "low"
    # Step 42 stays: the last of the rounds on the thinking tier.
    assert [escalation.round_settings(n, 3) for n in (1, 2, 3)] == [
        ("working", 0), ("working", 0), ("thinking", 0)
    ]  # fmt: skip


def test_with_the_cascade_a_round_counts_the_failed_ones_before_it(on):
    assert [escalation.round_settings(n, 3) for n in (1, 2, 3)] == [
        ("working", 0), ("working", 1), ("working", 2)
    ]  # fmt: skip


def test_a_wrong_setting_is_refused(monkeypatch):
    monkeypatch.setenv("LLM_CASCADE", "maybe")
    with pytest.raises(ValueError, match="on or off"):
        config.cascade()


def test_an_agent_is_made_with_the_raised_effort(on):
    agent = llm.make_agent("Developer", "Write code.", "working", failed=1)
    assert agent.model_settings.reasoning.effort == "medium"
    llm.raise_effort(agent, "working", 2)
    assert agent.model_settings.reasoning.effort == "high"
    first = llm.make_agent("Developer", "Write code.", "working")
    assert first.model_settings.reasoning.effort == "low"


def test_the_feed_shows_a_raised_effort_with_the_reason(on, tmp_path):
    assert llm.more_reasoning(tmp_path, "Developer", "working", 0, "") == "low"
    assert not (tmp_path / "events.jsonl").exists()  # the first round: nothing to say
    llm.more_reasoning(tmp_path, "Developer", "working", 1, "Structure check: 2 differences")
    llm.more_reasoning(tmp_path, "Architect", "thinking", 1, "Our check found 1 problem(s)")
    llm.more_reasoning(tmp_path, "Architect", "thinking", 2, "Our check found 1 problem(s)")
    lines = [json.loads(line) for line in (tmp_path / "events.jsonl").read_text().splitlines()]
    assert [(line["agent"], line["action"], line["why"]) for line in lines] == [
        (
            "Developer",
            "Round 2 with more reasoning (low → medium)",
            "Structure check: 2 differences",
        ),
        (
            "Architect",
            "Round 2 with more reasoning (medium → high)",
            "Our check found 1 problem(s)",
        ),
    ]  # fmt: skip  (already on high: no third line)


def test_without_the_cascade_the_feed_says_nothing(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_CASCADE", "off")
    assert llm.more_reasoning(tmp_path, "Developer", "working", 2, "sent back") == "low"
    assert not (tmp_path / "events.jsonl").exists()


def test_every_agent_has_its_own_model_setting(monkeypatch):
    monkeypatch.delenv("REVIEWER_MODEL", raising=False)
    assert set(config.AGENT_MODELS) == set(config.AGENTS)
    assert {config.model_for(name, "working") for name in config.AGENTS} == {config.MODEL}
    monkeypatch.setitem(config.AGENT_MODELS, "Developer", "lab/other-model")
    assert llm.make_agent("Developer", "x", "working").model == "lab/other-model"
    assert llm.make_agent("Test Engineer", "x", "working").model == config.MODEL
    assert llm.make_agent("Hello", "x", "light").model == config.MODELS["light"]  # not listed


def test_the_reviewers_can_have_a_model_of_their_own(monkeypatch):
    monkeypatch.setenv("REVIEWER_MODEL", "other-lab/reviewer")
    assert config.model_for("Design Reviewer", "thinking") == "other-lab/reviewer"
    assert config.model_for("Requirements Reviewer", "thinking") == "other-lab/reviewer"
    assert config.model_for("Architect", "thinking") == config.MODEL
    assert config.model_for("Requirements Analyst", "thinking") == config.MODEL


def test_the_fix_log_says_how_the_rounds_reasoned(on):
    from app.core import fix_log
    from tests.test_drift import maintenance_project

    ws = maintenance_project()
    fix_log.note_rounds(ws, "Developer", "structure", ["Class Book is missing"], 3, 2)
    (entry,) = fix_log.entries(ws, "structure:Class Book is missing")
    assert entry["tried"] == "3 round(s), each with more reasoning"
