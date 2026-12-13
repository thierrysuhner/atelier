"""What a design proposal changes, element by element (step 9).

The developer sees a change list ("class Loan removed", "LoanService.borrow:
parameter added", "SC-01: message added") next to the current and proposed
diagrams, instead of a raw JSON diff. Declared renames are shown as renames, not
as one class removed and another added.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from app.core.diagrams import Diagram, Marks, all_diagrams
from app.core.ids import Rename
from app.core.schemas import ClassDef, DecisionLog, DesignModel, Message, Method


@dataclass(frozen=True)
class Change:
    kind: str  # actor, use case, class, attribute, method, relation, scenario, message, ...
    element: str  # its ID or name, e.g. UC-03, Loan, LoanService.borrow
    change: str  # added | removed | changed | renamed
    detail: str = ""

    def text(self) -> str:
        detail = f": {self.detail}" if self.detail else ""
        return f"{self.kind} {self.element} {self.change}{detail}"


def _by(items, key) -> dict:
    return {key(item): item for item in items}


def _keyed_diff(kind: str, old: dict, new: dict, describe) -> list[Change]:
    """Added / removed / changed for two dicts of elements (key -> element)."""
    changes = [Change(kind, k, "removed") for k in old if k not in new]
    for key, item in new.items():
        if key not in old:
            changes.append(Change(kind, key, "added"))
        elif old[key] != item:
            changes.append(Change(kind, key, "changed", describe(old[key], item)))
    return changes


def _fields(old, new, names: list[str]) -> str:
    """Which of the given fields differ, e.g. "actors, requirement_ids"."""
    return ", ".join(n for n in names if getattr(old, n) != getattr(new, n))


def _signature(method: Method) -> str:
    params = ", ".join(f"{p.name}: {p.type}" for p in method.params)
    return f"{method.name}({params})" + (f": {method.returns}" if method.returns else "")


def _method_changes(cls: str, old: ClassDef, new: ClassDef) -> list[Change]:
    changes = []
    old_m, new_m = _by(old.methods, lambda m: m.name), _by(new.methods, lambda m: m.name)
    for name in old_m:
        if name not in new_m:
            changes.append(Change("method", f"{cls}.{name}", "removed"))
    for name, method in new_m.items():
        if name not in old_m:
            changes.append(Change("method", f"{cls}.{name}", "added", _signature(method)))
        elif old_m[name] != method:
            before = old_m[name]
            parts = []
            if _signature(before) != _signature(method):
                parts.append(f"{_signature(before)} → {_signature(method)}")
            if before.contract != method.contract:
                parts.append("contract changed")
            if before.description != method.description:
                parts.append("description changed")
            changes.append(Change("method", f"{cls}.{name}", "changed", "; ".join(parts)))
    old_a, new_a = _by(old.attributes, lambda a: a.name), _by(new.attributes, lambda a: a.name)
    changes += [
        c
        for c in _keyed_diff(
            "attribute",
            {f"{cls}.{k}": v for k, v in old_a.items()},
            {f"{cls}.{k}": v for k, v in new_a.items()},
            lambda a, b: f"{a.type} → {b.type}",
        )
    ]
    # By type and target: a changed label is a change, not "removed" + "added" with the
    # same text (found in the check after step 21: 30 such lines for added labels).
    old_r = {(r.type, r.target): r.label for r in old.relations}
    new_r = {(r.type, r.target): r.label for r in new.relations}
    for kind, target in sorted(old_r.keys() - new_r.keys()):
        changes.append(Change("relation", f"{cls} → {target}", "removed", kind))
    for kind, target in sorted(new_r.keys() - old_r.keys()):
        changes.append(Change("relation", f"{cls} → {target}", "added", kind))
    for kind, target in sorted(old_r.keys() & new_r.keys()):
        before, after = old_r[(kind, target)], new_r[(kind, target)]
        if before != after:
            changes.append(
                Change(
                    "relation",
                    f"{cls} → {target}",
                    "changed",
                    f"label {before or '(none)'!r} → {after or '(none)'!r}".replace(
                        "'(none)'", "none"
                    ),
                )
            )
    return changes


def _class_changes(old: DesignModel, new: DesignModel) -> list[Change]:
    changes = []
    old_c, new_c = _by(old.classes, lambda c: c.name), _by(new.classes, lambda c: c.name)
    for name in old_c:
        if name not in new_c:
            changes.append(Change("class", name, "removed"))
    for name, cls in new_c.items():
        if name not in old_c:
            changes.append(Change("class", name, "added", f"in {cls.component or 'no component'}"))
            continue
        before = old_c[name]
        fields = _fields(before, cls, ["kind", "component", "use_case_ids"])
        if fields:
            changes.append(Change("class", name, "changed", fields))
        changes += _method_changes(name, before, cls)
    return changes


def _message(m: Message) -> str:
    return f"{m.from_} → {m.to}.{m.call}"


def _scenario_changes(old: DesignModel, new: DesignModel) -> list[Change]:
    changes = []
    old_s, new_s = _by(old.scenarios, lambda s: s.id), _by(new.scenarios, lambda s: s.id)
    for sid in old_s:
        if sid not in new_s:
            changes.append(Change("scenario", sid, "removed", old_s[sid].name))
    for sid, scenario in new_s.items():
        if sid not in old_s:
            changes.append(Change("scenario", sid, "added", scenario.name))
            continue
        before = old_s[sid]
        if before.name != scenario.name or before.use_case_id != scenario.use_case_id:
            changes.append(
                Change(
                    "scenario", sid, "changed", _fields(before, scenario, ["name", "use_case_id"])
                )
            )
        old_msgs = [_message(m) for m in before.messages]
        new_msgs = [_message(m) for m in scenario.messages]
        for text in old_msgs:
            if text not in new_msgs:
                changes.append(Change("message", sid, "removed", text))
        for text in new_msgs:
            if text not in old_msgs:
                changes.append(Change("message", sid, "added", text))
        if sorted(old_msgs) == sorted(new_msgs) and old_msgs != new_msgs:
            changes.append(Change("message", sid, "changed", "new order"))
    return changes


def _apply_renames(old: DesignModel, renames: list[Rename]) -> tuple[DesignModel, list[Change]]:
    """Compare against the old model with the renames applied, so a rename is listed
    once ("renamed") instead of as removed + added."""
    from app.core.ids import AgentOutputError, apply_renames

    if not renames:
        return old, []
    try:
        renamed = apply_renames(old, renames)
    except AgentOutputError:
        return old, []
    kinds = {"class": "class", "method": "method"}
    return renamed, [Change(kinds[r.kind], r.old, "renamed", f"→ {r.new}") for r in renames]


def design_diff(
    old: DesignModel | None, new: DesignModel, renames: list[Rename] | None = None
) -> list[Change]:
    """All changes from `old` to `new`, in the order the diagrams are shown."""
    if old is None:
        return [Change("design", "", "added", "first design")]
    old, changes = _apply_renames(old, renames or [])
    if old.tech_stack != new.tech_stack:
        detail = ", ".join(
            f"{name}: {getattr(old.tech_stack, name)} → {getattr(new.tech_stack, name)}"
            for name in ("language", "framework", "database", "interface")
            if getattr(old.tech_stack, name) != getattr(new.tech_stack, name)
        )
        changes.append(Change("tech stack", "", "changed", detail))
    changes += _keyed_diff(
        "actor", _by(old.actors, lambda a: a.id), _by(new.actors, lambda a: a.id),
        lambda a, b: f"{a.name} → {b.name}",
    )  # fmt: skip
    changes += _keyed_diff(
        "use case", _by(old.use_cases, lambda u: u.id), _by(new.use_cases, lambda u: u.id),
        lambda a, b: _fields(a, b, ["name", "actors", "requirement_ids", "description"]),
    )  # fmt: skip
    changes += _class_changes(old, new)
    changes += _scenario_changes(old, new)
    changes += _keyed_diff(
        "activity", _by(old.activities, lambda a: a.id), _by(new.activities, lambda a: a.id),
        lambda a, b: _fields(a, b, ["name", "use_case_id", "steps"]),
    )  # fmt: skip
    changes += _keyed_diff(
        "component", _by(old.components, lambda c: c.name), _by(new.components, lambda c: c.name),
        lambda a, b: _fields(a, b, ["provides", "requires"]),
    )  # fmt: skip
    changes += _keyed_diff(
        "deployment node",
        _by(old.deployment_nodes, lambda n: n.name),
        _by(new.deployment_nodes, lambda n: n.name),
        lambda a, b: f"runs {', '.join(a.runs)} → {', '.join(b.runs)}",
    )
    return changes


def diagram_of(change: Change) -> str | None:
    """The diagram (key, as in all_diagrams) a change shows up in; None if no diagram
    draws it (the tech stack, contracts, descriptions, use case lists of a class)."""
    if change.change == "changed" and not _drawn(change):
        return None
    if change.kind in ("actor", "use case"):
        return "use_case"
    if change.kind in ("class", "attribute", "method", "relation"):
        return "class"
    if change.kind in ("scenario", "message"):
        return f"sequence_{change.element}"
    if change.kind == "activity":
        return f"activity_{change.element}"
    if change.kind == "component":
        return "component"
    if change.kind == "deployment node":
        return "deployment"
    return None


def _drawn(change: Change) -> bool:
    """Whether a "changed" entry touches something the diagrams draw."""
    if change.kind == "method":
        return "→" in change.detail  # the signature; contracts/descriptions aren't drawn
    fields = {f.strip() for f in change.detail.split(",") if f.strip()}
    if change.kind == "class":
        return bool(fields - {"use_case_ids"})
    if change.kind == "use case":
        return bool(fields - {"description"})
    return True


def _mark_key(change: Change, name: str, detail: str) -> str | None:
    """The diagrams' key of the element a change is about (see diagrams.Marks)."""
    keys = {
        "actor": f"actor:{name}",
        "use case": name,
        "class": f"class:{name}",
        "method": f"method:{name}",
        "attribute": f"attribute:{name}",
        "relation": f"relation:{name}",
        "component": f"component:{name}",
        "deployment node": f"deploy:{name}",
    }
    if change.kind == "message" and change.change in ("added", "removed"):
        return f"message:{name}:{detail}"
    return keys.get(change.kind)


