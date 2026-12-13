"""Problems found in the step 3 review: edits outside the environment, broken
files, ID reuse by the developer, and the two missing functions (rename, diff)."""

import pytest

from app.core.phases import PhaseController
from app.core.workspace import Workspace, WorkspaceError
from tests import factories


@pytest.fixture
def approved():
    """A project with approved requirements and design."""
    ws = Workspace.create("review")
    controller = PhaseController(ws)
    ws.write_requirements(factories.requirements(), author="environment")
    controller.approve("requirements")
    ws.write_design(factories.design(), author="environment")
    ws.write_decisions(factories.decisions(), author="environment")
    controller.approve("design")
    return ws, controller


def test_outside_edit_of_approved_requirements_marks_design_stale(approved):
    ws, controller = approved
    path = ws.root / "requirements/requirements.yaml"
    path.write_text(path.read_text().replace("Requirement 1", "Changed by hand"))

    assert controller.status("requirements") == "draft"
    assert controller.status("design") == "stale"
    ok, reason = controller.can_start("code")
    assert not ok and "The design is out of date (stale)" in reason


def test_broken_file_gives_a_clear_error(approved):
    ws, _ = approved
    (ws.root / "requirements/requirements.yaml").write_text("requirements: [unclosed\n")
    with pytest.raises(WorkspaceError, match="requirements.yaml can't be read"):
        ws.read_requirements()
    (ws.root / "design/design.json").write_text('{"tech_stack": {}}')
    with pytest.raises(WorkspaceError, match=r"design.json has invalid content: tech_stack"):
        ws.read_design()


def test_proposal_with_a_broken_file_is_not_applied(approved):
    ws, _ = approved
    proposal = ws.start_proposal("broken")
    (proposal.path / "requirements/requirements.yaml").write_text("requirements: [unclosed\n")
    with pytest.raises(WorkspaceError, match="proposed change isn't valid"):
        ws.accept_proposal(proposal.id)
    assert ws.read_requirements() == factories.requirements()  # project unchanged
    assert [p.id for p in ws.list_proposals()] == [proposal.id]


def test_proposal_with_placeholder_ids_is_not_applied(approved):
    ws, _ = approved
    proposal = ws.start_proposal("placeholders")
    path = proposal.path / "requirements/requirements.yaml"
    path.write_text(path.read_text().replace("REQ-003", "REQ-NEW-1"))
    with pytest.raises(WorkspaceError, match="Placeholder IDs can't be saved"):
        ws.accept_proposal(proposal.id)


def test_accepted_proposal_regenerates_the_readable_documents(approved):
    ws, _ = approved
    proposal = ws.start_proposal("retitle")
    path = proposal.path / "requirements/requirements.yaml"
    path.write_text(path.read_text().replace("Requirement 1", "Better title"))
    ws.accept_proposal(proposal.id)
    assert "Better title" in ws.read_file("requirements/requirements.md")


def test_developer_cannot_reuse_a_deleted_id(approved):
    ws, _ = approved
    doc = ws.read_requirements()
    doc.requirements = doc.requirements[:2]
    ws.write_requirements(doc, author="developer")  # the developer deletes REQ-003

    doc = ws.read_requirements()
    doc.requirements.append(factories.requirements(3).requirements[2])  # types REQ-003 again
    ws.write_requirements(doc, author="developer")
    saved = ws.read_requirements()
    assert [r.id for r in saved.requirements] == ["REQ-001", "REQ-002", "REQ-004"]
    assert saved.requirements[2].acceptance_criteria[0].id == "REQ-004-AC1"


def test_developer_may_use_placeholders_too(approved):
    ws, _ = approved
    doc = ws.read_requirements()
    doc.requirements.append(factories.requirements(1, placeholder=True).requirements[0])
    ws.write_requirements(doc, author="developer")
    assert ws.read_requirements().requirements[-1].id == "REQ-004"


def test_rename_class_updates_design_and_decisions(approved):
    ws, _ = approved
    ws.rename("class", "Loan", "Lending")
    design = ws.read_design()
    names = [c.name for c in design.classes]
    assert "Lending" in names and "Loan" not in names
    assert design.classes[0].methods[0].returns == "Lending"  # LoanService.borrow -> Lending
    assert ws.read_decisions().decisions[0].affected == ["class:Lending"]
    assert ws.load_state().artefacts["design"] == "draft"  # a change needs approval again


def test_rename_method_updates_scenarios(approved):
    ws, _ = approved
    ws.rename("method", "LoanRepository.save", "LoanRepository.store")
    messages = ws.read_design().scenarios[0].messages
    assert messages[1].call == "store"


def test_rename_unknown_class_gives_clear_error(approved):
    ws, _ = approved
    with pytest.raises(WorkspaceError, match="there is no class Nope"):
        ws.rename("class", "Nope", "Other")


def test_diff_of_a_changed_requirements_document(approved):
    ws, _ = approved
    doc = ws.read_requirements()
    doc.requirements[0].title = "A clearer title"
    diff = ws.diff_artefact(doc)
    assert "-  title: Requirement 1" in diff and "+  title: A clearer title" in diff
    assert ws.diff_artefact(ws.read_requirements()) == ""  # unchanged: empty diff


# ---------------------------------------------------------------- found in the step 5 check


def test_files_created_outside_make_the_artefact_a_draft():
    ws = Workspace.create("outside-files")
    (ws.root / "src").mkdir()
    (ws.root / "src/app.py").write_text("x = 1\n")
    controller = PhaseController(ws)
    assert controller.status("code") == "draft"
    ok, reason = controller.can_approve("code")
    assert not ok and reason == "Approve the design first."  # not "nothing to approve"


def test_deleting_all_files_of_an_artefact_sets_it_back_to_none(approved):
    ws, controller = approved
    (ws.root / "design/design.json").unlink()
    (ws.root / "design/decisions.yaml").unlink()
    (ws.root / "design/decisions.md").unlink()
    assert controller.status("design") == "none"
    ok, reason = controller.can_approve("design")
    assert not ok and "not created" in reason
