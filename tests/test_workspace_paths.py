"""Realistic situations found while reviewing step 3."""

import subprocess

import pytest

from app.core.workspace import ProposalConflictError, Workspace
from tests.test_workspace import hand_edit


@pytest.fixture
def ws():
    return Workspace.create("paths")


def test_file_names_with_umlauts_and_spaces(ws):
    ws.write_file("src/bücher.py", "x = 1\n", author="environment")
    hand_edit(ws, "src/bücher.py", "x = 2\n")
    hand_edit(ws, "src/my notes.py", "y = 1\n")
    assert ws.hand_edits() == ["src/bücher.py", "src/my notes.py"]
    ws.approve("code", "ok")  # commits them as developer
    assert ws.hand_edits() == ["src/bücher.py", "src/my notes.py"]


def test_commit_with_the_developers_own_git_counts_as_hand_edit(ws):
    ws.write_file("src/a.py", "a = 1\n", author="environment")
    hand_edit(ws, "src/a.py", "a = 2\n")
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=Karla",
            "-c",
            "user.email=k@example.com",
            "commit",
            "-qam",
            "my change",
        ],
        cwd=ws.root,
        check=True,
    )
    assert ws.hand_edits() == ["src/a.py"]


def test_file_deleted_by_hand_is_a_hand_edit(ws):
    ws.write_file("src/a.py", "a = 1\n", author="environment")
    (ws.root / "src/a.py").unlink()
    assert ws.hand_edits() == ["src/a.py"]


def test_two_open_proposals_on_different_files_can_both_be_accepted(ws):
    first = ws.start_proposal("first")
    second = ws.start_proposal("second")
    (first.path / "a.txt").write_text("a\n")
    (second.path / "b.txt").write_text("b\n")
    ws.accept_proposal(first.id)
    ws.accept_proposal(second.id)
    assert (ws.root / "a.txt").exists() and (ws.root / "b.txt").exists()
    assert ws.hand_edits() == []


def test_two_proposals_changing_the_same_file_second_one_conflicts(ws):
    ws.write_file("src/a.py", "a = 1\n", author="environment")
    first = ws.start_proposal("first")
    second = ws.start_proposal("second")
    (first.path / "src/a.py").write_text("a = 2\n")
    (second.path / "src/a.py").write_text("a = 3\n")
    ws.accept_proposal(first.id)
    with pytest.raises(ProposalConflictError):
        ws.accept_proposal(second.id)
    assert (ws.root / "src/a.py").read_text() == "a = 2\n"


def test_same_new_file_created_by_hand_and_by_proposal_conflicts(ws):
    proposal = ws.start_proposal("add file")
    (proposal.path / "new.py").write_text("from proposal\n")
    hand_edit(ws, "new.py", "by hand\n")
    with pytest.raises(ProposalConflictError) as error:
        ws.accept_proposal(proposal.id)
    assert error.value.files == ["new.py"]
    assert (ws.root / "new.py").read_text() == "by hand\n"


def test_empty_proposal_changes_nothing(ws):
    before = ws.head()
    proposal = ws.start_proposal("nothing")
    assert ws.accept_proposal(proposal.id) is None
    assert ws.head() == before
    assert ws.list_proposals() == []
