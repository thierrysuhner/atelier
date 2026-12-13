"""A workspace = one generated project, in its own folder and git repository.

Layout:
    requirements/requirements.yaml (+ generated requirements.md)
    design/design.json, design/decisions.yaml (+ generated decisions.md)
    (UML diagrams are drawn from design.json when shown, not stored: app/core/diagrams.py)
    src/, tests/, deploy/
    state.json, trace.json, events.jsonl, chat.jsonl   runtime files, not versioned
    .proposals/<id>/                                     agent drafts (git worktrees)

Who changed what is recorded as the git author:
- `se-environment`: changes made by the environment (accepted agent proposals,
  generated files),
- anyone else: hand edits (the UI's edit panel commits as `developer`; edits
  in an outside editor are uncommitted or committed by the developer's own git).
"""

from __future__ import annotations

import difflib
import json
import os
import re
import shutil
import subprocess
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import yaml
from pydantic import ValidationError

from app import config
from app.core import ids, phases
from app.core.phases import Artefact, State
from app.core.schemas import (
    DecisionLog,
    DesignModel,
    RequirementsDoc,
    is_placeholder,
)
from app.core.trace import TraceGraph

Author = Literal["environment", "developer"]
AUTHORS = {
    "environment": ("se-environment", "se-environment@localhost"),
    "developer": ("developer", "developer@localhost"),
}
ENVIRONMENT_NAME = AUTHORS["environment"][0]

RUNTIME_FILES = ("state.json", "trace.json", "events.jsonl", "chat.jsonl")
PROPOSALS_DIR = ".proposals"
ACCEPTED_LOG = "accepted.jsonl"  # which proposal became which commit (step 17)

# Dependency files at the project root count as code.
CODE_ROOT_FILES = ("requirements.txt", "pyproject.toml", "package.json", "package-lock.json")
ARTEFACT_PATHS: dict[str, tuple[str, ...]] = {
    "requirements": ("requirements/",),
    "design": ("design/",),
    "code": ("src/", *CODE_ROOT_FILES),
    "tests": ("tests/",),
    "deployment": (
        "deploy/",
        "run.sh",
        "config.example",
        "RUNNING.md",
        ".dockerignore",
        ".github/workflows/",
    ),  # the cloud's image workflow (step 30)
}

PROJECT_FILE = "project.md"  # name + initial description
CHANGELOG = "CHANGELOG.md"  # summaries of changes after deployment (step 17)
REQUIREMENTS_FILE = "requirements/requirements.yaml"
REQUIREMENTS_DOC = "requirements/requirements.md"
DESIGN_FILE = "design/design.json"
DECISIONS_FILE = "design/decisions.yaml"
DECISIONS_DOC = "design/decisions.md"

# No dash at the end either: an image name (ghcr.io/owner/<project>) may not end with one
# (found in the 2026-12-11 night check: "x-" was taken, "-x" refused).
NAME_PATTERN = r"[a-z0-9](?:[a-z0-9-]{0,48}[a-z0-9])?"


class WorkspaceError(RuntimeError):
    """A workspace operation failed; the message is meant for the developer."""


class ProposalConflictError(WorkspaceError):
    def __init__(self, files: list[str]):
        self.files = files
        super().__init__(
            "This change can't be applied because these files were also changed in the "
            f"meantime: {', '.join(files)}. Discard the change, or ask the agent to redo it "
            "on top of the current version."
        )


@dataclass
class Proposal:
    id: str
    label: str
    path: Path

    @property
    def branch(self) -> str:
        return f"proposal/{self.id}"


def write_atomically(path: Path, text: str) -> None:
    """Writes a file the UI may read while a job writes it: to a temporary file, then
    renamed, so a reader sees the old or the new content, never half of it (found by the
    end-to-end tests, step 31: state.json, then trace.json, read empty). In a project's own
    folder the temporary file goes to the ignored .proposals/, so git never sees it."""
    path = Path(path)
    folder = path.parent
    if (folder / ".git").exists():
        folder = folder / PROPOSALS_DIR
        folder.mkdir(exist_ok=True)
    partial = folder / f".{path.name}.{uuid.uuid4().hex}.tmp"
    partial.write_text(text, encoding="utf-8")
    os.replace(partial, path)


def artefact_of(path: str) -> Artefact | None:
    """Which artefact a project file belongs to (None for other files)."""
    for artefact, prefixes in ARTEFACT_PATHS.items():
        for prefix in prefixes:
            if path == prefix or (prefix.endswith("/") and path.startswith(prefix)):
                return artefact  # type: ignore[return-value]
    return None


def _git_env(author: Author) -> dict[str, str]:
    name, email = AUTHORS[author]
    return {
        **os.environ,
        "GIT_AUTHOR_NAME": name,
        "GIT_AUTHOR_EMAIL": email,
        "GIT_COMMITTER_NAME": name,
        "GIT_COMMITTER_EMAIL": email,
        # Reads (status, diff) never take .git/index.lock to refresh the index. Found when
        # CI ran after PR #5: the page's refresh ran `git status` in the project folder
        # while a job ran `git add`, and the job failed on index.lock. Writes still lock.
        "GIT_OPTIONAL_LOCKS": "0",
    }


# Another git process (the developer's own git, an editor's background `git status`) may
# hold .git/index.lock for a moment. A git call that finds it waits and tries again before
# failing (review of PR #6: a job failed at once, after its paid agent run).
LOCK_RETRIES = 5
LOCK_WAIT = 0.2  # seconds between tries


# Settings for every git call: no signing, no hooks, so personal git settings
# can't break the environment's own commits.
_GIT_FLAGS = (
    "-c",
    "commit.gpgsign=false",
    "-c",
    "tag.gpgsign=false",
    "-c",
    "core.hooksPath=/dev/null",
    "-c",
    "init.defaultBranch=main",
    "-c",
    "core.quotePath=false",  # file names with umlauts etc. come back unchanged
)


