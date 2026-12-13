import pytest

from app.core.ids import (
    AgentOutputError,
    Rename,
    apply_design_output,
    apply_requirements_output,
    next_id,
)
from app.core.schemas import DesignModel, RequirementsDoc
from app.core.workspace import Workspace
from tests import factories


def test_next_id_after_deleting_req_003_of_5_is_req_006():
    existing = ["REQ-001", "REQ-002", "REQ-004", "REQ-005"]  # REQ-003 was deleted
    assert next_id("REQ", {"REQ": 5}, existing) == "REQ-006"


def test_deleted_highest_id_is_not_reused_thanks_to_counters():
    counters = {"REQ": 5}  # REQ-005 existed once, now deleted
    assert next_id("REQ", counters, ["REQ-001", "REQ-002"]) == "REQ-006"
    assert counters["REQ"] == 6


def test_placeholder_requirement_gets_next_free_id():
    old = factories.requirements(2)
    new = old.model_copy(deep=True)
    new.requirements.append(factories.requirements(1, placeholder=True).requirements[0])
    result = apply_requirements_output(old, new, [], {})
    added = result.requirements[-1]
    assert added.id == "REQ-003"
    assert added.acceptance_criteria[0].id == "REQ-003-AC1"


def test_output_that_silently_drops_a_requirement_is_rejected():
    old = factories.requirements(3)
    new = old.model_copy(deep=True)
    new.requirements = [r for r in new.requirements if r.id != "REQ-002"]
    with pytest.raises(AgentOutputError, match="REQ-002"):
        apply_requirements_output(old, new, [], {})
    # Listed as deleted: accepted (its criteria are deleted with it).
    result = apply_requirements_output(old, new, ["REQ-002"], {})
    assert [r.id for r in result.requirements] == ["REQ-001", "REQ-003"]


def test_invented_id_that_reuses_a_deleted_number_is_renumbered():
    old = factories.requirements(2)
    new = old.model_copy(deep=True)
    extra = factories.requirements(3).requirements[2]  # the agent called it REQ-003 itself
    new.requirements.append(extra)
    counters = {"REQ": 3}  # but REQ-003 existed before and was deleted
    result = apply_requirements_output(old, new, [], counters)
    assert result.requirements[-1].id == "REQ-004"


def test_new_criterion_on_existing_requirement_gets_next_number():
    old = factories.requirements(1)
    new = old.model_copy(deep=True)
    data = new.model_dump(by_alias=True)
    data["requirements"][0]["acceptance_criteria"].append(
        {"id": "REQ-001-AC-NEW-1", "text": "another"}
    )
    result = apply_requirements_output(old, RequirementsDoc.model_validate(data), [], {})
    assert [c.id for c in result.requirements[0].acceptance_criteria] == [
        "REQ-001-AC1",
        "REQ-001-AC2",
    ]


def test_declared_class_rename_updates_all_references():
    old = factories.design()
    new = apply_design_output(old, old, [], [], {})  # unchanged output is fine
    renamed_input = old.model_dump(by_alias=True)
    renamed_input["classes"][1]["name"] = "LoanStore"
    renamed_input["classes"][0]["relations"][0]["target"] = "LoanStore"
    renamed_input["classes"][0]["attributes"][0]["type"] = "LoanStore"
    renamed_input["scenarios"][0]["messages"][1]["to"] = "LoanStore"
    new = DesignModel.model_validate(renamed_input)

    # Without declaring the rename, LoanRepository counts as silently dropped.
    with pytest.raises(AgentOutputError, match="class:LoanRepository"):
        apply_design_output(old, new, [], [], {})

    result = apply_design_output(
        old, new, [Rename(kind="class", old="LoanRepository", new="LoanStore")], [], {}
    )
    assert "LoanStore" in [c.name for c in result.classes]


def test_new_use_case_placeholder_is_renumbered_and_references_follow():
    old = factories.design()
    data = old.model_dump(by_alias=True)
    data["use_cases"].append(
        {"id": "UC-NEW-1", "name": "Return book", "actors": ["A-member"], "requirement_ids": []}
    )
    data["scenarios"].append(
        {"id": "SC-NEW-1", "use_case_id": "UC-NEW-1", "name": "Return", "messages": []}
    )
    data["classes"][0]["use_case_ids"].append("UC-NEW-1")
    result = apply_design_output(old, DesignModel.model_validate(data), [], [], {})
    assert result.use_cases[-1].id == "UC-02"
    assert result.scenarios[-1].id == "SC-02"
    assert result.scenarios[-1].use_case_id == "UC-02"
    assert "UC-02" in result.classes[0].use_case_ids


def test_workspace_remembers_counters_so_deleted_ids_stay_unused(tmp_path):
    ws = Workspace.create("ids-demo")
    ws.write_requirements(factories.requirements(3), author="environment")
    # Delete REQ-003 (the highest), then add a new one: it must become REQ-004.
    doc = ws.read_requirements()
    doc.requirements = doc.requirements[:2]
    ws.write_requirements(
        ws.apply_agent_output(doc, deletions=["REQ-003", "REQ-003-AC1"]), author="environment"
    )
    doc = ws.read_requirements()
    doc.requirements.append(factories.requirements(1, placeholder=True).requirements[0])
    result = ws.apply_agent_output(doc)
    assert result.requirements[-1].id == "REQ-004"


def test_a_proposal_gives_out_no_ids_until_it_is_accepted(tmp_path):
    """N8: each new proposal numbered the same decision again (D-003, then D-004). A
    proposal's IDs count as given out when it is accepted; a deleted one stays unused."""
    from app.core.schemas import Decision
    from app.core.workspace import serialize
    from app.tools.example import create

    ws = create("library")
    log = ws.read_decisions()
    after = f"D-{len(log.decisions) + 1:03d}"
    new = Decision.model_validate({**log.decisions[0].model_dump(mode="json"), "id": "D-NEW-1"})
    log.decisions.append(new)
    first = ws.apply_agent_output(log, proposal=True)
    again = ws.apply_agent_output(log, proposal=True)
    assert first.decisions[-1].id == again.decisions[-1].id == after
    proposal = ws.start_proposal("Design: a new decision")
    for path, text in serialize(first).items():
        (proposal.path / path).write_text(text, encoding="utf-8")
    ws.accept_proposal(proposal.id)
    # Deleted by hand, and a new one afterwards: the accepted number isn't given out again.
    kept = ws.read_decisions()
    kept.decisions = kept.decisions[:-1]
    ws.write_decisions(kept, author="developer")
    kept.decisions.append(new)
    assert ws.apply_agent_output(kept).decisions[-1].id == f"D-{len(log.decisions) + 1:03d}"


def test_a_method_rename_without_its_class_is_refused_clearly():
    """Found in step 9: "borrow" instead of "LoanService.borrow" crashed with a Python
    error instead of being sent back to the agent."""
    import pytest

    from app.core.ids import AgentOutputError, Rename, apply_renames
    from app.tools.example import example_design

    for old, new in (("borrow", "lend"), ("LoanService.borrow", "lend"), (".x", "A.y")):
        with pytest.raises(AgentOutputError, match="write a method as Class.method"):
            apply_renames(example_design(), [Rename(kind="method", old=old, new=new)])
