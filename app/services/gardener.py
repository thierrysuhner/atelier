"""Step 46: the Gardener cleans up what is no longer needed.

What it finds, in the project: branches of discarded proposals and changes, proposal folders
and their notes that no proposal has any more, git's records of removed folders, the copy of
a whole change that ended, the Azure working folder once nothing is deployed, and recorded
sessions beyond the newest 20 that nothing refers to. On the computer: our Docker images no
project needs (test tools for old dependencies, older tool images, builds of folders that are
gone), stopped containers, and containers and volumes of runs that ended.

Never: commits on main, tags, open proposals and their branches, the change in progress, the
current run and the session it records, any session or proposal a plan or bug report refers to,
and the last test, smoke, mutation and system test results (each kind keeps only its last run,
and the approvals rely on it). Nothing is removed without the developer's confirmation, and only
what the list shows now: a confirmation for something that has become needed meanwhile is
skipped.
"""

from __future__ import annotations

import re
import shutil
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from app import config
from app.core import cloud_deploy, whole_change
from app.core.chat import Reply
from app.core.jobs import Progress
from app.core.llm import log_event
from app.core.workspace import PROPOSALS_DIR, Workspace
from app.services import JobSpec, run, sessions
from app.tools import sandbox

AGENT = "Gardener"  # in the activity feed: our code, not a model
PROPOSAL_ID = re.compile(r"[0-9a-f]{8}")
SIDECAR = re.compile(r"([0-9a-f]{8})\.\w[\w.]*")
QUOTED_ID = re.compile(r'"([0-9a-f]{8})"')
BRANCHES = ("refs/heads/proposal/", "refs/heads/change/")
ON_OPEN_EVERY = 600  # seconds: containers are tidied at most this often per project


@dataclass
class Item:
    """One thing the Gardener would remove: what it is, why it can go, and its size."""

    id: str  # kind:reference, what the developer confirms
    kind: str
    what: str
    why: str
    size: int | None = None  # bytes; None where Docker or git can't say
    place: str = "project"  # or "docker": shared by all projects on this computer

    @property
    def ref(self) -> str:
        return self.id.split(":", 1)[1]


def _size(path: Path) -> int:
    if path.is_file() or path.is_symlink():
        return path.lstat().st_size
    return sum(p.lstat().st_size for p in path.rglob("*") if p.is_file() or p.is_symlink())


def _git_lines(ws: Workspace, *args: str) -> list[str]:
    return [line for line in ws._git(*args, check=False).stdout.splitlines() if line]


def _worktrees(ws: Workspace) -> list[dict[str, str]]:
    """`git worktree list --porcelain`, one dict per worktree (branch without refs/heads/)."""
    found: list[dict[str, str]] = []
    for block in ws._git("worktree", "list", "--porcelain", check=False).stdout.split("\n\n"):
        entry: dict[str, str] = {}
        for line in block.splitlines():
            key, _, value = line.partition(" ")
            entry[key] = value.removeprefix("refs/heads/")
        if "worktree" in entry:
            found.append(entry)
    return found


def _referenced_proposals(ws: Workspace) -> set[str]:
    """Proposal IDs a change plan or a whole change names: kept even if their folder is gone."""
    found: set[str] = set()
    for name in ("change.json", whole_change.RECORD):
        path = ws.root / PROPOSALS_DIR / name
        if path.is_file():
            found.update(QUOTED_ID.findall(path.read_text(encoding="utf-8", errors="replace")))
    return found


def _recording(ws: Workspace) -> str | None:
    current = run.current(ws)
    return current.recorder.id if current and current.recorder else None


# ---------------------------------------------------------------- the project


