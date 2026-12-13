"""Answers that miss the required format only by their wrapping are repaired before they are
refused (2026-12-13: the Consistency Keeper failed twice on a ticket, five answers each)."""

import json

import pytest
from agents import AgentOutputSchema
from pydantic import BaseModel

from app.agents.consistency import KeeperResult
from app.core import llm
from tests.test_llm_openrouter import answer

KEEPER = AgentOutputSchema(KeeperResult)
NO_CHANGE = {"kind": None, "steps": [], "message": "No change: the API has no colour theme."}


def _text(response) -> str:
    return "".join(p.text for p in response.output[0].content)


def test_json_in_a_fence_is_taken_out_of_it():
    """Seen live: the Keeper's JSON in a ```json fence, five times in a row."""
    complete = {**NO_CHANGE, "summary": "No change"}
    response = answer("```json\n" + json.dumps(complete, indent=2) + "\n```")
    llm._check_output(response, KEEPER)
    assert json.loads(_text(response)) == complete
    KEEPER.validate_json(_text(response))  # the agent reads it as it is now


def test_json_after_some_text_is_found():
    complete = {**NO_CHANGE, "summary": "No change"}
    response = answer("Here is the plan:\n" + json.dumps(complete) + "\nThat's all.")
    llm._check_output(response, KEEPER)
    assert json.loads(_text(response)) == complete


def test_the_keeper_may_leave_out_message_summary_and_affects():
    """Seen live: "message: Field required; summary: Field required; steps.0.affects: ..."."""
    response = answer("```json\n" + json.dumps(NO_CHANGE) + "\n```")  # no summary
    llm._check_output(response, KEEPER)
    assert json.loads(_text(response))["summary"] == ""
    plan = {
        "kind": "changed_requirement",
        "steps": [
            {"artefact": "requirements", "action": "update", "instruction": "Add R-1."},
            {
                "artefact": "design",
                "action": "keep",
                "instruction": "Nothing.",
                "affects": ["UC-01"],
            },
        ],
    }
    response = answer(json.dumps(plan))
    llm._check_output(response, KEEPER)
    repaired = json.loads(_text(response))
    assert (repaired["message"], repaired["summary"]) == ("", "")
    assert [s["affects"] for s in repaired["steps"]] == [[], ["UC-01"]]


def test_what_cant_be_repaired_is_still_refused():
    with pytest.raises(llm._InvalidOutput, match="Invalid JSON"):
        llm._check_output(answer("## Change plan\n\nThere is no colour theme."), KEEPER)
    # a field the Keeper doesn't declare as safe to leave out
    with pytest.raises(llm._InvalidOutput, match="steps"):
        llm._check_output(
            answer(json.dumps({"kind": None, "message": "x", "summary": "x"})), KEEPER
        )


def test_other_agents_get_no_fields_filled():
    class Strict(BaseModel):
        title: str
        text: str

    schema = AgentOutputSchema(Strict)
    with pytest.raises(llm._InvalidOutput, match="text"):
        llm._check_output(answer('```json\n{"title": "x"}\n```'), schema)
    response = answer('```json\n{"title": "x", "text": "y"}\n```')
    llm._check_output(response, schema)  # the fence alone is taken away for every agent
    assert json.loads(_text(response)) == {"title": "x", "text": "y"}


def test_a_valid_answer_is_left_as_it_is():
    text = json.dumps({**NO_CHANGE, "summary": "No change"}, indent=1)
    response = answer(text)
    llm._check_output(response, KEEPER)
    assert _text(response) == text


def test_a_plan_without_a_summary_gets_an_empty_one_to_fill():
    """plan_change then names the change after the request's first line."""
    result = KeeperResult.model_validate(
        KeeperResult.repair({"kind": "changed_requirement", "steps": []})
    )
    assert (result.summary, result.message, result.steps) == ("", "", [])
