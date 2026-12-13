"""Drift detection (step 16, P7): do code, design, and deployment still match?

The PDF asks for "detecting when they have diverged, for example after the developer
edited the code by hand, and offering to fix the inconsistency in one direction or the
other". Without any AI, this module combines:

- the structure check (classes, methods, parameters, scenario calls, trace tags),
- the files edited by hand since their artefact was last approved,
- the deployment check (compose services vs deployment nodes),

and links each difference to the diagrams and trace nodes it affects, and to the tests
that would need to run again. Fixing is the developer's choice per difference: the
Architect updates the design from the code, or the Developer (DevOps for the
deployment) changes the code to match the design. Both come back as proposals (R5).

Drift is only reported once the code (or the deployment) has been approved at least
once: before that, the Code and Deployment tabs show the same checks as work in
progress.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

from app.core import deploy_check
from app.core.phases import ARTEFACTS
from app.core.structure_check import accepted_keys, compare, is_accepted, read_structure
from app.core.trace import TraceError, TraceGraph
from app.core.workspace import artefact_of

if TYPE_CHECKING:
    from app.core.workspace import Workspace

Direction = Literal["design", "code", "deployment"]

# Which side can be changed to make a difference go away.
BOTH_WAYS = {
    "class_missing",
    "class_extra",
    "method_missing",
    "method_extra",
    "attribute_missing",
    "parameters_differ",
    "call_missing",
    "entry_missing",
    "endpoint_missing",  # step 37: the API contract against the code's routes
    "endpoint_extra",
}
ENDPOINT_KINDS = {"endpoint_missing", "endpoint_extra"}
# Trace tags and syntax errors are details of the code: the design can't fix them.
CODE_ONLY = {"tag_missing", "tag_unknown", "syntax", "dependency"}
# Deployment problems the design can explain: a node renamed, added, or regrouped.
DEPLOYMENT_AND_DESIGN = {"service_missing", "service_extra", "components_differ"}


@dataclass(frozen=True)
class DriftItem:
    source: Literal["structure", "deployment"]
    kind: str
    element: str
    message: str
    directions: tuple[Direction, ...]
    classes: tuple[str, ...] = ()  # classes of the code it concerns (for the Architect)
    methods: tuple[str, ...] = ()  # Class.method it names (what an update may change)
    diagrams: tuple[str, ...] = ()  # e.g. "class diagram", "sequence diagram SC-01"
    trace: tuple[str, ...] = ()  # the use cases and requirements it comes from
    tests: tuple[str, ...] = ()  # tests to run again after fixing it

    @property
    def key(self) -> str:
        """Stable across page loads, for the panel's buttons."""
        return hashlib.sha1(f"{self.source}:{self.message}".encode()).hexdigest()[:10]

    def to_dict(self) -> dict[str, object]:
        """What an agent job gets (plain data, so it can be retried)."""
        return {
            "source": self.source,
            "kind": self.kind,
            "element": self.element,
            "message": self.message,
            "classes": list(self.classes),
            "methods": list(self.methods),
        }


@dataclass
class DriftReport:
    active: bool = False  # False: nothing to compare yet (the code was never approved)
    note: str | None = None  # e.g. this language has no structure reading
    items: list[DriftItem] = field(default_factory=list)
    accepted: list[str] = field(default_factory=list)  # accepted in the Code tab
    hand_edits: dict[str, list[str]] = field(default_factory=dict)  # artefact -> files

    @property
    def drift(self) -> bool:
        return bool(self.items)


# ---------------------------------------------------------------- linking


def _diagrams(kind: str, element: str, message: str, design) -> tuple[str, ...]:
    if kind in ("call_missing", "entry_missing"):
        return (f"sequence diagram {element}",)
    if kind in ("class_missing", "class_extra", "attribute_missing"):
        return ("class diagram",)
    if kind in ("method_missing", "method_extra", "parameters_differ"):
        name = element.split(":", 1)[-1]
        owner, _, method = name.partition(".")
        scenarios = [
            s.id
            for s in design.scenarios
            if any(m.to == owner and m.call == method for m in s.messages)
        ]
        return ("class diagram", *(f"sequence diagram {s}" for s in scenarios))
    if kind in DEPLOYMENT_AND_DESIGN:
        return ("deployment diagram",)
    if kind in ENDPOINT_KINDS:
        return ("component diagram",)
    return ()


