import json
import shutil
import subprocess

import pytest

from app.core.phases import State
from app.core.workspace import ProposalConflictError, Workspace, WorkspaceError
from tests import factories


@pytest.fixture
def ws():
    return Workspace.create("library")


def git(ws, *args):
    return subprocess.run(
        ["git", *args], cwd=ws.root, capture_output=True, text=True, check=True
    ).stdout


def hand_edit(ws, relative, text):
    """Simulate the developer editing a file in their own editor (uncommitted)."""
    path = ws.root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


# ---------------------------------------------------------------- create / open


def test_create_open_list(ws):
    assert Workspace.list() == ["library"]
    assert Workspace.open("library").root == ws.root
    with pytest.raises(WorkspaceError, match="already exists"):
        Workspace.create("library")
    with pytest.raises(WorkspaceError, match="no project"):
        Workspace.open("unknown")
    for name in ("My Project", "-x", "x-", "a" * 51):
        with pytest.raises(WorkspaceError, match="no dash at the start or end"):
            Workspace.create(name)


def test_every_project_has_its_own_stable_id(ws):
    old_id = ws.project_id
    assert old_id and Workspace.open("library").project_id == old_id
    ws.save_state(State())  # a state without the id never drops it
    assert Workspace.open("library").project_id == old_id
    shutil.rmtree(ws.root)
    assert Workspace.create("library").project_id != old_id  # same name, new project


def test_project_made_before_ids_gets_one_on_first_open(ws):
    state = json.loads((ws.root / "state.json").read_text())
    del state["project_id"]
    (ws.root / "state.json").write_text(json.dumps(state))
    opened = Workspace.open("library")
    assert opened.project_id and opened.project_id == Workspace.open("library").project_id
    assert opened.load_state().legacy_usage_since  # its older name-only costs stay its own


# ---------------------------------------------------------------- approve


def test_write_requirements_then_approve_creates_commit_and_tag(ws):
    ws.write_requirements(factories.requirements(), author="environment")
    assert (ws.root / "requirements/requirements.md").read_text().startswith("# Requirements")
    commit = ws.approve("requirements", "Approve requirements")
    assert git(ws, "tag", "--list").split() == ["approved/requirements/1"]
    assert git(ws, "rev-parse", "approved/requirements/1").strip() == commit
    assert ws.load_state().artefacts["requirements"] == "approved"
    assert ws.read_requirements() == factories.requirements()


def test_runtime_files_never_show_up_in_git(ws):
    (ws.root / "trace.json").write_text("{}")
    (ws.root / "events.jsonl").write_text("{}\n")
    ws.save_state(ws.load_state())
    assert git(ws, "status", "--porcelain") == ""
    proposal = ws.start_proposal("test")
    (proposal.path / "state.json").write_text('{"x": 1}')
    assert ws.proposal_files(proposal.id) == []


def test_placeholders_cannot_be_saved(ws):
    with pytest.raises(WorkspaceError, match="Placeholder IDs"):
        ws.write_requirements(factories.requirements(1, placeholder=True), author="environment")


def test_paths_outside_the_project_are_refused(ws):
    with pytest.raises(WorkspaceError, match="outside the project"):
        ws.read_file("../other/secret.txt")
    with pytest.raises(WorkspaceError, match="managed by the environment"):
        ws.write_file("state.json", "{}", author="developer")


def test_decisions_round_trip_and_readable_document(ws):
    ws.write_decisions(factories.decisions(), author="environment")
    assert ws.read_decisions() == factories.decisions()
    assert "**Why:** A book can be lent many times." in ws.read_file("design/decisions.md")


# ---------------------------------------------------------------- changes + hand edits


def test_hand_edit_shows_up_in_changes_since_approval(ws):
    ws.write_file("src/x.py", "print(1)\n", author="environment")
    ws.approve("code", "Approve code")
    assert ws.changes_since_approval("code") == []
    hand_edit(ws, "src/x.py", "print(2)\n")
    assert ws.changes_since_approval("code") == ["src/x.py"]
    assert ws.hand_edits() == ["src/x.py"]


