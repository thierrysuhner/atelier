"""UML diagrams generated from the design model (P2, P3; step 7).

All six diagram types come from one `DesignModel`, so they can't contradict each
other (P3). Diagrams are never edited as PlantUML text: the developer changes the
model (chat or the Model editor), and the diagrams are generated again.

IDs and names become PlantUML aliases (`UC_01`, `comp_web`, ...), so every element
in a diagram can be linked back to the model and the trace graph (C5).

Every text from the model is put on one line: a line break in a name (from an
agent or a hand edit) could otherwise smuggle PlantUML commands into the diagram,
such as `!include` of a local file.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Set as AbstractSet
from dataclasses import dataclass

from app.core.schemas import (
    Activity,
    ActivityStep,
    ClassDef,
    DesignModel,
    IfStep,
    LoopStep,
    Scenario,
)


@dataclass(frozen=True)
class Diagram:
    kind: str  # use_case | class | sequence | activity | component | deployment
    key: str  # e.g. "sequence_SC-01"
    title: str
    puml: str


# ---------------------------------------------------------------- helpers


def alias(text: str, prefix: str = "") -> str:
    """A PlantUML-safe alias: letters, digits, and underscores only."""
    return prefix + re.sub(r"\W", "_", text, flags=re.ASCII)


class _Aliases:
    """Readable aliases that never collide: "Order Item" and "Order_Item" would both
    become Order_Item, and PlantUML would silently draw them as one element."""

    def __init__(self, prefix: str = "", names: list[str] = ()):
        self.prefix = prefix
        self._by_name: dict[str, str] = {}
        self._used: set[str] = set()
        for name in names:  # registered in model order, so aliases are stable
            self(name)

    def __call__(self, name: str) -> str:
        if name not in self._by_name:
            base = candidate = alias(name, self.prefix)
            n = 2
            while candidate in self._used:
                candidate, n = f"{base}_{n}", n + 1
            self._used.add(candidate)
            self._by_name[name] = candidate
        return self._by_name[name]


def _text(value: object) -> str:
    """Any text from the model, on one line (see the module docstring)."""
    return " ".join(str(value).split())


def _quote(value: object) -> str:
    """Text inside "..." (double quotes would end it)."""
    return _text(value).replace('"', "'")


def _wrap(lines: list[str], title: str | None = None) -> str:
    head = ["@startuml"]
    if title:
        head.append(f"title {_text(title)}")
    return "\n".join([*head, *lines, "@enduml"]) + "\n"


HIGHLIGHT = "#FFE08A"  # an element chosen in the Trace tab (step 18)
HIGHLIGHT_PART = "#FFF4CC"  # the class of a chosen method
HIGHLIGHT_TEXT = "#B03A2E"


def _marked(text: str) -> str:
    return f"<b><color:{HIGHLIGHT_TEXT}>{text}</color></b>"


# Step 60: what a change did to each element, in color in the diagrams before and after it.
# Marks map an element's key (as for `highlight`, plus actor:, attribute:, relation: and
# message: keys; see design_diff.change_marks) to added, changed or removed.
Marks = dict[str, str]
MARK_FILL = {"added": "#C9EBC9", "changed": "#FFE7A3", "removed": "#F6C6C6"}
MARK_TEXT = {"added": "#1E7B34", "changed": "#9A6700", "removed": "#B03A2E"}
MARK_PART = "#FFF6D6"  # a class with a member that changed


def _fill(key: str, highlight: str | None, marks: Marks | None) -> str:
    """The color after an element's alias: the Trace tab's choice, else the change's."""
    if highlight is not None and highlight == key:
        return f" {HIGHLIGHT}"
    mark = (marks or {}).get(key)
    return f" {MARK_FILL[mark]}" if mark else ""


def _in_color(text: str, mark: str | None) -> str:
    return f"<b><color:{MARK_TEXT[mark]}>{text}</color></b>" if mark else text


