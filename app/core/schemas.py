"""Data formats of the artefacts.

The same models are used for files in a workspace and for structured agent
output. Agents mark new elements with placeholder IDs (e.g. `REQ-NEW-1`);
`app.core.ids` replaces them with real IDs before anything is saved (R11).
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    field_validator,
    model_serializer,
    model_validator,
)

# ---------------------------------------------------------------- IDs

# Real IDs and the placeholders agents use for new elements.
ID_PATTERNS: dict[str, str] = {
    "REQ": r"REQ-(\d{3,}|NEW-\d+)",
    "UC": r"UC-(\d{2,}|NEW-\d+)",
    "SC": r"SC-(\d{2,}|NEW-\d+)",
    "ACT": r"ACT-(\d{2,}|NEW-\d+)",
    "Q": r"Q-(\d{3,}|NEW-\d+)",
    "D": r"D-(\d{3,}|NEW-\d+)",
    "API": r"API-(\d{2,}|NEW-\d+)",
}
AC_PATTERN = rf"(?P<req>{ID_PATTERNS['REQ']})-AC(\d+|-NEW-\d+)"
PLACEHOLDER = re.compile(r"NEW-\d+")


def _check_id(value: str, kind: str) -> str:
    if not re.fullmatch(ID_PATTERNS[kind], value):
        raise ValueError(f"{value!r} is not a valid {kind} ID (e.g. {_example(kind)})")
    return value


def _example(kind: str) -> str:
    return {
        "REQ": "REQ-001",
        "UC": "UC-01",
        "SC": "SC-01",
        "ACT": "ACT-01",
        "Q": "Q-001",
        "D": "D-001",
        "API": "API-01",
    }[kind]


def _pattern(regex: str) -> dict:
    """Put an ID pattern into the JSON schema the AI sees (as a strong hint; some
    providers enforce it). The Python validators below still check it with a clear
    message, so the pattern isn't enforced twice here."""
    return {"pattern": f"^{regex}$"}


def is_placeholder(element_id: str) -> bool:
    return bool(PLACEHOLDER.search(element_id))


def _no_duplicates(values: list[str], what: str) -> None:
    seen: set[str] = set()
    duplicates = sorted({v for v in values if v in seen or seen.add(v)})
    if duplicates:
        raise ValueError(f"duplicate {what}: {', '.join(duplicates)}")


class _Model(BaseModel):
    # Accept both the Python names (from_) and the file names (from).
    model_config = ConfigDict(populate_by_name=True, extra="forbid")


# ---------------------------------------------------------------- requirements


class AcceptanceCriterion(_Model):
    id: str = Field(
        description="REQ-001-AC1, or REQ-001-AC-NEW-1 for a new criterion",
        json_schema_extra=_pattern(r"REQ-(\d{3,}|NEW-\d+)-AC(\d+|-NEW-\d+)"),
    )
    text: str = Field(description="Given ..., when ..., then ...")

    @field_validator("id")
    @classmethod
    def _valid_id(cls, value: str) -> str:
        if not re.fullmatch(AC_PATTERN, value):
            raise ValueError(f"{value!r} is not a valid acceptance criterion ID (e.g. REQ-001-AC1)")
        return value


class Requirement(_Model):
    id: str = Field(
        description="REQ-001, or REQ-NEW-1 for a new requirement",
        json_schema_extra=_pattern(ID_PATTERNS["REQ"]),
    )
    title: str
    type: Literal["functional", "non-functional"]
    priority: Literal["must", "should", "could"]
    description: str
    acceptance_criteria: list[AcceptanceCriterion]
    source: str | None = Field(
        default=None, description="which question, answer, or edit it came from"
    )

    @field_validator("id")
    @classmethod
    def _valid_id(cls, value: str) -> str:
        return _check_id(value, "REQ")

    @model_validator(mode="after")
    def _criteria_belong_to_requirement(self) -> Requirement:
        for criterion in self.acceptance_criteria:
            owner = re.fullmatch(AC_PATTERN, criterion.id).group("req")
            if owner != self.id:
                raise ValueError(f"criterion {criterion.id} does not belong to {self.id}")
        return self


