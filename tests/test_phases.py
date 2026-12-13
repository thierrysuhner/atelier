from pathlib import Path

import pytest

from app.core import phases
from app.core.phases import PhaseController, PhaseError
from app.core.workspace import Workspace
from tests import factories


@pytest.fixture
def ws():
    return Workspace.create("phase-demo")


def test_downstream_artefacts():
    assert phases.downstream("requirements") == ["design", "code", "tests", "deployment"]
    assert phases.downstream("code") == ["tests", "deployment"]
    assert phases.downstream("deployment") == []


def test_code_cannot_start_while_design_is_a_draft(ws):
    controller = PhaseController(ws)
    ws.write_requirements(factories.requirements(), author="environment")
    controller.approve("requirements")
    ws.write_design(factories.design(), author="environment")
    ok, reason = controller.can_start("code")
    assert not ok and reason == "Approve the design first."
    with pytest.raises(PhaseError, match="Approve the design first"):
        controller.start("code")


def test_happy_path_requirements_to_code(ws):
    controller = PhaseController(ws)
    assert controller.can_start("requirements") == (True, "")
    ws.write_requirements(factories.requirements(), author="environment")
    controller.approve("requirements")
    controller.start("design")
    ws.write_design(factories.design(), author="environment")
    controller.approve("design")
    assert controller.can_start("code") == (True, "")
    controller.start("code")
    assert controller.current_phase() == "code"


def test_stale_requirements_block_approving_the_design(ws):
    controller = PhaseController(ws)
    ws.write_requirements(factories.requirements(), author="environment")
    controller.approve("requirements")
    ws.write_design(factories.design(), author="environment")
    controller.mark_stale(["requirements"])
    ok, reason = controller.can_approve("design")
    assert not ok and "out of date (stale)" in reason


def test_changing_approved_requirements_makes_design_stale(ws):
    controller = PhaseController(ws)
    ws.write_requirements(factories.requirements(), author="environment")
    controller.approve("requirements")
    ws.write_design(factories.design(), author="environment")
    controller.approve("design")

    ws.write_requirements(factories.requirements(4), author="developer")  # R9
    assert controller.status("requirements") == "draft"
    assert controller.status("design") == "stale"
    assert controller.status("code") == "none"  # nothing there yet, so nothing stale


def test_nothing_to_approve_before_it_exists(ws):
    ok, reason = PhaseController(ws).can_approve("design")
    assert not ok and "not created" in reason


def test_registered_check_blocks_approval(ws):
    def no_requirements_titled_requirement_1(workspace):
        doc = workspace.read_requirements()
        if any(r.title == "Requirement 1" for r in doc.requirements):
            return "Requirement 1 needs a better title."
        return None

    phases.register_check("requirements", no_requirements_titled_requirement_1)
    try:
        ws.write_requirements(factories.requirements(), author="environment")
        ok, reason = PhaseController(ws).can_approve("requirements")
        assert not ok and reason == "Requirement 1 needs a better title."
    finally:
        phases._CHECKS["requirements"].remove(no_requirements_titled_requirement_1)


def test_phases_only_move_forward(ws):
    """Found in the check after the larger showcase: "Start design" in maintenance moved the
    project back to the design phase, past the change plan."""
    controller = PhaseController(ws)
    ws.write_requirements(factories.requirements(), author="environment")
    controller.approve("requirements")
    controller.start("design")
    ws.write_design(factories.design(), author="environment")
    controller.approve("design")
    controller.start("code")
    ok, reason = controller.can_start("design")
    assert not ok and reason.startswith("The project is past the design phase.")
    assert "ask in the chat" in reason
    with pytest.raises(PhaseError, match="past the design phase"):
        controller.start("design")
    assert controller.current_phase() == "code"
    assert controller.can_start("requirements")[0] is False


def test_nothing_is_approved_while_a_proposed_change_to_it_waits(ws):
    """Found in the end-to-end check of the new UI: "Approve the requirements" could be
    clicked next to a waiting proposal, which would approve them without the change."""
    controller = PhaseController(ws)
    ws.write_requirements(factories.requirements(), author="environment")
    assert controller.can_approve("requirements") == (True, "")
    proposal = ws.start_proposal("Change the requirements")
    (proposal.path / "requirements" / "requirements.yaml").write_text("title: Changed\n")
    ok, reason = controller.can_approve("requirements")
    assert not ok and "is waiting" in reason
    with pytest.raises(PhaseError, match="is waiting"):
        controller.approve("requirements")
    ws.discard_proposal(proposal.id)
    assert controller.can_approve("requirements") == (True, "")


