"""Phase rules (R1, R9). They live in code, never in a prompt.

- A phase can only start when everything it is built from is approved.
- Changing an artefact makes it a draft again and marks everything built
  from it as stale.
- An artefact can only be approved when its inputs are approved; later steps
  add their own checks with `register_check` (e.g. "design has no diagram problems").
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from app.core.workspace import Workspace

Artefact = Literal["requirements", "design", "code", "tests", "deployment"]
Phase = Literal["requirements", "design", "code", "tests", "deployment", "maintenance"]
Status = Literal["none", "draft", "approved", "stale"]

ARTEFACTS: tuple[Artefact, ...] = ("requirements", "design", "code", "tests", "deployment")
PHASES: tuple[Phase, ...] = (*ARTEFACTS, "maintenance")

# What each artefact is built from (R4).
INPUTS: dict[str, tuple[Artefact, ...]] = {
    "requirements": (),
    "design": ("requirements",),
    "code": ("design",),
    "tests": ("requirements", "design", "code"),
    "deployment": ("design", "code", "tests"),
    "maintenance": ARTEFACTS,
}

PLURAL = {"requirements", "tests"}

LABELS = {
    "requirements": "the requirements",
    "design": "the design",
    "code": "the code",
    "tests": "the tests",
    "deployment": "the deployment",
    "maintenance": "maintenance",
}


def _are(artefact: str) -> str:
    return "are" if artefact in PLURAL else "is"


def downstream(artefact: Artefact) -> list[Artefact]:
    """Everything built (directly or indirectly) from `artefact`."""
    result: list[Artefact] = []
    for candidate in ARTEFACTS:
        if candidate == artefact:
            continue
        pending = list(INPUTS[candidate])
        while pending:
            current = pending.pop()
            if current == artefact:
                result.append(candidate)
                break
            pending.extend(INPUTS[current])
    return result


@dataclass
class State:
    """Contents of state.json (a runtime file, not versioned)."""

    phase: Phase = "requirements"
    artefacts: dict[str, Status] = field(default_factory=lambda: dict.fromkeys(ARTEFACTS, "none"))
    approved_commits: dict[str, str] = field(default_factory=dict)
    id_counters: dict[str, int] = field(default_factory=dict)
    # Stable id of the project, so costs stay with it even if another project later
    # gets the same name (logs/usage.jsonl). Set by Workspace.create / Workspace.open.
    project_id: str = ""
    # Only for projects made before project ids existed: lines in the usage log with
    # this project's name and no id, from this time (UTC, ISO) on, are this project's.
    legacy_usage_since: str | None = None

    def to_json(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "project_id": self.project_id,
            "phase": self.phase,
            "artefacts": self.artefacts,
            "approved_commits": self.approved_commits,
            "id_counters": self.id_counters,
        }
        if self.legacy_usage_since is not None:
            data["legacy_usage_since"] = self.legacy_usage_since
        return data

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> State:
        state = cls()
        state.phase = data.get("phase", "requirements")
        state.artefacts.update(data.get("artefacts", {}))
        state.approved_commits = dict(data.get("approved_commits", {}))
        state.id_counters = dict(data.get("id_counters", {}))
        state.project_id = data.get("project_id", "")
        state.legacy_usage_since = data.get("legacy_usage_since")
        return state


# ---------------------------------------------------------------- transitions


def after_change(state: State, artefact: Artefact) -> None:
    """An artefact was changed: it becomes a draft, everything built from it stale (R9)."""
    state.artefacts[artefact] = "draft"
    for dependent in downstream(artefact):
        if state.artefacts[dependent] != "none":
            state.artefacts[dependent] = "stale"


def mark_stale(state: State, artefacts: list[Artefact]) -> None:
    for artefact in artefacts:
        if state.artefacts[artefact] != "none":
            state.artefacts[artefact] = "stale"


def _inputs_problem(state: State, target: str) -> str | None:
    for needed in INPUTS[target]:
        status = state.artefacts[needed]
        if status == "stale":
            return (
                f"{LABELS[needed].capitalize()} {_are(needed)} out of date (stale) because "
                f"something {LABELS[needed]} {_are(needed)} built from changed. "
                f"Update and approve {LABELS[needed]} first."
            )
        if status != "approved":
            return f"Approve {LABELS[needed]} first."
    return None


def start_problem(state: State, phase: Phase) -> str | None:
    """Why `phase` can't start yet, or None if it can (R1). Phases only move forward:
    going back is a change plan (found in the check after the larger showcase: "Start design"
    in maintenance moved the project back to the design phase, past the change plan)."""
    if PHASES.index(phase) < PHASES.index(state.phase):
        return past_phase(phase)
    return _inputs_problem(state, phase)


def past_phase(phase: Phase) -> str:
    return (
        f"The project is past the {phase} phase. To change {LABELS[phase]}, ask in the chat: "
        "the change is carried through everything built from it."
    )


def approve_problem(state: State, artefact: Artefact) -> str | None:
    """Why `artefact` can't be approved yet (only the general rules), or None."""
    status = state.artefacts[artefact]
    if status == "none":
        return f"There is nothing to approve yet: {LABELS[artefact]} {_are(artefact)} not created."
    if status == "approved":
        return f"{LABELS[artefact].capitalize()} {_are(artefact)} already approved."
    return _inputs_problem(state, artefact)