def test_ui_edit_counts_as_hand_edit_but_environment_write_does_not(ws):
    ws.write_file("src/a.py", "a\n", author="environment")
    ws.write_file("src/b.py", "b\n", author="developer")
    assert ws.hand_edits() == ["src/b.py"]


# ---------------------------------------------------------------- proposals


def test_proposal_is_separate_until_accepted(ws):
    proposal = ws.start_proposal("Add a.py")
    (proposal.path / "src").mkdir()
    (proposal.path / "src/a.py").write_text("A = 1\n")

    assert "+A = 1" in ws.proposal_diff(proposal.id)
    assert not (ws.root / "src/a.py").exists()  # main folder unchanged

    ws.accept_proposal(proposal.id)
    assert (ws.root / "src/a.py").read_text() == "A = 1\n"
    assert ws.load_state().artefacts["code"] == "draft"
    assert ws.list_proposals() == []
    assert ws.hand_edits() == []  # accepted agent changes aren't hand edits


def test_discarded_proposal_leaves_no_trace(ws):
    before = ws.head()
    proposal = ws.start_proposal("Throwaway")
    (proposal.path / "junk.txt").write_text("junk")
    ws.discard_proposal(proposal.id)

    assert ws.head() == before
    assert not proposal.path.exists()
    assert "proposal/" not in git(ws, "branch", "--list")
    assert git(ws, "status", "--porcelain") == ""
    assert git(ws, "worktree", "list").count("\n") == 1  # only the main folder


def test_hand_edit_and_accepted_proposal_are_told_apart(ws):
    ws.write_file("src/a.py", "a = 1\n", author="environment")
    proposal = ws.start_proposal("Change a.py")
    (proposal.path / "src/a.py").write_text("a = 2\n")
    hand_edit(ws, "src/b.py", "b = 1\n")  # meanwhile, the developer edits b.py

    ws.accept_proposal(proposal.id)

    assert (ws.root / "src/a.py").read_text() == "a = 2\n"
    assert (ws.root / "src/b.py").read_text() == "b = 1\n"
    authors = {h["author"] for h in ws.history()}
    assert {"se-environment", "developer"} <= authors  # both are in the history
    assert ws.hand_edits() == ["src/b.py"]


def test_proposal_conflicting_with_a_hand_edit_is_not_applied(ws):
    ws.write_file("src/a.py", "a = 1\n", author="environment")
    proposal = ws.start_proposal("Change a.py")
    (proposal.path / "src/a.py").write_text("a = 2\n")
    hand_edit(ws, "src/a.py", "a = 3\n")  # the developer changed the same line

    with pytest.raises(ProposalConflictError) as error:
        ws.accept_proposal(proposal.id)
    assert error.value.files == ["src/a.py"]
    assert (ws.root / "src/a.py").read_text() == "a = 3\n"  # the hand edit is kept
    assert [p.id for p in ws.list_proposals()] == [proposal.id]  # still open
    assert git(ws, "status", "--porcelain") == ""  # no half-applied merge


def test_accepting_proposal_on_approved_requirements_marks_design_stale(ws):
    ws.write_requirements(factories.requirements(), author="environment")
    ws.approve("requirements", "ok")
    ws.write_design(factories.design(), author="environment")
    ws.approve("design", "ok")

    proposal = ws.start_proposal("Edit requirements")
    yaml_path = proposal.path / "requirements/requirements.yaml"
    yaml_path.write_text(yaml_path.read_text().replace("Requirement 1", "Requirement one"))
    ws.accept_proposal(proposal.id)

    state = ws.load_state()
    assert state.artefacts["requirements"] == "draft"
    assert state.artefacts["design"] == "stale"


def test_the_state_is_never_read_half_written(tmp_path, monkeypatch):
    """Found by the end-to-end demo path (step 31): a page asked for the state while a job
    wrote it, read an empty state.json, and got a 500."""
    import threading

    monkeypatch.setenv("WORKSPACES_DIR", str(tmp_path))
    ws = Workspace.create("racy")
    errors = []
    stop = threading.Event()

    def read():
        while not stop.is_set():
            try:
                ws.load_state()
            except ValueError as error:  # JSONDecodeError
                errors.append(error)

    reader = threading.Thread(target=read)
    reader.start()
    for _ in range(300):
        ws.save_state(ws.load_state())
    stop.set()
    reader.join()
    assert errors == []
    assert not [p for p in ws.root.iterdir() if p.name.endswith(".tmp")]
    assert ".state." not in " ".join(ws.all_files())


