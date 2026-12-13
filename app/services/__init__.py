"""What the developer can do in the environment, without any UI (step 22).

The web API (`app.api`) calls these functions (step 22 moved them out of the first UI),
so a rule lives in one place. Nothing here imports a UI framework: functions return data
and notices (`Notice`), and jobs as (label, function) pairs that the caller submits to the
project's `JobRunner` (R12).

Agents are reached through their module (`architect.architect_job(...)`), never imported
by name, so tests can replace them with `monkeypatch.setattr`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

NoticeKind = Literal["success", "info", "warning", "error"]


@dataclass(frozen=True)
class Notice:
    """A message for the developer after an action (shown above the artefact)."""

    kind: NoticeKind
    text: str

    def to_dict(self) -> dict[str, str]:
        return {"kind": self.kind, "text": self.text}


@dataclass(frozen=True)
class JobSpec:
    """An agent job to submit: its label (shown while it runs) and the function."""

    label: str
    function: Any