class OpenQuestion(_Model):
    id: str = Field(
        description="Q-001, or Q-NEW-1 for a new question (always the prefix Q-)",
        json_schema_extra=_pattern(ID_PATTERNS["Q"]),
    )
    question: str
    why: str
    suggested_answers: list[str] = []
    # Step 51 (KS7): the suggested answers are independent facts, ticked as checkboxes.
    # Saved only when true (`_several_only_when_true`).
    several: bool = False
    round: int = Field(default=1, description="clarification round in which it was asked")
    status: Literal["open", "answered", "skipped"] = "open"
    answer: str | None = None

    @model_serializer(mode="wrap")
    def _several_only_when_true(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        # requirements.yaml and the prompts built from it stay as they were for the
        # questions that have one answer (all questions before step 51).
        data = handler(self)
        if not self.several:
            data.pop("several", None)
        return data

    @field_validator("id")
    @classmethod
    def _valid_id(cls, value: str) -> str:
        return _check_id(value, "Q")


class RequirementsDoc(_Model):
    project: str
    initial_description: str = Field(description="kept for reference only (R4)")
    requirements: list[Requirement]
    open_questions: list[OpenQuestion] = []

    @model_validator(mode="after")
    def _unique_ids(self) -> RequirementsDoc:
        _no_duplicates([r.id for r in self.requirements], "requirement IDs")
        _no_duplicates(
            [c.id for r in self.requirements for c in r.acceptance_criteria],
            "acceptance criterion IDs",
        )
        _no_duplicates([q.id for q in self.open_questions], "question IDs")
        return self

    def all_ids(self) -> list[str]:
        ids = [r.id for r in self.requirements]
        ids += [c.id for r in self.requirements for c in r.acceptance_criteria]
        return ids + [q.id for q in self.open_questions]


# ---------------------------------------------------------------- design


class TechStack(_Model):
    language: str = Field(description="e.g. python, typescript, java")
    framework: str | None = None
    database: str | None = None
    interface: str | None = Field(default=None, description="e.g. web, cli, api")


class Actor(_Model):
    id: str = Field(
        description="A-<name>, e.g. A-member", json_schema_extra=_pattern(r"A-[a-z0-9][a-z0-9-]*")
    )
    name: str = Field(description="name used in sequence diagrams, e.g. Member")

    @field_validator("id")
    @classmethod
    def _valid_id(cls, value: str) -> str:
        if not re.fullmatch(r"A-[a-z0-9][a-z0-9-]*", value):
            raise ValueError(f"{value!r} is not a valid actor ID (e.g. A-member)")
        return value


class UseCase(_Model):
    id: str = Field(
        description="UC-01, or UC-NEW-1 for a new use case",
        json_schema_extra=_pattern(ID_PATTERNS["UC"]),
    )
    name: str
    actors: list[str] = Field(description="actor IDs")
    requirement_ids: list[str]
    description: str | None = None

    @field_validator("id")
    @classmethod
    def _valid_id(cls, value: str) -> str:
        return _check_id(value, "UC")


class Attribute(_Model):
    name: str
    type: str


class Param(_Model):
    name: str
    type: str


class Contract(_Model):
    """Behaviour rules derived from acceptance criteria (the code agent sees only the design)."""

    pre: list[str] = []
    post: list[str] = []
    errors: list[str] = []
    acceptance_criteria: list[str] = Field(default=[], description="acceptance criterion IDs")


class Method(_Model):
    name: str
    params: list[Param] = []
    returns: str | None = None
    description: str | None = None
    contract: Contract | None = None


class Relation(_Model):
    type: Literal[
        "association", "aggregation", "composition", "inheritance", "realization", "dependency"
    ]
    target: str = Field(description="name of the related class")
    label: str | None = None


class ClassDef(_Model):
    name: str
    kind: Literal["class", "interface", "abstract", "enum"] = "class"
    attributes: list[Attribute] = []
    methods: list[Method] = []
    relations: list[Relation] = []
    use_case_ids: list[str] = []
    component: str | None = None

    @model_validator(mode="after")
    def _unique_members(self) -> ClassDef:
        _no_duplicates([m.name for m in self.methods], f"method names in {self.name}")
        _no_duplicates([a.name for a in self.attributes], f"attribute names in {self.name}")
        return self


class Component(_Model):
    name: str
    provides: list[str] = []
    requires: list[str] = []


class DeploymentNode(_Model):
    name: str
    runs: list[str] = Field(description="component names")


class Message(_Model):
    from_: str = Field(alias="from", description="class or actor name")
    to: str = Field(description="class name")
    call: str = Field(description="method name on the receiving class")


class Scenario(_Model):
    id: str = Field(
        description="SC-01, or SC-NEW-1 for a new scenario",
        json_schema_extra=_pattern(ID_PATTERNS["SC"]),
    )
    use_case_id: str
    name: str
    messages: list[Message]

    @field_validator("id")
    @classmethod
    def _valid_id(cls, value: str) -> str:
        return _check_id(value, "SC")


class IfStep(_Model):
    if_: str = Field(alias="if", description="condition")
    then: list[ActivityStep]
    else_: list[ActivityStep] = Field(default=[], alias="else")


class LoopStep(_Model):
    while_: str = Field(alias="while", description="condition")
    do: list[ActivityStep]


ActivityStep = str | IfStep | LoopStep


class Activity(_Model):
    id: str = Field(
        description="ACT-01, or ACT-NEW-1 for a new activity",
        json_schema_extra=_pattern(ID_PATTERNS["ACT"]),
    )
    use_case_id: str
    name: str | None = None
    steps: list[ActivityStep]

    @field_validator("id")
    @classmethod
    def _valid_id(cls, value: str) -> str:
        return _check_id(value, "ACT")


class DesignModel(_Model):
    tech_stack: TechStack
    actors: list[Actor] = []
    use_cases: list[UseCase] = []
    classes: list[ClassDef] = []
    components: list[Component] = []
    deployment_nodes: list[DeploymentNode] = []
    scenarios: list[Scenario] = []
    activities: list[Activity] = []

    @model_validator(mode="after")
    def _unique_names_and_ids(self) -> DesignModel:
        _no_duplicates([a.id for a in self.actors], "actor IDs")
        _no_duplicates([u.id for u in self.use_cases], "use case IDs")
        _no_duplicates([c.name for c in self.classes], "class names")
        _no_duplicates([c.name for c in self.components], "component names")
        _no_duplicates([n.name for n in self.deployment_nodes], "deployment node names")
        _no_duplicates([s.id for s in self.scenarios], "scenario IDs")
        _no_duplicates([a.id for a in self.activities], "activity IDs")
        return self

    def all_ids(self) -> list[str]:
        """IDs and class names that must stay stable (R11)."""
        ids = [u.id for u in self.use_cases] + [s.id for s in self.scenarios]
        ids += [a.id for a in self.activities]
        return ids + [f"class:{c.name}" for c in self.classes]


# The design as the Architect writes it. Its JSON schema is part of every recorded
# answer's key (tests/llm_cache), so it stays exactly as it was; the API contract
# (step 37) extends it below and is written in its own step.
DesignCore = DesignModel

HTTP_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")


class Endpoint(_Model):
    """One HTTP endpoint of the API contract (step 37)."""

    id: str = Field(
        description="API-01, or API-NEW-1 for a new endpoint",
        json_schema_extra=_pattern(ID_PATTERNS["API"]),
    )
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"]
    path: str = Field(description="e.g. /books/{book_id}: path parameters in braces")
    summary: str = Field(description="what it does, in one short sentence")
    request: list[Param] = Field(
        default=[], description="the fields it reads from the body (JSON or a form); none: []"
    )
    response: str = Field(
        description='what it answers: a type of the design ("Book", "list[Book]"), "html" for '
        'a page, "redirect" after a form, or "none"'
    )
    errors: list[str] = Field(
        default=[], description='documented error answers: "404 the book doesn\'t exist"'
    )
    component: str = Field(description="the component that offers it")
    use_case_ids: list[str] = Field(description="the use cases it serves")
    handler: str = Field(description="the class method that serves it: Class.method")

    @field_validator("id")
    @classmethod
    def _valid_id(cls, value: str) -> str:
        return _check_id(value, "API")

    @field_validator("path")
    @classmethod
    def _valid_path(cls, value: str) -> str:
        value = value.strip()
        if not value.startswith("/") or any(c.isspace() for c in value):
            raise ValueError(f"{value!r} is not a path (e.g. /books/{{book_id}})")
        return value

    @property
    def route(self) -> str:
        return f"{self.method} {self.path}"


class DesignModel(DesignCore):  # noqa: F811 — the full design, with the API contract
    endpoints: list[Endpoint] = Field(
        default=[], description="the HTTP API: what each component offers (step 37)"
    )

    @model_validator(mode="after")
    def _unique_endpoints(self) -> DesignModel:
        _no_duplicates([e.id for e in self.endpoints], "endpoint IDs")
        return self

    @model_serializer(mode="wrap")
    def _without_empty_contract(self, handler):
        """A design without endpoints is saved and shown to the agents exactly as before."""
        data = handler(self)
        if isinstance(data, dict) and not data.get("endpoints"):
            data.pop("endpoints", None)
        return data

    def all_ids(self) -> list[str]:
        return super().all_ids() + [e.id for e in self.endpoints]

    def core(self) -> DesignCore:
        """The design without its API contract (what the Architect reads and writes)."""
        return DesignCore.model_validate(self.model_dump(by_alias=True, exclude={"endpoints"}))

    @classmethod
    def with_contract(cls, core: DesignCore, endpoints: list[Endpoint]) -> DesignModel:
        data = core.model_dump(by_alias=True)
        data.pop("endpoints", None)
        return cls.model_validate({**data, "endpoints": [e.model_dump() for e in endpoints]})


class Decision(_Model):
    id: str = Field(
        description="D-001, or D-NEW-1 for a new decision",
        json_schema_extra=_pattern(ID_PATTERNS["D"]),
    )
    topic: str
    choice: str
    alternatives: list[str] = []
    rationale: str
    affected: list[str] = Field(default=[], description="affected element IDs or class names")

    @field_validator("id")
    @classmethod
    def _valid_id(cls, value: str) -> str:
        return _check_id(value, "D")


class DecisionLog(_Model):
    decisions: list[Decision] = []

    @model_validator(mode="after")
    def _unique_ids(self) -> DecisionLog:
        _no_duplicates([d.id for d in self.decisions], "decision IDs")
        return self


IfStep.model_rebuild()
LoopStep.model_rebuild()
Activity.model_rebuild()