def test_the_trace_graph_is_never_read_half_written(tmp_path, monkeypatch):
    """Found in CI (step 31): the Trace view read trace.json while a job saved it."""
    import threading

    from app.core.trace import TraceGraph

    monkeypatch.setenv("WORKSPACES_DIR", str(tmp_path))
    ws = Workspace.create("racy-trace")
    graph = TraceGraph()
    for index in range(300):
        graph.add_node(f"REQ-{index:03d}", "requirement", "x" * 200)
    graph.save(ws.trace_path)
    errors, stop = [], threading.Event()

    def read():
        while not stop.is_set():
            try:
                TraceGraph.load(ws.trace_path)
            except ValueError as error:
                errors.append(error)

    reader = threading.Thread(target=read)
    reader.start()
    for _ in range(100):
        graph.save(ws.trace_path)
    stop.set()
    reader.join()
    assert errors == []
    assert ".tmp" not in " ".join(ws.all_files())


def test_reading_the_project_leaves_the_git_index_alone(ws):
    """Found when CI ran after PR #5: the page's refresh ran `git status` in the project
    folder, which rewrote the index under .git/index.lock, and a job's `git add` at the
    same moment failed on that lock. Reads now take no optional lock."""
    import os
    import time

    ws.write_file("src/a.py", "a = 1\n", author="environment")
    index = ws.root / ".git" / "index"
    time.sleep(1.1)  # the file's timestamp is newer than the index: git would refresh
    os.utime(ws.root / "src" / "a.py")  # same content, so not a hand edit
    before = index.stat()
    assert ws.hand_edits() == []  # runs git status
    after = index.stat()
    assert (after.st_ino, after.st_mtime_ns) == (before.st_ino, before.st_mtime_ns)


def test_a_git_lock_another_program_holds_for_a_moment_is_waited_for(ws, monkeypatch):
    """Review of PR #6: an editor's background `git status` or the developer's own git
    holds .git/index.lock for a moment, and a job's commit failed at once."""
    import threading

    from app.core import workspace

    monkeypatch.setattr(workspace, "LOCK_WAIT", 0.05)
    monkeypatch.setattr(workspace, "LOCK_RETRIES", 40)  # up to 2 s: a slow CI machine has time
    lock = ws.root / ".git" / "index.lock"
    lock.write_text("")
    threading.Timer(0.12, lock.unlink).start()  # the other program is done after a moment
    ws.write_file("src/a.py", "a = 1\n", author="environment")
    assert ws.read_file("src/a.py") == "a = 1\n" and ws.hand_edits() == []


def test_a_git_lock_that_stays_fails_with_why(ws, monkeypatch):
    from app.core import workspace

    monkeypatch.setattr(workspace, "LOCK_WAIT", 0.01)
    (ws.root / ".git" / "index.lock").write_text("")
    with pytest.raises(WorkspaceError, match="another git program") as error:
        ws.write_file("src/a.py", "a = 1\n", author="environment")
    assert "delete .git/index.lock" in str(error.value)  # a crashed git leaves it behind


def test_a_git_lock_is_found_in_any_language(ws, monkeypatch):
    """Review of PR #7: a git that translates its messages ("Datei existiert bereits") was
    never retried."""
    from app.core import workspace

    monkeypatch.setattr(workspace, "LOCK_WAIT", 0.01)
    (ws.root / ".git" / "index.lock").write_text("")
    calls = []
    real = workspace.subprocess.run

    def counting(*args, **kwargs):
        calls.append(args[0])
        result = real(*args, **kwargs)
        if "index.lock" in result.stderr:  # as a translating git would say it
            result.stderr = result.stderr.replace("File exists", "Datei existiert bereits")
        return result

    monkeypatch.setattr(workspace.subprocess, "run", counting)
    with pytest.raises(WorkspaceError, match="another git program"):
        ws.write_file("src/a.py", "a = 1\n", author="environment")
    assert sum(1 for c in calls if "add" in c) == workspace.LOCK_RETRIES + 1