class Workspace:
    def __init__(self, root: Path):
        self.root = Path(root)
        # refresh_status() result, until this object saves anything (see there).
        self._status_cache: State | None = None

    # ------------------------------------------------------------ create / open

    @staticmethod
    def base_dir(base: Path | None = None) -> Path:
        return Path(base) if base is not None else config.workspaces_dir()

    @classmethod
    def create(cls, name: str, base: Path | None = None, description: str = "") -> Workspace:
        if not re.fullmatch(NAME_PATTERN, name):
            raise WorkspaceError(
                f"{name!r} isn't a valid project name: use lowercase letters, digits, and "
                "dashes, with no dash at the start or end (e.g. library-app)."
            )
        root = cls.base_dir(base) / name
        if root.exists():
            raise WorkspaceError(f"A project called {name!r} already exists.")
        root.mkdir(parents=True)
        workspace = cls(root)
        workspace._git("init", "-q")
        ignore = "\n".join([*RUNTIME_FILES, f"{PROPOSALS_DIR}/"]) + "\n"
        (root / ".gitignore").write_text(ignore, encoding="utf-8")
        (root / PROJECT_FILE).write_text(f"# {name}\n\n{description.strip()}\n", encoding="utf-8")
        workspace._commit_all("Create project", author="environment")
        workspace.save_state(State(project_id=_new_project_id()))
        return workspace

    @classmethod
    def open(cls, name: str, base: Path | None = None) -> Workspace:
        root = cls.base_dir(base) / name
        if not (root / ".git").exists():
            raise WorkspaceError(f"There is no project called {name!r}.")
        workspace = cls(root)
        _ = workspace.project_id  # projects made before ids existed get one now
        return workspace

    @classmethod
    def list(cls, base: Path | None = None) -> list[str]:
        folder = cls.base_dir(base)
        if not folder.exists():
            return []
        return sorted(p.name for p in folder.iterdir() if (p / ".git").exists())

    @property
    def name(self) -> str:
        return self.root.name

    @property
    def project_id(self) -> str:
        """Stable id of this project (in state.json). Costs are counted by this id, not
        by the name, so a new project with the name of a deleted one starts at $0."""
        state = self.load_state()
        if not state.project_id:
            # Made before project ids existed: its older usage-log lines only have its
            # name, so remember from when on those lines are its own (not a deleted
            # project's with the same name).
            state.project_id = _new_project_id()
            state.legacy_usage_since = self._created_at()
            self.save_state(state)
        return state.project_id

    def _created_at(self) -> str | None:
        """Time of the first commit (UTC, ISO like the usage log), or None without git."""
        result = self._git("log", "--reverse", "--format=%ct", check=False)
        first = result.stdout.split()[:1] if result.returncode == 0 else []
        if not first:
            return None
        return datetime.fromtimestamp(int(first[0]), UTC).isoformat(timespec="seconds")

    def description(self) -> str:
        """The developer's initial description of the project (entered when creating it)."""
        path = self.root / PROJECT_FILE
        if not path.exists():
            return ""
        return path.read_text(encoding="utf-8").split("\n", 2)[-1].strip()

    # ------------------------------------------------------------ git helpers

    def _git(
        self,
        *args: str,
        cwd: Path | None = None,
        author: Author = "environment",
        check: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        for attempt in range(LOCK_RETRIES + 1):
            result = subprocess.run(
                ["git", *_GIT_FLAGS, *args],
                cwd=cwd or self.root,
                env=_git_env(author),
                capture_output=True,
                text=True,
            )
            # Only the path: a git that translates its messages says "File exists" in the
            # user's language, and then it never retried (review of PR #7).
            held = result.returncode != 0 and "index.lock" in result.stderr
            if result.returncode == 0 or not held or attempt == LOCK_RETRIES:
                break
            time.sleep(LOCK_WAIT)  # git changed nothing: it stops before writing
        if check and result.returncode != 0:
            why = (
                " (another git program, e.g. an editor or your own git, kept using this "
                "project folder; try again when it's done. If no git program is running, an "
                "earlier one crashed: delete .git/index.lock in the project folder)"
                if held
                else ""
            )
            raise WorkspaceError(f"git {' '.join(args)} failed: {result.stderr.strip()}{why}")
        return result

    def _commit_all(self, message: str, author: Author, cwd: Path | None = None) -> str | None:
        """Commit every change in the folder; returns the hash, or None if nothing changed."""
        self._git("add", "-A", cwd=cwd, author=author)
        if self._git("diff", "--cached", "--quiet", cwd=cwd, check=False).returncode == 0:
            return None
        self._git("commit", "-q", "--no-verify", "-m", message, cwd=cwd, author=author)
        return self.head(cwd)

    def head(self, cwd: Path | None = None) -> str:
        return self._git("rev-parse", "HEAD", cwd=cwd).stdout.strip()

    # ------------------------------------------------------------ state

    def load_state(self) -> State:
        path = self.root / "state.json"
        if not path.exists():
            return State()
        return State.from_json(json.loads(path.read_text(encoding="utf-8")))

    def save_state(self, state: State) -> None:
        self._status_cache = None
        if not state.project_id:  # a state loaded before the id was given never drops it
            saved = self.load_state()
            state.project_id = saved.project_id
            state.legacy_usage_since = saved.legacy_usage_since
        # Atomically: a page asking for the state while a job writes it read an empty file
        # and got a 500 (found by the end-to-end demo path, step 31).
        write_atomically(self.root / "state.json", json.dumps(state.to_json(), indent=2))

    def refresh_status(self) -> State:
        """Bring the statuses up to date with edits made outside the environment (R9):
        an approved artefact whose files changed since its approval becomes a draft
        again, and everything built from it becomes stale. Files created outside the
        environment make an artefact a draft; if all its files are deleted, it is
        "none" again."""
        # Checking costs a few git calls and the UI asks many times per page render,
        # so the result is reused until this object saves anything. A Workspace object
        # lives for one page render, so edits made outside are seen on the next one.
        if self._status_cache is not None:
            return self._status_cache
        state = self.load_state()
        before = dict(state.artefacts)
        all_files = self._existing_files()  # one listing for all artefacts (speed)
        for artefact in phases.ARTEFACTS:
            status = state.artefacts[artefact]
            has_files = any(artefact_of(f) == artefact for f in all_files)
            if status == "approved" and self.changes_since_approval(artefact):
                phases.after_change(state, artefact)
            elif status == "none" and has_files:  # files created outside the environment
                phases.after_change(state, artefact)
            if state.artefacts[artefact] != "none" and not has_files:
                # All files deleted: nothing left to approve; what was built from it is stale.
                phases.after_change(state, artefact)
                state.artefacts[artefact] = "none"
        if state.artefacts != before:
            self.save_state(state)
        self._status_cache = state
        return state

    # ------------------------------------------------------------ trace graph

    @property
    def trace_path(self) -> Path:
        return self.root / "trace.json"

    def trace(self) -> TraceGraph:
        """The trace graph, rebuilt from the current requirements and design, so it
        can't silently go out of date (also after edits outside the environment).
        Links to code and tests are kept. If a file is broken, the last saved graph
        is returned unchanged."""
        graph = TraceGraph.load(self.trace_path)
        try:
            requirements, design = self.read_requirements(), self.read_design()
        except WorkspaceError:
            return graph
        graph.rebuild_from(requirements, design)
        self._link_code(graph, design)
        self._link_tests(graph, design)
        graph.save(self.trace_path)
        return graph

    def _link_code(self, graph: TraceGraph, design: DesignModel | None) -> None:
        """class -> file and method -> file:line, read from the code as it is now."""
        if design is None or not (self.root / "src").is_dir():
            return
        from app.languages import adapter_for  # the adapters use this package's schemas

        code = adapter_for(design.tech_stack.language).extract_structure(self.root / "src")
        if not code.supported:
            return
        links: dict[str, tuple[str, int | None]] = {}
        for item in code.classes:
            links[f"class:{item.name}"] = (f"src/{item.file}", None)
            for method in item.methods:
                links[f"method:{item.name}.{method.name}"] = (f"src/{item.file}", method.line)
        graph.set_code_links(links)

    def _link_tests(self, graph: TraceGraph, design: DesignModel | None) -> None:
        """REQ/AC/UC/SC -> test, read from each test's "Verifies:" line."""
        if design is None or not (self.root / "tests").is_dir():
            return
        from app.languages import adapter_for

        tests = adapter_for(design.tech_stack.language).extract_tests(self.root / "tests")
        graph.set_test_links({t.id: (t.name, t.verifies) for t in tests})

    def revert_commit(self, commit: str, message: str) -> None:
        """Undo one commit with a new commit. Nothing changes if later edits conflict."""
        self._commit_all("Hand edits (outside the environment)", author="developer")
        files = self._git("show", "--name-only", "--format=", commit).stdout.splitlines()
        done = self._git("revert", "--no-commit", commit, check=False)
        if done.returncode != 0:
            self._git("revert", "--abort", check=False)
            self._git("reset", "-q", "--hard", "HEAD")
            raise WorkspaceError("It can't be undone: those lines were changed afterwards.")
        self._commit_all(message, author="environment")
        self._changed({a for f in files if (a := artefact_of(f))})

    def restore(self, commit: str) -> str | None:
        """Make the project look as it did at `commit`, with a new commit (step 17: the way
        back if a change went wrong). Nothing in the history is lost, and a restore can
        itself be undone the same way. What changed becomes a draft again, everything
        built from it stale (R9). Hand edits are committed first, so they're kept."""
        if self._git("cat-file", "-t", commit, check=False).stdout.strip() != "commit":
            raise WorkspaceError(f"There is no version {commit!r}.")
        self._commit_all("Hand edits (outside the environment)", author="developer")
        # Only the artefacts go back: the change log, .gitignore (with .env in it), and the
        # project description stay (found in the step 17 browser check: restoring a
        # version from before the first change deleted CHANGELOG.md).
        changed = [
            f
            for f in self._git("diff", "--name-only", commit, "HEAD").stdout.splitlines()
            if artefact_of(f) is not None
        ]
        if not changed:
            return None
        old_files = set(self._git("ls-tree", "-r", "--name-only", commit).stdout.splitlines())
        for relative in changed:
            if relative in old_files:
                self._git("checkout", commit, "--", relative)
            else:  # added after that version
                self._git("rm", "-q", "--", relative)
        subject = self._git("log", "-1", "--format=%s", commit).stdout.strip()
        done = self._commit_all(f"Restore version {commit[:7]} ({subject})", author="environment")
        self._changed({a for f in changed if (a := artefact_of(f))})
        return done

    def save_trace(self, graph: TraceGraph) -> None:
        graph.save(self.trace_path)

    def _rename_in_trace(self, renames: list[ids.Rename]) -> None:
        graph = TraceGraph.load(self.trace_path)
        for rename in renames:
            prefix = "class:" if rename.kind == "class" else "method:"
            graph.rename_node(prefix + rename.old, prefix + rename.new)
        graph.save(self.trace_path)

    def _changed(self, artefacts: set[str]) -> None:
        state = self.load_state()
        # In phase order: what changed itself is a draft, even if something it is built
        # from changed too (found in the step 17 check: a restored design showed "stale").
        for artefact in [a for a in phases.ARTEFACTS if a in artefacts]:
            phases.after_change(state, artefact)
        self.save_state(state)

    # ------------------------------------------------------------ files

    def path(self, relative: str) -> Path:
        """Absolute path of a project file; refuses paths outside the workspace."""
        target = (self.root / relative).resolve()
        if self.root.resolve() not in target.parents and target != self.root.resolve():
            raise WorkspaceError(f"{relative!r} is outside the project folder.")
        if target.name in RUNTIME_FILES or PROPOSALS_DIR in target.parts or ".git" in target.parts:
            raise WorkspaceError(f"{relative!r} is managed by the environment.")
        return target

    def read_file(self, relative: str) -> str:
        return self.path(relative).read_text(encoding="utf-8")

    def write_file(
        self, relative: str, text: str, author: Author, message: str | None = None
    ) -> None:
        self.write_files({relative: text}, author, message or f"Edit {relative}")

    def write_files(self, files: dict[str, str], author: Author, message: str) -> None:
        """Write files and commit them at once with the given author."""
        for relative, text in files.items():
            target = self.path(relative)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        self._git("add", "--", *files.keys(), author=author)
        if self._git("diff", "--cached", "--quiet", check=False).returncode != 0:
            self._git("commit", "-q", "--no-verify", "-m", message, author=author)
        self._changed({a for f in files if (a := artefact_of(f))})

    def delete_file(self, relative: str, author: Author, message: str | None = None) -> None:
        """Delete one file and commit it (step 51, N3: the developer's hand edit; before,
        only a shell could remove a file the deploy check wanted gone)."""
        target = self.path(relative)
        if not target.is_file() or target.is_symlink():
            raise WorkspaceError(f"{relative} isn't a file of the project.")
        # Review of PR #13: git rm refuses a file that isn't committed (new, or changed in
        # the developer's own editor). Hand edits are committed first, as for an Accept.
        self._commit_all("Hand edits (outside the environment)", author="developer")
        self._git("rm", "-q", "--", relative, author=author)
        self._git("commit", "-q", "--no-verify", "-m", message or f"Delete {relative}",
                  author=author)  # fmt: skip
        self._changed({a for a in [artefact_of(relative)] if a})

    # ------------------------------------------------------------ artefacts

    def read_requirements(self) -> RequirementsDoc | None:
        return _read_structured(self.root, REQUIREMENTS_FILE)  # type: ignore[return-value]

    def read_design(self) -> DesignModel | None:
        return _read_structured(self.root, DESIGN_FILE)  # type: ignore[return-value]

    def read_decisions(self) -> DecisionLog | None:
        return _read_structured(self.root, DECISIONS_FILE)  # type: ignore[return-value]

    def write_requirements(self, doc: RequirementsDoc, author: Author, message: str | None = None):
        self._write_structured(doc, author, message or "Update requirements")

    def write_design(self, model: DesignModel, author: Author, message: str | None = None):
        self._write_structured(model, author, message or "Update design")

    def write_decisions(self, log: DecisionLog, author: Author, message: str | None = None):
        self._write_structured(log, author, message or "Update design decisions")

    def _write_structured(self, model: Structured, author: Author, message: str) -> None:
        """Save requirements, design, or decisions.

        Developer edits go through the ID rules here (R11): new or re-typed IDs
        get the next free number, so a deleted ID is never reused. The
        environment's own writes must already have gone through
        `apply_agent_output`.
        """
        if author == "developer":
            model = self.apply_developer_edit(model)
        _reject_placeholders(_ids_of(model))
        self.write_files(serialize(model), author, message)

    def apply_agent_output(
        self,
        new: Structured,
        renames: list[ids.Rename] | None = None,
        deletions: list[str] | None = None,
        proposal: bool = False,
    ) -> Structured:
        """The single entry point for agent results on requirements, design, and decisions (R11).

        Checks that no existing element was silently dropped, applies declared
        renames, and replaces placeholder IDs. Doesn't save anything. For a `proposal`
        the counters aren't advanced: an ID counts as given out once it is in the project
        (N8: each new proposal numbered the same decision again, D-003 became D-004).
        """
        state = self.load_state()
        renames, deletions = renames or [], deletions or []
        if isinstance(new, RequirementsDoc):
            result = ids.apply_requirements_output(
                self.read_requirements(), new, deletions, state.id_counters
            )
        elif isinstance(new, DesignModel):
            result = ids.apply_design_output(
                self.read_design(), new, renames, deletions, state.id_counters
            )
        else:
            result = ids.apply_decisions_output(
                self.read_decisions(), new, deletions, state.id_counters
            )
        if not proposal:
            self.save_state(state)  # counters: given-out IDs are never reused
        return result

    def apply_developer_edit(self, new: Structured) -> Structured:
        """Like apply_agent_output, for edits by the developer: removing elements is
        allowed (it's their decision), and every new ID gets the next free number."""
        current = self._read_same_kind(new)
        missing = [i for i in (_ids_of(current) if current else []) if i not in _ids_of(new)]
        return self.apply_agent_output(new, deletions=missing)

    def _read_same_kind(self, model: Structured) -> Structured | None:
        if isinstance(model, RequirementsDoc):
            return self.read_requirements()
        if isinstance(model, DesignModel):
            return self.read_design()
        return self.read_decisions()

    def rename(self, kind: str, old: str, new: str, author: Author = "developer") -> None:
        """Rename a class (`Old` -> `New`) or method (`Class.old` -> `Class.new`) everywhere
        in the design, and in the decisions that mention it (R11).
        Trace links (to code and tests) move along to the new name."""
        design = self.read_design()
        if design is None:
            raise WorkspaceError("There is no design yet.")
        try:
            renamed = ids.apply_renames(design, [ids.Rename(kind=kind, old=old, new=new)])
        except ids.AgentOutputError as error:
            raise WorkspaceError(str(error)) from error
        files = serialize(renamed)
        decisions = self.read_decisions()
        if decisions is not None:
            old_ref, new_ref = (f"class:{old}", f"class:{new}") if kind == "class" else (old, new)
            for decision in decisions.decisions:
                decision.affected = [new_ref if a == old_ref else a for a in decision.affected]
            files.update(serialize(decisions))
        self.write_files(files, author, f"Rename {old} to {new}")
        self._rename_in_trace([ids.Rename(kind=kind, old=old, new=new)])

    def propose_structured(self, model: Structured | list[Structured], label: str) -> Proposal:
        """Put changed requirements/design/decisions documents into one proposal, so the
        developer sees a diff and accepts or discards them together (R5). The models
        must already have gone through apply_agent_output (no placeholder IDs)."""
        models = model if isinstance(model, list) else [model]
        for item in models:
            _reject_placeholders(_ids_of(item))
        proposal = self.start_proposal(label)
        for item in models:
            for relative, text in serialize(item).items():
                target = proposal.path / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text, encoding="utf-8")
        return proposal

    def diff(self, relative: str, new_content: str) -> str:
        """Unified diff between a project file and proposed new content (R5)."""
        target = self.root / relative
        old = target.read_text(encoding="utf-8") if target.exists() else ""
        return "".join(
            difflib.unified_diff(
                old.splitlines(keepends=True),
                new_content.splitlines(keepends=True),
                fromfile=f"current/{relative}",
                tofile=f"proposed/{relative}",
            )
        )

    def diff_artefact(self, new: Structured) -> str:
        """Diff between the saved requirements/design/decisions and a proposed version (R5),
        in exactly the format they are saved in."""
        main_file, text = next(iter(serialize(new).items()))
        return self.diff(main_file, text)

    # ------------------------------------------------------------ approval + history

    def approve(self, artefact: Artefact, message: str) -> str:
        """Commit pending hand edits, tag the commit approved/<artefact>/<n>, mark approved.

        Use PhaseController.approve: it checks the phase rules first.
        """
        self._commit_all("Hand edits (outside the environment)", author="developer")
        number = len(self._approval_tags(artefact)) + 1
        commit = self.head()
        self._git("tag", f"approved/{artefact}/{number}", commit)
        state = self.load_state()
        state.artefacts[artefact] = "approved"
        state.approved_commits[artefact] = commit
        self.save_state(state)
        return commit

    def _approval_tags(self, artefact: Artefact) -> list[str]:
        output = self._git("tag", "--list", f"approved/{artefact}/*").stdout
        tags = [t for t in output.splitlines() if t]
        return sorted(tags, key=lambda t: int(t.rsplit("/", 1)[1]))

    def _files_in(self, artefact: Artefact, paths: list[str]) -> list[str]:
        return sorted({p for p in paths if artefact_of(p) == artefact})

    def _existing_files(self) -> list[str]:
        """All files in the project folder (committed or not), in one git call."""
        output = self._git("ls-files", "--cached", "--others", "--exclude-standard").stdout
        return sorted({f for f in output.split("\n") if f and (self.root / f).exists()})

    def all_files(self) -> list[str]:
        """Every file of the project, committed or not."""
        return self._existing_files()

    def files_of(self, artefact: Artefact) -> list[str]:
        """All current files of an artefact (committed or not)."""
        return self._files_in(artefact, self._existing_files())

    def changes_since_approval(self, artefact: Artefact) -> list[str]:
        """Files of an artefact changed since its last approval (by anyone)."""
        tags = self._approval_tags(artefact)
        untracked = self._git("ls-files", "-o", "--exclude-standard").stdout.splitlines()
        if not tags:
            tracked = self._git("ls-files").stdout.splitlines()
            return self._files_in(artefact, tracked + untracked)
        changed = self._git("diff", "--name-only", tags[-1]).stdout.splitlines()
        return self._files_in(artefact, changed + untracked)

    def hand_edits(self) -> list[str]:
        """Files whose latest change was not made by the environment (R: drift detection).

        Includes uncommitted changes in the project folder and commits by anyone
        other than `se-environment` (the UI's edit panel, the developer's own git).
        """
        last_author: dict[str, str] = {}
        log = self._git("log", "--format=%x1e%an", "--name-only").stdout
        author = ""
        # split("\n"), not splitlines(): splitlines() also breaks at \x1e.
        for line in log.split("\n"):
            if line.startswith("\x1e"):
                author = line[1:]
            elif line and line not in last_author:
                last_author[line] = author
        edited = {f for f, a in last_author.items() if a != ENVIRONMENT_NAME}
        # -z: NUL-separated, so names with spaces or quotes are read correctly.
        status = self._git("status", "--porcelain", "-z", "--untracked-files=all").stdout
        entries = status.split("\0")
        index = 0
        while index < len(entries):
            entry = entries[index]
            index += 1
            if not entry:
                continue
            edited.add(entry[3:])
            if entry[0] in "RC":  # renamed/copied: the next entry is the old name
                edited.add(entries[index])
                index += 1
        return sorted(edited)

    def tags_by_commit(self) -> dict[str, list[str]]:
        """commit -> its approval tags, shown as "approved design" (step 17 history)."""
        output = self._git(
            "for-each-ref", "refs/tags", "--format=%(objectname) %(refname:short)", check=False
        ).stdout
        found: dict[str, list[str]] = {}
        for line in output.splitlines():
            commit, _, tag = line.partition(" ")
            parts = tag.split("/")
            label = f"approved {parts[1]}" if len(parts) == 3 and parts[0] == "approved" else tag
            labels = found.setdefault(commit, [])
            if label not in labels:  # approved twice without a change (seen in step 21)
                labels.append(label)
        return found

    def first_approvals(self) -> dict[str, str]:
        """artefact -> when it was first approved (its first tag's commit time, ISO): when
        the project left that artefact's phase, for older cost lines without a phase."""
        output = self._git(
            "for-each-ref",
            "refs/tags/approved",
            "--format=%(refname:short) %(creatordate:iso-strict)",
            check=False,
        ).stdout
        found: dict[str, tuple[int, str]] = {}
        for line in output.splitlines():
            tag, _, when = line.partition(" ")
            parts = tag.split("/")
            if len(parts) != 3 or not parts[2].isdigit() or not when:
                continue
            number = int(parts[2])
            if parts[1] not in found or number < found[parts[1]][0]:
                found[parts[1]] = (number, when)
        return {artefact: when for artefact, (_, when) in found.items()}

    def file_at_approval(self, artefact: Artefact, relative: str) -> str | None:
        """A file as it was when `artefact` was last approved (None if never approved, or
        the file didn't exist then). Used for the Trace tab's stale markers (step 18)."""
        tags = self._approval_tags(artefact)
        if not tags:
            return None
        shown = self._git("show", f"{tags[-1]}:{relative}", check=False)
        return shown.stdout if shown.returncode == 0 else None

    def file_at(self, commit: str, relative: str) -> str | None:
        """A file as it was at a commit (None if it didn't exist then)."""
        shown = self._git("show", f"{commit}:{relative}", check=False)
        return shown.stdout if shown.returncode == 0 else None

    def commit_changes(self, commits: list[str]) -> tuple[str | None, str | None, list[str]]:
        """For a step's commits (any order): the commit before the first, the last commit,
        and the changed files as "path added|changed|removed" (change summaries, step 17)."""
        ordered = self._git("log", "--format=%H", "--no-walk=sorted", *commits, check=False)
        known = [c for c in ordered.stdout.split() if c]
        if not known:
            return None, None, []
        first, last = known[-1], known[0]
        parent = self._git("rev-parse", "--verify", "-q", f"{first}~1", check=False)
        before = parent.stdout.strip() if parent.returncode == 0 else None
        words = {"A": "added", "D": "removed"}
        changed: dict[str, str] = {}
        for commit in reversed(known):
            out = self._git("show", "--format=", "--name-status", commit, check=False).stdout
            for line in out.splitlines():
                status, _, path = line.partition("\t")
                if path and path not in changed:
                    changed[path] = words.get(status[:1], "changed")
        return before, last, [f"{path} {how}" for path, how in changed.items()]

    def history(self, limit: int = 50) -> list[dict[str, str]]:
        """Commits, newest first: hash, author, date, message."""
        output = self._git(
            "log", f"-{limit}", "--format=%H%x1f%an%x1f%aI%x1f%s", check=False
        ).stdout
        keys = ("commit", "author", "date", "message")
        lines = [line for line in output.split("\n") if line]
        return [dict(zip(keys, line.split("\x1f"), strict=True)) for line in lines]

    # ------------------------------------------------------------ proposals (R5)

    def _proposal(self, proposal_id: str) -> Proposal:
        path = self.root / PROPOSALS_DIR / proposal_id
        label_file = path.parent / f"{proposal_id}.label"
        if not path.exists():
            raise WorkspaceError(f"There is no open proposal {proposal_id!r}.")
        label = label_file.read_text(encoding="utf-8") if label_file.exists() else proposal_id
        return Proposal(proposal_id, label, path)

    def start_proposal(self, label: str) -> Proposal:
        """A separate folder (git worktree) where an agent job writes its changes. Hand
        edits made outside the environment are committed first (author `developer`), so
        the agent works on the files as they are now (found in the step 13 check)."""
        self._commit_all("Hand edits (outside the environment)", author="developer")
        proposal_id = uuid.uuid4().hex[:8]
        proposal = Proposal(proposal_id, label, self.root / PROPOSALS_DIR / proposal_id)
        proposal.path.parent.mkdir(exist_ok=True)
        self._git("worktree", "add", "-q", "-b", proposal.branch, str(proposal.path), "HEAD")
        (proposal.path.parent / f"{proposal_id}.label").write_text(label, encoding="utf-8")
        return proposal

    def adopt_proposal(self, source: Workspace, proposal_id: str) -> Proposal:
        """A proposal of another clone of the project (a whole change's preview), brought
        over with its id: its branch, its folder and the files beside it (label, review)."""
        theirs = source._proposal(proposal_id)
        source._save_proposal_work(theirs)
        self._git("fetch", "-q", "--no-tags", str(source.root),
                  f"+{theirs.branch}:refs/heads/{theirs.branch}")  # fmt: skip
        proposal = Proposal(proposal_id, theirs.label, self.root / PROPOSALS_DIR / proposal_id)
        proposal.path.parent.mkdir(exist_ok=True)
        self._git("worktree", "add", "-q", str(proposal.path), proposal.branch)
        for sidecar in theirs.path.parent.glob(f"{proposal_id}.*"):
            shutil.copy2(sidecar, proposal.path.parent / sidecar.name)
        return proposal

    def record_renames(self, proposal_id: str, renames: list[ids.Rename]) -> None:
        """Remember the renames of an agent's design proposal: when it is accepted,
        the trace links move along to the new names."""
        proposal = self._proposal(proposal_id)
        path = proposal.path.parent / f"{proposal.id}.renames.json"
        path.write_text(json.dumps([r.model_dump() for r in renames]), encoding="utf-8")

    def _recorded_renames(self, proposal: Proposal) -> list[ids.Rename]:
        path = proposal.path.parent / f"{proposal.id}.renames.json"
        if not path.exists():
            return []
        return [ids.Rename.model_validate(r) for r in json.loads(path.read_text(encoding="utf-8"))]

    def proposal_is_current(self, proposal_id: str) -> bool:
        """Whether the proposal was made on top of the current state (nothing accepted
        since). If not, Accept still merges it, but what was checked about it (its
        review) refers to the state before."""
        proposal = self._proposal(proposal_id)
        base = self._git("merge-base", "HEAD", proposal.branch, check=False).stdout.strip()
        return base == self.head()

    def proposal_renames(self, proposal_id: str) -> list[ids.Rename]:
        return self._recorded_renames(self._proposal(proposal_id))

    def read_proposed(self, proposal_id: str, relative: str) -> Structured | None:
        """The requirements/design/decisions as the proposal itself has them (as of when
        it was made). For what Accept would produce now, use `proposal_result`."""
        return _read_structured(self._proposal(proposal_id).path, relative)

    def proposal_result(self, proposal_id: str, relative: str) -> Structured | None:
        """The requirements/design/decisions as they would be after accepting the
        proposal now: its changes merged into the current state, computed without
        touching any file (`git merge-tree`, as Accept does).

        Found in the step 9 check: a proposal made before another one was accepted,
        compared with the current design, seemed to undo the other change, although
        Accept keeps both. Raises ProposalConflictError if it can't be merged anymore."""
        proposal = self._proposal(proposal_id)
        self._save_proposal_work(proposal)
        merged = self._git(
            "merge-tree", "--write-tree", "--name-only", "HEAD", proposal.branch, check=False
        )
        if merged.returncode == 1:
            lines = merged.stdout.splitlines()[1:]
            raise ProposalConflictError(
                sorted(set(lines[: lines.index("")] if "" in lines else lines))
            )
        if merged.returncode != 0:
            raise WorkspaceError(f"Couldn't check the proposal: {merged.stderr.strip()}")
        tree = merged.stdout.splitlines()[0]
        shown = self._git("show", f"{tree}:{relative}", check=False)
        return _parse_structured(relative, shown.stdout) if shown.returncode == 0 else None

    def list_proposals(self) -> list[Proposal]:
        folder = self.root / PROPOSALS_DIR
        if not folder.exists():
            return []
        # A proposal's folder has its label next to it; other folders there aren't
        # proposals (step 27's recorded sessions in runs/, seen live).
        return [
            self._proposal(p.name)
            for p in sorted(folder.iterdir())
            if p.is_dir() and (folder / f"{p.name}.label").exists()
        ]

    def _save_proposal_work(self, proposal: Proposal) -> None:
        self._commit_all(f"Proposal: {proposal.label}", author="environment", cwd=proposal.path)

    def proposal_changes(self, proposal_id: str) -> list[str]:
        """The files a proposal changes, without touching its folder: for checks that also run
        while an agent works in it. `proposal_files` commits there first, and a refresh of the
        page during a job could take git's lock from the job (found in the review of PR #3)."""
        proposal = self._proposal(proposal_id)
        base = self._git("merge-base", "HEAD", proposal.branch).stdout.strip()
        found: set[str] = set()
        for command in (
            ("diff", "--name-only", "-z", "--no-renames", base),
            ("ls-files", "-z", "--others", "--exclude-standard"),
        ):
            output = self._git("--no-optional-locks", *command, cwd=proposal.path).stdout
            found.update(f for f in output.split("\0") if f)
        return sorted(found)

    def proposal_files(self, proposal_id: str) -> list[str]:
        """The files a proposal changes, after saving its work. A moved file counts with its
        old and its new name, as in `proposal_changes`: a tab's list of proposals and the
        proposal itself agree (found in the review of PR #4)."""
        proposal = self._proposal(proposal_id)
        self._save_proposal_work(proposal)
        output = self._git("diff", "--name-only", "--no-renames", f"HEAD...{proposal.branch}")
        return sorted(f for f in output.stdout.splitlines() if f)

    def proposal_diff(self, proposal_id: str, *, save: bool = True) -> str:
        """What the proposal changes, compared to where it started. With `save=False` its
        folder is left alone (no commit, no git lock), so only work already saved shows: for
        views the page refreshes while an agent may be at work (found in the review of PR #4)."""
        proposal = self._proposal(proposal_id)
        if save:
            self._save_proposal_work(proposal)
        return self._git("--no-optional-locks", "diff", f"HEAD...{proposal.branch}").stdout

    def accept_proposal(self, proposal_id: str, message: str | None = None) -> str | None:
        """Apply a proposal to the project (one commit by the environment).

        Hand edits in the project folder are committed first (author `developer`),
        so they are kept and still recognised as hand edits. If the proposal and
        the hand edits changed the same files, nothing is applied.
        """
        proposal = self._proposal(proposal_id)
        self._check_and_render_proposal(proposal)
        self._save_proposal_work(proposal)
        self._commit_all("Hand edits (outside the environment)", author="developer")

        check = self._git(
            "merge-tree", "--write-tree", "--name-only", "HEAD", proposal.branch, check=False
        )
        if check.returncode == 1:
            lines = check.stdout.splitlines()[1:]
            conflicts = lines[: lines.index("")] if "" in lines else lines
            raise ProposalConflictError(sorted(set(conflicts)))
        if check.returncode != 0:
            raise WorkspaceError(f"Couldn't check the proposal: {check.stderr.strip()}")

        files = self.proposal_files(proposal_id)
        renames = self._recorded_renames(proposal)
        self._git("merge", "--squash", "-q", proposal.branch)
        commit = self._commit_all(message or f"Accept: {proposal.label}", author="environment")
        self._remember_ids()
        if renames:
            self._rename_in_trace(renames)
        # Logged before the proposal is removed: a change plan looks at both, and in between
        # an accepted proposal looked discarded and stopped the change (found by the
        # end-to-end demo path, step 31: the change panel asks while Accept runs).
        log = self.root / PROPOSALS_DIR / ACCEPTED_LOG
        with log.open("a", encoding="utf-8") as handle:  # a change plan follows its steps
            handle.write(json.dumps({"proposal": proposal.id, "commit": commit}) + "\n")
        self._remove_proposal(proposal)
        self._changed({a for f in files if (a := artefact_of(f))})
        return commit

    def _remember_ids(self) -> None:
        """The IDs that are in the project now count as given out (a proposal's IDs are given
        out when it is accepted: see `apply_agent_output`), so a later deletion never frees
        them for reuse."""
        state = self.load_state()
        before = dict(state.id_counters)
        for model in (self.read_requirements(), self.read_design(), self.read_decisions()):
            if model is not None:
                ids.remember_ids(state.id_counters, _ids_of(model))
        if state.id_counters != before:
            self.save_state(state)

    def _check_and_render_proposal(self, proposal: Proposal) -> None:
        """Before applying a proposal: its requirements/design/decisions must be valid and
        free of placeholder IDs (R11), and their readable documents are regenerated."""
        for relative in _FILE_MODELS:
            if not (proposal.path / relative).exists():
                continue
            try:
                model = _read_structured(proposal.path, relative)
            except WorkspaceError as error:
                raise WorkspaceError(f"The proposed change isn't valid: {error}") from error
            _reject_placeholders(_ids_of(model))
            for generated, text in list(serialize(model).items())[1:]:
                (proposal.path / generated).write_text(text, encoding="utf-8")

    def discard_proposal(self, proposal_id: str) -> None:
        self._remove_proposal(self._proposal(proposal_id))

    def _remove_proposal(self, proposal: Proposal) -> None:
        self._git("worktree", "remove", "--force", str(proposal.path), check=False)
        if proposal.path.exists():
            shutil.rmtree(proposal.path)
        self._git("worktree", "prune", check=False)
        self._git("branch", "-D", proposal.branch, check=False)
        for sidecar in proposal.path.parent.glob(f"{proposal.id}.*"):  # label, renames, review
            sidecar.unlink(missing_ok=True)