def test_checking_an_approval_leaves_a_proposal_s_folder_alone(ws):
    """Found in the review of PR #3: the check committed in the folder an agent may be
    writing in, and could take git's lock from it (the job then discards its work)."""
    ws.write_requirements(factories.requirements(), author="environment")
    ws.write_file("src/a.py", "a = 1\n", author="environment")
    proposal = ws.start_proposal("Work in progress")

    def git(*args):
        return ws._git(*args, cwd=proposal.path).stdout

    (proposal.path / "src" / "a.py").write_text("a = 2\n")
    (proposal.path / "requirements" / "ä notes.md").write_text("half written\n")
    (proposal.path / "src" / "deleted.py").write_text("")
    git("add", "-A")
    git("commit", "-q", "-m", "the agent's own")
    (proposal.path / "src" / "deleted.py").unlink()
    (proposal.path / "src" / "new.py").write_text("")
    before = git("log", "--format=%H"), git("status", "--porcelain", "-uall")
    lock = Path(git("rev-parse", "--absolute-git-dir").strip()) / "index.lock"
    lock.write_text("")  # git is at work in there, e.g. the job's own commit
    try:
        ok, reason = PhaseController(ws).can_approve("requirements")
        assert not ok and "is waiting" in reason
        changed = ws.proposal_changes(proposal.id)
    finally:
        lock.unlink()
    assert (git("log", "--format=%H"), git("status", "--porcelain", "-uall")) == before
    assert changed == ["requirements/ä notes.md", "src/a.py", "src/new.py"]
    assert changed == ws.proposal_files(proposal.id)  # the same list as the saving one


def test_listing_the_proposals_of_an_artefact_leaves_their_folders_alone(ws):
    """Found in the re-review of PR #3: every refresh of the page (GET /artefacts) committed
    in each proposal's folder, also in one a job started writing in just then."""
    from app.services import artefacts

    ws.write_file("src/a.py", "a = 1\n", author="environment")
    proposal = ws.start_proposal("Work in progress")

    def git(*args):
        return ws._git(*args, cwd=proposal.path).stdout

    (proposal.path / "src" / "a.py").write_text("a = 2\n")
    (proposal.path / "src" / "new.py").write_text("")
    before = git("log", "--format=%H"), git("status", "--porcelain", "-uall")
    lock = Path(git("rev-parse", "--absolute-git-dir").strip()) / "index.lock"
    lock.write_text("")  # git is at work in there, e.g. the job's own commit
    try:
        found = artefacts.proposals_for(ws, "code")
        assert artefacts.proposals_for(ws, "tests") == []
    finally:
        lock.unlink()
    assert (git("log", "--format=%H"), git("status", "--porcelain", "-uall")) == before
    assert [(p.id, files) for p, files in found] == [(proposal.id, ["src/a.py", "src/new.py"])]


def test_the_tests_view_shows_a_fix_without_committing_in_its_folder(ws):
    """Found in the review of PR #4: every refresh of the Tests tab committed in each Bug
    Fixer proposal's folder, also in the moment the job made its own commit there."""
    import json

    from app.agents import bug_fixer
    from app.services import testing

    ws.write_file("src/a.py", "a = 1\n", author="environment")
    proposal = ws.start_proposal("Fix: a")

    def git(*args):
        return ws._git(*args, cwd=proposal.path).stdout

    (proposal.path / "src" / "a.py").write_text("a = 2\n")
    ws.proposal_files(proposal.id)  # the job saves its patch
    task = {"kind": "bug", "criterion": "AC-1", "description": "Off by one."}
    bug_fixer._task_path(ws, proposal.id).write_text(json.dumps(task), encoding="utf-8")
    (proposal.path / "src" / "new.py").write_text("")  # not saved yet
    before = git("log", "--format=%H"), git("status", "--porcelain", "-uall")
    lock = Path(git("rev-parse", "--absolute-git-dir").strip()) / "index.lock"
    lock.write_text("")  # git is at work in there
    try:
        shown = testing.task_proposal(ws, proposal)
    finally:
        lock.unlink()
    assert (git("log", "--format=%H"), git("status", "--porcelain", "-uall")) == before
    assert "+a = 2" in shown["diff"] and "new.py" not in shown["diff"]
    assert "new.py" in ws.proposal_diff(proposal.id)  # opened in full, it is saved first


def test_a_moved_file_counts_with_both_names_in_the_list_and_the_proposal(ws):
    """Found in the review of PR #4: the list of a tab's proposals counted a moved file with
    both names, the proposal itself only with the new one (its old name gave a 404)."""
    from app.services import artefacts

    ws.write_file("src/helpers.py", "def helper():\n    return 1\n", author="environment")
    proposal = ws.start_proposal("Move the helper")
    (proposal.path / "tests").mkdir(exist_ok=True)
    (proposal.path / "src" / "helpers.py").rename(proposal.path / "tests" / "helpers.py")

    both = ["src/helpers.py", "tests/helpers.py"]
    for artefact in ("code", "tests"):
        assert [files for _, files in artefacts.proposals_for(ws, artefact)] == [both]
    assert ws.proposal_files(proposal.id) == both
