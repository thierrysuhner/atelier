"""Create a project from the hand-written library example (step 7).

Shows the Design tab with real diagrams before the Architect (step 8) exists, and
gives Part C (code, tests, deployment) a design to start from.

    python -m app.tools.example            # project "library-example"
    python -m app.tools.example my-name

The requirements are approved; the design is a draft, ready to look at or approve.
"""

from __future__ import annotations

import json
import sys

import yaml

from app import config
from app.core.phases import PhaseController
from app.core.schemas import DecisionLog, DesignModel, RequirementsDoc
from app.core.workspace import Workspace

FIXTURES = config.PROJECT_ROOT / "tests" / "fixtures"


def example_requirements() -> RequirementsDoc:
    text = (FIXTURES / "library_requirements.yaml").read_text(encoding="utf-8")
    return RequirementsDoc.model_validate(yaml.safe_load(text))


def example_design() -> DesignModel:
    text = (FIXTURES / "library_design.json").read_text(encoding="utf-8")
    return DesignModel.model_validate(json.loads(text))


def example_decisions() -> DecisionLog:
    text = (FIXTURES / "library_decisions.yaml").read_text(encoding="utf-8")
    return DecisionLog.model_validate(yaml.safe_load(text))


def create(name: str = "library-example") -> Workspace:
    requirements = example_requirements()
    ws = Workspace.create(name, description=requirements.initial_description)
    ws.write_requirements(
        requirements.model_copy(update={"project": name}),
        author="environment",
        message="Example requirements (library)",
    )
    controller = PhaseController(ws)
    controller.approve("requirements")
    controller.start("design")
    ws.write_design(example_design(), author="environment", message="Example design (library)")
    ws.write_decisions(example_decisions(), author="environment", message="Example decisions")
    return ws


if __name__ == "__main__":
    from app.core.workspace import WorkspaceError

    try:
        workspace = create(*sys.argv[1:2])
    except WorkspaceError as error:
        sys.exit(f"{error} Give another name: python -m app.tools.example <name>")
    print(f"Created {workspace.name} in {workspace.root}")