# ---------------------------------------------------------------- helpers

Structured = RequirementsDoc | DesignModel | DecisionLog
_FILE_MODELS = {
    REQUIREMENTS_FILE: RequirementsDoc,
    DESIGN_FILE: DesignModel,
    DECISIONS_FILE: DecisionLog,
}


def _new_project_id() -> str:
    return uuid.uuid4().hex


def serialize(model: Structured) -> dict[str, str]:
    """The files an artefact is saved as (main file first, then generated documents)."""
    if isinstance(model, RequirementsDoc):
        data = model.model_dump(by_alias=True, mode="json")
        return {
            REQUIREMENTS_FILE: yaml.safe_dump(data, sort_keys=False, allow_unicode=True),
            REQUIREMENTS_DOC: render_requirements(model),
        }
    if isinstance(model, DesignModel):
        data = model.model_dump(by_alias=True, mode="json", exclude_none=True)
        files = {DESIGN_FILE: json.dumps(data, indent=2) + "\n"}
        if model.endpoints:  # step 37: generated from the model, so it can't drift from it
            from app.core.openapi import OPENAPI_FILE, render

            files[OPENAPI_FILE] = render(model)
        return files
    data = model.model_dump(by_alias=True, mode="json")
    return {
        DECISIONS_FILE: yaml.safe_dump(data, sort_keys=False, allow_unicode=True),
        DECISIONS_DOC: render_decisions(model),
    }