def _colored(arrow: str, mark: str | None, style: str = "thickness=2") -> str:
    """An arrow in the mark's color: "-->" becomes "-[#1E7B34,thickness=2]->", "..|>"
    ".[…].|>". Thicker, not bold: in a class diagram, bold draws a dependency's dashes as
    a solid line. A sequence diagram takes bold and refuses thickness."""
    if not mark:
        return arrow
    at = next(i for i, char in enumerate(arrow) if char in "-.") + 1
    return f"{arrow[:at]}[{MARK_TEXT[mark]},{style}]{arrow[at:]}"


def _signature(method) -> str:
    params = ", ".join(f"{_text(p.name)}: {_text(p.type)}" for p in method.params)
    returns = f": {_text(method.returns)}" if method.returns else ""
    return f"{_text(method.name)}({params}){returns}"


# ---------------------------------------------------------------- use case


def use_case_diagram(
    model: DesignModel,
    system: str = "System",
    highlight: str | None = None,
    marks: Marks | None = None,
    compact: bool = True,
) -> str:
    lines = ["left to right direction", "skinparam packageStyle rectangle"]
    actors = _Aliases(names=[a.id for a in model.actors])
    for actor in model.actors:
        color = _fill(f"actor:{actor.id}", highlight, marks)
        lines.append(f'actor "{_quote(actor.name)}" as {actors(actor.id)}{color}')
    lines.append(f'rectangle "{_quote(system)}" {{')
    for uc in model.use_cases:
        color = _fill(uc.id, highlight, marks)
        lines.append(
            f'  usecase "{_quote(uc.name)}\\n<size:10>{uc.id}</size>" as {alias(uc.id)}{color}'
        )
    lines.append("}")
    for uc in model.use_cases:
        for actor_id in uc.actors:
            # UML: an actor and a use case are joined by a plain line, not an arrow.
            lines.append(f"{actors(actor_id)} -- {alias(uc.id)}")
    for uc in model.use_cases:
        if uc.requirement_ids:  # which requirements it covers (C5)
            if compact:
                covered = f"<size:10>{_requirement_list(uc.requirement_ids)}</size>"
            else:
                covered = ", ".join(_text(r) for r in uc.requirement_ids)
            lines.append(f"note right of {alias(uc.id)} : {covered}")
    return _wrap(lines, "Use cases")


_REQUIREMENT_ID = re.compile(r"REQ-(\d+)")


def _requirement_list(ids: list[str]) -> str:
    """The requirements a use case covers, short: "REQ-001–004, 009, 012" instead of eight
    full IDs, in order. A use case covering eleven requirements made its note longer than the
    diagram (step 61). Runs of three or more become a range; other IDs stay as they are."""
    numbers: list[tuple[int, str]] = []
    others: list[str] = []
    for raw in dict.fromkeys(_text(r) for r in ids):
        found = _REQUIREMENT_ID.fullmatch(raw)
        if found:
            numbers.append((int(found.group(1)), found.group(1)))
        else:
            others.append(raw)
    numbers.sort()
    parts: list[str] = []
    i = 0
    while i < len(numbers):
        j = i
        while j + 1 < len(numbers) and numbers[j + 1][0] == numbers[j][0] + 1:
            j += 1
        if j - i >= 2:
            parts.append(f"{numbers[i][1]}–{numbers[j][1]}")
        else:
            parts += [n[1] for n in numbers[i : j + 1]]
        i = j + 1
    short = f"REQ-{', '.join(parts)}" if parts else ""
    return ", ".join(filter(None, [short, *others]))


# ---------------------------------------------------------------- class

_ARROWS = {
    "association": "-->",
    "aggregation": "o--",
    "composition": "*--",
    "inheritance": "--|>",
    "realization": "..|>",
    "dependency": "..>",
}


# An attribute is one end of an association: UML draws it either as an attribute or as an
# arrow, not both. "booking_service: BookingService" next to an arrow to BookingService only
# made the classes longer (step 61). Only association, aggregation and composition stand for
# an attribute: a dependency means "uses", not "has", and inheritance and realization don't
# (review of PR #25: a dependency arrow hid a field the class really holds).
_ATTRIBUTE_ARROWS = ("association", "aggregation", "composition")