def project_items(ws: Workspace, *, cleaning: bool = False) -> list[Item]:
    items: list[Item] = []
    proposals = ws.root / PROPOSALS_DIR
    open_ids = {p.id for p in ws.list_proposals()}
    keep_ids = open_ids | _referenced_proposals(ws)
    record = whole_change.load(ws)
    worktrees = _worktrees(ws)  # git's records; one whose folder is gone is "prunable"
    checked_out = {w["branch"] for w in worktrees if "branch" in w and "prunable" not in w}
    registered = {Path(w["worktree"]).resolve() for w in worktrees if "prunable" not in w}

    pruned = [w for w in worktrees if "prunable" in w]
    if pruned:
        items.append(Item("worktrees:prune", "worktrees",
                          f"git's records of {len(pruned)} removed proposal folder(s)",
                          "their folders are gone"))  # fmt: skip

    current_change = whole_change.branch_of(record) if record else None
    for branch in _git_lines(ws, "for-each-ref", "--format=%(refname:short)", *BRANCHES):
        kind, _, ident = branch.partition("/")
        if branch in checked_out or branch == current_change or ident in keep_ids:
            continue
        why = (
            "a discarded proposal's branch (not merged: Accept copies a proposal's changes)"
            if kind == "proposal"
            else "the branch of a whole change that ended"
        )
        items.append(Item(f"branch:{branch}", "branch", f"branch {branch}", why))

    # An empty proposal while no job runs: a job stopped by a restart left it. No tab shows
    # one, so it could never be discarded (found in the 2026-12-11 night check). The job
    # that cleans up is the one job running then (R12), so it doesn't count.
    from app.core.jobs import JobRunner

    if cleaning or not JobRunner.for_workspace(ws.root).busy:
        named = _referenced_proposals(ws)
        for proposal in ws.list_proposals():
            if proposal.id not in named and not ws.proposal_changes(proposal.id):
                items.append(Item(f"proposal:{proposal.id}", "proposal",
                                  f"the empty proposal {proposal.id} ({proposal.label})",
                                  "a stopped job left it; it changes nothing",
                                  _size(proposal.path)))  # fmt: skip

    if proposals.is_dir():
        for path in sorted(proposals.iterdir()):
            name = path.name
            if path.is_dir() and PROPOSAL_ID.fullmatch(name):
                if name in keep_ids or path.resolve() in registered:
                    continue
                items.append(Item(f"folder:{name}", "folder", f"proposal folder {name}",
                                  "no proposal uses it", _size(path)))  # fmt: skip
            elif path.is_file() and (match := SIDECAR.fullmatch(name)):
                if match[1] in keep_ids or (proposals / match[1]).exists():
                    continue
                items.append(Item(f"file:{name}", "file", f"note {name}",
                                  "of a proposal that is gone", _size(path)))  # fmt: skip

        preview = proposals / whole_change.PREVIEW_DIR
        if preview.is_dir() and record is None:
            items.append(Item("preview:whole", "preview", "the copy of a whole change",
                              "the change was accepted or discarded", _size(preview)))  # fmt: skip

        azure = cloud_deploy.azure_folder(ws.root)
        status = (cloud_deploy.load(ws.root).get("azure") or {}).get("status")
        if azure.is_dir() and status in (None, "removed"):
            items.append(Item("azure:folder", "azure", "the Azure working folder (azd)",
                              "nothing is deployed to Azure", _size(azure)))  # fmt: skip

    folder = proposals / "runs"
    for session in sessions.beyond_the_limit(ws, _recording(ws)):
        items.append(Item(f"session:{session}", "session", f"recorded session {session}",
                          f"older than the newest {sessions.KEEP}, and nothing refers to it",
                          _size(folder / session)))  # fmt: skip
    return items


# ---------------------------------------------------------------- Docker


def _projects() -> list[Path]:
    base = config.workspaces_dir()
    return sorted(p for p in base.iterdir() if (p / ".git").is_dir()) if base.is_dir() else []


def _needed_images() -> set[str]:
    """The test images and builds that a project or one of its open proposals needs now."""
    needed: set[str] = set()
    for root in _projects():
        folders = [root, *(p.path for p in Workspace(root).list_proposals())]
        for folder in folders:
            if tag := sandbox.test_image_tag(folder):
                needed.add(tag)
            needed.add(sandbox.build_image_tag(folder))
    return needed


def _current_runs() -> set[str]:
    return {sandbox.run_name(root) for root in run.running_roots()}


def docker_items() -> list[Item]:
    found = sandbox.docker_leftovers(_needed_images(), _current_runs())
    return [
        Item(f"{f['kind']}:{f['ref']}", f["kind"], f["what"], f["why"], f["size"], "docker")
        for f in found
    ]


# ---------------------------------------------------------------- the list and the removal


def plan(ws: Workspace, docker: bool = True) -> dict[str, Any]:
    """What *Clean up* would remove, and how much space: nothing is changed."""
    items = project_items(ws)
    notes: list[str] = []
    if docker:
        try:
            items += docker_items()
        except sandbox.SandboxError as error:
            notes.append(str(error))
    sized = [i.size for i in items if i.size]
    return {
        "items": [asdict(i) | {"ref": i.ref} for i in items],
        "bytes": sum(sized),
        "notes": notes,
        "keeps": (
            "Kept always: the history and its tags, open proposals, the change in progress, the "
            "current run and its session, sessions and proposals a plan or bug report refers "
            "to, and the last results of every kind of test (the approvals rely on them)."
        ),
    }


