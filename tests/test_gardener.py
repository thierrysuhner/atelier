"""Step 46: the Gardener removes what no longer serves, and nothing that does.
Docker is replaced by a recorder that answers like it (no image is removed here)."""

import asyncio
import json
import shutil

import pytest

from app.core import cloud_deploy, whole_change
from app.core.workspace import PROPOSALS_DIR, Workspace
from app.services import gardener, sessions
from app.tools import sandbox
from tests.test_devops import with_deployment


@pytest.fixture
def ws(monkeypatch):
    monkeypatch.setattr(gardener, "docker_items", lambda: [])
    return Workspace.create("garden", description="A small library app.")


def ids(ws, **kwargs) -> list[str]:
    return [item["id"] for item in gardener.plan(ws, **kwargs)["items"]]


def state(ws) -> tuple:
    """Everything a dry run must leave as it was."""
    files = sorted(
        (p.relative_to(ws.root).as_posix(), p.stat().st_mtime_ns)
        for p in ws.root.rglob("*")
        if ".git" not in p.relative_to(ws.root).parts
    )
    refs = ws._git("for-each-ref", "--format=%(refname) %(objectname)").stdout
    worktrees = ws._git("worktree", "list", "--porcelain").stdout
    return files, refs, worktrees


def crashed_proposal(ws) -> str:
    """A proposal whose folder vanished (the environment was killed while removing it)."""
    proposal = ws.start_proposal("Gone")
    shutil.rmtree(proposal.path)
    return proposal.id


# ---------------------------------------------------------------- the project


def test_a_vanished_proposal_leaves_a_branch_a_note_and_a_worktree_record(ws):
    gone = crashed_proposal(ws)
    kept = ws.start_proposal("Still open")
    (kept.path / "notes.md").write_text("A change waiting for the developer.\n")
    listed = ids(ws)
    assert f"branch:proposal/{gone}" in listed and f"file:{gone}.label" in listed
    assert "worktrees:prune" in listed
    assert not [i for i in listed if kept.id in i]  # an open proposal is never listed


def test_an_empty_proposal_a_stopped_job_left_can_go(ws, monkeypatch):
    """Found in the 2026-12-11 night check: no tab shows an empty proposal, so one that a
    job stopped by a restart left behind could never be discarded."""
    from app.core.jobs import JobRunner

    left = ws.start_proposal("Tests: The test run never ends")
    assert f"proposal:{left.id}" in ids(ws)
    monkeypatch.setattr(JobRunner, "busy", property(lambda self: True))
    assert f"proposal:{left.id}" not in ids(ws)  # a running job may still write in it
    # The cleaning job itself is the job running then (it removed nothing in the night check).
    gardener.clean(Workspace(ws.root), [f"proposal:{left.id}"])
    monkeypatch.undo()
    fresh = Workspace(ws.root)
    assert fresh.list_proposals() == [] and not left.path.exists()
    assert not [i for i in ids(fresh) if left.id in i]  # no branch or note is left either


def test_a_folder_no_proposal_uses_is_listed_but_one_a_plan_names_is_kept(ws):
    stray = ws.root / PROPOSALS_DIR / "cafebabe"
    stray.mkdir(parents=True)
    (stray / "notes.txt").write_text("left over")
    named = crashed_proposal(ws)
    (ws.root / PROPOSALS_DIR / "change.json").write_text(
        json.dumps({"steps": [{"proposals": [named]}]})
    )
    listed = ids(ws)
    assert "folder:cafebabe" in listed
    assert not [i for i in listed if named in i]  # the change plan refers to it


def test_a_whole_change_copy_goes_only_after_the_change_ended(ws):
    preview = ws.root / PROPOSALS_DIR / whole_change.PREVIEW_DIR / ws.name
    preview.mkdir(parents=True)
    whole_change.save(ws, {"change": "abc", "status": "ready"})
    ws._git("branch", "change/abc")
    assert not {"preview:whole", "branch:change/abc"} & set(ids(ws))
    (ws.root / PROPOSALS_DIR / whole_change.RECORD).unlink()  # accepted or discarded
    assert {"preview:whole", "branch:change/abc"} <= set(ids(ws))