def _arrow_counts(cls: ClassDef, known: AbstractSet[str], marks: Marks | None) -> Counter[str]:
    """How many drawn arrows of this class can stand for an attribute, per target class. One
    arrow stands for one attribute (review of PR #25: one arrow to User hid both created_by
    and cancelled_by). An arrow a change marks doesn't: the change is about the link, and the
    attribute stays the same on both sides of the comparison (step 60)."""
    counts: Counter[str] = Counter()
    for relation in cls.relations:
        if relation.target not in known or relation.type not in _ATTRIBUTE_ARROWS:
            continue
        if (marks or {}).get(f"relation:{cls.name} → {relation.target}"):
            continue
        counts[relation.target] += 1
    return counts


def _shown_by_arrow(type_text: object, arrows: Counter[str]) -> str | None:
    """The class an arrow already shows for this attribute's type ("BookingService",
    "list[Room]", "Room | None"), if an arrow to it is still free; it's then used up."""
    for name in re.findall(r"[A-Za-z_]\w*", str(type_text or "")):
        if arrows[name] > 0:
            arrows[name] -= 1
            return name
    return None


def _class_block(
    cls: ClassDef,
    name: str,
    indent: str,
    highlight: str | None = None,
    marks: Marks | None = None,
    known: AbstractSet[str] = frozenset(),
    compact: bool = True,
) -> list[str]:
    """A class with its members. An attribute the arrows already show is left out, unless a
    change marks it (step 60): then it's what the change is about."""
    keyword = {
        "class": "class",
        "interface": "interface",
        "abstract": "abstract class",
        "enum": "enum",
    }[cls.kind]
    marks = marks or {}
    color = _fill(f"class:{cls.name}", highlight, marks)
    members = (f"method:{cls.name}.", f"attribute:{cls.name}.")
    if not color and highlight and highlight.startswith(f"method:{cls.name}."):
        color = f" {HIGHLIGHT_PART}"
    elif not color and any(key.startswith(members) for key in marks):
        color = f" {MARK_PART}"
    lines = [f'{indent}{keyword} "{_quote(cls.name)}" as {name}{color} {{']
    arrows = _arrow_counts(cls, known, marks) if compact else Counter()
    for attribute in cls.attributes:
        mark = marks.get(f"attribute:{cls.name}.{attribute.name}")
        if cls.kind != "enum" and not mark and _shown_by_arrow(attribute.type, arrows):
            continue
        if cls.kind == "enum":
            lines.append(f"{indent}  {_in_color(_text(attribute.name), mark)}")
        else:
            text = f"{_text(attribute.name)}: {_text(attribute.type)}"
            lines.append(f"{indent}  +{_in_color(text, mark)}")
    for method in cls.methods:
        signature = _signature(method)
        if highlight == f"method:{cls.name}.{method.name}":
            signature = _marked(signature)
        else:
            signature = _in_color(signature, marks.get(f"method:{cls.name}.{method.name}"))
        lines.append(f"{indent}  +{signature}")
    lines.append(f"{indent}}}")
    return lines


def class_diagram(
    model: DesignModel,
    highlight: str | None = None,
    marks: Marks | None = None,
    compact: bool = True,
) -> str:
    lines = ["hide empty members", "skinparam packageStyle folder"]
    classes = _Aliases(names=[c.name for c in model.classes])
    packages = _Aliases("pkg_", [c.name for c in model.components])
    components = [c.name for c in model.components]
    known = {c.name for c in model.classes}
    for component in components:
        members = [c for c in model.classes if c.component == component]
        if not members:
            continue
        lines.append(f'package "{_quote(component)}" as {packages(component)} {{')
        for cls in members:
            lines += _class_block(cls, classes(cls.name), "  ", highlight, marks, known, compact)
        lines.append("}")
    for cls in model.classes:  # classes without (a known) component
        if cls.component not in components:
            lines += _class_block(cls, classes(cls.name), "", highlight, marks, known, compact)
    for cls in model.classes:
        for relation in cls.relations:
            if relation.target not in known:
                continue  # reported by diagram_check; PlantUML would invent a class
            mark = (marks or {}).get(f"relation:{cls.name} → {relation.target}")
            label = f" : {_in_color(_text(relation.label), mark)}" if relation.label else ""
            arrow = _colored(_ARROWS[relation.type], mark)
            lines.append(f"{classes(cls.name)} {arrow} {classes(relation.target)}{label}")
    return _wrap(lines, "Classes")