def _as_before(changes: list[Change]):
    """A change's element and detail under the names the diagram before it draws. The diff
    compares with the old design with its renames applied, so a change inside a renamed
    class has the new name ("method Lending.return_book removed"), which the diagram before
    doesn't have (review of PR #20: nothing in a renamed class was red before)."""
    classes: dict[str, str] = {}
    methods: dict[str, str] = {}
    for change in changes:
        if change.change == "renamed":
            new = change.detail.removeprefix("→").strip()
            (classes if change.kind == "class" else methods)[new] = change.element

    def cls(name: str) -> str:
        return classes.get(name, name)

    def member(name: str) -> str:  # Class.member; a method renamed after its class too
        owner, dot, rest = methods.get(name, name).partition(".")
        return f"{cls(owner)}{dot}{rest}"

    def named(change: Change) -> tuple[str, str]:
        name, detail = change.element, change.detail
        if change.change == "renamed":
            return name, detail  # already the old name
        if change.kind == "class":
            name = cls(name)
        elif change.kind in ("method", "attribute"):
            name = member(name)
        elif change.kind == "relation":
            source, _, target = name.partition(" → ")
            name = f"{cls(source)} → {cls(target)}"
        elif change.kind == "message":
            source, _, call = detail.partition(" → ")
            detail = f"{cls(source)} → {member(call)}"
        return name, detail

    return named


