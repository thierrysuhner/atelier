"""Stable IDs (behaviour rule R11).

- Agents mark new elements with placeholders (`REQ-NEW-1`); our code turns
  them into the next free ID. IDs an agent invents itself are treated the same
  way, so an LLM can never reuse an old ID.
- Existing IDs must come back unchanged. An agent output that drops an existing
  element without listing it in `deletions` is rejected.
- Renaming a class or method must be declared (`renames`), so references follow.
- IDs of deleted elements are never reused: counters remember the highest
  number ever given out.
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field

from app.core.schemas import (
    AC_PATTERN,
    DecisionLog,
    DesignModel,
    Endpoint,
    RequirementsDoc,
)

# Digits per ID kind: REQ-001, UC-01, ...
WIDTH = {"REQ": 3, "UC": 2, "SC": 2, "ACT": 2, "Q": 3, "D": 3, "API": 2}


class AgentOutputError(ValueError):
    """An agent's output breaks the ID rules; it is not saved (the agent should fix it)."""


class Rename(BaseModel):
    kind: Literal["class", "method"]
    old: str = Field(description="class name, or Class.method for a method")
    new: str = Field(description="new class name, or Class.method for a method")


def plain_renames(renames: list[Rename]) -> list[Rename]:
    """Renames as names only: "TaskService.add_task(title)" → "TaskService.add_task". Seen
    when re-recording step 44: the model wrote a changed parameter list as a rename; once the
    lists are gone, a rename to the same name is no rename and is dropped."""
    plain = [
        rename.model_copy(update={"old": _name_only(rename.old), "new": _name_only(rename.new)})
        for rename in renames
    ]
    return [rename for rename in plain if rename.old != rename.new]


def _name_only(name: str) -> str:
    return name.split("(", 1)[0].strip()


Counters = dict[str, int]


# ---------------------------------------------------------------- allocator


def _number(element_id: str, prefix: str) -> int | None:
    match = re.fullmatch(rf"{re.escape(prefix)}-?(\d+)", element_id)
    return int(match.group(1)) if match else None


def next_id(prefix: str, counters: Counters, existing: list[str]) -> str:
    """Next free ID for `prefix` (REQ, UC, ..., or REQ-001-AC for criteria).

    Uses the highest number ever given out (counters) or currently in use,
    whichever is higher, so deleted IDs are never reused.
    """
    in_use = [n for n in (_number(e, prefix) for e in existing) if n is not None]
    highest = max([counters.get(prefix, 0), *in_use])
    counters[prefix] = highest + 1
    if prefix.endswith("-AC"):
        return f"{prefix}{highest + 1}"
    return f"{prefix}-{highest + 1:0{WIDTH[prefix]}d}"


def remember_ids(counters: Counters, ids: list[str]) -> None:
    """Update counters with IDs that exist now (e.g. written by hand)."""
    for element_id in ids:
        ac = re.fullmatch(AC_PATTERN, element_id)
        if ac:
            number = _number(element_id, f"{ac.group('req')}-AC")  # None for placeholders
            if number is not None:
                key = f"{ac.group('req')}-AC"
                counters[key] = max(counters.get(key, 0), number)
            continue
        for prefix in WIDTH:
            number = _number(element_id, prefix)
            if number is not None:
                counters[prefix] = max(counters.get(prefix, 0), number)


# ---------------------------------------------------------------- helpers


def _deleted(element_id: str, deletions: list[str]) -> bool:
    """Listed as deleted, or a criterion of a deleted requirement."""
    if element_id in deletions:
        return True
    ac = re.fullmatch(AC_PATTERN, element_id)
    return bool(ac and ac.group("req") in deletions)


def _check_nothing_dropped(old_ids: list[str], new_ids: list[str], deletions: list[str]) -> None:
    missing = [i for i in old_ids if i not in new_ids and not _deleted(i, deletions)]
    if missing:
        raise AgentOutputError(
            "These existing elements are missing from the output but were not listed as "
            f"deleted: {', '.join(missing)}. Keep them, or list them in `deletions`."
        )


def _is_new(element_id: str, old_ids: set[str]) -> bool:
    return element_id not in old_ids


# ---------------------------------------------------------------- requirements


def apply_requirements_output(
    old: RequirementsDoc | None,
    new: RequirementsDoc,
    deletions: list[str],
    counters: Counters,
) -> RequirementsDoc:
    """Check an agent's requirements output and give new elements real IDs."""
    new = new.model_copy(deep=True)
    old_ids = old.all_ids() if old else []
    remember_ids(counters, old_ids)
    _check_nothing_dropped(old_ids, new.all_ids(), deletions)
    old_set = set(old_ids)
    taken = list(old_ids)

    for requirement in new.requirements:
        if _is_new(requirement.id, old_set):
            requirement.id = next_id("REQ", counters, taken)
            taken.append(requirement.id)
        for criterion in requirement.acceptance_criteria:
            if _is_new(criterion.id, old_set):
                criterion.id = next_id(f"{requirement.id}-AC", counters, taken)
                taken.append(criterion.id)
    for question in new.open_questions:
        if _is_new(question.id, old_set):
            question.id = next_id("Q", counters, taken)
            taken.append(question.id)
    # Validate again: IDs changed, and the criterion prefixes must match.
    return RequirementsDoc.model_validate(new.model_dump(by_alias=True))


# ---------------------------------------------------------------- design