# ---------------------------------------------------------------- sequence


def sequence_diagram(
    model: DesignModel,
    scenario: Scenario,
    highlight: str | None = None,
    marks: Marks | None = None,
) -> str:
    actors = {a.name for a in model.actors}
    classes = {c.name: c for c in model.classes}
    lines = ["autonumber", "hide footbox"]
    order: list[str] = []
    for message in scenario.messages:
        for name in (message.from_, message.to):
            if name not in order:
                order.append(name)
    participants = _Aliases("p_", order)
    for name in order:
        kind = "actor" if name in actors else "participant"
        lines.append(f'{kind} "{_quote(name)}" as {participants(name)}')
    if not scenario.messages:  # PlantUML can't draw a sequence diagram without one
        lines.append('participant "(no messages yet)" as p_none')
    for message in scenario.messages:
        target = classes.get(message.to)
        method = (
            next((m for m in target.methods if m.name == message.call), None) if target else None
        )
        params = ", ".join(_text(p.name) for p in method.params) if method else ""
        call = f"{_text(message.call)}({params})"
        arrow = "->"
        if highlight == f"method:{message.to}.{message.call}":
            call, arrow = _marked(call), f"-[{HIGHLIGHT_TEXT}]>"
        else:
            key = f"message:{scenario.id}:{message.from_} → {message.to}.{message.call}"
            mark = (marks or {}).get(key)
            call, arrow = _in_color(call, mark), _colored(arrow, mark, "bold")
        lines.append(f"{participants(message.from_)} {arrow} {participants(message.to)} : {call}")
    return _wrap(lines, f"{scenario.id}: {scenario.name} ({scenario.use_case_id})")


# ---------------------------------------------------------------- activity


def _label(text: str) -> str:
    """An activity label: ';' would end it early."""
    return _text(text.replace(";", ","))


def _condition(text: str) -> str:
    return _label(text).replace("(", "[").replace(")", "]").rstrip("?")


def _steps(steps: list[ActivityStep], indent: str) -> list[str]:
    lines: list[str] = []
    for step in steps:
        if isinstance(step, str):
            lines.append(f"{indent}:{_label(step)};")
        elif isinstance(step, IfStep):
            lines.append(f"{indent}if ({_condition(step.if_)}?) then (yes)")
            lines += _steps(step.then, indent + "  ")
            if step.else_:
                lines.append(f"{indent}else (no)")
                lines += _steps(step.else_, indent + "  ")
            lines.append(f"{indent}endif")
        elif isinstance(step, LoopStep):
            lines.append(f"{indent}while ({_condition(step.while_)}?) is (yes)")
            lines += _steps(step.do, indent + "  ")
            lines.append(f"{indent}endwhile (no)")
    return lines


def activity_diagram(activity: Activity) -> str:
    name = f": {activity.name}" if activity.name else ""
    lines = ["start", *_steps(activity.steps, ""), "stop"]
    return _wrap(lines, f"{activity.id}{name} ({activity.use_case_id})")


# ---------------------------------------------------------------- component + deployment


def component_diagram(
    model: DesignModel, highlight: str | None = None, marks: Marks | None = None
) -> str:
    # Left to right, so a component's interfaces stack vertically: side by side, their
    # names (drawn under the circles) overlapped ("book list pageHTTP user interface",
    # found by using the new UI).
    lines = ["left to right direction"]
    components = _Aliases("comp_", [c.name for c in model.components])
    interfaces = sorted({i for c in model.components for i in (*c.provides, *c.requires)})
    interface_alias = _Aliases("if_", interfaces)
    for component in model.components:
        color = _fill(f"component:{component.name}", highlight, marks)
        lines.append(f'component "{_quote(component.name)}" as {components(component.name)}{color}')
    for interface in interfaces:
        lines.append(f'interface "{_quote(interface)}" as {interface_alias(interface)}')
    for component in model.components:
        for interface in component.provides:
            lines.append(f"{components(component.name)} -- {interface_alias(interface)}")
        for interface in component.requires:
            lines.append(f"{components(component.name)} ..> {interface_alias(interface)} : use")
    # Step 37: the HTTP interface a component provides, with its endpoints.
    for component in model.components:
        offered = [e for e in getattr(model, "endpoints", []) if e.component == component.name]
        if offered:
            routes = "\\n".join(_quote(f"{e.id} {e.route}") for e in offered)
            name = interface_alias(f"\0http {component.name}")
            lines.append(f'interface "HTTP API\\n{routes}" as {name}')
            lines.append(f"{components(component.name)} -- {name}")
    return _wrap(lines, "Components")


