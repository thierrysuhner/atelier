import pytest
from pydantic import ValidationError

from app.core.schemas import DesignModel, Requirement, RequirementsDoc, is_placeholder
from tests import factories


def _requirement(**overrides):
    data = {
        "id": "REQ-001",
        "title": "t",
        "type": "functional",
        "priority": "must",
        "description": "d",
        "acceptance_criteria": [{"id": "REQ-001-AC1", "text": "x"}],
    }
    return {**data, **overrides}


@pytest.mark.parametrize("bad_id", ["REQ-1", "REQ-01", "req-001", "R-001", "REQ-001a"])
def test_invalid_requirement_ids_are_rejected(bad_id):
    with pytest.raises(ValidationError, match="not a valid REQ ID"):
        Requirement.model_validate(_requirement(id=bad_id, acceptance_criteria=[]))


def test_criterion_must_belong_to_its_requirement():
    data = _requirement(acceptance_criteria=[{"id": "REQ-002-AC1", "text": "x"}])
    with pytest.raises(ValidationError, match="does not belong to REQ-001"):
        Requirement.model_validate(data)


def test_duplicate_requirement_ids_are_rejected():
    doc = factories.requirements(2).model_dump(by_alias=True)
    doc["requirements"][1]["id"] = "REQ-001"
    doc["requirements"][1]["acceptance_criteria"][0]["id"] = "REQ-001-AC2"
    with pytest.raises(ValidationError, match="duplicate requirement IDs: REQ-001"):
        RequirementsDoc.model_validate(doc)


def test_placeholders_are_valid_but_recognisable():
    doc = factories.requirements(1, placeholder=True)
    assert doc.requirements[0].id == "REQ-NEW-1"
    assert all(is_placeholder(i) for i in doc.all_ids())
    assert not is_placeholder("REQ-001")


def test_design_uses_file_names_from_and_if():
    model = factories.design()
    message = model.model_dump(by_alias=True)["scenarios"][0]["messages"][0]
    assert message["from"] == "Member"
    model = DesignModel.model_validate(
        {
            "tech_stack": {"language": "python"},
            "activities": [
                {
                    "id": "ACT-01",
                    "use_case_id": "UC-01",
                    "steps": ["start", {"if": "ok", "then": ["a"], "else": ["b"]}],
                }
            ],
        }
    )
    assert model.activities[0].steps[1].if_ == "ok"


def test_duplicate_class_names_are_rejected():
    data = factories.design().model_dump(by_alias=True)
    data["classes"].append(dict(data["classes"][0]))
    with pytest.raises(ValidationError, match="duplicate class names: LoanService"):
        DesignModel.model_validate(data)


def test_unknown_fields_are_rejected():
    with pytest.raises(ValidationError):
        Requirement.model_validate(_requirement(colour="red"))