def rename_class(model: DesignModel, old: str, new: str) -> DesignModel:
    """Rename a class everywhere it is referenced."""
    model = model.model_copy(deep=True)

    def swap(text: str | None) -> str | None:
        if text is None:
            return None
        return re.sub(rf"\b{re.escape(old)}\b", new, text)

    for cls in model.classes:
        if cls.name == old:
            cls.name = new
        for relation in cls.relations:
            if relation.target == old:
                relation.target = new
        for attribute in cls.attributes:
            attribute.type = swap(attribute.type)
        for method in cls.methods:
            method.returns = swap(method.returns)
            for param in method.params:
                param.type = swap(param.type)
    for scenario in model.scenarios:
        for message in scenario.messages:
            if message.from_ == old:
                message.from_ = new
            if message.to == old:
                message.to = new
    for endpoint in getattr(model, "endpoints", []):
        owner, dot, method = endpoint.handler.partition(".")
        if owner == old:
            endpoint.handler = f"{new}{dot}{method}"
    return model


def rename_method(model: DesignModel, old: str, new: str) -> DesignModel:
    """Rename `Class.old` to `Class.new` (the class stays the same)."""
    class_name, old_method = old.split(".", 1)
    new_class, new_method = new.split(".", 1)
    if new_class != class_name:
        raise AgentOutputError(f"rename {old} -> {new}: a method rename can't change the class")
    model = model.model_copy(deep=True)
    for cls in model.classes:
        if cls.name == class_name:
            for method in cls.methods:
                if method.name == old_method:
                    method.name = new_method
    for scenario in model.scenarios:
        for message in scenario.messages:
            if message.to == class_name and message.call == old_method:
                message.call = new_method
    for endpoint in getattr(model, "endpoints", []):
        if endpoint.handler == old:
            endpoint.handler = new
    return model


def follow_renames(endpoints: list[Endpoint], renames: list[Rename]) -> list[Endpoint]:
    """The API contract's handlers after classes or methods were renamed (step 37)."""
    endpoints = [e.model_copy() for e in endpoints]
    for rename in renames:
        for endpoint in endpoints:
            owner, dot, method = endpoint.handler.partition(".")
            if rename.kind == "class" and owner == rename.old:
                endpoint.handler = f"{rename.new}{dot}{method}"
            elif rename.kind != "class" and endpoint.handler == rename.old:
                endpoint.handler = rename.new
    return endpoints


def apply_renames(model: DesignModel, renames: list[Rename]) -> DesignModel:
    for rename in renames:
        if rename.kind == "class":
            names = {c.name for c in model.classes}
            if rename.old not in names:
                raise AgentOutputError(f"rename: there is no class {rename.old}")
            if rename.new in names:
                raise AgentOutputError(f"rename: a class called {rename.new} already exists")
            model = rename_class(model, rename.old, rename.new)
        else:
            # Found in step 9: a model wrote "borrow" instead of "LoanService.borrow",
            # and the split below crashed instead of asking the agent to fix it.
            for name in (rename.old, rename.new):
                if name.count(".") != 1 or not all(name.split(".")):
                    raise AgentOutputError(f"rename: write a method as Class.method (got {name!r})")
            class_name, old_method = rename.old.split(".", 1)
            cls = next((c for c in model.classes if c.name == class_name), None)
            if cls is None or old_method not in {m.name for m in cls.methods}:
                raise AgentOutputError(f"rename: there is no method {rename.old}")
            if rename.new.split(".", 1)[1] in {m.name for m in cls.methods}:
                raise AgentOutputError(f"rename: a method called {rename.new} already exists")
            model = rename_method(model, rename.old, rename.new)
    # Validate the result: a rename must never produce an unreadable design.
    return DesignModel.model_validate(model.model_dump(by_alias=True))


def apply_design_output(
    old: DesignModel | None,
    new: DesignModel,
    renames: list[Rename],
    deletions: list[str],
    counters: Counters,
) -> DesignModel:
    """Check an agent's design output and give new elements real IDs.

    Renames are applied to the old model first, so a renamed class doesn't
    count as "dropped".
    """
    new = new.model_copy(deep=True)
    if old is not None and renames:
        old = apply_renames(old, renames)
    old_ids = old.all_ids() if old else []
    remember_ids(counters, old_ids)
    _check_nothing_dropped(old_ids, new.all_ids(), deletions)
    old_set = set(old_ids)
    taken = list(old_ids)

    mapping: dict[str, str] = {}
    for element_list, prefix in (
        (new.use_cases, "UC"),
        (new.scenarios, "SC"),
        (new.activities, "ACT"),
        (getattr(new, "endpoints", []), "API"),
    ):
        for element in element_list:
            if _is_new(element.id, old_set):
                real = next_id(prefix, counters, taken)
                mapping[element.id] = real
                element.id = real
                taken.append(real)

    # Update references to renumbered use cases.
    for cls in new.classes:
        cls.use_case_ids = [mapping.get(i, i) for i in cls.use_case_ids]
    for element in (*new.scenarios, *new.activities):
        element.use_case_id = mapping.get(element.use_case_id, element.use_case_id)
    for endpoint in getattr(new, "endpoints", []):
        endpoint.use_case_ids = [mapping.get(i, i) for i in endpoint.use_case_ids]
    return DesignModel.model_validate(new.model_dump(by_alias=True))


# ---------------------------------------------------------------- decisions


def apply_decisions_output(
    old: DecisionLog | None,
    new: DecisionLog,
    deletions: list[str],
    counters: Counters,
) -> DecisionLog:
    new = new.model_copy(deep=True)
    old_ids = [d.id for d in old.decisions] if old else []
    remember_ids(counters, old_ids)
    _check_nothing_dropped(old_ids, [d.id for d in new.decisions], deletions)
    taken = list(old_ids)
    for decision in new.decisions:
        if decision.id not in old_ids:
            decision.id = next_id("D", counters, taken)
            taken.append(decision.id)
    return DecisionLog.model_validate(new.model_dump(by_alias=True))