def deployment_diagram(
    model: DesignModel, highlight: str | None = None, marks: Marks | None = None
) -> str:
    """Nodes with the components they run. A component on several nodes is drawn on
    each of them; a dependency goes to the provider on the same node if there is one."""
    lines = []
    nodes = _Aliases("node_", [n.name for n in model.deployment_nodes])
    instances: dict[str, list[tuple[str, str]]] = {}  # component -> [(node, alias)]
    names = _Aliases("comp_")
    for node in model.deployment_nodes:
        color = _fill(f"deploy:{node.name}", highlight, marks)
        lines.append(f'node "{_quote(node.name)}" as {nodes(node.name)}{color} {{')
        for component in dict.fromkeys(node.runs):
            # The first instance keeps the component diagram's alias (comp_web).
            instance = (
                names(component)
                if component not in instances
                else names(f"{component}\0{node.name}")
            )
            instances.setdefault(component, []).append((node.name, instance))
            color = _fill(f"component:{component}", highlight, marks)
            lines.append(f'  component "{_quote(component)}" as {instance}{color}')
        lines.append("}")
    for component in model.components:
        if component.name not in instances:
            instance = names(component.name)
            instances[component.name] = [("", instance)]
            color = _fill(f"component:{component.name}", highlight, marks)
            lines.append(f'component "{_quote(component.name)}" as {instance}{color}')
    providers = {i: c.name for c in model.components for i in c.provides}
    for component in model.components:
        for interface in component.requires:
            provider = providers.get(interface)
            if not provider or provider == component.name or provider not in instances:
                continue
            for node, instance in instances.get(component.name, []):
                target = next(
                    (a for n, a in instances[provider] if n == node), instances[provider][0][1]
                )
                lines.append(f"{instance} ..> {target} : {_text(interface)}")
    return _wrap(lines, "Deployment")


# ---------------------------------------------------------------- all


def all_diagrams(
    model: DesignModel,
    system: str = "System",
    highlight: str | None = None,
    marks: Marks | None = None,
    compact: bool = True,
) -> list[Diagram]:
    """Every diagram of the model, in the order the Design tab shows them.
    `system` names the system boundary in the use case diagram (the project name).
    `highlight`: an element chosen in the Trace tab (step 18), e.g. class:Loan,
    method:LoanService.borrow, UC-02, component:web, deploy:<node>, drawn in color.
    `marks`: what a change added, changed or removed (step 60), each in its color.
    `compact` (step 61) is for people: no attribute the arrows already show, the requirements
    of a use case short. An agent reads them with compact=False: every detail, and its input
    stays what it was when its answers were recorded (cache/, tests/recordings)."""
    h, m = highlight, marks
    use_cases = use_case_diagram(model, system, h, m, compact)
    diagrams = [Diagram("use_case", "use_case", "Use case", use_cases)]
    diagrams.append(Diagram("class", "class", "Class", class_diagram(model, h, m, compact)))
    for scenario in model.scenarios:
        diagrams.append(
            Diagram(
                "sequence",
                f"sequence_{scenario.id}",
                f"{scenario.id}: {scenario.name}",
                sequence_diagram(model, scenario, h, m),
            )
        )
    for activity in model.activities:
        diagrams.append(
            Diagram(
                "activity",
                f"activity_{activity.id}",
                f"{activity.id}: {activity.name or activity.use_case_id}",
                activity_diagram(activity),
            )
        )
    diagrams.append(Diagram("component", "component", "Component", component_diagram(model, h, m)))
    diagrams.append(
        Diagram("deployment", "deployment", "Deployment", deployment_diagram(model, h, m))
    )
    return diagrams