def test_the_azure_folder_stays_while_something_may_be_deployed(ws):
    cloud_deploy.azure_folder(ws.root).mkdir(parents=True)
    for status in ("deploying", "waiting", "deployed", "failed"):
        cloud_deploy.save(ws.root, "azure", status=status)
        assert "azure:folder" not in ids(ws), status  # azd down needs it
    cloud_deploy.save(ws.root, "azure", status="removed")
    assert "azure:folder" in ids(ws)


def test_old_sessions_go_unless_something_refers_to_them_or_they_record_now(ws):
    runs = ws.root / PROPOSALS_DIR / "runs"
    for number in range(1, sessions.KEEP + 5):  # S1 … S24: S1–S4 beyond the limit
        (runs / f"S{number}").mkdir(parents=True)
        (runs / f"S{number}" / "events.jsonl").write_text("{}\n")
    with (ws.root / "chat.jsonl").open("a") as chat:
        chat.write(json.dumps({"text": "Report a bug: @S2#4-9 shows no due date"}) + "\n")
    (ws.root / PROPOSALS_DIR / "fix-log.jsonl").write_text(json.dumps({"bug": "@S3"}) + "\n")
    assert sessions.beyond_the_limit(ws) == ["S1", "S4"]
    assert sessions.beyond_the_limit(ws, recording="S4") == ["S1"]
    assert {"session:S1", "session:S4"} <= set(ids(ws))


def test_the_dry_run_changes_nothing(ws):
    crashed_proposal(ws)
    ws.start_proposal("Open")
    (ws.root / PROPOSALS_DIR / "deadbeef.review.json").write_text("{}")
    before = state(ws)
    result = gardener.plan(ws)
    assert result["items"] and "Kept always" in result["keeps"]
    assert state(ws) == before


def test_clean_removes_only_what_is_listed_now(ws):
    gone = crashed_proposal(ws)
    kept = ws.start_proposal("Open")
    (kept.path / "notes.md").write_text("A change waiting for the developer.\n")
    ws._git("tag", "approved-v1")
    head = ws.head()
    asked = [f"branch:proposal/{gone}", f"file:{gone}.label", "worktrees:prune",
             "branch:main", f"branch:{kept.branch}", "folder:00000000"]  # fmt: skip
    result = gardener.clean(ws, asked)
    assert sorted(result["removed"]) == sorted(asked[:3])
    assert sorted(result["skipped"]) == sorted(asked[3:])  # never listed: never removed
    after = Workspace.open("garden")
    assert after.head() == head and "approved-v1" in after._git("tag").stdout
    assert [p.id for p in after.list_proposals()] == [kept.id]
    assert ids(after) == []


def test_the_job_says_what_it_removed_and_what_it_skipped(ws):
    gone = crashed_proposal(ws)
    spec = gardener.job(ws, [f"branch:proposal/{gone}", "branch:main"])
    reply = asyncio.run(spec.function(lambda text: None))
    assert "Removed 1 item(s)" in reply.text and "Skipped 1" in reply.text


# ---------------------------------------------------------------- Docker


class FakeDocker:
    """Answers `docker ps`, `image ls` and `volume ls` like Docker; records removals."""

    def __init__(self):
        self.calls: list[tuple[str, ...]] = []

    def __call__(self, *args, timeout, cwd=None, limit=0):
        self.calls.append(args)
        out = ""
        if args[0] == "ps":
            out = "\n".join([
                "c1\texited\told-test\t\t",
                "c2\trunning\tse-run-aaaaaaaaaaaa-web-1\tse-run-aaaaaaaaaaaa\t",  # a leftover
                "c3\trunning\tse-run-bbbbbbbbbbbb-web-1\tse-run-bbbbbbbbbbbb\t",  # current
                "c4\trunning\tse-system-cccccccccccc-web-1\tse-system-cccccccccccc\t",  # a job
            ])  # fmt: skip
        elif args[:2] == ("image", "ls") and "dangling=true" in args:
            out = "sha256:dd\t10MB"
        elif args[:2] == ("image", "ls"):
            browser, bicep = sorted(sandbox.tool_image_tags())
            out = "\n".join([
                "se-sandbox-test\tneeded\ti1\t600MB",
                "se-sandbox-test\told\ti2\t1.2GB",
                f"{browser.replace(':', chr(9))}\ti3\t3.8GB",
                "se-sandbox-browser\tolder\ti4\t3.7GB",
                "se-sandbox-run\tx\ti5\t1MB",
                "se-system-cccccccccccc-web\tlatest\ti6\t200MB",  # its test still runs
                "se-run-dddddddddddd-web\tlatest\ti7\t200MB",  # its run ended
                "postgres\t16\ti8\t400MB",  # not ours
            ])  # fmt: skip
        elif args[:2] == ("volume", "ls"):
            out = "se-run-dddddddddddd_data\tse-run-dddddddddddd\nmydata\tother-project"
        return sandbox._Output(0, out.encode(), b"")