# ---------------------------------------------------------------- controller

# Extra approval checks registered by later steps: fn(workspace) -> problem or None.
_CHECKS: dict[str, list[Callable[[Workspace], str | None]]] = {a: [] for a in ARTEFACTS}


def register_check(artefact: Artefact, check: Callable[[Workspace], str | None]) -> None:
    if check not in _CHECKS[artefact]:
        _CHECKS[artefact].append(check)


def _proposal_waiting(ws: Workspace, artefact: Artefact) -> str | None:
    """A proposed change to the artefact waits for Accept or Discard: approving now would
    approve it without the change (found in the end-to-end check of the new UI: "Approve the
    requirements" could be clicked next to a waiting proposal)."""
    from app.core.workspace import WorkspaceError, artefact_of

    try:
        for proposal in ws.list_proposals():
            if any(artefact_of(f) == artefact for f in ws.proposal_changes(proposal.id)):
                return (
                    f"A proposed change to {LABELS[artefact]} is waiting: accept or discard "
                    "it first."
                )
    except (WorkspaceError, OSError):  # e.g. a read-only view of the project (MCP server)
        return None
    return None


class PhaseError(RuntimeError):
    """A phase action isn't allowed right now; the message explains why."""


class PhaseController:
    """The phase rules for one workspace (used by the UI buttons, never by agents directly)."""

    def __init__(self, workspace: Workspace):
        self.workspace = workspace

    @property
    def state(self) -> State:
        # Up to date with edits made outside the environment (R9).
        return self.workspace.refresh_status()

    def current_phase(self) -> Phase:
        return self.state.phase

    def status(self, artefact: Artefact) -> Status:
        return self.state.artefacts[artefact]

    def can_start(self, phase: Phase) -> tuple[bool, str]:
        problem = start_problem(self.state, phase)
        return (problem is None, problem or "")

    def start(self, phase: Phase) -> None:
        ok, reason = self.can_start(phase)
        if not ok:
            raise PhaseError(reason)
        state = self.state
        state.phase = phase
        self.workspace.save_state(state)

    def can_approve(self, artefact: Artefact) -> tuple[bool, str]:
        problem = approve_problem(self.state, artefact) or _proposal_waiting(
            self.workspace, artefact
        )
        if problem is None:
            for check in _CHECKS[artefact]:
                problem = check(self.workspace)
                if problem:
                    break
        return (problem is None, problem or "")

    def approve(self, artefact: Artefact, message: str | None = None) -> str:
        ok, reason = self.can_approve(artefact)
        if not ok:
            raise PhaseError(reason)
        return self.workspace.approve(artefact, message or f"Approve {LABELS[artefact]}")

    def mark_stale(self, artefacts: list[Artefact]) -> None:
        state = self.state
        mark_stale(state, artefacts)
        self.workspace.save_state(state)