def _remove(ws: Workspace, item: Item) -> str | None:
    """Removes one item; None, or what went wrong."""
    if item.kind == "worktrees":
        ws._git("worktree", "prune", check=False)
    elif item.kind == "branch":
        ws._git("worktree", "prune", check=False)  # a record of a vanished folder holds it
        result = ws._git("branch", "-D", item.ref, check=False)
        if result.returncode != 0:
            return result.stderr.strip() or "git branch -D failed"
    elif item.kind == "folder":
        shutil.rmtree(ws.root / PROPOSALS_DIR / item.ref, ignore_errors=True)
    elif item.kind == "file":
        (ws.root / PROPOSALS_DIR / item.ref).unlink(missing_ok=True)
    elif item.kind == "proposal":
        ws.discard_proposal(item.ref)
    elif item.kind == "preview":
        shutil.rmtree(ws.root / PROPOSALS_DIR / whole_change.PREVIEW_DIR, ignore_errors=True)
    elif item.kind == "azure":
        shutil.rmtree(cloud_deploy.azure_folder(ws.root), ignore_errors=True)
    elif item.kind == "session":
        sessions.delete(ws, item.ref)
    else:
        return sandbox.remove_docker(item.kind, item.ref)
    return None


def clean(
    ws: Workspace, ids: list[str], progress: Callable[[str], None] = lambda _: None
) -> dict[str, Any]:
    """Removes the confirmed items that the list still shows now (it is made again first:
    something needed since the developer looked is skipped)."""
    wanted = set(ids)
    current = project_items(ws, cleaning=True)
    if any(i.startswith(("container:", "image:", "volume:")) for i in wanted):
        try:
            current += docker_items()
        except sandbox.SandboxError:
            pass
    now = {item.id: item for item in current}
    removed, failed, freed = [], [], 0
    for index, ident in enumerate(i for i in ids if i in now):
        item = now[ident]
        progress(f"Removing {item.what} ({index + 1}) …")
        problem = _remove(ws, item)
        if problem:
            failed.append({"id": ident, "what": item.what, "error": problem})
        else:
            removed.append(ident)
            freed += item.size or 0
    skipped = sorted(wanted - set(now))
    return {"removed": removed, "failed": failed, "skipped": skipped, "bytes": freed}


def readable(size: int) -> str:
    for unit, factor in (("GB", 1000**3), ("MB", 1000**2), ("kB", 1000)):
        if size >= factor:
            return f"{size / factor:.1f} {unit}"
    return f"{size} B"


def job(ws: Workspace, ids: list[str]) -> JobSpec:
    async def work(progress: Progress) -> Reply:
        result = clean(ws, ids, progress)
        parts = [f"Removed {len(result['removed'])} item(s), {readable(result['bytes'])}."]
        if result["skipped"]:
            parts.append(
                f"Skipped {len(result['skipped'])}: no longer there, or needed again since "
                "the list was made."
            )
        parts += [f"Not removed: {f['what']}: {f['error']}" for f in result["failed"]]
        text = " ".join(parts)
        log_event(ws.root, AGENT, f"Clean up: {text}")
        return Reply(AGENT, text)

    return JobSpec("Cleaning up", work)


# ---------------------------------------------------------------- when a project is opened

_tidied: dict[Path, float] = {}
_tidy_lock = threading.Lock()


def tidy_on_open(ws: Workspace) -> None:
    """Stopped containers and those of runs that ended, at most every ON_OPEN_EVERY seconds
    per project, in the background (opening the project doesn't wait for Docker)."""
    with _tidy_lock:
        if time.monotonic() - _tidied.get(ws.root, -ON_OPEN_EVERY) < ON_OPEN_EVERY:
            return
        _tidied[ws.root] = time.monotonic()

    def tidy() -> None:
        try:
            for item in sandbox.docker_leftovers(set(), _current_runs(), containers_only=True):
                sandbox.remove_docker("container", item["ref"])
        except sandbox.SandboxError:
            pass

    threading.Thread(target=tidy, name="se-gardener", daemon=True).start()