def test_docker_leftovers_are_only_ours_and_only_what_nothing_uses(monkeypatch):
    monkeypatch.setattr(sandbox, "_docker", FakeDocker())
    found = sandbox.docker_leftovers({"se-sandbox-test:needed"}, {"se-run-bbbbbbbbbbbb"})
    refs = {(f["kind"], f["ref"]) for f in found}
    assert refs == {
        ("container", "c1"), ("container", "c2"),
        ("image", "se-sandbox-test:old"), ("image", "se-sandbox-browser:older"),
        ("image", "se-run-dddddddddddd-web:latest"), ("image", "sha256:dd"),
        ("volume", "se-run-dddddddddddd_data"),
    }  # fmt: skip
    old = next(f for f in found if f["ref"] == "se-sandbox-test:old")
    assert old["size"] == 1_200_000_000
    only = sandbox.docker_leftovers(set(), {"se-run-bbbbbbbbbbbb"}, containers_only=True)
    assert {f["kind"] for f in only} == {"container"}


def test_without_docker_the_list_says_so(ws, monkeypatch):
    def down():
        raise sandbox.SandboxError("Docker isn't running: its leftovers can't be listed.")

    monkeypatch.setattr(gardener, "docker_items", down)
    assert "Docker isn't running" in gardener.plan(ws)["notes"][0]


def test_an_image_in_use_stays_and_the_reason_is_shown(monkeypatch):
    def docker(*args, timeout, cwd=None, limit=0):
        return sandbox._Output(1, b"", b"Error: image is being used by running container c3")

    monkeypatch.setattr(sandbox, "_docker", docker)
    assert "being used" in sandbox.remove_docker("image", "se-sandbox-test:x")


def test_the_images_a_project_needs_are_the_ones_its_tests_use(monkeypatch):
    monkeypatch.setenv("LLM_CACHE_MODE", "off")
    ws = with_deployment()  # a Python project with its requirements.txt
    proposal = ws.start_proposal("New dependency")
    (proposal.path / "requirements.txt").write_text("pytest\nhypothesis\n")
    needed = gardener._needed_images()
    assert sandbox.test_image_tag(ws.root) in needed
    assert sandbox.test_image_tag(proposal.path) in needed  # an open proposal's, too
    assert sandbox.test_image_tag(ws.root) != sandbox.test_image_tag(proposal.path)


def test_opening_a_project_tidies_containers_only_and_not_every_time(ws, monkeypatch):
    removed, listed = [], []

    def leftovers(images, projects, containers_only=False):
        listed.append(containers_only)
        return [{"kind": "container", "ref": "c1"}]

    monkeypatch.setattr(sandbox, "docker_leftovers", leftovers)
    monkeypatch.setattr(sandbox, "remove_docker", lambda kind, ref: removed.append((kind, ref)))
    monkeypatch.setattr(gardener.threading, "Thread", lambda target, **kw: type(
        "Now", (), {"start": staticmethod(target)})())  # fmt: skip
    gardener._tidied.clear()
    gardener.tidy_on_open(ws)
    gardener.tidy_on_open(ws)  # again right away: not again
    assert removed == [("container", "c1")] and listed == [True]