def change_marks(changes: list[Change], side: Literal["before", "after"]) -> Marks:
    """Step 60: what to color in the diagram before a change (what it removes or changes)
    and after it (what it adds or changes). Asked for while using it: in the diagrams
    before and after, the changed elements were hard to find."""
    marks: Marks = {}
    before = _as_before(changes) if side == "before" else None
    for change in changes:
        if change.change == "changed" and not _drawn(change):
            continue  # nothing of it is drawn (a contract, a description)
        name, detail = before(change) if before else (change.element, change.detail)
        if change.change == "renamed":
            mark = "changed"
            if side == "after":
                name = change.detail.removeprefix("→").strip()
        elif change.change == "changed":
            mark = "changed"
        elif change.change == ("added" if side == "after" else "removed"):
            mark = change.change
        else:
            continue
        key = _mark_key(change, name, detail)
        if key is not None:
            marks.setdefault(key, mark)
    return marks


def decisions_diff(old: DecisionLog | None, new: DecisionLog | None) -> list[Change]:
    old_d = _by(old.decisions, lambda d: d.id) if old else {}
    new_d = _by(new.decisions, lambda d: d.id) if new else {}
    changes = _keyed_diff(
        "decision",
        old_d,
        new_d,
        lambda a, b: _fields(a, b, ["topic", "choice", "alternatives", "rationale", "affected"]),
    )
    return [
        Change(
            c.kind,
            f"{c.element} ({new_d.get(c.element, old_d.get(c.element)).topic})",
            c.change,
            c.detail,
        )
        for c in changes
    ]


def changed_diagrams(
    old: DesignModel | None,
    new: DesignModel,
    system: str = "System",
    changes: list[Change] | None = None,
) -> list[tuple[Diagram | None, Diagram | None]]:
    """(current, proposed) for every diagram whose PlantUML differs, in tab order. With
    `changes` (design_diff's), both are drawn with what changed in color (step 60)."""
    # Which diagrams changed is decided on every detail: the compact view leaves out an
    # attribute the arrows show, and a change to it alone would otherwise not count (step 61).
    before = {d.key: d for d in all_diagrams(old, system, compact=False)} if old else {}
    after = {d.key: d for d in all_diagrams(new, system, compact=False)}
    keys = list(dict.fromkeys([*after, *before]))
    changed = [
        k
        for k in keys
        if (before.get(k).puml if k in before else None)
        != (after.get(k).puml if k in after else None)
    ]
    # Shown compact, and with `changes` in color (compared without the colors, which differ
    # on both sides).
    old_marks = change_marks(changes, "before") if changes else None
    new_marks = change_marks(changes, "after") if changes else None
    before = {d.key: d for d in all_diagrams(old, system, marks=old_marks)} if old else {}
    after = {d.key: d for d in all_diagrams(new, system, marks=new_marks)}
    return [(before.get(k), after.get(k)) for k in changed]