def _node(graph: TraceGraph, element: str) -> str | None:
    """The trace node of an element; a part that isn't in the design maps to its class."""
    if element in graph.nodes:
        return element
    if element.startswith(("method:", "attribute:")):
        owner = element.split(":", 1)[1].split(".", 1)[0]
        return f"class:{owner}" if f"class:{owner}" in graph.nodes else None
    return None


def _links(graph: TraceGraph, element: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """(the use cases and requirements it comes from, the tests to run again)."""
    node = _node(graph, element)
    if node is None:
        return (), ()
    try:
        upstream = graph.upstream(node)
        tests = graph.impact([node]).get("tests", [])
    except TraceError:
        return (), ()
    origin = sorted(n for n in upstream | {node} if graph.kind(n) in ("use_case", "requirement"))
    return tuple(origin), tuple(t.removeprefix("test:") for t in tests)


def _classes_in(text: str, names: set[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(n for n in re.findall(r"[A-Za-z_]\w*", text) if n in names))


def _methods_in(text: str, names: set[str]) -> tuple[str, ...]:
    """ "SC-01: LoanService.borrow never calls LibraryRepository.count_open_loans." ->
    LoanService.borrow, LibraryRepository.count_open_loans."""
    found = re.findall(r"\b([A-Za-z_]\w*)\.([A-Za-z_]\w*)", text)
    return tuple(dict.fromkeys(f"{c}.{m}" for c, m in found if c in names))


# ---------------------------------------------------------------- detect


def hand_edited(ws: Workspace) -> dict[str, list[str]]:
    """Files edited by hand (in the UI or another editor) since their artefact was last
    approved. Once approved again, they no longer count: the developer has seen them."""
    edited = set(ws.hand_edits())
    if not edited:
        return {}
    state = ws.load_state()
    found: dict[str, list[str]] = {}
    touched = {artefact_of(f) for f in edited}  # only these need a look at git (speed)
    for artefact in ARTEFACTS:
        if artefact not in touched:
            continue
        if artefact in state.approved_commits:
            changed = set(ws.changes_since_approval(artefact))
        else:
            changed = set(ws.files_of(artefact))
        files = sorted(edited & changed)
        if files:
            found[artefact] = files
    return found


def detect(ws: Workspace) -> DriftReport:
    """Everything in which code, design, and deployment differ (no AI, no Docker)."""
    state = ws.load_state()
    design = ws.read_design()
    report = DriftReport(hand_edits=hand_edited(ws))
    if design is None or "code" not in state.approved_commits or not ws.files_of("code"):
        return report
    report.active = True
    graph = ws.trace()
    code = read_structure(ws.root, design)
    names = {c.name for c in code.classes} | {c.name for c in design.classes}
    if not code.supported:
        report.note = code.note or "This language has no structure reading."
    accepted = accepted_keys(ws)
    differences = compare(design, code)
    # A file that can't be parsed hides its classes: "Update design" would then delete
    # them from the design (found in the step 16 check). Until it's fixed, only the syntax
    # error itself can be fixed.
    broken = any(d.kind == "syntax" for d in differences)
    if broken:
        report.note = (
            "A file has a syntax error, so the code can't be read reliably. Fix it first; "
            "the other differences may then go away."
        )
    for difference in differences:
        if is_accepted(difference, accepted):
            report.accepted.append(difference.message)
            continue
        directions: tuple[Direction, ...] = (
            ("design", "code") if difference.kind in BOTH_WAYS else ("code",)
        )
        if broken and difference.kind != "syntax":
            directions = ()
        trace, tests = _links(graph, difference.element)
        report.items.append(
            DriftItem(
                source="structure",
                kind=difference.kind,
                element=difference.element,
                message=difference.message,
                directions=directions,
                classes=_classes_in(difference.message, names),
                methods=_methods_in(difference.message, names),
                diagrams=_diagrams(difference.kind, difference.element, difference.message, design),
                trace=trace,
                tests=tests,
            )
        )
    if "deployment" in state.approved_commits and ws.files_of("deployment"):
        for problem in deploy_check.check(design, ws.root):
            directions = (
                ("deployment", "design")
                if problem.kind in DEPLOYMENT_AND_DESIGN
                else ("deployment",)
            )
            trace, _ = _links(graph, problem.element)
            report.items.append(
                DriftItem(
                    source="deployment",
                    kind=problem.kind,
                    element=problem.element,
                    message=problem.message,
                    directions=directions,
                    diagrams=_diagrams(problem.kind, problem.element, problem.message, design),
                    trace=trace,
                )
            )
    return report


# ---------------------------------------------------------------- after a fix


def still_differs(ws: Workspace, design, items: list[dict]) -> list[str]:
    """Which of these differences a (proposed) design still has with the code and the
    deployment as they are now. Used to check the Architect's "update from the code"."""
    wanted = {i["message"] for i in items}
    found: set[str] = set()
    if any(i["source"] == "structure" for i in items):
        found |= {d.message for d in compare(design, read_structure(ws.root, design))}
    if any(i["source"] == "deployment" for i in items):
        found |= {p.message for p in deploy_check.check(design, ws.root)}
    return sorted(wanted & found)


@dataclass
class _Scope:
    """What an update of the design from the code may change, for chosen differences."""

    whole: set[str] = field(default_factory=set)  # classes that may change entirely
    methods: set[str] = field(default_factory=set)  # Class.method that may change
    scenarios: set[str] = field(default_factory=set)
    moved: set[str] = field(default_factory=set)  # classes added or removed
    deployment: bool = False

    @classmethod
    def of(cls, items: list[dict]) -> _Scope:
        scope = cls()
        for item in items:
            element = item.get("element", "")
            if item.get("source") == "deployment":
                scope.deployment = True
            elif element.startswith("method:"):
                scope.methods.add(element.removeprefix("method:"))
            elif element.startswith(("class:", "attribute:")):
                owner = element.split(":", 1)[1].split(".", 1)[0]
                scope.whole.add(owner)
                if item.get("kind") in ("class_missing", "class_extra"):
                    scope.moved.add(owner)
            else:
                # A scenario call: only the methods it names. Found in the step 16
                # check: with both classes in scope, the model rewrote every
                # description of the second class. Older items without methods: classes.
                scope.scenarios.add(element)
                named = set(item.get("methods", []))
                scope.methods |= named
                covered = {m.split(".", 1)[0] for m in named}
                scope.whole |= set(item.get("classes", [])) - covered
        return scope

    @property
    def owners(self) -> set[str]:
        return self.whole | {m.split(".", 1)[0] for m in self.methods}

    def mentions_moved(self, text: str) -> bool:
        return any(re.search(rf"\b{re.escape(name)}\b", text) for name in self.moved)

    def touches(self, scenario, scenario_id: str) -> bool:
        if scenario_id in self.scenarios:
            return True
        return scenario is not None and any(
            {m.from_, m.to} & (self.whole | self.moved) or f"{m.to}.{m.call}" in self.methods
            for m in scenario.messages
        )


def scope_classes(items: list[dict]) -> set[str]:
    """The classes an update from the code may change (for its decisions)."""
    scope = _Scope.of(items)
    return scope.owners | scope.moved


def mentions(text: str, names: set[str]) -> bool:
    return any(re.search(rf"\b{re.escape(name)}\b", text) for name in names)


def _typed(model, name: str) -> str:
    """The types an attribute or method of a class uses (to see if it follows a moved class)."""
    owner, _, part = name.partition(".")
    cls = next((c for c in model.classes if c.name == owner), None)
    if cls is None:
        return ""
    found = [a.type or "" for a in cls.attributes if a.name == part]
    for method in cls.methods:
        if method.name == part:
            found += [p.type or "" for p in method.params] + [method.returns or ""]
    return " ".join(found)


def _class_text(cls) -> str:
    return cls.model_dump_json() if cls is not None else ""


def unrelated_changes(before, after, items: list[dict]) -> list[str]:
    """What an update of the design from the code changes beyond the chosen differences.

    Found in the step 16 check: asked to add one method, the Architect also wrote
    descriptions for use cases and contracts for other classes' methods, which made new
    drift (their trace tags). Allowed: the classes and methods the differences name,
    what a class added or removed drags along (relations, types, scenario messages),
    the scenarios concerned, and the deployment nodes for a deployment difference."""
    from app.core.design_diff import design_diff

    scope = _Scope.of(items)
    old_s = {s.id: s for s in before.scenarios}
    new_s = {s.id: s for s in after.scenarios}

    def allowed(change) -> bool:
        name = change.element
        if change.kind == "class":
            return name in scope.owners or name in scope.moved
        if change.kind in ("method", "attribute"):
            owner = name.split(".", 1)[0]
            return (
                owner in scope.whole
                or name in scope.methods
                or scope.mentions_moved(_typed(before, name) + " " + _typed(after, name))
            )
        if change.kind == "relation":
            source, _, target = name.partition(" → ")
            return source in scope.owners or target in scope.moved
        if change.kind in ("scenario", "message"):
            return scope.touches(old_s.get(name), name) or scope.touches(new_s.get(name), name)
        if change.kind == "activity":
            return any(
                a.id == name and a.use_case_id in flows
                for a in [*before.activities, *after.activities]
            )
        if change.kind in ("deployment node", "component"):
            return scope.deployment or (change.kind == "component" and change.change == "added")
        return False  # use cases, actors, the tech stack

    flows = _flows(before, scope)
    return [c.text() for c in design_diff(before, after) if not allowed(c)]


def _flows(before, scope: _Scope) -> set[str]:
    """Use cases whose scenario is in scope: their activities show the same flow (found
    in the step 16 check: the Reviewer rightly asked to update ACT-01, which was put back)."""
    return {s.use_case_id for s in before.scenarios if s.id in scope.scenarios}


def keep_in_scope(before, after, items: list[dict]):
    """The proposed design with everything the chosen differences don't concern put back
    as it was. Found in the step 16 check: the model filled empty optional fields (use
    case descriptions, contracts of other classes) on every try, even when sent back
    with the list. What can't be put back this way stays and is sent back."""
    scope = _Scope.of(items)
    old_classes = {c.name: c for c in before.classes}
    classes = []
    for cls in after.classes:
        old = old_classes.get(cls.name)
        if old is None or cls.name in scope.whole or cls.name in scope.moved:
            classes.append(cls)
        elif cls.name in scope.owners:  # only some of its methods may change
            wanted = {m.split(".", 1)[1] for m in scope.methods if m.startswith(f"{cls.name}.")}
            new_methods = {m.name: m for m in cls.methods}
            methods = [new_methods.get(m.name, m) if m.name in wanted else m for m in old.methods]
            methods = [m for m in methods if m.name not in wanted or m.name in new_methods]
            methods += [m for m in cls.methods if m.name in wanted and m.name not in
                        {o.name for o in old.methods}]  # fmt: skip
            classes.append(old.model_copy(update={"methods": methods, "relations": cls.relations}))
        elif scope.moved and scope.mentions_moved(_class_text(cls) + _class_text(old)):
            classes.append(cls)  # follows a class that was added or removed
        else:
            classes.append(old)
    kept = {c.name for c in classes}
    classes += [c for c in before.classes if c.name not in kept and c.name not in scope.moved
                and c.name not in {x.name for x in after.classes}]  # fmt: skip
    old_scenarios = {s.id: s for s in before.scenarios}
    scenarios = []
    for scenario in after.scenarios:
        old = old_scenarios.get(scenario.id)
        if old is None or scope.touches(old, scenario.id) or scope.touches(scenario, scenario.id):
            scenarios.append(scenario)
        else:
            scenarios.append(old)
    present = {s.id for s in after.scenarios}
    scenarios += [s for s in before.scenarios if s.id not in present and not scope.touches(s, s.id)]
    flows = _flows(before, scope)
    old_activities = {a.id: a for a in before.activities}
    activities = [
        a if a.use_case_id in flows or a.id not in old_activities else old_activities[a.id]
        for a in after.activities
    ]
    present = {a.id for a in after.activities}
    activities += [
        a for a in before.activities if a.id not in present and a.use_case_id not in flows
    ]
    update = {
        "tech_stack": before.tech_stack,
        "actors": before.actors,
        "use_cases": before.use_cases,
        "activities": activities,
        "classes": classes,
        "scenarios": scenarios,
    }
    if not scope.deployment:
        added = [c for c in after.components if c.name not in {o.name for o in before.components}]
        update["components"] = [*before.components, *added]
        update["deployment_nodes"] = before.deployment_nodes
    return after.model_copy(update=update)