def _read_structured(root: Path, relative: str) -> Structured | None:
    """Read and validate a structured artefact; clear message if it's broken (R8)."""
    path = root / relative
    if not path.exists():
        return None
    return _parse_structured(relative, path.read_text(encoding="utf-8"))


def _parse_structured(relative: str, text: str) -> Structured:
    try:
        data = json.loads(text) if relative.endswith(".json") else yaml.safe_load(text)
        return _FILE_MODELS[relative].model_validate(data)
    except (yaml.YAMLError, json.JSONDecodeError) as error:
        raise WorkspaceError(f"{relative} can't be read (syntax error): {error}") from error
    except ValidationError as error:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in error.errors()[:5]
        )
        raise WorkspaceError(f"{relative} has invalid content: {problems}") from error


def _ids_of(model: Structured) -> list[str]:
    if isinstance(model, DecisionLog):
        return [d.id for d in model.decisions]
    return model.all_ids()


def _reject_placeholders(element_ids: list[str]) -> None:
    placeholders = [i for i in element_ids if is_placeholder(i)]
    if placeholders:
        raise WorkspaceError(
            f"Placeholder IDs can't be saved: {', '.join(placeholders)}. "
            "Pass agent output through Workspace.apply_agent_output first (R11)."
        )


def render_requirements(doc: RequirementsDoc) -> str:
    """The readable requirements document (P1)."""
    lines = [f"# Requirements: {doc.project}", "", f"> {doc.initial_description}", ""]
    for requirement in doc.requirements:
        lines += [
            f"## {requirement.id} — {requirement.title}",
            "",
            f"*{requirement.type}, {requirement.priority}*",
            "",
            requirement.description,
            "",
            "**Acceptance criteria**",
            "",
        ]
        lines += [f"- **{c.id}**: {c.text}" for c in requirement.acceptance_criteria]
        lines.append("")
    if doc.open_questions:
        lines += ["## Open questions", ""]
        for question in doc.open_questions:
            answer = f" → {question.answer}" if question.answer else ""
            lines.append(f"- **{question.id}** ({question.status}): {question.question}{answer}")
        lines.append("")
    return "\n".join(lines)


def render_decisions(log: DecisionLog) -> str:
    lines = ["# Design decisions", ""]
    for decision in log.decisions:
        lines += [f"## {decision.id} — {decision.topic}", "", f"**Chosen:** {decision.choice}", ""]
        if decision.alternatives:
            lines += ["**Alternatives:** " + "; ".join(decision.alternatives), ""]
        lines += [f"**Why:** {decision.rationale}", ""]
        if decision.affected:
            lines += ["**Affects:** " + ", ".join(decision.affected), ""]
    return "\n".join(lines)
